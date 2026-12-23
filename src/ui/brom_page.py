# src/ui/brom_page.py
"""
Page 2: BROM Manager (MTKClient-style Partition Manager).

Contains:
* Top BROM access bar:
  - 'Enter BROM (from ADB/Fastboot)' (reboots & listens for BROM port)
  - 'Wait for BROM (from Shutdown)' (polls 0E8D:0003 with guided instructions)
* Handshake / DA / GPT controls
* Live partition table: [Checkbox | Partition Name | Start Addr | Size | Read | Write]
* Batch Read Selected / Write Selected actions
"""

from __future__ import annotations

import threading
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import TYPE_CHECKING, Optional

import customtkinter as ctk

from src.core.brom_service import (
    BROMHandshakeResult,
    BROMPartition,
    enter_brom_from_device,
    find_brom_port_info,
    load_partitions_from_scatter_or_gpt,
    perform_brom_handshake,
    read_partition_via_brom,
    wait_for_brom,
    write_partition_via_brom,
)
from src.core.utils import format_bytes
from src.ui.theme import (
    COLOR_BG,
    COLOR_BORDER,
    COLOR_MUTED,
    COLOR_PRIMARY,
    COLOR_PRIMARY_HV,
    COLOR_SUBTEXT,
    COLOR_SURFACE2,
    COLOR_TEXT,
    FONT_BODY,
    FONT_MONO,
    FONT_MONO_SM,
    FONT_SMALL,
    FONT_TITLE,
    CardFrame,
    DangerButton,
    PrimaryButton,
    SecondaryButton,
    SectionLabel,
    StatusBadge,
    WarningButton,
    run_in_thread,
)

if TYPE_CHECKING:
    from src.ui.main_window import MainWindow


class BROMManagerPage(ctk.CTkFrame):
    """Page 2 — MediaTek BROM Manager."""

    def __init__(self, master, *, app: "MainWindow", **kwargs):
        super().__init__(master, fg_color=COLOR_BG, corner_radius=0, **kwargs)
        self.app = app

        self._stop_wait = threading.Event()
        self._waiting = False
        self._busy = False
        self._da_ready = False
        self._port: Optional[str] = None
        self._partitions: list[BROMPartition] = []
        self._row_widgets: list[dict] = []

        self._build()

    def _build(self) -> None:
        # Header
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=4, pady=(0, 10))
        ctk.CTkLabel(hdr, text="BROM Manager", font=FONT_TITLE, text_color=COLOR_TEXT).pack(side="left")
        self.brom_badge = StatusBadge(hdr, text="BROM: Disconnected")
        self.brom_badge.pack(side="right")

        # ── Top BROM Access Bar ──────────────────────────────────────────
        access_card = CardFrame(self)
        access_card.pack(fill="x", padx=4, pady=(0, 10))

        bar = ctk.CTkFrame(access_card, fg_color="transparent")
        bar.pack(fill="x", padx=14, pady=(12, 8))

        self.enter_brom_btn = PrimaryButton(
            bar,
            text="Enter BROM (from ADB/Fastboot)",
            command=self._start_enter_brom,
            width=230,
        )
        self.enter_brom_btn.pack(side="left", padx=(0, 8))

        self.wait_brom_btn = SecondaryButton(
            bar,
            text="Wait for BROM (from Shutdown)",
            command=self._toggle_wait_brom,
            width=220,
        )
        self.wait_brom_btn.pack(side="left", padx=(0, 8))

        self.cancel_wait_btn = DangerButton(
            bar,
            text="Cancel Wait",
            command=self._cancel_wait,
            width=110,
        )
        # Packed dynamically only while waiting

        self.handshake_btn = SecondaryButton(
            bar,
            text="Handshake / Read GPT",
            command=self._manual_handshake,
            width=165,
        )
        self.handshake_btn.pack(side="right")

        # Guided instructions & optional DA / scatter row
        self.guide_lbl = ctk.CTkLabel(
            access_card,
            text=(
                "Note: Hold BOTH Volume Up + Volume Down during reboot (Enter BROM) or while "
                "plugging in from power-off (Wait for BROM), or most MTK phones will boot normally."
            ),
            font=FONT_SMALL,
            text_color=COLOR_SUBTEXT,
            anchor="w",
            wraplength=820,
            justify="left",
        )
        self.guide_lbl.pack(fill="x", padx=16, pady=(0, 8))

        opts_row = ctk.CTkFrame(access_card, fg_color=COLOR_SURFACE2, corner_radius=8)
        opts_row.pack(fill="x", padx=14, pady=(0, 12))

        ctk.CTkLabel(opts_row, text="DA Binary:", font=FONT_SMALL, text_color=COLOR_MUTED).pack(
            side="left", padx=(10, 6), pady=6
        )
        self.da_var = ctk.StringVar(value="")
        ctk.CTkEntry(
            opts_row,
            textvariable=self.da_var,
            font=FONT_MONO_SM,
            height=28,
            fg_color=COLOR_BG,
            border_color=COLOR_BORDER,
            placeholder_text="Optional MTK_AllInOne_DA.bin",
        ).pack(side="left", fill="x", expand=True, padx=(0, 6), pady=6)
        SecondaryButton(opts_row, text="DA…", width=56, height=28, command=self._pick_da).pack(
            side="left", padx=(0, 10), pady=6
        )

        ctk.CTkLabel(opts_row, text="Auth Cert:", font=FONT_SMALL, text_color=COLOR_MUTED).pack(
            side="left", padx=(0, 6), pady=6
        )
        self.cert_var = ctk.StringVar(value="")
        ctk.CTkEntry(
            opts_row,
            textvariable=self.cert_var,
            font=FONT_MONO_SM,
            height=28,
            width=160,
            fg_color=COLOR_BG,
            border_color=COLOR_BORDER,
            placeholder_text="Optional .auth/.bin",
        ).pack(side="left", padx=(0, 6), pady=6)
        SecondaryButton(opts_row, text="Cert…", width=60, height=28, command=self._pick_cert).pack(
            side="left", padx=(0, 10), pady=6
        )

        SecondaryButton(
            opts_row,
            text="Load GPT / Scatter",
            width=132,
            height=28,
            command=self._load_gpt_or_scatter,
        ).pack(side="right", padx=(0, 8), pady=6)

        # ── Live Partition Table ─────────────────────────────────────────
        table_card = CardFrame(self)
        table_card.pack(fill="both", expand=True, padx=4, pady=(0, 8))

        tbl_top = ctk.CTkFrame(table_card, fg_color="transparent")
        tbl_top.pack(fill="x", padx=14, pady=(10, 6))
        SectionLabel(tbl_top, text="Partition Table (GPT)").pack(side="left")
        self.part_count_lbl = ctk.CTkLabel(
            tbl_top, text="0 partitions", font=FONT_SMALL, text_color=COLOR_MUTED
        )
        self.part_count_lbl.pack(side="right")

        # Column headers
        col_hdr = ctk.CTkFrame(table_card, fg_color=COLOR_SURFACE2, corner_radius=6)
        col_hdr.pack(fill="x", padx=12, pady=(0, 2))
        col_hdr.columnconfigure(1, weight=1)

        headers = [
            ("Sel", 40, "w"),
            ("Partition Name", 0, "ew"),
            ("Start Addr", 150, "w"),
            ("Size", 105, "w"),
            ("Read", 76, "c"),
            ("Write", 76, "c"),
        ]
        for col, (lbl, width, sticky) in enumerate(headers):
            kw = {"width": width} if width else {}
            ctk.CTkLabel(
                col_hdr,
                text=lbl,
                font=("Segoe UI", 10, "bold"),
                text_color=COLOR_MUTED,
                anchor="w" if sticky != "c" else "center",
                **kw,
            ).grid(row=0, column=col, padx=6, pady=5, sticky="ew" if sticky == "ew" else "w")

        self.scroll_frame = ctk.CTkScrollableFrame(
            table_card,
            fg_color=COLOR_BG,
            corner_radius=8,
            scrollbar_button_color=COLOR_SURFACE2,
            scrollbar_button_hover_color=COLOR_PRIMARY,
        )
        self.scroll_frame.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.scroll_frame.columnconfigure(1, weight=1)

        self._show_placeholder("Run a BROM handshake to populate partitions from GPT (or load a GPT/scatter file).")

        # Batch action bar + progress bar
        action_bar = ctk.CTkFrame(table_card, fg_color="transparent")
        action_bar.pack(fill="x", padx=12, pady=(0, 6))

        SecondaryButton(action_bar, text="All", width=56, height=32, command=lambda: self._set_all(True)).pack(
            side="left", padx=(0, 6)
        )
        SecondaryButton(action_bar, text="None", width=60, height=32, command=lambda: self._set_all(False)).pack(
            side="left", padx=(0, 12)
        )

        self.write_sel_btn = WarningButton(
            action_bar,
            text="Write Selected",
            width=136,
            height=34,
            command=self._write_selected,
        )
        self.write_sel_btn.pack(side="right")

        self.read_sel_btn = PrimaryButton(
            action_bar,
            text="Read Selected",
            width=136,
            height=34,
            command=self._read_selected,
        )
        self.read_sel_btn.pack(side="right", padx=(0, 8))

        self.progress = ctk.CTkProgressBar(
            table_card, fg_color=COLOR_SURFACE2, progress_color=COLOR_PRIMARY, height=8
        )
        self.progress.set(0)
        self.progress.pack(fill="x", padx=12, pady=(0, 10))

    def is_busy(self) -> bool:
        return self._busy or self._waiting

    def on_show(self) -> None:
        pass

    def on_hide(self) -> None:
        pass

    # ── BROM Entry & Handshake ───────────────────────────────────────────

    def _set_waiting_ui(self, waiting: bool, guide: str = "") -> None:
        self._waiting = waiting
        if waiting:
            self.enter_brom_btn.configure(state="disabled")
            self.wait_brom_btn.configure(state="disabled")
            self.cancel_wait_btn.pack(side="left", padx=(0, 8))
            self.brom_badge.set_state("info", "BROM: Listening…")
        else:
            self.enter_brom_btn.configure(state="normal")
            self.wait_brom_btn.configure(state="normal")
            self.cancel_wait_btn.pack_forget()
        if guide:
            self.guide_lbl.configure(text=guide)

    def _cancel_wait(self) -> None:
        self._stop_wait.set()
        self.app.log("BROM wait canceled by user.")
        self._set_waiting_ui(False, "Wait canceled.")
        self.brom_badge.set_state("muted", "BROM: Disconnected")

    def _start_enter_brom(self) -> None:
        if self._waiting or self._busy:
            return
        self._stop_wait.clear()
        self.app.console.ensure_expanded()
        msg = (
            "Rebooting to BROM… Hold BOTH Volume Up + Volume Down NOW as the device restarts "
            "(listening for 0E8D:0003)…"
        )
        self._set_waiting_ui(True, msg)
        self.app.log("Entering BROM from ADB/Fastboot — hold BOTH Volume Up + Volume Down during reboot!")
        run_in_thread(self._worker_enter_brom)

    def _worker_enter_brom(self) -> None:
        try:
            port, vid_pid, desc = enter_brom_from_device(
                self.app.config.get("adb_path", "adb"),
                self.app.config.get("fastboot_path", "fastboot"),
                self._stop_wait,
                callback=self.app.log,
            )
            self.after(0, self._on_brom_found, port, vid_pid, desc)
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR entering BROM: {exc}")
            self.after(0, lambda: self._set_waiting_ui(False, f"Error: {exc}"))

    def _toggle_wait_brom(self) -> None:
        if self._waiting or self._busy:
            return
        self._stop_wait.clear()
        self.app.console.ensure_expanded()
        guide = (
            "1) Power OFF the phone completely  →  2) Hold Vol+ & Vol- (or Vol Down)  →  "
            "3) Connect USB cable. Polling for 0E8D:0003…"
        )
        self._set_waiting_ui(True, guide)
        self.app.log("Waiting for MediaTek BROM (0E8D:0003) from shutdown…")
        self.app.log(guide)
        run_in_thread(self._worker_wait_brom)

    def _worker_wait_brom(self) -> None:
        try:
            port, vid_pid, desc = wait_for_brom(
                self._stop_wait,
                timeout_sec=90.0,
                strict_brom_pid=True,
                callback=self.app.log,
            )
            self.after(0, self._on_brom_found, port, vid_pid, desc)
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR polling for BROM: {exc}")
            self.after(0, lambda: self._set_waiting_ui(False, f"Error: {exc}"))

    def _on_brom_found(self, port: Optional[str], vid_pid: Optional[str], desc: str) -> None:
        self._set_waiting_ui(False)
        if not port and not vid_pid:
            if not self._stop_wait.is_set():
                self.brom_badge.set_state("danger", "BROM: Timed Out")
                self.guide_lbl.configure(text="BROM port (0E8D:0003) was not detected before timeout.")
                self.app.log("BROM wait timed out with no 0E8D:0003 device detected.")
            return

        self._port = port
        label = port or vid_pid or "USB"
        self.brom_badge.set_state("warning", f"BROM: {label}")
        self.guide_lbl.configure(text=f"Connected: {desc} ({vid_pid or ''}) on {port or 'USB'}")
        self.app.log(f"BROM detected: {desc} ({vid_pid}) port={port or 'N/A'}")

        if port:
            self._run_handshake(port)
        else:
            self.app.log(
                "BROM USB device detected without a Windows COM port (likely bound to UsbDk/WinUSB). "
                "Install MediaTek VCOM driver for COM port handshake."
            )

    def _manual_handshake(self) -> None:
        if self._busy or self._waiting:
            return
        self.app.console.ensure_expanded()
        port, vid_pid, desc = find_brom_port_info()
        if not port:
            if vid_pid:
                self.app.log(f"Found {desc} ({vid_pid}) but no COM port is assigned.")
                messagebox.showwarning(
                    "No BROM COM Port",
                    f"Detected {desc} ({vid_pid}) without a COM port.\n"
                    "Ensure the MediaTek VCOM/Serial driver is installed.",
                )
            else:
                self.app.log("No MediaTek BROM device detected for handshake.")
                messagebox.showwarning(
                    "BROM Not Detected",
                    "No MediaTek BROM device found.\nUse 'Enter BROM' or 'Wait for BROM' first.",
                )
            return
        self._port = port
        self._run_handshake(port)

    def _run_handshake(self, port: str) -> None:
        self._busy = True
        self.handshake_btn.configure(state="disabled", text="Handshaking…")
        da = Path(self.da_var.get().strip()) if self.da_var.get().strip() else None
        cert = Path(self.cert_var.get().strip()) if self.cert_var.get().strip() else None
        run_in_thread(self._worker_handshake, port, da, cert)

    def _worker_handshake(self, port: str, da: Optional[Path], cert: Optional[Path]) -> None:
        try:
            res: BROMHandshakeResult = perform_brom_handshake(
                port,
                da_path=da,
                cert_path=cert,
                callback=self.app.log,
            )
            self.after(0, self._apply_handshake_result, res)
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR during BROM handshake: {exc}")
        finally:
            self._busy = False
            self.after(0, lambda: self.handshake_btn.configure(state="normal", text="Handshake / Read GPT"))

    def _apply_handshake_result(self, res: BROMHandshakeResult) -> None:
        self._da_ready = res.da_ready
        if res.connected:
            hw = f" · {res.hw_code}" if res.hw_code else ""
            self.brom_badge.set_state("success", f"BROM OK ({res.port}{hw})")
            self.guide_lbl.configure(text=res.message)
            if res.partitions:
                self._partitions = res.partitions
                self._populate_table()
        else:
            self.brom_badge.set_state("danger", "Handshake Failed")
            self.guide_lbl.configure(text=res.message)

    # ── DA / Cert / GPT Scatter Pickers ──────────────────────────────────

    def _pick_da(self) -> None:
        p = filedialog.askopenfilename(
            title="Select MediaTek Download Agent (DA)",
            filetypes=[("DA Binary", "*.bin"), ("All files", "*.*")],
        )
        if p:
            self.da_var.set(p)
            self.app.log(f"Selected DA binary: {Path(p).name}")

    def _pick_cert(self) -> None:
        p = filedialog.askopenfilename(
            title="Select DA Auth Certificate",
            filetypes=[("Auth Certificate", "*.auth *.bin"), ("All files", "*.*")],
        )
        if p:
            self.cert_var.set(p)
            self.app.log(f"Selected DA Auth cert: {Path(p).name}")

    def _load_gpt_or_scatter(self) -> None:
        p = filedialog.askopenfilename(
            title="Load GPT Binary or MTK Scatter / Rawprogram XML",
            filetypes=[
                ("GPT / Scatter / XML", "*.bin *.img *.txt *.xml"),
                ("All files", "*.*"),
            ],
        )
        if not p:
            return
        try:
            parts = load_partitions_from_scatter_or_gpt(Path(p))
            self._partitions = parts
            self._populate_table()
            self.app.log(f"Loaded {len(parts)} partition(s) from {Path(p).name}")
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR loading partition table: {exc}")
            messagebox.showerror("Load Failed", str(exc))

    # ── Partition Table Population ───────────────────────────────────────

    def _show_placeholder(self, text: str) -> None:
        for w in self.scroll_frame.winfo_children():
            w.destroy()
        self._row_widgets.clear()
        ctk.CTkLabel(
            self.scroll_frame, text=text, font=FONT_BODY, text_color=COLOR_MUTED
        ).grid(row=0, column=0, columnspan=6, pady=48, padx=20)
        self.part_count_lbl.configure(text="0 partitions")

    def _populate_table(self) -> None:
        for w in self.scroll_frame.winfo_children():
            w.destroy()
        self._row_widgets.clear()

        if not self._partitions:
            self._show_placeholder("No partitions found.")
            return

        for idx, part in enumerate(self._partitions):
            sel_var = ctk.BooleanVar(value=part.selected)
            chk = ctk.CTkCheckBox(
                self.scroll_frame,
                text="",
                variable=sel_var,
                width=22,
                height=22,
                checkbox_width=18,
                checkbox_height=18,
                fg_color=COLOR_PRIMARY,
                hover_color=COLOR_PRIMARY_HV,
            )
            chk.grid(row=idx, column=0, padx=(10, 6), pady=3, sticky="w")

            ctk.CTkLabel(
                self.scroll_frame,
                text=part.name,
                font=FONT_MONO,
                text_color=COLOR_TEXT,
                anchor="w",
            ).grid(row=idx, column=1, padx=6, pady=3, sticky="ew")

            ctk.CTkLabel(
                self.scroll_frame,
                text=f"0x{part.start_addr:012X}",
                font=FONT_MONO_SM,
                text_color=COLOR_SUBTEXT,
                anchor="w",
                width=150,
            ).grid(row=idx, column=2, padx=6, pady=3, sticky="w")

            ctk.CTkLabel(
                self.scroll_frame,
                text=format_bytes(part.size) if part.size else "?",
                font=FONT_MONO_SM,
                text_color=COLOR_SUBTEXT,
                anchor="w",
                width=105,
            ).grid(row=idx, column=3, padx=6, pady=3, sticky="w")

            read_btn = SecondaryButton(
                self.scroll_frame,
                text="Read",
                width=68,
                height=26,
                font=FONT_SMALL,
                command=lambda p=part: self._read_single(p),
            )
            read_btn.grid(row=idx, column=4, padx=4, pady=3)

            write_btn = WarningButton(
                self.scroll_frame,
                text="Write",
                width=68,
                height=26,
                font=FONT_SMALL,
                command=lambda p=part: self._write_single(p),
            )
            write_btn.grid(row=idx, column=5, padx=(4, 10), pady=3)

            self._row_widgets.append({"var": sel_var, "part": part})

        self.part_count_lbl.configure(text=f"{len(self._partitions)} partition(s)")

    def _set_all(self, state: bool) -> None:
        for row in self._row_widgets:
            row["var"].set(state)

    # ── Read / Write Actions ─────────────────────────────────────────────

    def _read_single(self, part: BROMPartition) -> None:
        if self._busy:
            return
        out = filedialog.asksaveasfilename(
            title=f"Save '{part.name}' Partition Image",
            initialfile=f"{part.name}.img",
            defaultextension=".img",
            filetypes=[("Image files", "*.img *.bin"), ("All files", "*.*")],
        )
        if not out:
            return
        self._start_batch_read([(part, Path(out))])

    def _read_selected(self) -> None:
        if self._busy:
            return
        selected = [r["part"] for r in self._row_widgets if r["var"].get()]
        if not selected:
            messagebox.showwarning("Nothing Selected", "Select at least one partition to read.")
            return
        out_dir = filedialog.askdirectory(title="Select Output Folder for Read Partition Images")
        if not out_dir:
            return
        base = Path(out_dir)
        items = [(p, base / f"{p.name}.img") for p in selected]
        self._start_batch_read(items)

    def _start_batch_read(self, items: list[tuple[BROMPartition, Path]]) -> None:
        self._busy = True
        self.app.console.ensure_expanded()
        self.read_sel_btn.configure(state="disabled")
        self.write_sel_btn.configure(state="disabled")
        self.progress.set(0)
        run_in_thread(self._worker_read, items)

    def _worker_read(self, items: list[tuple[BROMPartition, Path]]) -> None:
        total = len(items)
        ok = 0
        try:
            adb = self.app.config.get("adb_path", "adb")
            fb = self.app.config.get("fastboot_path", "fastboot")
            for idx, (part, out_path) in enumerate(items, 1):
                success, _ = read_partition_via_brom(
                    part,
                    out_path,
                    da_ready=self._da_ready,
                    adb_path=adb,
                    fastboot_path=fb,
                    callback=self.app.log,
                )
                if success:
                    ok += 1
                self.after(0, self.progress.set, idx / total)
            self.app.log(f"BROM Read finished: {ok}/{total} partition(s) succeeded.")
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR reading partitions: {exc}")
        finally:
            self._busy = False
            self.after(0, lambda: self.read_sel_btn.configure(state="normal"))
            self.after(0, lambda: self.write_sel_btn.configure(state="normal"))

    def _write_single(self, part: BROMPartition) -> None:
        if self._busy:
            return
        img = filedialog.askopenfilename(
            title=f"Select Image to Write to '{part.name}'",
            filetypes=[("Image files", "*.img *.bin"), ("All files", "*.*")],
        )
        if not img:
            return
        if not messagebox.askyesno(
            "Confirm Partition Write",
            f"Write '{Path(img).name}' to partition '{part.name}'?\n\n"
            "Writing the wrong image can brick the device.",
        ):
            return
        self._start_batch_write([(part, Path(img))])

    def _write_selected(self) -> None:
        if self._busy:
            return
        selected = [r["part"] for r in self._row_widgets if r["var"].get()]
        if not selected:
            messagebox.showwarning("Nothing Selected", "Select at least one partition to write.")
            return
        img_dir = filedialog.askdirectory(
            title="Select Folder Containing Matching Partition Images (<partition>.img)"
        )
        if not img_dir:
            return
        base = Path(img_dir)
        items: list[tuple[BROMPartition, Path]] = []
        missing: list[str] = []
        for p in selected:
            candidate_img = base / f"{p.name}.img"
            candidate_bin = base / f"{p.name}.bin"
            if candidate_img.exists():
                items.append((p, candidate_img))
            elif candidate_bin.exists():
                items.append((p, candidate_bin))
            else:
                missing.append(p.name)

        if not items:
            messagebox.showwarning(
                "No Matching Images",
                f"No <partition>.img or <partition>.bin files found in {base} for selected rows.",
            )
            return
        if missing:
            self.app.log(f"Skipping partitions with no matching file in {base}: {', '.join(missing)}")

        if not messagebox.askyesno(
            "Confirm Batch Write",
            f"Write {len(items)} partition(s) from {base}?\n\n"
            "This overwrites device flash partitions.",
        ):
            return
        self._start_batch_write(items)

    def _start_batch_write(self, items: list[tuple[BROMPartition, Path]]) -> None:
        self._busy = True
        self.app.console.ensure_expanded()
        self.read_sel_btn.configure(state="disabled")
        self.write_sel_btn.configure(state="disabled")
        self.progress.set(0)
        run_in_thread(self._worker_write, items)

    def _worker_write(self, items: list[tuple[BROMPartition, Path]]) -> None:
        total = len(items)
        ok = 0
        try:
            fb = self.app.config.get("fastboot_path", "fastboot")
            for idx, (part, img_path) in enumerate(items, 1):
                success, _ = write_partition_via_brom(
                    part,
                    img_path,
                    da_ready=self._da_ready,
                    fastboot_path=fb,
                    callback=self.app.log,
                )
                if success:
                    ok += 1
                self.after(0, self.progress.set, idx / total)
            self.app.log(f"BROM Write finished: {ok}/{total} partition(s) succeeded.")
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR writing partitions: {exc}")
        finally:
            self._busy = False
            self.after(0, lambda: self.read_sel_btn.configure(state="normal"))
            self.after(0, lambda: self.write_sel_btn.configure(state="normal"))
