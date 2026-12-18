# src/ui/theme.py
"""Consistent dark-theme palette, typography, and reusable button/card widgets."""

from __future__ import annotations

import threading
import customtkinter as ctk

# Appearance
ctk.set_appearance_mode("dark")
ctk.set_default_color_theme("blue")

# Surface & border palette
COLOR_BG        = "#0D0F14"
COLOR_SURFACE   = "#151A24"
COLOR_SURFACE2  = "#1D2432"
COLOR_SURFACE3  = "#252E40"
COLOR_BORDER    = "#2D3748"

# Text hierarchy
COLOR_TEXT      = "#E2E8F0"
COLOR_SUBTEXT   = "#94A3B8"
COLOR_MUTED     = "#64748B"

# Semantic action hierarchy
# Primary Blue -> main CTAs
COLOR_PRIMARY       = "#3B82F6"
COLOR_PRIMARY_HV    = "#2563EB"
# Neutral Dark Gray -> secondary actions
COLOR_SECONDARY     = "#262F40"
COLOR_SECONDARY_HV  = "#334155"
# Amber -> caution / write / reboot-to-BROM
COLOR_WARNING       = "#F59E0B"
COLOR_WARNING_HV    = "#D97706"
# Red -> destructive actions (erase / format / stop)
COLOR_DANGER        = "#EF4444"
COLOR_DANGER_HV     = "#DC2626"
# Status indicators
COLOR_SUCCESS       = "#22C55E"
COLOR_SUCCESS_BG    = "#14291E"
COLOR_INFO          = "#38BDF8"
COLOR_PURPLE        = "#A855F7"

# Fonts
FONT_TITLE   = ("Segoe UI", 20, "bold")
FONT_HEADING = ("Segoe UI", 14, "bold")
FONT_SECTION = ("Segoe UI", 11, "bold")
FONT_BODY    = ("Segoe UI", 12)
FONT_SMALL   = ("Segoe UI", 11)
FONT_MONO    = ("Consolas", 11)
FONT_MONO_SM = ("Consolas", 10)


def run_in_thread(fn, *args, **kwargs) -> threading.Thread:
    """Launch *fn* on a background daemon thread and return it."""
    t = threading.Thread(target=fn, args=args, kwargs=kwargs, daemon=True)
    t.start()
    return t


class SectionLabel(ctk.CTkLabel):
    def __init__(self, master, text: str, **kwargs):
        super().__init__(
            master,
            text=text.upper(),
            font=FONT_SECTION,
            text_color=COLOR_MUTED,
            **kwargs,
        )


class CardFrame(ctk.CTkFrame):
    def __init__(self, master, **kwargs):
        kwargs.setdefault("fg_color", COLOR_SURFACE)
        kwargs.setdefault("corner_radius", 12)
        kwargs.setdefault("border_width", 1)
        kwargs.setdefault("border_color", COLOR_BORDER)
        super().__init__(master, **kwargs)


class PrimaryButton(ctk.CTkButton):
    """Primary blue button for main call-to-action."""

    def __init__(self, master, text: str, command=None, **kwargs):
        kwargs.setdefault("font", FONT_BODY)
        kwargs.setdefault("fg_color", COLOR_PRIMARY)
        kwargs.setdefault("hover_color", COLOR_PRIMARY_HV)
        kwargs.setdefault("text_color", "#FFFFFF")
        kwargs.setdefault("corner_radius", 8)
        kwargs.setdefault("height", 36)
        super().__init__(master, text=text, command=command, **kwargs)


class SecondaryButton(ctk.CTkButton):
    """Neutral dark-gray button for secondary actions."""

    def __init__(self, master, text: str, command=None, **kwargs):
        kwargs.setdefault("font", FONT_BODY)
        kwargs.setdefault("fg_color", COLOR_SECONDARY)
        kwargs.setdefault("hover_color", COLOR_SECONDARY_HV)
        kwargs.setdefault("text_color", COLOR_TEXT)
        kwargs.setdefault("border_width", 1)
        kwargs.setdefault("border_color", COLOR_BORDER)
        kwargs.setdefault("corner_radius", 8)
        kwargs.setdefault("height", 36)
        super().__init__(master, text=text, command=command, **kwargs)


class WarningButton(ctk.CTkButton):
    """Amber button for caution/write actions."""

    def __init__(self, master, text: str, command=None, **kwargs):
        kwargs.setdefault("font", FONT_BODY)
        kwargs.setdefault("fg_color", COLOR_WARNING)
        kwargs.setdefault("hover_color", COLOR_WARNING_HV)
        kwargs.setdefault("text_color", "#111827")
        kwargs.setdefault("corner_radius", 8)
        kwargs.setdefault("height", 36)
        super().__init__(master, text=text, command=command, **kwargs)


class DangerButton(ctk.CTkButton):
    """Red button for destructive actions like erase/format."""

    def __init__(self, master, text: str, command=None, **kwargs):
        kwargs.setdefault("font", FONT_BODY)
        kwargs.setdefault("fg_color", COLOR_DANGER)
        kwargs.setdefault("hover_color", COLOR_DANGER_HV)
        kwargs.setdefault("text_color", "#FFFFFF")
        kwargs.setdefault("corner_radius", 8)
        kwargs.setdefault("height", 36)
        super().__init__(master, text=text, command=command, **kwargs)


class StatusBadge(ctk.CTkLabel):
    """Compact pill badge for status & mode indicators."""

    def __init__(self, master, text: str = "Unknown", **kwargs):
        kwargs.setdefault("font", ("Segoe UI", 11, "bold"))
        kwargs.setdefault("corner_radius", 6)
        kwargs.setdefault("padx", 10)
        kwargs.setdefault("pady", 4)
        super().__init__(master, text=text, **kwargs)
        self.set_state("muted", text)

    def set_state(self, tone: str, text: str) -> None:
        palettes = {
            "success": ("#143322", COLOR_SUCCESS),
            "primary": ("#172B4D", "#60A5FA"),
            "info":    ("#122D3D", COLOR_INFO),
            "warning": ("#332411", COLOR_WARNING),
            "danger":  ("#35181C", COLOR_DANGER),
            "purple":  ("#2B1C3D", COLOR_PURPLE),
            "muted":   (COLOR_SURFACE2, COLOR_SUBTEXT),
        }
        bg, fg = palettes.get(tone, palettes["muted"])
        self.configure(text=text, fg_color=bg, text_color=fg)
