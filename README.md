# ⚡ AutoFlash Tool

> [!WARNING]
> **Status: Under Development (WIP) — Not Ready for Use**
>
> AutoFlash Tool is currently in active development and **cannot be used for production or end-user device flashing yet**. Several hardware-level operations (such as full MediaTek Download Agent storage read/write sessions and OEM SLA/DAA RSA challenge-response authentication) are incomplete or untested against live devices. Use at your own risk for development and testing only.

---

## Overview

**AutoFlash Tool** is a Windows-focused Python + CustomTkinter desktop utility designed to unify Android device detection, USB driver readiness checks, MediaTek BROM/Preloader inspection, and Fastboot/Fastbootd partition flashing behind a clean 3-page GUI with a shared collapsible console.

---

## Current Status

| Area | Status | Notes |
| --- | --- | --- |
| 3-Page CustomTkinter UI & Shared Console | Implemented | Dashboard, BROM Manager, Fastboot Flasher, collapsible timestamped console (`Copy` / `Clear`) |
| Device Detection (`ADB`, `Fastboot`, `Fastbootd`, `BROM/Preloader`, `EDL`) | Implemented | Uses `adb`, `fastboot getvar is-userspace`, filtered Windows WMI, and PyUSB fallback |
| Windows Driver Readiness & `pnputil` Installer | Implemented | Checks `ADB / Fastboot`, `MediaTek VCOM / BROM`, `UsbDk / WinUSB`; requires Administrator for `pnputil` |
| Fastboot / Fastbootd `getvar all` Parser & Flasher | Implemented (WIP) | Supports A/B slots, `is-logical` dynamic partitions, multi-file auto-match, Flash & Erase |
| Drag-and-Drop (`tkinterdnd2`) | Optional / Fallback | Auto-matches dropped `.img` files when `tkinterdnd2` is installed; falls back to file browser |
| MediaTek BROM Handshake & GPT / Scatter Parser | Partial (WIP) | Serial handshake (`0xA0 0x0A 0x50 0x05`), HW code probe, EFI GPT & MTK scatter parsing |
| Full MTK DA Storage Read/Write & SLA/DAA Auth | Incomplete | Chip-specific DA binary upload/storage protocol & RSA challenge-response are not yet complete |

---

## 3-Page Workflow

### 1. Dashboard (Device & Driver Status)
- **Live Device Connection Card:** Displays current mode (`Disconnected`, `ADB`, `Fastboot`, `Fastbootd`, `BROM/Preloader`, `EDL`), serial or COM port identifier, device details, and a manual **Refresh** button (with background auto-polling).
- **Driver Readiness Checker:** Verifies **ADB / Fastboot**, **MediaTek VCOM / BROM**, and **UsbDk / WinUSB** status via `pnputil /enum-drivers` and Windows WMI, with an **Install Missing Drivers** action that installs `.inf` packages from `drivers/` using `pnputil`.
- **Quick Reboot Controls:** Mode-aware buttons for **Reboot System**, **Fastboot**, **Fastbootd**, and **Recovery**.

### 2. BROM Manager (MTKClient-style Partition Manager)
- **Top BROM Access Bar:**
  - **Enter BROM (from ADB/Fastboot):** Sends `adb reboot download` or fastboot OEM download commands and immediately polls for the BROM port.
  - **Wait for BROM (from Shutdown):** Polls USB/COM for MediaTek BROM (`VID 0x0E8D / PID 0x0003`) while guiding the user through hardware button entry, with cancel support.
- **Handshake & Partition Table:** Performs the standard BROM serial handshake, queries hardware code / target config, and displays partitions (`Checkbox`, `Partition Name`, `Start Addr`, `Size`, `Read`, `Write`) with batch **Read Selected** and **Write Selected** actions. Also supports loading an EFI GPT `.bin`/`.img` or MTK `scatter.txt` / `rawprogram*.xml`.

### 3. Fastboot / Fastbootd Flasher
- **Mode Indicator & Toggle:** Displays **Fastboot (Bootloader)** vs **Fastbootd (Userspace)** and active A/B slot, with a toggle button (`fastboot reboot fastboot` / `fastboot reboot bootloader`).
- **Partition Detection:** **Detect Partitions** parses `fastboot getvar all` (including `_a`/`_b` slots and `is-logical` dynamic partitions) into an interactive table.
- **Image Assignment:** Supports per-row **Browse**, multi-file selection, and optional `tkinterdnd2` drag-and-drop with automatic filename-to-partition matching (e.g., `boot.img` → `boot_a` when slot A is active).
- **Action Bar:** **All**, **None**, **Erase Selected** (with confirmation), **Flash Selected**, and a full-width progress bar.

### Shared Collapsible Bottom Console
- Single shared drawer across all three pages with `[HH:MM:SS]` timestamps, **Copy**, and **Clear** controls.

---

## Project Structure

```text
AutoFlash Tool/
├── drivers/                  # Place USB driver .inf packages here
├── tools/                    # Optional bundled adb.exe / fastboot.exe (falls back to system PATH)
├── src/
│   ├── main.py               # Application entry point
│   ├── core/                 # Service layer (device, driver, BROM, fastboot, utils)
│   ├── backend/              # Low-level wrappers (driver_manager, flasher, hardware_detective, mtk_brom, scatter_parser)
│   └── ui/                   # CustomTkinter pages, theme, DnD wrapper, shared console, MainWindow
├── requirements.txt
├── README.md
└── README.txt
```

---

## Requirements & Setup

- **OS:** Windows 10 / 11 (required for `wmi`, `pywin32`, and `pnputil` driver management)
- **Python:** 3.10+
- **External Tools:** Android Platform Tools (`adb` and `fastboot`) either in `tools/` or on system `PATH`

### Core Dependencies (`requirements.txt`)
- `customtkinter>=5.2.2`
- `wmi>=1.5.1`
- `pyusb>=1.2.1`
- `pyinstaller>=6.6.0`

### Optional Dependencies
- `pyserial` — required for direct serial BROM COM-port handshakes
- `tkinterdnd2` — enables OS drag-and-drop on the Fastboot Flasher table (gracefully falls back to file browser if absent)

### Installation & Launch

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt

# Run the application
python -m src.main
```

---

## Design & Safety Policy

- **Non-Exploit Approach:** BROM utilities avoid exploit payload injection and rely on standard documented serial/ADB/Fastboot commands.
- **No Shell Injection:** Subprocess wrappers invoke `adb`, `fastboot`, and `pnputil` with argument lists (`shell=False`).
- **Non-Blocking UI:** Long-running USB polling, driver installs, and flashing operations execute on background daemon threads.
- **Privilege Note:** Silent `.inf` installation via `pnputil` requires running AutoFlash Tool as **Administrator**.
