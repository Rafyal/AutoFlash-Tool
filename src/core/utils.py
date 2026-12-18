# src/core/utils.py
"""Shared core utilities for subprocess execution, COM threading, and formatting."""

from __future__ import annotations

import logging
import subprocess
from contextlib import contextmanager
from typing import Callable, Iterator, Optional

logger = logging.getLogger(__name__)

LineCallback = Callable[[str], None]


def _creation_flags() -> int:
    return subprocess.CREATE_NO_WINDOW if hasattr(subprocess, "CREATE_NO_WINDOW") else 0


@contextmanager
def com_context() -> Iterator[None]:
    """
    Initialize Windows COM on the current thread for WMI calls, if pythoncom
    is available, and uninitialize cleanly when leaving the block.
    """
    initialized = False
    pythoncom_mod = None
    try:
        import pythoncom  # type: ignore[import]

        pythoncom_mod = pythoncom
        pythoncom_mod.CoInitialize()
        initialized = True
    except Exception:  # noqa: BLE001
        pass
    try:
        yield
    finally:
        if initialized and pythoncom_mod is not None:
            try:
                pythoncom_mod.CoUninitialize()
            except Exception:  # noqa: BLE001
                pass


def run_command_capture(cmd: list[str], timeout: int = 15) -> tuple[int, str]:
    """
    Run *cmd* without a shell and return (returncode, combined_stdout_stderr).
    Returns (-1, error_message) on timeout or missing binary.
    """
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            timeout=timeout,
            creationflags=_creation_flags(),
        )
        return proc.returncode, (proc.stdout or "").strip()
    except FileNotFoundError:
        return -1, f"Executable not found: {cmd[0]}"
    except subprocess.TimeoutExpired:
        return -1, f"Command timed out after {timeout}s: {' '.join(cmd)}"
    except Exception as exc:  # noqa: BLE001
        return -1, str(exc)


def format_bytes(num_bytes: int) -> str:
    """Format a byte count into a human-readable string."""
    if num_bytes <= 0:
        return "0 B"
    units = ("B", "KB", "MB", "GB", "TB")
    val = float(num_bytes)
    for unit in units:
        if val < 1024.0 or unit == units[-1]:
            if unit == "B":
                return f"{int(val)} B"
            return f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{num_bytes} B"
