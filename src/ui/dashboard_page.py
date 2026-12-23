# src/ui/dashboard_page.py
"""
Page 1: Dashboard (Device & Driver Status).

Contains:
* Live device connection card (mode, identifier/COM port, Refresh)
* Driver readiness checker (ADB/Fastboot, MTK VCOM/BROM, UsbDk/WinUSB) + Install Missing Drivers
* Quick reboot buttons (Reboot System, Fastboot, Fastbootd, Recovery)
"""

from __future__ import annotations

from pathlib import Path
from tkinter import filedialog, messagebox
from typing import TYPE_CHECKING, Optional

import customtkinter as ctk

from src.core.device_service import (
    MODE_ADB,
    MODE_BROM,
    MODE_DISCONNECTED,
    MODE_EDL,
    MODE_FASTBOOT,
    MODE_FASTBOOTD,
    ConnectionSnapshot,
    detect_device_state,
    reboot_device,
)
from src.core.driver_service import DriverStatus, check_driver_readiness, install_missing_drivers
from src.ui.theme import (
    COLOR_BG,
    COLOR_BORDER,
    COLOR_MUTED,
    COLOR_SUBTEXT,
    COLOR_SURFACE2,
    COLOR_TEXT,
    FONT_BODY,
    FONT_HEADING,
    FONT_MONO,
    FONT_SMALL,
    FONT_TITLE,
    CardFrame,
    PrimaryButton,
    SecondaryButton,
    SectionLabel,
    StatusBadge,
    run_in_thread,
)

if TYPE_CHECKING:
    from src.ui.main_window import MainWindow

_MODE_TONES = {
    MODE_DISCONNECTED: "muted",
    MODE_ADB: "success",
    MODE_FASTBOOT: "primary",
    MODE_FASTBOOTD: "info",
    MODE_BROM: "warning",
    MODE_EDL: "purple",
}


class DashboardPage(ctk.CTkFrame):
    """Page 1 — Live Device Status, Driver Readiness, and Quick Reboot."""

    def __init__(self, master, *, app: "MainWindow", **kwargs):
        super().__init__(master, fg_color=COLOR_BG, corner_radius=0, **kwargs)
        self.app = app
        self._polling = False
        self._driver_checking = False
        self._installing_drivers = False
        self._rebooting = False
        self._last_snapshot = ConnectionSnapshot()
        self._driver_rows: dict[str, tuple[StatusBadge, ctk.CTkLabel]] = {}
        self._auto_poll_job: Optional[str] = None

        self._scroll = ctk.CTkScrollableFrame(self, fg_color=COLOR_BG, corner_radius=0)
        self._scroll.pack(fill="both", expand=True)

        self._build()

    def _build(self) -> None:
        parent = self._scroll
        # Page header
        hdr = ctk.CTkFrame(parent, fg_color="transparent")
        hdr.pack(fill="x", padx=4, pady=(0, 12))
        ctk.CTkLabel(hdr, text="Dashboard", font=FONT_TITLE, text_color=COLOR_TEXT).pack(side="left")
        ctk.CTkLabel(
            hdr,
            text="Device connection, Windows driver readiness & quick power actions",
            font=FONT_SMALL,
            text_color=COLOR_MUTED,
        ).pack(side="left", padx=(12, 0), pady=(6, 0))

        # ── 1. Live Device Connection Card ───────────────────────────────
        dev_card = CardFrame(parent)
        dev_card.pack(fill="x", padx=4, pady=(0, 12))

        dev_top = ctk.CTkFrame(dev_card, fg_color="transparent")
        dev_top.pack(fill="x", padx=16, pady=(14, 10))
        SectionLabel(dev_top, text="Live Device Connection").pack(side="left")

        self.refresh_btn = SecondaryButton(
            dev_top, text="Refresh", width=96, height=30, command=lambda: self.refresh_device(manual=True)
        )
        self.refresh_btn.pack(side="right")

        self.live_hint = ctk.CTkLabel(
            dev_top, text="Auto-polling every 4s", font=FONT_SMALL, text_color=COLOR_MUTED
        )
        self.live_hint.pack(side="right", padx=(0, 12))

        # Info grid
        info_grid = ctk.CTkFrame(dev_card, fg_color=COLOR_SURFACE2, corner_radius=8)
        info_grid.pack(fill="x", padx=16, pady=(0, 14))
        info_grid.columnconfigure(1, weight=1)
        info_grid.columnconfigure(3, weight=1)

        ctk.CTkLabel(info_grid, text="Mode:", font=FONT_SMALL, text_color=COLOR_MUTED).grid(
            row=0, column=0, padx=(14, 8), pady=(10, 6), sticky="w"
        )
        self.mode_badge = StatusBadge(info_grid, text=MODE_DISCONNECTED)
        self.mode_badge.grid(row=0, column=1, padx=4, pady=(10, 6), sticky="w")

        ctk.CTkLabel(info_grid, text="Identifier / Port:", font=FONT_SMALL, text_color=COLOR_MUTED).grid(
            row=0, column=2, padx=(18, 8), pady=(10, 6), sticky="w"
        )
        self.ident_lbl = ctk.CTkLabel(
            info_grid, text="—", font=FONT_MONO, text_color=COLOR_TEXT, anchor="w"
        )
        self.ident_lbl.grid(row=0, column=3, padx=(4, 14), pady=(10, 6), sticky="w")

        ctk.CTkLabel(info_grid, text="Details:", font=FONT_SMALL, text_color=COLOR_MUTED).grid(
            row=1, column=0, padx=(14, 8), pady=(2, 10), sticky="w"
        )
        self.details_lbl = ctk.CTkLabel(
            info_grid, text="No device detected", font=FONT_BODY, text_color=COLOR_SUBTEXT, anchor="w"
        )
        self.details_lbl.grid(row=1, column=1, columnspan=3, padx=4, pady=(2, 10), sticky="ew")

        # ── 2. Driver Readiness Checker ──────────────────────────────────
        drv_card = CardFrame(parent)
        drv_card.pack(fill="x", padx=4, pady=(0, 12))

        drv_top = ctk.CTkFrame(drv_card, fg_color="transparent")
        drv_top.pack(fill="x", padx=16, pady=(14, 10))
        SectionLabel(drv_top, text="Driver Readiness").pack(side="left")

        self.install_drv_btn = PrimaryButton(
            drv_top,
            text="Install Missing Drivers",
            width=170,
            height=32,
            command=self._install_missing_drivers,
        )
        self.install_drv_btn.pack(side="right")

        self.check_drv_btn = SecondaryButton(
            drv_top,
            text="Check Drivers",
            width=110,
            height=32,
            command=lambda: self.refresh_drivers(manual=True),
        )
        self.check_drv_btn.pack(side="right", padx=(0, 8))

        drv_list = ctk.CTkFrame(drv_card, fg_color=COLOR_SURFACE2, corner_radius=8)
        drv_list.pack(fill="x", padx=16, pady=(0, 14))
        drv_list.columnconfigure(2, weight=1)

        driver_defs = [
            ("adb_fastboot", "ADB / Fastboot"),
            ("mtk_vcom", "MediaTek VCOM / BROM"),
            ("usbdk_winusb", "UsbDk / WinUSB"),
        ]
        for idx, (key, title) in enumerate(driver_defs):
            ctk.CTkLabel(
                drv_list, text=title, font=FONT_HEADING, text_color=COLOR_TEXT, width=190, anchor="w"
            ).grid(row=idx, column=0, padx=(14, 10), pady=8, sticky="w")

            badge = StatusBadge(drv_list, text="Checking…")
            badge.grid(row=idx, column=1, padx=8, pady=8, sticky="w")

            detail = ctk.CTkLabel(
                drv_list, text="Verifying driver status…", font=FONT_SMALL, text_color=COLOR_SUBTEXT, anchor="w"
            )
            detail.grid(row=idx, column=2, padx=(8, 14), pady=8, sticky="ew")

            self._driver_rows[key] = (badge, detail)

        # ── 3. Quick Reboot Buttons ──────────────────────────────────────
        rb_card = CardFrame(parent)
        rb_card.pack(fill="x", padx=4, pady=(0, 4))

        rb_top = ctk.CTkFrame(rb_card, fg_color="transparent")
        rb_top.pack(fill="x", padx=16, pady=(14, 8))
        SectionLabel(rb_top, text="Quick Reboot").pack(side="left")
        ctk.CTkLabel(
            rb_top,
            text="Works when device is connected in ADB, Fastboot, or Fastbootd",
            font=FONT_SMALL,
            text_color=COLOR_MUTED,
        ).pack(side="right")

        rb_grid = ctk.CTkFrame(rb_card, fg_color="transparent")
        rb_grid.pack(fill="x", padx=16, pady=(0, 14))
        rb_grid.columnconfigure((0, 1, 2, 3), weight=1)

        reboot_targets = [
            ("Reboot System", "system"),
            ("Fastboot", "fastboot"),
            ("Fastbootd", "fastbootd"),
            ("Recovery", "recovery"),
        ]
        self._reboot_buttons: list[SecondaryButton] = []
        for col, (label, target) in enumerate(reboot_targets):
            btn = SecondaryButton(
                rb_grid,
                text=label,
                height=38,
                command=lambda t=target, lbl=label: self._reboot_to(t, lbl),
            )
            btn.grid(row=0, column=col, padx=(0 if col == 0 else 6, 0 if col == 3 else 6), sticky="ew")
            self._reboot_buttons.append(btn)

    # ── Lifecycle & Auto-Polling ─────────────────────────────────────────

    def on_show(self) -> None:
        self.refresh_device(manual=False)
        if not hasattr(self, "_drivers_checked_once"):
            self._drivers_checked_once = True
            self.refresh_drivers(manual=False)
        self._schedule_auto_poll()

    def on_hide(self) -> None:
        if self._auto_poll_job is not None:
            try:
                self.after_cancel(self._auto_poll_job)
            except Exception:  # noqa: BLE001
                pass
            self._auto_poll_job = None

    def _schedule_auto_poll(self) -> None:
        if self._auto_poll_job is not None:
            try:
                self.after_cancel(self._auto_poll_job)
            except Exception:  # noqa: BLE001
                pass
        self._auto_poll_job = self.after(4000, self._auto_poll_tick)

    def _auto_poll_tick(self) -> None:
        self._auto_poll_job = None
        if not self.winfo_exists():
            return
        if self.app.active_page == "dashboard" and not self.app.is_operation_busy():
            self.refresh_device(manual=False)
        if self.app.active_page == "dashboard":
            self._schedule_auto_poll()

    # ── Device Detection ─────────────────────────────────────────────────

    def refresh_device(self, *, manual: bool = True) -> None:
        if self._polling:
            return
        self._polling = True
        if manual:
            self.refresh_btn.configure(state="disabled", text="Scanning…")
            self.app.log("Scanning for connected devices (ADB / Fastboot / Fastbootd / BROM)…")
        run_in_thread(self._do_refresh_device, manual)

    def _do_refresh_device(self, manual: bool) -> None:
        try:
            snap = detect_device_state(
                adb_path=self.app.config.get("adb_path", "adb"),
                fastboot_path=self.app.config.get("fastboot_path", "fastboot"),
            )
            self.after(0, self._apply_snapshot, snap, manual)
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR detecting device: {exc}")
        finally:
            self._polling = False
            self.after(0, lambda: self.refresh_btn.configure(state="normal", text="Refresh"))

    def _apply_snapshot(self, snap: ConnectionSnapshot, manual: bool) -> None:
        if not self.winfo_exists():
            return
        prev_mode = self._last_snapshot.mode
        prev_ident = self._last_snapshot.identifier
        self._last_snapshot = snap

        tone = _MODE_TONES.get(snap.mode, "muted")
        self.mode_badge.set_state(tone, snap.mode)
        self.ident_lbl.configure(text=snap.identifier or "—")
        self.details_lbl.configure(text=snap.details or "No device detected")
        self.app.update_sidebar_device_status(snap)

        if manual or snap.mode != prev_mode or snap.identifier != prev_ident:
            if snap.mode == MODE_DISCONNECTED:
                if manual:
                    self.app.log("Device status: Disconnected.")
            else:
                self.app.log(f"Detected {snap.mode} device [{snap.identifier}] — {snap.details}")

    # ── Driver Readiness & Installation ──────────────────────────────────

    def refresh_drivers(self, *, manual: bool = True) -> None:
        if self._driver_checking:
            return
        self._driver_checking = True
        self.check_drv_btn.configure(state="disabled", text="Checking…")
        if manual:
            self.app.log("Checking driver readiness (ADB/Fastboot, MTK VCOM/BROM, UsbDk/WinUSB)…")
        run_in_thread(self._do_refresh_drivers, manual)

    def _do_refresh_drivers(self, manual: bool) -> None:
        try:
            statuses = check_driver_readiness(
                adb_path=self.app.config.get("adb_path", "adb"),
                fastboot_path=self.app.config.get("fastboot_path", "fastboot"),
            )
            self.after(0, self._apply_driver_statuses, statuses, manual)
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR checking drivers: {exc}")
        finally:
            self._driver_checking = False
            self.after(0, lambda: self.check_drv_btn.configure(state="normal", text="Check Drivers"))

    def _apply_driver_statuses(self, statuses: list[DriverStatus], manual: bool) -> None:
        if not self.winfo_exists():
            return
        for st in statuses:
            pair = self._driver_rows.get(st.key)
            if not pair:
                continue
            badge, detail = pair
            if st.ready and st.status_text == "Ready":
                tone = "success"
            elif st.ready:
                tone = "warning"
            else:
                tone = "danger"
            badge.set_state(tone, st.status_text)
            detail.configure(text=st.details)
            if manual:
                self.app.log(f"Driver [{st.name}]: {st.status_text} — {st.details}")

    def _install_missing_drivers(self) -> None:
        if self._installing_drivers:
            return

        drivers_dir = Path(self.app.config.get("drivers_dir", "drivers"))
        inf_files = list(drivers_dir.glob("**/*.inf")) if drivers_dir.is_dir() else []

        target_dir = drivers_dir
        if not inf_files:
            choose = messagebox.askyesno(
                "No .inf Drivers in drivers/",
                f"No .inf files were found inside:\n{drivers_dir}\n\n"
                "Would you like to select a folder containing your USB driver .inf files?",
            )
            if not choose:
                self.app.log(f"Driver install canceled: place .inf packages into {drivers_dir}")
                return
            picked = filedialog.askdirectory(title="Select Driver Folder Containing .inf Files")
            if not picked:
                return
            target_dir = Path(picked)

        self._installing_drivers = True
        self.install_drv_btn.configure(state="disabled", text="Installing…")
        self.app.console.ensure_expanded()
        run_in_thread(self._do_install_drivers, target_dir)

    def _do_install_drivers(self, target_dir: Path) -> None:
        try:
            ok, summary = install_missing_drivers(target_dir, callback=self.app.log)
            self.after(0, lambda: self.refresh_drivers(manual=False))
            if not ok:
                self.app.log(f"Driver installation finished with notes: {summary}")
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR installing drivers: {exc}")
        finally:
            self._installing_drivers = False
            self.after(
                0,
                lambda: self.install_drv_btn.configure(state="normal", text="Install Missing Drivers"),
            )

    # ── Quick Reboot ─────────────────────────────────────────────────────

    def _reboot_to(self, target: str, label: str) -> None:
        if self._rebooting:
            return
        self._rebooting = True
        for b in self._reboot_buttons:
            b.configure(state="disabled")
        self.app.log(f"Quick Reboot -> {label}…")
        run_in_thread(self._do_reboot, target)

    def _do_reboot(self, target: str) -> None:
        try:
            ok, msg = reboot_device(
                target,
                adb_path=self.app.config.get("adb_path", "adb"),
                fastboot_path=self.app.config.get("fastboot_path", "fastboot"),
                snapshot=self._last_snapshot,
                callback=self.app.log,
            )
            if not ok:
                self.app.log(f"Reboot error: {msg}")
            self.after(1500, lambda: self.refresh_device(manual=False))
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR during reboot: {exc}")
        finally:
            self._rebooting = False
            self.after(0, lambda: [b.configure(state="normal") for b in self._reboot_buttons])
