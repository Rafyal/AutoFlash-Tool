# src/ui/fastboot_page.py
"""
Page 3: Fastboot / Fastbootd Flasher.

Contains:
* Live Fastboot vs Fastbootd mode indicator + toggle button (fastboot reboot fastboot)
* 'Detect Partitions' button parsing `fastboot getvar all` (A/B slots + dynamic partitions)
* Interactive partition table with per-row Browse + optional tkinterdnd2 drag-and-drop
  (including multi-file drop auto-matching e.g. boot.img -> boot / boot_a)
* Action bar with All, None, Erase Selected, Flash Selected, and full-width progress bar
"""

from __future__ import annotations

from pathlib import Path
from tkinter import filedialog, messagebox
from typing import TYPE_CHECKING, Optional

import customtkinter as ctk

from src.core.device_service import MODE_FASTBOOT, MODE_FASTBOOTD
from src.core.fastboot_service import (
    FastbootDeviceState,
    FastbootPartition,
    detect_fastboot_partitions,
    erase_selected_partitions,
    flash_selected_partitions,
    get_fastboot_mode_quick,
    match_images_to_partitions,
    toggle_fastboot_mode,
)
from src.core.utils import format_bytes
from src.ui.dnd_support import bind_file_drop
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
    run_in_thread,
)

if TYPE_CHECKING:
    from src.ui.main_window import MainWindow


class FastbootFlasherPage(ctk.CTkFrame):
    """Page 3 — Fastboot / Fastbootd Flasher."""

    def __init__(self, master, *, app: "MainWindow", **kwargs):
        super().__init__(master, fg_color=COLOR_BG, corner_radius=0, **kwargs)
        self.app = app
        self._busy = False
        self._is_userspace = False
        self._connected = False
        self._serial: Optional[str] = None
        self._current_slot = ""
        self._partitions: list[FastbootPartition] = []
        self._row_widgets: list[dict] = []
        self._mode_poll_job: Optional[str] = None
        self._dnd_active = False

        self._build()

    def _build(self) -> None:
        # Header
        hdr = ctk.CTkFrame(self, fg_color="transparent")
        hdr.pack(fill="x", padx=4, pady=(0, 10))
        ctk.CTkLabel(hdr, text="Fastboot / Fastbootd Flasher", font=FONT_TITLE, text_color=COLOR_TEXT).pack(
            side="left"
        )
        self.slot_badge = StatusBadge(hdr, text="Slot: —")
        self.slot_badge.pack(side="right")

        # ── Top Mode & Detection Bar ─────────────────────────────────────
        top_card = CardFrame(self)
        top_card.pack(fill="x", padx=4, pady=(0, 10))

        mode_row = ctk.CTkFrame(top_card, fg_color="transparent")
        mode_row.pack(fill="x", padx=14, pady=12)

        ctk.CTkLabel(mode_row, text="Mode:", font=FONT_BODY, text_color=COLOR_MUTED).pack(
            side="left", padx=(0, 8)
        )
        self.mode_badge = StatusBadge(mode_row, text="Disconnected")
        self.mode_badge.pack(side="left", padx=(0, 12))

        self.toggle_mode_btn = SecondaryButton(
            mode_row,
            text="Reboot to Fastbootd",
            width=165,
            height=34,
            command=self._toggle_mode,
        )
        self.toggle_mode_btn.pack(side="left")

        self.detect_btn = PrimaryButton(
            mode_row,
            text="Detect Partitions",
            width=155,
            height=34,
            command=self._detect_partitions,
        )
        self.detect_btn.pack(side="right")

        self.browse_multi_btn = SecondaryButton(
            mode_row,
            text="Browse .img Files…",
            width=145,
            height=34,
            command=self._pick_multiple_images,
        )
        self.browse_multi_btn.pack(side="right", padx=(0, 8))

        # ── Partition Table Card ─────────────────────────────────────────
        table_card = CardFrame(self)
        table_card.pack(fill="both", expand=True, padx=4, pady=(0, 8))

        # Drop zone + summary header
        self.drop_banner = ctk.CTkFrame(
            table_card, fg_color=COLOR_SURFACE2, corner_radius=8, border_width=1, border_color=COLOR_BORDER
        )
        self.drop_banner.pack(fill="x", padx=12, pady=(10, 6))

        self.drop_lbl = ctk.CTkLabel(
            self.drop_banner,
            text="Drop .img files here or click 'Browse .img Files…' to auto-match partitions",
            font=FONT_SMALL,
            text_color=COLOR_SUBTEXT,
            anchor="w",
        )
        self.drop_lbl.pack(side="left", padx=12, pady=7)

        self.part_summary_lbl = ctk.CTkLabel(
            self.drop_banner,
            text="0 partitions",
            font=FONT_SMALL,
            text_color=COLOR_MUTED,
        )
        self.part_summary_lbl.pack(side="right", padx=12, pady=7)

        # Column headers
        col_hdr = ctk.CTkFrame(table_card, fg_color=COLOR_SURFACE2, corner_radius=6)
        col_hdr.pack(fill="x", padx=12, pady=(0, 2))
        col_hdr.columnconfigure(3, weight=1)

        cols = [
            ("Sel", 40, "w"),
            ("Partition", 160, "w"),
            ("Info / Size", 170, "w"),
            ("Image File (.img)", 0, "ew"),
            ("", 74, "e"),
        ]
        for col_idx, (lbl, width, sticky) in enumerate(cols):
            kw = {"width": width} if width else {}
            ctk.CTkLabel(
                col_hdr,
                text=lbl,
                font=("Segoe UI", 10, "bold"),
                text_color=COLOR_MUTED,
                anchor="w",
                **kw,
            ).grid(row=0, column=col_idx, padx=6, pady=5, sticky="ew" if sticky == "ew" else "w")

        self.scroll_frame = ctk.CTkScrollableFrame(
            table_card,
            fg_color=COLOR_BG,
            corner_radius=8,
            scrollbar_button_color=COLOR_SURFACE2,
            scrollbar_button_hover_color=COLOR_PRIMARY,
        )
        self.scroll_frame.pack(fill="both", expand=True, padx=12, pady=(0, 8))
        self.scroll_frame.columnconfigure(3, weight=1)

        # Bind DnD if tkinterdnd2 is available (graceful fallback otherwise)
        b1 = bind_file_drop(self.drop_banner, self._on_files_dropped)
        b2 = bind_file_drop(self.scroll_frame, self._on_files_dropped)
        self._dnd_active = b1 or b2
        if not self._dnd_active:
            self.drop_lbl.configure(
                text="Click 'Browse .img Files…' (or per-row Browse) to auto-match or assign .img files"
            )
            self.drop_banner.bind("<Button-1>", lambda _e: self._pick_multiple_images())
            self.drop_lbl.bind("<Button-1>", lambda _e: self._pick_multiple_images())

        self._show_placeholder("Click 'Detect Partitions' with a Fastboot or Fastbootd device connected.")

        # ── Action Bar + Full-Width Progress Bar ─────────────────────────
        action_bar = ctk.CTkFrame(table_card, fg_color="transparent")
        action_bar.pack(fill="x", padx=12, pady=(0, 6))

        SecondaryButton(action_bar, text="All", width=56, height=34, command=lambda: self._set_all(True)).pack(
            side="left", padx=(0, 6)
        )
        SecondaryButton(action_bar, text="None", width=60, height=34, command=lambda: self._set_all(False)).pack(
            side="left", padx=(0, 12)
        )

        self.flash_btn = PrimaryButton(
            action_bar,
            text="Flash Selected",
            width=145,
            height=36,
            command=self._flash_selected,
        )
        self.flash_btn.pack(side="right")

        self.erase_btn = DangerButton(
            action_bar,
            text="Erase Selected",
            width=130,
            height=36,
            command=self._erase_selected,
        )
        self.erase_btn.pack(side="right", padx=(0, 8))

        self.progress = ctk.CTkProgressBar(
            table_card, fg_color=COLOR_SURFACE2, progress_color=COLOR_PRIMARY, height=10
        )
        self.progress.set(0)
        self.progress.pack(fill="x", padx=12, pady=(0, 12))

    def is_busy(self) -> bool:
        return self._busy

    # ── Lifecycle & Mode Polling ─────────────────────────────────────────

    def on_show(self) -> None:
        self._refresh_mode_async()
        self._schedule_mode_poll()

    def on_hide(self) -> None:
        if self._mode_poll_job is not None:
            try:
                self.after_cancel(self._mode_poll_job)
            except Exception:  # noqa: BLE001
                pass
            self._mode_poll_job = None

    def _schedule_mode_poll(self) -> None:
        if self._mode_poll_job is not None:
            try:
                self.after_cancel(self._mode_poll_job)
            except Exception:  # noqa: BLE001
                pass
        self._mode_poll_job = self.after(3500, self._mode_poll_tick)

    def _mode_poll_tick(self) -> None:
        self._mode_poll_job = None
        if not self.winfo_exists():
            return
        if self.app.active_page == "fastboot" and not self._busy:
            self._refresh_mode_async()
        if self.app.active_page == "fastboot":
            self._schedule_mode_poll()

    def _refresh_mode_async(self) -> None:
        run_in_thread(self._worker_check_mode)

    def _worker_check_mode(self) -> None:
        fb = self.app.config.get("fastboot_path", "fastboot")
        connected, serial, mode, product = get_fastboot_mode_quick(fb)
        self.after(0, self._apply_mode_ui, connected, serial, mode, product)

    def _apply_mode_ui(self, connected: bool, serial: Optional[str], mode: str, product: str) -> None:
        if not self.winfo_exists():
            return
        self._connected = connected
        self._serial = serial
        self._is_userspace = mode == MODE_FASTBOOTD

        if not connected:
            self.mode_badge.set_state("muted", "Disconnected")
            self.toggle_mode_btn.configure(text="Reboot to Fastbootd", state="disabled")
        elif self._is_userspace:
            label = f"Fastbootd (Userspace)" + (f" · {product}" if product else "")
            self.mode_badge.set_state("info", label)
            self.toggle_mode_btn.configure(text="Reboot to Fastboot", state="normal")
        else:
            label = f"Fastboot (Bootloader)" + (f" · {product}" if product else "")
            self.mode_badge.set_state("primary", label)
            self.toggle_mode_btn.configure(text="Reboot to Fastbootd", state="normal")

    # ── Toggle Mode & Detect Partitions ──────────────────────────────────

    def _toggle_mode(self) -> None:
        if self._busy:
            return
        target_fastbootd = not self._is_userspace
        self._set_busy(True)
        self.app.console.ensure_expanded()
        run_in_thread(self._worker_toggle_mode, target_fastbootd)

    def _worker_toggle_mode(self, to_fastbootd: bool) -> None:
        try:
            fb = self.app.config.get("fastboot_path", "fastboot")
            ok, msg = toggle_fastboot_mode(
                fb,
                to_fastbootd=to_fastbootd,
                serial=self._serial,
                callback=self.app.log,
            )
            if not ok:
                self.app.log(f"Mode toggle note: {msg}")
            connected, serial, mode, product = get_fastboot_mode_quick(fb)
            self.after(0, self._apply_mode_ui, connected, serial, mode, product)
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR toggling mode: {exc}")
        finally:
            self.after(0, self._set_busy, False)

    def _detect_partitions(self) -> None:
        if self._busy:
            return
        self._set_busy(True)
        self.app.console.ensure_expanded()
        self.detect_btn.configure(text="Detecting…")
        run_in_thread(self._worker_detect_partitions)

    def _worker_detect_partitions(self) -> None:
        try:
            fb = self.app.config.get("fastboot_path", "fastboot")
            state = detect_fastboot_partitions(fb, serial=self._serial, callback=self.app.log)
            self.after(0, self._apply_partition_state, state)
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR detecting partitions: {exc}")
        finally:
            self.after(0, self._set_busy, False)
            self.after(0, lambda: self.detect_btn.configure(text="Detect Partitions"))

    def _apply_partition_state(self, state: FastbootDeviceState) -> None:
        if not state.connected:
            self._apply_mode_ui(False, None, "Disconnected", "")
            messagebox.showwarning(
                "No Fastboot Device",
                "No device detected in Fastboot or Fastbootd mode.",
            )
            return

        mode_name = MODE_FASTBOOTD if state.is_userspace else MODE_FASTBOOT
        self._apply_mode_ui(True, state.serial, mode_name, state.product)
        self._current_slot = state.current_slot

        if state.current_slot:
            self.slot_badge.set_state("success", f"Active Slot: {state.current_slot.upper()}")
        elif state.slot_count:
            self.slot_badge.set_state("muted", f"Slots: {state.slot_count}")
        else:
            self.slot_badge.set_state("muted", "A-Only")

        self._partitions = state.partitions
        self._populate_table()

    # ── Partition Table & File Matching ──────────────────────────────────

    def _show_placeholder(self, text: str) -> None:
        for w in self.scroll_frame.winfo_children():
            w.destroy()
        self._row_widgets.clear()
        ctk.CTkLabel(
            self.scroll_frame, text=text, font=FONT_BODY, text_color=COLOR_MUTED
        ).grid(row=0, column=0, columnspan=5, pady=48, padx=20)
        self.part_summary_lbl.configure(text="0 partitions")

    def _populate_table(self) -> None:
        for w in self.scroll_frame.winfo_children():
            w.destroy()
        self._row_widgets.clear()

        if not self._partitions:
            self._show_placeholder("No partition variables returned by fastboot getvar all.")
            return

        dyn_count = sum(1 for p in self._partitions if p.is_logical)
        self.part_summary_lbl.configure(
            text=f"{len(self._partitions)} partition(s) · {dyn_count} dynamic"
        )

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
                width=160,
            ).grid(row=idx, column=1, padx=6, pady=3, sticky="w")

            info_bits = [format_bytes(part.size_bytes) if part.size_bytes else "?"]
            if part.part_type:
                info_bits.append(part.part_type)
            if part.is_logical:
                info_bits.append("dynamic")
            ctk.CTkLabel(
                self.scroll_frame,
                text=" · ".join(info_bits),
                font=FONT_MONO_SM,
                text_color=COLOR_SUBTEXT,
                anchor="w",
                width=170,
            ).grid(row=idx, column=2, padx=6, pady=3, sticky="w")

            path_var = ctk.StringVar(value=str(part.image_path) if part.image_path else "")
            entry = ctk.CTkEntry(
                self.scroll_frame,
                textvariable=path_var,
                font=FONT_MONO_SM,
                height=28,
                fg_color=COLOR_SURFACE2,
                border_color=COLOR_BORDER,
                text_color=COLOR_TEXT,
                placeholder_text="No .img assigned",
            )
            entry.grid(row=idx, column=3, padx=6, pady=3, sticky="ew")

            if self._dnd_active:
                bind_file_drop(
                    entry,
                    lambda paths, p=part, pv=path_var, sv=sel_var: self._on_row_drop(paths, p, pv, sv),
                )

            SecondaryButton(
                self.scroll_frame,
                text="Browse",
                width=68,
                height=28,
                font=FONT_SMALL,
                command=lambda p=part, pv=path_var, sv=sel_var: self._browse_single(p, pv, sv),
            ).grid(row=idx, column=4, padx=(4, 10), pady=3)

            self._row_widgets.append(
                {"var": sel_var, "path_var": path_var, "part": part}
            )

    def _browse_single(self, part: FastbootPartition, path_var: ctk.StringVar, sel_var: ctk.BooleanVar) -> None:
        path = filedialog.askopenfilename(
            title=f"Select Image for {part.name}",
            filetypes=[("Image files", "*.img *.bin"), ("All files", "*.*")],
        )
        if path:
            p = Path(path)
            part.image_path = p
            path_var.set(str(p))
            sel_var.set(True)
            self.app.log(f"Assigned {p.name} -> {part.name}")

    def _pick_multiple_images(self) -> None:
        if not self._partitions:
            messagebox.showinfo(
                "Detect Partitions First",
                "Run 'Detect Partitions' first so dropped/selected .img files can be matched to partitions.",
            )
            return
        paths = filedialog.askopenfilenames(
            title="Select .img Files to Auto-Match",
            filetypes=[("Image files", "*.img *.bin"), ("All files", "*.*")],
        )
        if paths:
            self._on_files_dropped([Path(p) for p in paths])

    def _on_row_drop(
        self,
        paths: list[Path],
        part: FastbootPartition,
        path_var: ctk.StringVar,
        sel_var: ctk.BooleanVar,
    ) -> None:
        if len(paths) == 1 and paths[0].is_file():
            p = paths[0]
            part.image_path = p
            path_var.set(str(p))
            sel_var.set(True)
            self.app.log(f"Dropped {p.name} -> {part.name}")
        else:
            self._on_files_dropped(paths)

    def _on_files_dropped(self, paths: list[Path]) -> None:
        if not self._partitions:
            self.app.log("Detect partitions first before dropping .img files.")
            return

        matches = match_images_to_partitions(
            paths, self._partitions, current_slot=self._current_slot
        )
        if not matches:
            self.app.log("No dropped filenames matched the detected partition table.")
            return

        row_by_name = {r["part"].name: r for r in self._row_widgets}
        for part, img_path in matches:
            row = row_by_name.get(part.name)
            if row:
                part.image_path = img_path
                row["path_var"].set(str(img_path))
                row["var"].set(True)
                self.app.log(f"Auto-matched {img_path.name} -> {part.name}")

    def _set_all(self, state: bool) -> None:
        for row in self._row_widgets:
            row["var"].set(state)

    # ── Flash / Erase Execution ──────────────────────────────────────────

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        state = "disabled" if busy else "normal"
        self.detect_btn.configure(state=state)
        self.browse_multi_btn.configure(state=state)
        self.flash_btn.configure(state=state)
        self.erase_btn.configure(state=state)
        if busy:
            self.toggle_mode_btn.configure(state="disabled")
        else:
            self.toggle_mode_btn.configure(state="normal" if self._connected else "disabled")

    def _flash_selected(self) -> None:
        if self._busy:
            return
        if not self._row_widgets:
            messagebox.showwarning("No Partitions", "Detect partitions first.")
            return

        items: list[tuple[str, Path]] = []
        for row in self._row_widgets:
            if row["var"].get():
                raw = row["path_var"].get().strip()
                if raw:
                    items.append((row["part"].name, Path(raw)))

        if not items:
            messagebox.showwarning(
                "Nothing to Flash",
                "Check at least one partition and assign an .img file.",
            )
            return

        missing = [name for name, p in items if not p.exists()]
        if missing:
            messagebox.showerror("Missing File", f"Image file not found for: {', '.join(missing)}")
            return

        self._set_busy(True)
        self.progress.set(0)
        self.app.console.ensure_expanded()
        run_in_thread(self._worker_flash, items)

    def _worker_flash(self, items: list[tuple[str, Path]]) -> None:
        try:
            fb = self.app.config.get("fastboot_path", "fastboot")
            ok, total = flash_selected_partitions(
                fb,
                items,
                serial=self._serial,
                callback=self.app.log,
                progress_cb=lambda done, tot, _p: self.after(0, self.progress.set, done / max(tot, 1)),
            )
            self.app.log(f"Fastboot flash complete: {ok}/{total} partition(s) succeeded.")
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR flashing partitions: {exc}")
        finally:
            self.after(0, self._set_busy, False)

    def _erase_selected(self) -> None:
        if self._busy:
            return
        names = [row["part"].name for row in self._row_widgets if row["var"].get()]
        if not names:
            messagebox.showwarning("Nothing Selected", "Check at least one partition to erase.")
            return
        if not messagebox.askyesno(
            "Confirm Partition Erase",
            f"Permanently ERASE {len(names)} selected partition(s)?\n"
            f"({', '.join(names[:8])}{'…' if len(names) > 8 else ''})\n\n"
            "This action cannot be undone.",
        ):
            return

        self._set_busy(True)
        self.progress.set(0)
        self.app.console.ensure_expanded()
        run_in_thread(self._worker_erase, names)

    def _worker_erase(self, names: list[str]) -> None:
        try:
            fb = self.app.config.get("fastboot_path", "fastboot")
            ok, total = erase_selected_partitions(
                fb,
                names,
                serial=self._serial,
                callback=self.app.log,
                progress_cb=lambda done, tot, _p: self.after(0, self.progress.set, done / max(tot, 1)),
            )
            self.app.log(f"Fastboot erase complete: {ok}/{total} partition(s) succeeded.")
        except Exception as exc:  # noqa: BLE001
            self.app.log(f"ERROR erasing partitions: {exc}")
        finally:
            self.after(0, self._set_busy, False)
