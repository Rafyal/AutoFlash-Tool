# src/ui/dnd_support.py
"""
Optional tkinterdnd2 integration with graceful fallback when unavailable.
"""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Callable

import customtkinter as ctk

logger = logging.getLogger(__name__)

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD  # type: ignore[import]

    _HAS_TKDND_IMPORT = True
except Exception:  # noqa: BLE001
    DND_FILES = None
    TkinterDnD = None
    _HAS_TKDND_IMPORT = False


def get_root_base_class():
    """
    Return ``(ctk.CTk, TkinterDnD.DnDWrapper)`` when ``tkinterdnd2`` is
    installed, otherwise plain ``ctk.CTk``.
    """
    if _HAS_TKDND_IMPORT and TkinterDnD is not None:
        class _CTkDnDRoot(ctk.CTk, TkinterDnD.DnDWrapper):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                try:
                    self.TkdndVersion = TkinterDnD._require(self)
                    self.dnd_enabled = True
                except Exception as exc:  # noqa: BLE001
                    logger.warning("tkinterdnd2 native init failed, falling back to browse-only: %s", exc)
                    self.dnd_enabled = False

        return _CTkDnDRoot

    class _CTkPlainRoot(ctk.CTk):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            self.dnd_enabled = False

    return _CTkPlainRoot


def parse_drop_files(raw_data: str, tk_interp=None) -> list[Path]:
    """
    Parse a TkDnD ``<<Drop>>`` payload string into a list of :class:`Path` objects.
    Handles Tcl brace-quoted paths containing spaces.
    """
    if not raw_data:
        return []
    if tk_interp is not None:
        try:
            items = tk_interp.splitlist(raw_data)
            return [Path(str(item)) for item in items if str(item).strip()]
        except Exception:  # noqa: BLE001
            pass

    # Regex fallback: {C:\path with spaces\a.img} or unquoted tokens
    tokens = re.findall(r"\{([^}]+)\}|(\S+)", raw_data)
    return [Path(a or b) for a, b in tokens if (a or b).strip()]


def bind_file_drop(widget, on_files: Callable[[list[Path]], None]) -> bool:
    """
    Register *widget* as a file drop target if ``tkinterdnd2`` is active on the
    root window. Returns True when drag-and-drop was successfully attached.
    """
    if not _HAS_TKDND_IMPORT or DND_FILES is None:
        return False

    try:
        top = widget.winfo_toplevel()
        if not getattr(top, "dnd_enabled", False):
            return False

        widget.drop_target_register(DND_FILES)

        def _handle_drop(event):
            paths = parse_drop_files(getattr(event, "data", ""), tk_interp=widget.tk)
            if paths:
                on_files(paths)
            return "break"

        widget.dnd_bind("<<Drop>>", _handle_drop)
        return True
    except Exception as exc:  # noqa: BLE001
        logger.debug("bind_file_drop fallback for %s: %s", widget, exc)
        return False
