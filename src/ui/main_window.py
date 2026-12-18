# src/ui/main_window.py
"""
AutoFlash Tool — Main Window (3-Page Workflow + Shared Collapsible Console).

Pages
-----
1. Dashboard        — Live device status, driver readiness, quick reboot
2. BROM Manager     — MTKClient-style BROM access & GPT partition manager
3. Fastboot Flasher — Fastboot / Fastbootd partition detector & .img flasher
"""

from __future__ import annotations

import logging
from typing import Optional

import customtkinter as ctk

from src.core.device_service import (
    MODE_ADB,
    MODE_BROM,
    MODE_DISCONNECTED,
    MODE_EDL,
    MODE_FASTBOOT,
    MODE_FASTBOOTD,
    ConnectionSnapshot,
)
from src.ui.brom_page import BROMManagerPage
from src.ui.console_panel import CollapsibleConsolePanel
from src.ui.dashboard_page import DashboardPage
from src.ui.dnd_support import get_root_base_class
from src.ui.fastboot_page import FastbootFlasherPage
from src.ui.theme import (
    COLOR_BG,
    COLOR_BORDER,
    COLOR_MUTED,
    COLOR_PRIMARY,
    COLOR_SURFACE,
    COLOR_SURFACE2,
    COLOR_TEXT,
    FONT_BODY,
    FONT_SMALL,
    StatusBadge,
)

logger = logging.getLogger(__name__)

_RootBase = get_root_base_class()

_MODE_TONES = {
    MODE_DISCONNECTED: "muted",
    MODE_ADB: "success",
    MODE_FASTBOOT: "primary",
    MODE_FASTBOOTD: "info",
    MODE_BROM: "warning",
    MODE_EDL: "purple",
}


class MainWindow(_RootBase):
    """Root application window for the 3-page AutoFlash Tool workflow."""

    def __init__(self, config: Optional[dict] = None):
        super().__init__()
        self.config: dict = config or {}
        self.active_page: str = "dashboard"

        self.title("AutoFlash Tool")
        self.geometry("1120x780")
        self.minsize(900, 640)
        self.configure(fg_color=COLOR_BG)

        self._nav_buttons: dict[str, ctk.CTkButton] = {}
        self.pages: dict[str, ctk.CTkFrame] = {}

        self._build_layout()
        self._show_page("dashboard")

        dnd_status = "enabled (tkinterdnd2)" if getattr(self, "dnd_enabled", False) else "fallback (browse mode)"
        self.log(f"AutoFlash Tool ready — drag-and-drop {dnd_status}.")

    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=0)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)

        # ── Left Sidebar ─────────────────────────────────────────────────
        self.sidebar = ctk.CTkFrame(
            self, fg_color=COLOR_SURFACE, width=220, corner_radius=0
        )
        self.sidebar.grid(row=0, column=0, sticky="nsw")
        self.sidebar.grid_propagate(False)

        brand = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        brand.pack(fill="x", padx=18, pady=(22, 10))
        ctk.CTkLabel(
            brand, text="AutoFlash Tool", font=("Segoe UI", 18, "bold"), text_color=COLOR_TEXT
        ).pack(anchor="w")
        ctk.CTkLabel(
            brand, text="ADB · Fastboot · MTK BROM", font=FONT_SMALL, text_color=COLOR_MUTED
        ).pack(anchor="w", pady=(2, 0))

        ctk.CTkFrame(self.sidebar, fg_color=COLOR_BORDER, height=1).pack(
            fill="x", padx=16, pady=(6, 12)
        )

        nav_items = [
            ("dashboard", "1. Dashboard"),
            ("brom",      "2. BROM Manager"),
            ("fastboot",  "3. Fastboot Flasher"),
        ]
        for key, label in nav_items:
            btn = ctk.CTkButton(
                self.sidebar,
                text=label,
                font=FONT_BODY,
                fg_color="transparent",
                hover_color=COLOR_SURFACE2,
                text_color=COLOR_TEXT,
                anchor="w",
                corner_radius=8,
                height=42,
                command=lambda k=key: self._show_page(k),
            )
            btn.pack(fill="x", padx=12, pady=3)
            self._nav_buttons[key] = btn

        # Sidebar footer: live device badge
        footer = ctk.CTkFrame(self.sidebar, fg_color="transparent")
        footer.pack(side="bottom", fill="x", padx=14, pady=14)
        ctk.CTkFrame(footer, fg_color=COLOR_BORDER, height=1).pack(fill="x", pady=(0, 10))
        ctk.CTkLabel(
            footer, text="DEVICE STATUS", font=("Segoe UI", 10, "bold"), text_color=COLOR_MUTED
        ).pack(anchor="w", pady=(0, 4))
        self.sidebar_badge = StatusBadge(footer, text=MODE_DISCONNECTED)
        self.sidebar_badge.pack(anchor="w", fill="x")

        # ── Right Workspace (Pages + Shared Collapsible Console) ─────────
        right = ctk.CTkFrame(self, fg_color=COLOR_BG, corner_radius=0)
        right.grid(row=0, column=1, sticky="nsew")
        right.grid_columnconfigure(0, weight=1)
        right.grid_rowconfigure(0, weight=1)
        right.grid_rowconfigure(1, weight=0)

        self.page_container = ctk.CTkFrame(right, fg_color=COLOR_BG, corner_radius=0)
        self.page_container.grid(row=0, column=0, sticky="nsew", padx=18, pady=(16, 8))
        self.page_container.grid_rowconfigure(0, weight=1)
        self.page_container.grid_columnconfigure(0, weight=1)

        self.console = CollapsibleConsolePanel(right, expanded=True, height=155)
        self.console.grid(row=1, column=0, sticky="ew", padx=18, pady=(0, 14))

        # Instantiate the 3 workflow pages
        self.pages = {
            "dashboard": DashboardPage(self.page_container, app=self),
            "brom": BROMManagerPage(self.page_container, app=self),
            "fastboot": FastbootFlasherPage(self.page_container, app=self),
        }
        for page in self.pages.values():
            page.grid(row=0, column=0, sticky="nsew")

    def _show_page(self, key: str) -> None:
        old_page = self.pages.get(self.active_page)
        if old_page is not None and hasattr(old_page, "on_hide"):
            old_page.on_hide()

        self.active_page = key
        for k, page in self.pages.items():
            if k == key:
                page.tkraise()
            else:
                page.lower()

        for k, btn in self._nav_buttons.items():
            is_active = k == key
            btn.configure(
                fg_color=COLOR_SURFACE2 if is_active else "transparent",
                text_color=COLOR_PRIMARY if is_active else COLOR_TEXT,
            )

        new_page = self.pages.get(key)
        if new_page is not None and hasattr(new_page, "on_show"):
            new_page.on_show()

    def log(self, message: str) -> None:
        """Append a timestamped log line to the shared bottom console."""
        self.console.log(message)

    def is_operation_busy(self) -> bool:
        """Return True when BROM or Fastboot page is running an exclusive task."""
        brom_busy = getattr(self.pages.get("brom"), "is_busy", lambda: False)()
        fb_busy = getattr(self.pages.get("fastboot"), "is_busy", lambda: False)()
        return bool(brom_busy or fb_busy)

    def update_sidebar_device_status(self, snapshot: ConnectionSnapshot) -> None:
        tone = _MODE_TONES.get(snapshot.mode, "muted")
        label = snapshot.mode
        if snapshot.mode != MODE_DISCONNECTED and snapshot.identifier and snapshot.identifier != "—":
            label = f"{snapshot.mode} · {snapshot.identifier}"
        self.sidebar_badge.set_state(tone, label)
