# src/main.py
"""
AutoFlash Tool — entry point.

Usage
-----
    python -m src.main
    python src/main.py

The script:
1. Configures root-level logging.
2. Resolves paths to the bundled adb/fastboot tools in ./tools/.
3. Instantiates and runs the CustomTkinter MainWindow.
"""

import logging
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# Logging setup (before any imports that might log)
# ---------------------------------------------------------------------------
logging.basicConfig(
    level=logging.DEBUG,
    format="%(asctime)s  %(levelname)-8s  %(name)s — %(message)s",
    datefmt="%H:%M:%S",
    handlers=[
        logging.StreamHandler(sys.stdout),
    ],
)
logger = logging.getLogger("autoflash")


# ---------------------------------------------------------------------------
# Path resolution
# ---------------------------------------------------------------------------

def _resolve_base_dir() -> Path:
    """
    Return the workspace/bundle root directory whether running from source
    or as a PyInstaller bundle.
    """
    if getattr(sys, "frozen", False):
        return Path(sys._MEIPASS)  # type: ignore[attr-defined]
    return Path(__file__).parent.parent


def _resolve_tools_dir() -> Path:
    """
    Return the absolute path to the tools/ directory whether we're running
    from source or as a PyInstaller bundle.
    """
    base = _resolve_base_dir()
    tools = base / "tools"
    if not tools.exists():
        logger.warning("tools/ directory not found at %s — using system PATH for adb/fastboot", tools)
    return tools


def _build_config(tools_dir: Path) -> dict:
    """Build the runtime config dict passed to the UI."""
    adb_exe      = "adb.exe"      if sys.platform == "win32" else "adb"
    fastboot_exe = "fastboot.exe" if sys.platform == "win32" else "fastboot"

    adb_path      = str(tools_dir / adb_exe)      if (tools_dir / adb_exe).exists()      else "adb"
    fastboot_path = str(tools_dir / fastboot_exe) if (tools_dir / fastboot_exe).exists() else "fastboot"
    drivers_dir   = _resolve_base_dir() / "drivers"

    return {
        "adb_path":      adb_path,
        "fastboot_path": fastboot_path,
        "tools_dir":     str(tools_dir),
        "drivers_dir":   str(drivers_dir),
    }


# ---------------------------------------------------------------------------
# Bootstrap
# ---------------------------------------------------------------------------

def main() -> None:
    logger.info("AutoFlash Tool starting…")

    # Ensure project root is importable when invoked as `python src/main.py`
    root_dir = str(_resolve_base_dir())
    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)

    tools_dir = _resolve_tools_dir()
    config    = _build_config(tools_dir)

    logger.debug("adb      -> %s", config["adb_path"])
    logger.debug("fastboot -> %s", config["fastboot_path"])

    from src.ui.main_window import MainWindow

    app = MainWindow(config=config)
    logger.info("MainWindow created — entering event loop.")
    app.mainloop()
    logger.info("AutoFlash Tool exited cleanly.")


if __name__ == "__main__":
    main()
