# src/core/fastboot_service.py
"""
Fastboot / Fastbootd Flasher service.

Reuses ``src.backend.flasher.FastbootFlasher`` and
``src.backend.hardware_detective.poll_fastboot_devices`` while adding:
* Fastboot vs Fastbootd detection and mode toggling
* ``fastboot getvar all`` parser supporting A/B slots and dynamic partitions
* Multi-file image auto-matching to partition rows
* Background-safe sequential flashing and erasing with progress updates
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

from src.backend.flasher import FastbootFlasher
from src.backend.hardware_detective import poll_fastboot_devices
from src.core.device_service import MODE_FASTBOOT, MODE_FASTBOOTD, detect_fastboot_submode
from src.core.utils import LineCallback, run_command_capture

logger = logging.getLogger(__name__)

ProgressCallback = Callable[[int, int, str], None]

_GETVAR_PREFIX_RE = re.compile(r"^\s*(?:\(bootloader\)|INFO)\s*", re.IGNORECASE)
_SLOT_SUFFIX_RE = re.compile(r"^(.+)_([ab])$", re.IGNORECASE)


@dataclass
class FastbootPartition:
    """Single partition entry discovered from ``fastboot getvar all``."""

    name: str
    base_name: str
    slot: str = ""
    size_bytes: int = 0
    part_type: str = ""
    is_logical: bool = False
    selected: bool = False
    image_path: Optional[Path] = None


@dataclass
class FastbootDeviceState:
    """Parsed state of a connected Fastboot / Fastbootd device."""

    connected: bool = False
    serial: Optional[str] = None
    is_userspace: bool = False
    product: str = ""
    current_slot: str = ""
    slot_count: int = 0
    partitions: list[FastbootPartition] = field(default_factory=list)
    raw_output: str = ""


def _parse_int_auto(value: str) -> int:
    v = value.strip()
    try:
        return int(v, 16) if v.lower().startswith("0x") else int(v)
    except (ValueError, TypeError):
        return 0


def parse_getvar_all(output: str, serial: Optional[str] = None) -> FastbootDeviceState:
    """
    Parse the combined stdout/stderr text of ``fastboot getvar all``.

    Handles A/B slot suffixes (``_a`` / ``_b``), ``current-slot``,
    ``slot-count``, ``is-userspace``, ``partition-size:<name>``,
    ``partition-type:<name>``, and ``is-logical:<name>``.
    """
    state = FastbootDeviceState(connected=True, serial=serial, raw_output=output)

    sizes: dict[str, int] = {}
    types: dict[str, str] = {}
    logical: dict[str, bool] = {}
    ordered_names: list[str] = []

    def _remember(name: str) -> None:
        if name and name not in ordered_names:
            ordered_names.append(name)

    for raw_line in output.splitlines():
        line = _GETVAR_PREFIX_RE.sub("", raw_line).strip()
        if not line or ":" not in line:
            continue

        lower = line.lower()
        if lower.startswith("all:") or lower.startswith("finished.") or lower.startswith("total time:"):
            continue

        if lower.startswith("is-userspace:"):
            val = line.split(":", 1)[1].strip().lower()
            state.is_userspace = val in ("yes", "true", "1")
        elif lower.startswith("product:"):
            state.product = line.split(":", 1)[1].strip()
        elif lower.startswith("current-slot:"):
            slot_val = line.split(":", 1)[1].strip().lstrip("_").lower()
            if slot_val in ("a", "b"):
                state.current_slot = slot_val
        elif lower.startswith("slot-count:"):
            state.slot_count = _parse_int_auto(line.split(":", 1)[1])
        elif lower.startswith("partition-size:"):
            rest = line[len("partition-size:") :]
            if ":" in rest:
                pname, pval = rest.rsplit(":", 1)
                pname = pname.strip()
                _remember(pname)
                sizes[pname] = _parse_int_auto(pval)
        elif lower.startswith("partition-type:"):
            rest = line[len("partition-type:") :]
            if ":" in rest:
                pname, pval = rest.rsplit(":", 1)
                pname = pname.strip()
                _remember(pname)
                types[pname] = pval.strip()
        elif lower.startswith("is-logical:"):
            rest = line[len("is-logical:") :]
            if ":" in rest:
                pname, pval = rest.rsplit(":", 1)
                pname = pname.strip()
                _remember(pname)
                logical[pname] = pval.strip().lower() in ("yes", "true", "1")

    partitions: list[FastbootPartition] = []
    for pname in ordered_names:
        m = _SLOT_SUFFIX_RE.match(pname)
        base_name = m.group(1) if m else pname
        slot = m.group(2).lower() if m else ""
        partitions.append(
            FastbootPartition(
                name=pname,
                base_name=base_name,
                slot=slot,
                size_bytes=sizes.get(pname, 0),
                part_type=types.get(pname, ""),
                is_logical=logical.get(pname, False),
            )
        )

    state.partitions = partitions
    return state


def get_fastboot_mode_quick(fastboot_path: str = "fastboot") -> tuple[bool, Optional[str], str, str]:
    """
    Quickly determine if a Fastboot / Fastbootd device is connected.

    Returns
    -------
    tuple[bool, Optional[str], str, str]
        (connected, serial, mode_name, product)
    """
    devs = poll_fastboot_devices(fastboot_path)
    if not devs:
        return False, None, "Disconnected", ""
    serial = devs[0].serial
    mode, product = detect_fastboot_submode(fastboot_path, serial=serial)
    return True, serial, mode, product


def detect_fastboot_partitions(
    fastboot_path: str = "fastboot",
    serial: Optional[str] = None,
    callback: Optional[LineCallback] = None,
) -> FastbootDeviceState:
    """
    Query ``fastboot getvar all`` and return a parsed :class:`FastbootDeviceState`.
    """
    def _log(msg: str) -> None:
        if callback:
            callback(msg)

    devs = poll_fastboot_devices(fastboot_path)
    if not devs:
        _log("No Fastboot / Fastbootd device detected.")
        return FastbootDeviceState(connected=False)

    target_serial = serial or devs[0].serial
    _log(f"Querying partition table via fastboot getvar all (serial={target_serial})…")

    cmd = [fastboot_path]
    if target_serial:
        cmd += ["-s", target_serial]
    cmd += ["getvar", "all"]

    rc, out = run_command_capture(cmd, timeout=20)
    if not out:
        _log(f"ERROR: fastboot getvar all returned empty output (exit code {rc}).")
        return FastbootDeviceState(connected=False, serial=target_serial)

    state = parse_getvar_all(out, serial=target_serial)
    mode_label = MODE_FASTBOOTD if state.is_userspace else MODE_FASTBOOT
    dynamic_count = sum(1 for p in state.partitions if p.is_logical)
    slot_info = f", active slot={state.current_slot.upper()}" if state.current_slot else ""
    _log(
        f"Detected {len(state.partitions)} partition(s) in {mode_label} "
        f"({dynamic_count} dynamic/logical{slot_info})."
    )
    return state


def toggle_fastboot_mode(
    fastboot_path: str = "fastboot",
    *,
    to_fastbootd: bool,
    serial: Optional[str] = None,
    callback: Optional[LineCallback] = None,
) -> tuple[bool, str]:
    """
    Switch between Bootloader Fastboot and userspace Fastbootd via
    ``fastboot reboot fastboot`` / ``fastboot reboot bootloader``, then wait for
    re-enumeration.
    """
    def _log(msg: str) -> None:
        if callback:
            callback(msg)

    devs = poll_fastboot_devices(fastboot_path)
    if not devs:
        msg = "No Fastboot device connected to toggle."
        _log(f"ERROR: {msg}")
        return False, msg

    target_serial = serial or devs[0].serial
    target_arg = "fastboot" if to_fastbootd else "bootloader"
    target_mode = MODE_FASTBOOTD if to_fastbootd else MODE_FASTBOOT

    _log(f"Sending: fastboot reboot {target_arg}")
    rc, out = FastbootFlasher(fastboot_path).reboot(target_arg, serial=target_serial, callback=_log)
    if rc != 0:
        return False, out or f"fastboot reboot {target_arg} failed (exit code {rc})."

    _log(f"Waiting for device to re-enumerate in {target_mode}…")
    deadline = time.monotonic() + 25.0
    while time.monotonic() < deadline:
        time.sleep(1.0)
        connected, _, mode, _ = get_fastboot_mode_quick(fastboot_path)
        if connected and mode == target_mode:
            _log(f"Device is now in {target_mode}.")
            return True, f"Switched to {target_mode}."

    _log("Timed out waiting for device to re-enumerate in target mode.")
    return False, f"Reboot sent, but {target_mode} did not enumerate within 25s."


def match_images_to_partitions(
    file_paths: list[Path],
    partitions: list[FastbootPartition],
    current_slot: str = "",
) -> list[tuple[FastbootPartition, Path]]:
    """
    Auto-match image filenames (e.g. ``boot.img``, ``vendor_boot_a.img``) to
    rows in *partitions*.
    """
    by_name: dict[str, FastbootPartition] = {p.name.lower(): p for p in partitions}
    active_slot = current_slot.strip().lstrip("_").lower()
    matches: list[tuple[FastbootPartition, Path]] = []

    for raw_path in file_paths:
        p = Path(raw_path)
        if not p.is_file():
            continue
        stem = p.stem.lower()

        # 1. Exact partition name match (e.g. boot_a.img -> boot_a, super.img -> super)
        target = by_name.get(stem)

        # 2. Match base name against active slot (e.g. boot.img -> boot_a)
        if target is None and active_slot:
            target = by_name.get(f"{stem}_{active_slot}")

        # 3. Match base name against _a or unique slotted partition if current_slot unknown
        if target is None:
            slotted = [part for part in partitions if part.base_name.lower() == stem]
            if len(slotted) == 1:
                target = slotted[0]
            elif len(slotted) > 1:
                target = next((part for part in slotted if part.slot == "a"), slotted[0])

        if target is not None:
            matches.append((target, p))

    return matches


def flash_selected_partitions(
    fastboot_path: str,
    items: list[tuple[str, Path]],
    *,
    serial: Optional[str] = None,
    callback: Optional[LineCallback] = None,
    progress_cb: Optional[ProgressCallback] = None,
) -> tuple[int, int]:
    """
    Flash selected ``(partition_name, image_path)`` pairs sequentially.
    Returns ``(succeeded_count, total_count)``.
    """
    flasher = FastbootFlasher(fastboot_path=fastboot_path)
    total = len(items)
    ok = 0

    for idx, (part_name, img_path) in enumerate(items, 1):
        if callback:
            callback(f"[{idx}/{total}] Flashing {part_name} <- {img_path.name}")
        rc, _ = flasher.flash(part_name, img_path, serial=serial, callback=callback)
        if rc == 0:
            ok += 1
            if callback:
                callback(f"OK: {part_name}")
        else:
            if callback:
                callback(f"FAILED: {part_name} (exit code {rc})")
        if progress_cb:
            progress_cb(idx, total, part_name)

    return ok, total


def erase_selected_partitions(
    fastboot_path: str,
    partition_names: list[str],
    *,
    serial: Optional[str] = None,
    callback: Optional[LineCallback] = None,
    progress_cb: Optional[ProgressCallback] = None,
) -> tuple[int, int]:
    """
    Erase selected partitions sequentially via ``fastboot erase``.
    Returns ``(succeeded_count, total_count)``.
    """
    flasher = FastbootFlasher(fastboot_path=fastboot_path)
    total = len(partition_names)
    ok = 0

    for idx, part_name in enumerate(partition_names, 1):
        if callback:
            callback(f"[{idx}/{total}] Erasing {part_name}…")
        rc, _ = flasher.erase(part_name, serial=serial, callback=callback)
        if rc == 0:
            ok += 1
            if callback:
                callback(f"ERASED: {part_name}")
        else:
            if callback:
                callback(f"FAILED to erase {part_name} (exit code {rc})")
        if progress_cb:
            progress_cb(idx, total, part_name)

    return ok, total
