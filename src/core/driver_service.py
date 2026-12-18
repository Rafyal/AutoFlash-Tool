# src/core/driver_service.py
"""
Driver readiness checker and pnputil installer service.

Verifies ADB/Fastboot, MediaTek VCOM/BROM, and UsbDk/WinUSB readiness on
Windows and reuses ``src.backend.driver_manager`` for silent INF installs.
"""

from __future__ import annotations

import logging
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from src.backend.driver_manager import (
    WINDOWS,
    install_drivers_from_directory,
    is_elevated,
    list_installed_oem_drivers,
)
from src.core.utils import LineCallback, com_context

logger = logging.getLogger(__name__)


@dataclass
class DriverStatus:
    """Readiness state for a single driver/tool category."""

    key: str
    name: str
    ready: bool
    status_text: str
    details: str


def _collect_windows_driver_inventory() -> tuple[str, list[str], list[str]]:
    """
    Collect OEM INF output, active PnP USB device descriptions, and targeted
    system driver service names on Windows (avoiding slow full-table
    Win32_PnPSignedDriver scans).
    """
    oem_text = ""
    if WINDOWS:
        try:
            rc, out = list_installed_oem_drivers()
            if rc == 0:
                oem_text = out.lower()
        except Exception as exc:  # noqa: BLE001
            logger.debug("pnputil /enum-drivers failed: %s", exc)

    signed_names: list[str] = []
    sys_drivers: list[str] = []

    if WINDOWS:
        with com_context():
            try:
                import wmi  # type: ignore[import]

                c = wmi.WMI()
                for drv_name in ("UsbDk", "WinUSB", "WINUSB", "usb2ser"):
                    for sdrv in c.Win32_SystemDriver(Name=drv_name):
                        name = str(getattr(sdrv, "Name", "") or "").lower()
                        path = str(getattr(sdrv, "PathName", "") or "").lower()
                        if name or path:
                            sys_drivers.append(f"{name} {path}".strip())

                for dev in c.Win32_PnPEntity(PNPClass="AndroidUsbDeviceClass"):
                    desc = str(getattr(dev, "Name", "") or getattr(dev, "Description", "") or "").lower()
                    if desc:
                        signed_names.append(desc)
            except Exception as exc:  # noqa: BLE001
                logger.debug("WMI driver inventory error: %s", exc)

    return oem_text, signed_names, sys_drivers


def _match_any(keywords: tuple[str, ...], oem_text: str, signed_names: list[str], sys_drivers: list[str]) -> list[str]:
    hits: list[str] = []
    for kw in keywords:
        if kw in oem_text:
            hits.append(kw)
            continue
        if any(kw in item for item in signed_names) or any(kw in item for item in sys_drivers):
            hits.append(kw)
    return hits


def check_driver_readiness(
    adb_path: str = "adb",
    fastboot_path: str = "fastboot",
) -> list[DriverStatus]:
    """
    Verify readiness for:
      1. ADB / Fastboot
      2. MediaTek VCOM / BROM
      3. UsbDk / WinUSB
    """
    adb_ok = Path(adb_path).exists() or shutil.which(adb_path) is not None
    fb_ok = Path(fastboot_path).exists() or shutil.which(fastboot_path) is not None

    if not WINDOWS:
        return [
            DriverStatus(
                key="adb_fastboot",
                name="ADB / Fastboot",
                ready=adb_ok and fb_ok,
                status_text="Ready" if (adb_ok and fb_ok) else "Tools Missing",
                details=f"adb={'OK' if adb_ok else 'Missing'}, fastboot={'OK' if fb_ok else 'Missing'}",
            ),
            DriverStatus(
                key="mtk_vcom",
                name="MediaTek VCOM / BROM",
                ready=False,
                status_text="Windows Only",
                details="VCOM driver checks require Windows",
            ),
            DriverStatus(
                key="usbdk_winusb",
                name="UsbDk / WinUSB",
                ready=False,
                status_text="Windows Only",
                details="Driver checks require Windows",
            ),
        ]

    oem_text, signed_names, sys_drivers = _collect_windows_driver_inventory()

    # 1. ADB / Fastboot
    adb_drv_hits = _match_any(
        ("android_winusb", "android usb", "adb interface", "bootloader interface", "google, inc.", "winusb"),
        oem_text,
        signed_names,
        sys_drivers,
    )
    adb_ready = adb_ok and fb_ok and bool(adb_drv_hits)
    if not (adb_ok and fb_ok):
        adb_status = "Tools Missing"
        adb_detail = f"adb={'OK' if adb_ok else 'Missing'}, fastboot={'OK' if fb_ok else 'Missing'}"
    elif adb_drv_hits:
        adb_status = "Ready"
        adb_detail = "Platform-tools & Android USB/WinUSB driver detected"
    else:
        adb_status = "Driver Missing"
        adb_detail = "Tools found, no Android/ADB INF detected in driver store"

    # 2. MediaTek VCOM / BROM
    mtk_hits = _match_any(
        ("mediatek", "mtk", "vcom", "preloader", "vid_0e8d", "usb2ser"),
        oem_text,
        signed_names,
        sys_drivers,
    )
    mtk_ready = bool(mtk_hits)
    mtk_status = "Ready" if mtk_ready else "Missing"
    mtk_detail = (
        "MediaTek VCOM / Preloader INF detected"
        if mtk_ready
        else "No MediaTek VCOM / BROM INF detected in driver store"
    )

    # 3. UsbDk / WinUSB
    usbdk_sys = Path(r"C:\Windows\System32\drivers\UsbDk.sys").exists()
    winusb_sys = Path(r"C:\Windows\System32\drivers\winusb.sys").exists()
    usbdk_hits = _match_any(("usbdk",), oem_text, signed_names, sys_drivers)
    winusb_hits = _match_any(("winusb",), oem_text, signed_names, sys_drivers)

    has_usbdk = usbdk_sys or bool(usbdk_hits)
    has_winusb = winusb_sys or bool(winusb_hits)
    usb_ready = has_usbdk or has_winusb
    parts = []
    if has_usbdk:
        parts.append("UsbDk")
    if has_winusb:
        parts.append("WinUSB")
    usb_status = "Ready" if (has_usbdk and has_winusb) else ("Partial" if usb_ready else "Missing")
    usb_detail = (
        f"Detected: {', '.join(parts)}" + ("" if has_usbdk else " (UsbDk not installed)")
        if parts
        else "Neither UsbDk nor WinUSB detected"
    )

    return [
        DriverStatus("adb_fastboot", "ADB / Fastboot", adb_ready, adb_status, adb_detail),
        DriverStatus("mtk_vcom", "MediaTek VCOM / BROM", mtk_ready, mtk_status, mtk_detail),
        DriverStatus("usbdk_winusb", "UsbDk / WinUSB", usb_ready, usb_status, usb_detail),
    ]


def install_missing_drivers(
    driver_dir: Path,
    *,
    force_replace: bool = False,
    callback: Optional[LineCallback] = None,
) -> tuple[bool, str]:
    """
    Scan *driver_dir* recursively for ``.inf`` driver packages and install them
    silently using ``src.backend.driver_manager``.
    """
    def _log(msg: str) -> None:
        if callback:
            callback(msg)

    if not WINDOWS:
        msg = "Driver installation via pnputil is only supported on Windows."
        _log(f"ERROR: {msg}")
        return False, msg

    resolved = Path(driver_dir).resolve()
    if not resolved.is_dir():
        msg = f"Driver directory not found: {resolved}"
        _log(f"ERROR: {msg}")
        return False, msg

    inf_files = list(resolved.glob("**/*.inf"))
    if not inf_files:
        msg = f"No .inf driver packages found in {resolved}"
        _log(f"WARN: {msg}")
        return False, msg

    if not is_elevated():
        _log("WARN: Process is not running as Administrator — pnputil may require elevation.")

    _log(f"Found {len(inf_files)} .inf package(s) in {resolved}. Running pnputil…")
    results = install_drivers_from_directory(
        resolved,
        recursive=True,
        install=True,
        force_replace=force_replace,
        callback=_log,
    )
    ok_count = sum(1 for rc, _ in results.values() if rc == 0)
    total = len(results)
    summary = f"Installed {ok_count}/{total} driver package(s)."
    _log(summary)
    return ok_count > 0 and ok_count == total, summary
