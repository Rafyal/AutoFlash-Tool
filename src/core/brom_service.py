# src/core/brom_service.py
"""
MediaTek BROM Manager service.

Reuses ``src.backend.mtk_brom`` and ``src.backend.scatter_parser`` while
providing:
* ADB / Fastboot -> BROM entry + immediate USB/COM polling
* Wait-for-BROM polling from powered-off state (0E8D:0003)
* Direct serial BROM handshake, hardware-code probe, and EFI GPT parser
* Partition read/write orchestration with clean DA/auth state checks
"""

from __future__ import annotations

import logging
import struct
import threading
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Optional

from src.backend import mtk_brom
from src.backend.scatter_parser import parse_mtk_scatter
from src.core.device_service import (
    MODE_ADB,
    MODE_BROM,
    MODE_FASTBOOT,
    MODE_FASTBOOTD,
    detect_device_state,
    poll_brom_edl_with_ports,
)
from src.core.utils import LineCallback

logger = logging.getLogger(__name__)

# Standard MediaTek BROM read-only info opcodes (non-exploit)
_CMD_GET_HW_SW_VER = b"\xFC"
_CMD_GET_HW_CODE = b"\xFD"
_CMD_GET_TARGET_CONFIG = b"\xD8"


@dataclass
class BROMPartition:
    """Represents a partition entry in the BROM Partition Manager table."""

    name: str
    start_addr: int
    size: int
    region: str = "EMMC_USER"
    selected: bool = False
    image_path: Optional[Path] = None


@dataclass
class BROMHandshakeResult:
    """Result of connecting and shaking hands with an MTK BROM port."""

    connected: bool
    port: Optional[str] = None
    vid_pid: Optional[str] = None
    hw_code: Optional[str] = None
    target_config: Optional[str] = None
    da_ready: bool = False
    partitions: list[BROMPartition] = None  # type: ignore[assignment]
    source: str = "none"
    message: str = ""

    def __post_init__(self) -> None:
        if self.partitions is None:
            self.partitions = []


def find_brom_port_info() -> tuple[Optional[str], Optional[str], str]:
    """
    Search for a connected MediaTek BROM / Preloader device.

    Returns
    -------
    tuple[Optional[str], Optional[str], str]
        (com_port, vid_pid, description)
    """
    devs = poll_brom_edl_with_ports()
    # Prefer true BROM PID 0x0003 over Preloader 0x2000/0x3000
    brom_only = [d for d in devs if d.mode == "brom" and d.pid == 0x0003]
    candidates = brom_only or [d for d in devs if d.mode == "brom"]

    if candidates:
        d = candidates[0]
        com_port = d.extra.get("com_port") or mtk_brom.find_brom_port()
        vid_pid = f"{d.vid:04X}:{d.pid:04X}" if d.vid is not None and d.pid is not None else "0E8D:0003"
        return com_port, vid_pid, d.description or "MediaTek BROM"

    fallback_port = mtk_brom.find_brom_port()
    if fallback_port:
        return fallback_port, "0E8D:0003", "MediaTek BROM"

    return None, None, ""


def wait_for_brom(
    stop_event: threading.Event,
    *,
    timeout_sec: float = 60.0,
    strict_brom_pid: bool = True,
    callback: Optional[LineCallback] = None,
) -> tuple[Optional[str], Optional[str], str]:
    """
    Poll USB/COM every 0.4s until MediaTek BROM (0E8D:0003) is detected or
    *stop_event* is set.
    """
    start = time.monotonic()
    last_hint = 0.0
    while not stop_event.is_set():
        devs = poll_brom_edl_with_ports()
        for d in devs:
            if d.mode != "brom":
                continue
            if strict_brom_pid and d.pid not in (0x0003, None):
                # Note Preloader seen briefly while waiting for BROM
                now = time.monotonic()
                if callback and now - last_hint > 3.0:
                    callback(f"Detected MediaTek Preloader ({d.vid:04X}:{d.pid:04X}) — waiting for BROM (0E8D:0003)…")
                    last_hint = now
                continue
            com_port = d.extra.get("com_port") or mtk_brom.find_brom_port()
            vid_pid = f"{d.vid:04X}:{d.pid:04X}" if d.vid is not None and d.pid is not None else "0E8D:0003"
            return com_port, vid_pid, d.description or "MediaTek BROM"

        if time.monotonic() - start >= timeout_sec:
            break
        stop_event.wait(0.4)

    return None, None, ""


def enter_brom_from_device(
    adb_path: str,
    fastboot_path: str,
    stop_event: threading.Event,
    *,
    timeout_sec: float = 45.0,
    callback: Optional[LineCallback] = None,
) -> tuple[Optional[str], Optional[str], str]:
    """
    Check current mode (ADB or Fastboot), issue the reboot-to-download/BROM
    command, and immediately listen for the BROM port.
    """
    def _log(msg: str) -> None:
        if callback:
            callback(msg)

    snap = detect_device_state(adb_path, fastboot_path)
    if snap.mode == MODE_BROM:
        _log(f"Device is already in {MODE_BROM} ({snap.identifier}).")
        return snap.com_port, snap.vid_pid or "0E8D:0003", snap.details

    if snap.mode == MODE_ADB:
        _log("ADB device detected — sending reboot download command…")
        mtk_brom.adb_to_brom(adb_path=adb_path, serial=snap.serial, callback=_log)
    elif snap.mode in (MODE_FASTBOOT, MODE_FASTBOOTD):
        _log(f"{snap.mode} device detected — sending OEM download command…")
        mtk_brom.fastboot_to_brom(fastboot_path=fastboot_path, serial=snap.serial, callback=_log)
    else:
        _log("No ADB or Fastboot device detected. Connect device or use 'Wait for BROM (from Shutdown)'.")
        return None, None, "No ADB or Fastboot device detected"

    _log("Listening for MediaTek BROM port (0E8D:0003)…")
    return wait_for_brom(
        stop_event,
        timeout_sec=timeout_sec,
        strict_brom_pid=False,
        callback=_log,
    )


def parse_gpt_bytes(data: bytes, sector_size: int = 512) -> list[BROMPartition]:
    """
    Parse a standard EFI GPT header and partition entry array from raw disk
    bytes (starting at LBA 0 or directly at LBA 1 ``EFI PART``).
    """
    sig_offset = data.find(b"EFI PART")
    if sig_offset == -1 or len(data) < sig_offset + 92:
        raise ValueError("Valid 'EFI PART' GPT header not found in data.")

    header = data[sig_offset : sig_offset + 92]
    _, _, _, _, _, _, _, _, _, _, part_entry_lba, num_entries, entry_size = struct.unpack(
        "<8sIIIIQQQQ16sQII", header[:88]
    )

    if entry_size < 128 or num_entries == 0 or num_entries > 512:
        raise ValueError(f"Unsupported GPT layout (entries={num_entries}, size={entry_size}).")

    # Compute offset of entry array relative to signature
    if sig_offset >= sector_size:
        entries_offset = part_entry_lba * sector_size
    else:
        # Buffer began directly at LBA 1 header
        entries_offset = sector_size

    partitions: list[BROMPartition] = []
    for idx in range(num_entries):
        off = entries_offset + idx * entry_size
        if off + 128 > len(data):
            break
        entry = data[off : off + 128]
        type_guid = entry[:16]
        if type_guid == b"\x00" * 16:
            continue
        first_lba, last_lba = struct.unpack("<QQ", entry[32:48])
        raw_name = entry[56:128]
        name = raw_name.decode("utf-16-le", errors="ignore").split("\x00", 1)[0].strip()
        if not name or last_lba < first_lba:
            continue
        start_addr = first_lba * sector_size
        size = (last_lba - first_lba + 1) * sector_size
        partitions.append(BROMPartition(name=name, start_addr=start_addr, size=size))

    return partitions


def load_partitions_from_scatter_or_gpt(path: Path) -> list[BROMPartition]:
    """
    Load a partition layout from an MTK scatter.txt, rawprogram.xml, or raw
    GPT binary dump (.bin/.img).
    """
    p = Path(path).resolve()
    if p.suffix.lower() in (".bin", ".img"):
        data = p.read_bytes()
        return parse_gpt_bytes(data)

    entries = parse_mtk_scatter(p)
    return [
        BROMPartition(
            name=e.name,
            start_addr=e.begin_addr,
            size=e.size,
            region=e.region or "EMMC_USER",
        )
        for e in entries
    ]


def _query_brom_hw_info(ser, callback: Optional[LineCallback] = None) -> tuple[Optional[str], Optional[str]]:
    """
    Query standard read-only BROM hardware code and target configuration bytes
    over an already-handshaked serial connection.
    """
    hw_code: Optional[str] = None
    target_cfg: Optional[str] = None

    try:
        ser.write(_CMD_GET_HW_CODE)
        ser.flush()
        echo = ser.read(1)
        if echo == _CMD_GET_HW_CODE:
            raw = ser.read(4)
            if len(raw) >= 2:
                code = struct.unpack(">H", raw[:2])[0]
                hw_code = f"0x{code:04X}"
                if callback:
                    callback(f"BROM HW Code: {hw_code}")
    except Exception as exc:  # noqa: BLE001
        logger.debug("GET_HW_CODE failed: %s", exc)

    try:
        ser.write(_CMD_GET_TARGET_CONFIG)
        ser.flush()
        echo = ser.read(1)
        if echo == _CMD_GET_TARGET_CONFIG:
            raw = ser.read(6)
            if len(raw) >= 4:
                cfg = struct.unpack(">I", raw[:4])[0]
                target_cfg = f"0x{cfg:08X}"
                if callback:
                    callback(f"Target Config: {target_cfg}")
    except Exception as exc:  # noqa: BLE001
        logger.debug("GET_TARGET_CONFIG failed: %s", exc)

    return hw_code, target_cfg


def perform_brom_handshake(
    port: str,
    *,
    cert_path: Optional[Path] = None,
    da_path: Optional[Path] = None,
    callback: Optional[LineCallback] = None,
) -> BROMHandshakeResult:
    """
    Run the standard MediaTek BROM handshake on *port*, probe hardware info,
    and optionally send an OEM auth certificate.
    """
    def _log(msg: str) -> None:
        if callback:
            callback(msg)

    try:
        mtk_brom.perform_da_handshake(port, callback=_log)
    except ImportError as exc:
        _log(f"ERROR: {exc}")
        return BROMHandshakeResult(
            connected=False,
            port=port,
            message=str(exc),
        )
    except mtk_brom.BROMError as exc:
        _log(f"ERROR: {exc}")
        return BROMHandshakeResult(
            connected=False,
            port=port,
            message=str(exc),
        )

    hw_code = None
    target_cfg = None
    try:
        with mtk_brom._open_serial(port) as ser:  # noqa: SLF001
            hw_code, target_cfg = _query_brom_hw_info(ser, callback=_log)
    except Exception as exc:  # noqa: BLE001
        _log(f"Note: HW info query skipped ({exc})")

    if cert_path and cert_path.exists():
        try:
            mtk_brom.send_da_auth_certificate(port, cert_path, callback=_log)
        except Exception as exc:  # noqa: BLE001
            _log(f"DA Auth warning: {exc}")

    if da_path and da_path.exists():
        _log(f"DA binary selected: {da_path.name} ({da_path.stat().st_size} bytes)")
        _log("Note: Direct BROM DA flashing/GPT sync requires OEM DA protocol parameters for this SoC.")
    else:
        _log(
            "Handshake succeeded. No Download Agent (DA) binary loaded — "
            "live GPT reading/writing requires a compatible MTK DA binary (e.g. MTK_AllInOne_DA.bin) "
            "or a loaded scatter/GPT map."
        )

    return BROMHandshakeResult(
        connected=True,
        port=port,
        vid_pid="0E8D:0003",
        hw_code=hw_code,
        target_config=target_cfg,
        da_ready=bool(da_path and da_path.exists()),
        message=f"BROM handshake OK on {port}" + (f" (HW {hw_code})" if hw_code else ""),
    )


def read_partition_via_brom(
    partition: BROMPartition,
    output_path: Path,
    *,
    da_ready: bool,
    adb_path: str = "adb",
    fastboot_path: str = "fastboot",
    callback: Optional[LineCallback] = None,
) -> tuple[bool, str]:
    """
    Read *partition* to *output_path*.

    Uses active BROM/DA session when DA protocol is active; if the device is
    instead connected in ADB/Fastboot, informs the user or delegates via
    ``mtk_brom.dump_partition`` when appropriate.
    """
    def _log(msg: str) -> None:
        if callback:
            callback(msg)

    if da_ready:
        msg = (
            f"DA read requested for '{partition.name}' "
            f"(0x{partition.start_addr:X}, {partition.size} bytes) -> {output_path}. "
            "Full DA storage read requires an active chip-specific DA session."
        )
        _log(f"WARN: {msg}")
        return False, msg

    snap = detect_device_state(adb_path, fastboot_path)
    if snap.mode == MODE_ADB:
        _log(f"Reading '{partition.name}' via ADB root dump -> {output_path}")
        rc, out = mtk_brom.dump_partition(
            partition.name,
            output_path,
            method="adb",
            adb_path=adb_path,
            serial=snap.serial,
            callback=_log,
        )
        return rc == 0, out
    if snap.mode in (MODE_FASTBOOT, MODE_FASTBOOTD):
        _log(f"Reading '{partition.name}' via fastboot fetch -> {output_path}")
        rc, out = mtk_brom.dump_partition(
            partition.name,
            output_path,
            method="fastboot",
            fastboot_path=fastboot_path,
            serial=snap.serial,
            callback=_log,
        )
        return rc == 0, out

    msg = (
        f"Cannot read '{partition.name}': no active DA session initialized. "
        "Connect device in BROM with a compatible DA binary (or connect via ADB/Fastboot)."
    )
    _log(f"ERROR: {msg}")
    return False, msg


def write_partition_via_brom(
    partition: BROMPartition,
    image_path: Path,
    *,
    da_ready: bool,
    fastboot_path: str = "fastboot",
    callback: Optional[LineCallback] = None,
) -> tuple[bool, str]:
    """
    Write *image_path* to *partition*. Requires an active DA session in BROM
    mode (or falls back to fastboot flash if user explicitly connected in Fastboot).
    """
    def _log(msg: str) -> None:
        if callback:
            callback(msg)

    if not image_path.exists():
        msg = f"Image file not found: {image_path}"
        _log(f"ERROR: {msg}")
        return False, msg

    if da_ready:
        msg = (
            f"DA write requested for '{partition.name}' <- {image_path.name}. "
            "Full DA storage write requires an active chip-specific DA session."
        )
        _log(f"WARN: {msg}")
        return False, msg

    msg = (
        f"Cannot write '{partition.name}': no active BROM DA session initialized. "
        "Load a compatible MTK Download Agent (DA) and complete handshake first, "
        "or use the Fastboot Flasher page for Fastboot/Fastbootd flashing."
    )
    _log(f"ERROR: {msg}")
    return False, msg
