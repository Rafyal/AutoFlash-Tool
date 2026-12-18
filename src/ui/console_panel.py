# src/ui/console_panel.py
"""
Shared collapsible bottom console panel with timestamps, Copy, and Clear.
"""

from __future__ import annotations

from datetime import datetime

import customtkinter as ctk

from src.ui.theme import (
    COLOR_BG,
    COLOR_BORDER,
    COLOR_MUTED,
    COLOR_SECONDARY,
    COLOR_SECONDARY_HV,
    COLOR_SUBTEXT,
    COLOR_SURFACE,
    COLOR_SURFACE2,
    COLOR_TEXT,
    FONT_MONO_SM,
    FONT_SECTION,
    FONT_SMALL,
)


class CollapsibleConsolePanel(ctk.CTkFrame):
    """
    Single shared bottom console drawer used across all 3 pages.

    Provides thread-safe ``log()``, automatic ``[HH:MM:SS]`` timestamps,
    expand/collapse toggle, ``Copy``, and ``Clear`` buttons.
    """

    def __init__(self, master, expanded: bool = True, height: int = 165, **kwargs):
        super().__init__(
            master,
            fg_color=COLOR_SURFACE,
            corner_radius=10,
            border_width=1,
            border_color=COLOR_BORDER,
            **kwargs,
        )
        self._expanded = expanded
        self._console_height = height
        self._copy_reset_after_id = None
        self._build()

    def _build(self) -> None:
        # Header bar (always visible)
        self.header = ctk.CTkFrame(self, fg_color=COLOR_SURFACE2, corner_radius=8, height=34)
        self.header.pack(fill="x", padx=4, pady=4)
        self.header.pack_propagate(False)

        self.toggle_btn = ctk.CTkButton(
            self.header,
            text="▼  CONSOLE",
            font=FONT_SECTION,
            fg_color="transparent",
            hover_color=COLOR_BORDER,
            text_color=COLOR_TEXT,
            anchor="w",
            width=120,
            height=26,
            command=self.toggle,
        )
        self.toggle_btn.pack(side="left", padx=(6, 8))

        self.preview_lbl = ctk.CTkLabel(
            self.header,
            text="Ready",
            font=FONT_MONO_SM,
            text_color=COLOR_MUTED,
            anchor="w",
        )
        self.preview_lbl.pack(side="left", fill="x", expand=True, padx=(0, 8))

        self.clear_btn = ctk.CTkButton(
            self.header,
            text="Clear",
            font=FONT_SMALL,
            fg_color=COLOR_SECONDARY,
            hover_color=COLOR_SECONDARY_HV,
            text_color=COLOR_TEXT,
            width=64,
            height=24,
            corner_radius=6,
            command=self.clear,
        )
        self.clear_btn.pack(side="right", padx=(4, 6))

        self.copy_btn = ctk.CTkButton(
            self.header,
            text="Copy",
            font=FONT_SMALL,
            fg_color=COLOR_SECONDARY,
            hover_color=COLOR_SECONDARY_HV,
            text_color=COLOR_TEXT,
            width=64,
            height=24,
            corner_radius=6,
            command=self.copy_all,
        )
        self.copy_btn.pack(side="right", padx=4)

        # Collapsible body
        self.body = ctk.CTkFrame(self, fg_color="transparent")
        self.textbox = ctk.CTkTextbox(
            self.body,
            font=FONT_MONO_SM,
            fg_color=COLOR_BG,
            text_color=COLOR_TEXT,
            border_width=1,
            border_color=COLOR_BORDER,
            corner_radius=6,
            height=self._console_height,
            state="disabled",
            wrap="word",
        )
        self.textbox.pack(fill="both", expand=True, padx=4, pady=(0, 4))

        if self._expanded:
            self.body.pack(fill="both", expand=True)
        else:
            self.toggle_btn.configure(text="▲  CONSOLE")

    def toggle(self) -> None:
        self._expanded = not self._expanded
        if self._expanded:
            self.body.pack(fill="both", expand=True)
            self.toggle_btn.configure(text="▼  CONSOLE")
        else:
            self.body.pack_forget()
            self.toggle_btn.configure(text="▲  CONSOLE")

    def ensure_expanded(self) -> None:
        if not self._expanded:
            self.after(0, self._expand_if_collapsed)

    def _expand_if_collapsed(self) -> None:
        if not self._expanded:
            self.toggle()

    def log(self, message: str) -> None:
        """Thread-safe timestamped append to the shared console."""
        if message is None:
            return
        try:
            self.after(0, self._append_safe, str(message))
        except Exception:  # noqa: BLE001
            pass

    def _append_safe(self, message: str) -> None:
        if not self.winfo_exists():
            return
        ts = datetime.now().strftime("%H:%M:%S")
        lines = message.splitlines() or [""]
        formatted = "\n".join(f"[{ts}] {line}" for line in lines)

        self.textbox.configure(state="normal")
        self.textbox.insert("end", formatted + "\n")
        self.textbox.see("end")
        self.textbox.configure(state="disabled")

        last_line = lines[-1].strip()
        if last_line:
            short = last_line if len(last_line) <= 90 else last_line[:87] + "…"
            self.preview_lbl.configure(text=short, text_color=COLOR_SUBTEXT)

    def get_text(self) -> str:
        self.textbox.configure(state="normal")
        content = self.textbox.get("1.0", "end-1c")
        self.textbox.configure(state="disabled")
        return content

    def copy_all(self) -> None:
        content = self.get_text()
        top = self.winfo_toplevel()
        top.clipboard_clear()
        top.clipboard_append(content)
        self.copy_btn.configure(text="Copied")
        if self._copy_reset_after_id is not None:
            try:
                self.after_cancel(self._copy_reset_after_id)
            except Exception:  # noqa: BLE001
                pass
        self._copy_reset_after_id = self.after(1400, lambda: self.copy_btn.configure(text="Copy"))

    def clear(self) -> None:
        try:
            self.after(0, self._clear_safe)
        except Exception:  # noqa: BLE001
            pass

    def _clear_safe(self) -> None:
        if not self.winfo_exists():
            return
        self.textbox.configure(state="normal")
        self.textbox.delete("1.0", "end")
        self.textbox.configure(state="disabled")
        self.preview_lbl.configure(text="Cleared", text_color=COLOR_MUTED)
