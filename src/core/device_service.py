# src/core/device_service.py
"""
Device detection and reboot orchestration service.

Reuses hardware polling and ADB/Fastboot wrappers from ``src.backend`` while
adding COM-safe WMI queries, Fastboot vs Fastbootd detection, COM port
extraction, and mode-aware reboot helpers.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Optional

from src.backend.flasher import ADBFlasher, FastbootFlasher
from src.backend.hardware_detective import (
    MTK_BROM_PIDS,
    MTK_BROM_VIDS,
    QCOM_EDL_PID,
    QCOM_EDL_VID,
    DeviceInfo,
    _parse_vid_pid,
    poll_adb_devices,
    poll_fastboot_devices,
)
from src.core.utils import LineCallback, com_context, run_command_capture

logger = logging.getLogger(__name__)

MODE_DISCONNECTED = "Disconnected"
MODE_ADB = "ADB"
MODE_FASTBOOT = "Fastboot"
MODE_FASTBOOTD = "Fastbootd"
MODE_BROM = "BROM/Preloader"
MODE_EDL = "EDL"

_COM_RE = re.compile(r"\((COM\d+)\)", re.IGNORECASE)


@dataclass
class ConnectionSnapshot:
    """Normalized view of the currently connected device."""

    mode: str = MODE_DISCONNECTED
    identifier: str = "—"
    com_port: Optional[str] = None
    serial: Optional[str] = None
    vid_pid: Optional[str] = None
    details: str = "No device detected"
    devices: list[DeviceInfo] = field(default_factory=list)


def _extract_com_port(name: str) -> Optional[str]:
    m = _COM_RE.search(name or "")
    return m.group(1).upper() if m else None


def poll_brom_edl_with_ports() -> list[DeviceInfo]:
    """
    Poll Windows WMI (thread-safe COM init) and fallback PyUSB for MTK BROM,
    MTK Preloader, and Qualcomm EDL devices, capturing COM port names when present.
    """
    devices: list[DeviceInfo] = []
    seen_keys: set[tuple[int, int, str]] = set()

    with com_context():
        try:
            import wmi  # type: ignore[import]

            c = wmi.WMI()
            pnp_devs = c.query(
                "SELECT Name, Description, Manufacturer, PNPDeviceID, ConfigManagerErrorCode "
                "FROM Win32_PnPEntity "
                "WHERE PNPDeviceID LIKE 'USB\\\\VID_0E8D%' OR PNPDeviceID LIKE 'USB\\\\VID_05C6%'"
            )

            for usb_dev in pnp_devs:
                err_code = getattr(usb_dev, "ConfigManagerErrorCode", 0)
                if err_code not in (0, None):
                    continue
                pnp_id: str = getattr(usb_dev, "PNPDeviceID", "") or ""
                vid, pid = _parse_vid_pid(pnp_id)
                if vid is None or pid is None:
                    continue

                mode: Optional[str] = None
                if vid in MTK_BROM_VIDS and pid in MTK_BROM_PIDS:
                    mode = "brom"
                elif vid == QCOM_EDL_VID and pid == QCOM_EDL_PID:
                    mode = "edl"

                if not mode:
                    continue

                name = str(getattr(usb_dev, "Name", "") or getattr(usb_dev, "Description", "") or "")
                com_port = _extract_com_port(name)
                key = (vid, pid, com_port or pnp_id)
                if key in seen_keys:
                    continue
                seen_keys.add(key)

                devices.append(
                    DeviceInfo(
                        serial=com_port or "",
                        vid=vid,
                        pid=pid,
                        mode=mode,
                        manufacturer=str(getattr(usb_dev, "Manufacturer", "") or ""),
                        description=name,
                        extra={
                            "pnp_id": pnp_id,
                            "com_port": com_port or "",
                        },
                    )
                )
        except ImportError:
            logger.debug("wmi unavailable; skipping WMI BROM polling.")
        except Exception as exc:  # noqa: BLE001
            logger.debug("WMI polling error: %s", exc)

    # PyUSB fallback for UsbDk / WinUSB-bound BROM devices without WMI port
    if not devices:
        try:
            import usb.core  # type: ignore[import]

            for vid in MTK_BROM_VIDS:
                for pid in MTK_BROM_PIDS:
                    dev = usb.core.find(idVendor=vid, idProduct=pid)
                    if dev is not None:
                        devices.append(
                            DeviceInfo(
                                vid=vid,
                                pid=pid,
                                mode="brom",
                                description=f"MediaTek USB ({vid:04X}:{pid:04X})",
                                extra={"usb_backend": "pyusb"},
                            )
                        )
        except Exception:  # noqa: BLE001
            pass

    return devices


def detect_fastboot_submode(fastboot_path: str, serial: Optional[str] = None) -> tuple[str, str]:
    """
    Distinguish Bootloader Fastboot from userspace Fastbootd via
    ``fastboot getvar is-userspace``.

    Returns (mode, product_hint).
    """
    cmd = [fastboot_path]
    if serial:
        cmd += ["-s", serial]
    cmd += ["getvar", "is-userspace"]
    _, out = run_command_capture(cmd, timeout=6)
    is_userspace = "is-userspace: yes" in out.lower() or "is-userspace:yes" in out.lower()

    prod_cmd = [fastboot_path]
    if serial:
        prod_cmd += ["-s", serial]
    prod_cmd += ["getvar", "product"]
    _, prod_out = run_command_capture(prod_cmd, timeout=6)
    product = ""
    for line in prod_out.splitlines():
        if "product:" in line.lower():
            product = line.split("product:", 1)[-1].strip()
            break

    return (MODE_FASTBOOTD if is_userspace else MODE_FASTBOOT), product


def detect_device_state(
    adb_path: str = "adb",
    fastboot_path: str = "fastboot",
) -> ConnectionSnapshot:
    """
    Run tiered detection across BROM/Preloader, Fastboot/Fastbootd, and ADB,
    returning a normalized :class:`ConnectionSnapshot`.
    """
    brom_devs = poll_brom_edl_with_ports()
    fb_devs = poll_fastboot_devices(fastboot_path)
    adb_devs = poll_adb_devices(adb_path)

    all_devs = [*brom_devs, *fb_devs, *adb_devs]

    # Check BROM/Preloader first (emergency / download mode takes priority)
    for dev in brom_devs:
        if dev.mode == "brom":
            vid_pid = f"{dev.vid:04X}:{dev.pid:04X}" if dev.vid is not None and dev.pid is not None else None
            com_port = dev.extra.get("com_port") or None
            role = "BROM" if dev.pid == 0x0003 else "Preloader"
            ident = com_port or vid_pid or "USB"
            desc = dev.description or f"MediaTek {role}"
            return ConnectionSnapshot(
                mode=MODE_BROM,
                identifier=ident,
                com_port=com_port,
                vid_pid=vid_pid,
                details=f"{role} ({vid_pid}) — {desc}" if vid_pid else desc,
                devices=all_devs,
            )

    if fb_devs:
        fb = fb_devs[0]
        mode, product = detect_fastboot_submode(fastboot_path, serial=fb.serial)
        details = f"Product: {product}" if product else fb.description
        return ConnectionSnapshot(
            mode=mode,
            identifier=fb.serial,
            serial=fb.serial,
            details=details,
            devices=all_devs,
        )

    if adb_devs:
        adb = adb_devs[0]
        model = adb.extra.get("model") or adb.description or "ADB Device"
        return ConnectionSnapshot(
            mode=MODE_ADB,
            identifier=adb.serial,
            serial=adb.serial,
            details=f"Model: {model}",
            devices=all_devs,
        )

    for dev in brom_devs:
        if dev.mode == "edl":
            vid_pid = f"{dev.vid:04X}:{dev.pid:04X}" if dev.vid is not None and dev.pid is not None else None
            com_port = dev.extra.get("com_port") or None
            return ConnectionSnapshot(
                mode=MODE_EDL,
                identifier=com_port or vid_pid or "EDL",
                com_port=com_port,
                vid_pid=vid_pid,
                details=dev.description or "Qualcomm EDL (9008)",
                devices=all_devs,
            )

    return ConnectionSnapshot(devices=all_devs)


def reboot_device(
    target: str,
    adb_path: str = "adb",
    fastboot_path: str = "fastboot",
    snapshot: Optional[ConnectionSnapshot] = None,
    callback: Optional[LineCallback] = None,
) -> tuple[bool, str]:
    """
    Reboot the connected ADB or Fastboot/Fastbootd device to *target*.

    Parameters
    ----------
    target : str
        One of ``'system'``, ``'fastboot'``, ``'fastbootd'``, ``'recovery'``.
    """
    snap = snapshot or detect_device_state(adb_path, fastboot_path)
    target_norm = target.strip().lower()

    adb_targets = {
        "system": "",
        "fastboot": "bootloader",
        "fastbootd": "fastboot",
        "recovery": "recovery",
    }
    fb_targets = {
        "system": "",
        "fastboot": "bootloader",
        "fastbootd": "fastboot",
        "recovery": "recovery",
    }

    if snap.mode == MODE_ADB:
        if target_norm not in adb_targets:
            return False, f"Unsupported reboot target: {target}"
        arg = adb_targets[target_norm]
        if callback:
            callback(f"Executing: adb reboot {arg}".strip())
        rc, out = ADBFlasher(adb_path).reboot(arg, serial=snap.serial, callback=callback)
        return rc == 0, out or ("Reboot command sent." if rc == 0 else "adb reboot failed.")

    if snap.mode in (MODE_FASTBOOT, MODE_FASTBOOTD):
        if target_norm not in fb_targets:
            return False, f"Unsupported reboot target: {target}"
        arg = fb_targets[target_norm]
        if callback:
            callback(f"Executing: fastboot reboot {arg}".strip())
        rc, out = FastbootFlasher(fastboot_path).reboot(arg, serial=snap.serial, callback=callback)
        return rc == 0, out or ("Reboot command sent." if rc == 0 else "fastboot reboot failed.")

    return False, f"Cannot reboot from current mode ({snap.mode}). Connect device in ADB or Fastboot mode."
