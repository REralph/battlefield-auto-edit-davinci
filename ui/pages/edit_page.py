"""
ui/pages/edit_page.py
------------------------
EDIT tab: cut the dead air out of a recording.

Between two bookmarked kills there is often a long stretch where nothing happens. This page finds every
gap longer than a threshold, removes all of it except a little footage after the first kill and before the
next one, and chooses the cut points so the camera is doing the same thing on both sides of the join
(turning left stays turning left -- see video/seam_finder.py). Nothing is changed in place: the result is
a NEW timeline in DaVinci Resolve built from the footage that stays, and/or a cut list file.

    FIND DEAD AIR  ->  review the cuts (switch any off, look at the join, play it)  ->  CREATE CUT TIMELINE

Heavy work (reading footage around each gap, talking to Resolve) runs on worker threads and reports back
through MainWindow.post_to_main(); widgets are only ever touched on the main thread.
"""

from __future__ import annotations

import math
import os
import threading
import tkinter as tk
from typing import List, Optional

import customtkinter as ctk
import cv2
import numpy as np
from PIL import Image

import ui.devtools as devtools
from data.config import (
    EDIT_KEEP_RANGE, EDIT_MIN_GAP_RANGE, EDIT_SEARCH_RANGE, save_config,
)
from data.export import get_output_dir
from resolve.resolve_controller import (
    ResolveConnectionError, ResolveCutError, create_cut_timeline, get_current_project, get_current_timeline,
    get_resolve,
)
from ui.dialogs import InfoIcon
from video.dead_air import (
    Cut, CutPlan, CutSettings, plan_cuts, read_seam_frames, write_cut_list,
)
from video.video_probe import extract_frame

STILL_WIDTH = 320
STILL_HEIGHT = 180
PLAY_FRAME_MS = 33


def clock(seconds: float) -> str:
    """0:07, 12:05 or 1:02:09 -- whole seconds, no leading zero on the largest unit."""
    total = max(0, int(round(seconds)))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def _to_image(frame_bgr: np.ndarray, width: int, height: int) -> ctk.CTkImage:
    """A BGR frame, fitted inside width x height (aspect kept), as a CTkImage."""
    scale = min(width / frame_bgr.shape[1], height / frame_bgr.shape[0])
    size = (max(1, int(frame_bgr.shape[1] * scale)), max(1, int(frame_bgr.shape[0] * scale)))
    resized = cv2.resize(frame_bgr, size, interpolation=cv2.INTER_AREA)
    pil = Image.fromarray(cv2.cvtColor(resized, cv2.COLOR_BGR2RGB))
    return ctk.CTkImage(light_image=pil, dark_image=pil, size=pil.size)


class EditPage(ctk.CTkFrame):
    def __init__(self, master, app, colors: dict):
        super().__init__(master, fg_color=colors["bg"])
        self.app = app
        self.colors = colors

        self.plan: Optional[CutPlan] = None
        self._plan_signature = None
        self._finding = False
        self._cancel = threading.Event()
        self._creating = False
        self._selected: Optional[Cut] = None
        self._preview_token = 0           # a newer selection makes an older, slower preview load stale
        self._play_job = None
        self._play_frames: list = []
        self._play_split = 0
        self._play_position = 0
        self._row_frames: dict = {}
        self._enabled_vars: dict = {}
        self._status_sticky = False       # a result/error message stays until the next search; hints never overwrite it
        self._build()

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _build(self) -> None:
        colors = self.colors
        ctk.CTkLabel(
            self, text="EDIT", font=("Segoe UI", 22, "bold"), text_color=colors["text_primary"]
        ).pack(anchor="w", padx=28, pady=(24, 0))
        devtools.page_label(self, self.app, colors, "EDIT")
        ctk.CTkLabel(
            self, text="Cut the dead air between your kills and join the footage where the camera is doing the "
            "same thing on both sides.", font=("Segoe UI", 12), text_color=colors["text_secondary"],
            wraplength=900, justify="left",
        ).pack(anchor="w", padx=28, pady=(0, 6))

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.scroll.pack(fill="both", expand=True, padx=20, pady=(0, 10))

        self._build_settings_card()
        self._build_plan_card()
        self._build_create_card()

    def _card(self, title: str, ref_id: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(self.scroll, fg_color=self.colors["panel"], corner_radius=10)
        card.pack(fill="x", padx=8, pady=(0, 12))
        heading = ctk.CTkLabel(
            card, text=title, font=("Segoe UI", 14, "bold"), text_color=self.colors["text_primary"]
        )
        heading.pack(anchor="w", padx=20, pady=(14, 8))
        devtools.section_label(card, self.app, self.colors, ref_id, "EDIT", anchor=heading)
        return card

    def _number_row(self, card, label: str, unit: str, ref_id: str, info: str, initial: float) -> tk.StringVar:
        row = ctk.CTkFrame(card, fg_color="transparent")
        row.pack(fill="x", padx=20, pady=3)
        ctk.CTkLabel(row, text=label, width=230, anchor="w", text_color=self.colors["text_primary"]).pack(side="left")
        var = tk.StringVar(value=f"{initial:g}")
        entry = ctk.CTkEntry(row, textvariable=var, width=80, justify="center")
        entry.pack(side="left")
        ctk.CTkLabel(row, text=unit, text_color=self.colors["text_secondary"]).pack(side="left", padx=(8, 0))
        InfoIcon(row, self.colors, label, info).pack(side="left", padx=(8, 0))
        devtools.field_label(row, self.app, self.colors, ref_id, lambda: var.get(), anchor=entry, side="inside")
        return var

    def _build_settings_card(self) -> None:
        colors, config = self.colors, self.app.config
        card = self._card("DEAD AIR", "DEAD_AIR_SETTINGS")
        self.min_gap_var = self._number_row(
            card, "Cut gaps longer than", "seconds", "EDIT_MIN_GAP",
            "Only a stretch with no kill in it that is at least this long (from the end of one kill to the "
            "start of the next) is cut. Shorter quiet moments are left alone.",
            config.edit_min_gap_seconds,
        )
        self.keep_after_var = self._number_row(
            card, "Keep after each kill", "seconds", "EDIT_KEEP_AFTER",
            "Footage kept straight after a kill ends, before the cut can happen.",
            config.edit_keep_after_seconds,
        )
        self.keep_before_var = self._number_row(
            card, "Keep before the next kill", "seconds", "EDIT_KEEP_BEFORE",
            "Footage kept leading up to the next kill, after the cut.",
            config.edit_keep_before_seconds,
        )
        self.search_var = self._number_row(
            card, "Look for a matching moment within", "seconds", "EDIT_SEARCH",
            "A cut may slide this far into the quiet stretch to find two moments where the camera is moving the "
            "same way (turning left on both sides, or standing still on both). A longer search finds better "
            "joins but keeps a little more footage. 0 cuts exactly at the kept margins with no matching.",
            config.edit_search_seconds,
        )

        checks = ctk.CTkFrame(card, fg_color="transparent")
        checks.pack(fill="x", padx=20, pady=(6, 0))
        self.trim_start_var = tk.BooleanVar(value=config.edit_trim_start)
        self.trim_end_var = tk.BooleanVar(value=config.edit_trim_end)
        ctk.CTkCheckBox(
            checks, text="Also trim before the first kill", variable=self.trim_start_var,
            text_color=colors["text_primary"],
        ).pack(side="left")
        ctk.CTkCheckBox(
            checks, text="Also trim after the last kill", variable=self.trim_end_var,
            text_color=colors["text_primary"],
        ).pack(side="left", padx=(24, 0))

        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=20, pady=(14, 4))
        self.find_btn = devtools.dev_button(
            buttons, self.app, colors, "FIND_DEAD_AIR", "EDIT", "DEAD_AIR_SETTINGS",
            text="FIND DEAD AIR", fg_color=colors["accent"], hover_color=colors["accent_hover"],
            font=("Segoe UI", 13, "bold"), height=34, corner_radius=8, command=self._on_find,
            pack_opts={"side": "left"},
        )
        self.cancel_btn = ctk.CTkButton(
            buttons, text="CANCEL", fg_color=colors["panel_alt"], hover_color=colors["danger"],
            text_color=colors["text_primary"], height=34, width=90, command=self._cancel.set,
        )
        self.status_label = ctk.CTkLabel(
            card, text="", text_color=colors["text_secondary"], justify="left", anchor="w", wraplength=900,
        )
        self.status_label.pack(fill="x", padx=20, pady=(2, 0))
        self.progress = ctk.CTkProgressBar(card, progress_color=colors["accent"])
        self.progress.set(0)
        ctk.CTkFrame(card, fg_color="transparent", height=10).pack()

    def _build_plan_card(self) -> None:
        colors = self.colors
        card = self._card("CUT PLAN", "CUT_PLAN")
        self.summary_label = ctk.CTkLabel(
            card, text="", font=("Segoe UI", 13, "bold"), text_color=colors["text_primary"], anchor="w",
            justify="left", wraplength=900,
        )
        self.summary_label.pack(fill="x", padx=20, pady=(0, 8))

        self.preview_frame = ctk.CTkFrame(card, fg_color=colors["panel_alt"], corner_radius=8)
        self.preview_frame.pack(fill="x", padx=20, pady=(0, 8))
        self.preview_label = ctk.CTkLabel(
            self.preview_frame, text="Select a cut below to see the join.", text_color=colors["text_secondary"],
            width=STILL_WIDTH * 2 + 24, height=STILL_HEIGHT + 8,
        )
        self.preview_label.pack(padx=10, pady=(8, 2))
        self.preview_caption = ctk.CTkLabel(
            self.preview_frame, text="", font=("Segoe UI", 12), text_color=colors["text_secondary"],
        )
        self.preview_caption.pack(pady=(0, 4))
        self.play_btn = devtools.dev_button(
            self.preview_frame, self.app, colors, "PLAY_SEAM", "EDIT", "CUT_PLAN",
            text="PLAY THE JOIN", fg_color=colors["panel"], hover_color=colors["accent_dim"],
            text_color=colors["text_primary"], height=28, command=self._on_play, pack_opts={"pady": (0, 10)},
        )

        self.rows_frame = ctk.CTkFrame(card, fg_color="transparent")
        self.rows_frame.pack(fill="x", padx=20, pady=(0, 14))

    def _build_create_card(self) -> None:
        colors = self.colors
        card = self._card("CREATE THE EDIT", "CREATE_EDIT")
        ctk.CTkLabel(
            card, text="Your timeline and your recording are never changed. The cut is built as a separate, new "
            "timeline in DaVinci Resolve (picture and sound together).", text_color=colors["text_secondary"],
            font=("Segoe UI", 11), wraplength=900, justify="left", anchor="w",
        ).pack(fill="x", padx=20)
        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=20, pady=(10, 4))
        self.create_btn = devtools.dev_button(
            buttons, self.app, colors, "CREATE_CUT_TIMELINE", "EDIT", "CREATE_EDIT",
            text="CREATE CUT TIMELINE IN RESOLVE", fg_color=colors["accent"], hover_color=colors["accent_hover"],
            font=("Segoe UI", 13, "bold"), height=34, corner_radius=8, command=self._on_create,
            pack_opts={"side": "left"},
        )
        self.save_list_btn = devtools.dev_button(
            buttons, self.app, colors, "SAVE_CUT_LIST", "EDIT", "CREATE_EDIT",
            text="SAVE CUT LIST", fg_color=colors["panel_alt"], hover_color=colors["accent_dim"],
            text_color=colors["text_primary"], height=34, command=self._on_save_list,
            pack_opts={"side": "left", "padx": 10},
        )
        self.result_label = ctk.CTkLabel(
            card, text="", text_color=colors["text_secondary"], justify="left", anchor="w", wraplength=900,
        )
        self.result_label.pack(fill="x", padx=20, pady=(4, 14))

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    def on_show(self) -> None:
        self._refresh_state()

    def refresh(self) -> None:
        self._refresh_state()

    def _signature(self):
        app = self.app
        return (
            app.video_path,
            tuple((e.event_number, round(e.timestamp_seconds, 3), e.event_end_seconds) for e in app.events),
        )

    def _plan_is_current(self) -> bool:
        return self.plan is not None and self._plan_signature == self._signature()

    def _set_status(self, text: str, colour: str, sticky: bool = False) -> None:
        self.status_label.configure(text=text, text_color=colour)
        self._status_sticky = sticky

    def _refresh_state(self) -> None:
        app = self.app
        secondary = self.colors["text_secondary"]
        if self.plan is not None and not self._plan_is_current() and not self._finding:
            self._clear_plan()
            self._set_status("Your video or kills changed since the last plan -- press FIND DEAD AIR again.", secondary, True)
        elif self.plan is None and not self._finding and not self._status_sticky:
            if not app.session.is_loaded:
                self._set_status("Load a video on WORKFLOW and analyse it first -- the cuts are placed around your kills.", secondary)
            elif not app.events:
                self._set_status("No kills found in this video yet -- analyse it on WORKFLOW first.", secondary)
            else:
                self._set_status(f"{len(app.events)} kill(s) ready. Press FIND DEAD AIR.", secondary)
        can_find = app.session.is_loaded and bool(app.events) and not self._finding and not app.analysis_running
        self.find_btn.configure(state="normal" if can_find else "disabled")
        ready = self._plan_is_current() and bool(self.plan.active_cuts) and not self._finding   # nothing to do without a cut
        self.create_btn.configure(state="normal" if ready and not self._creating else "disabled")
        self.save_list_btn.configure(state="normal" if ready else "disabled")
        playable = self._selected is not None and self._selected.kind == "gap" and self._selected.seam is not None
        self.play_btn.configure(state="normal" if playable and self._play_job is None else "disabled")

    def _clear_plan(self) -> None:
        self._stop_playback()
        self.plan = None
        self._plan_signature = None
        self._selected = None
        self._preview_token += 1
        self.summary_label.configure(text="")
        for child in self.rows_frame.winfo_children():
            child.destroy()
        self._row_frames.clear()
        self._enabled_vars.clear()
        self.preview_label.configure(image=None, text="Select a cut below to see the join.")
        self.preview_caption.configure(text="")
        self.result_label.configure(text="")

    # ------------------------------------------------------------------
    # FIND DEAD AIR
    # ------------------------------------------------------------------
    def _read_settings(self) -> Optional[CutSettings]:
        """The fields as a CutSettings, clamped to their ranges (and the entries rewritten to show the clamped
        value). None, with a message, if a field isn't a number."""
        fields = (
            ("Cut gaps longer than", self.min_gap_var, EDIT_MIN_GAP_RANGE),
            ("Keep after each kill", self.keep_after_var, EDIT_KEEP_RANGE),
            ("Keep before the next kill", self.keep_before_var, EDIT_KEEP_RANGE),
            ("Look for a matching moment within", self.search_var, EDIT_SEARCH_RANGE),
        )
        values = []
        for label, var, (low, high) in fields:
            try:
                value = float(var.get().strip())
            except ValueError:
                value = math.nan
            if not math.isfinite(value):
                self._set_status(f"\"{label}\" needs a number of seconds.", self.colors["danger"], True)
                return None
            value = min(max(value, low), high)
            var.set(f"{value:g}")
            values.append(value)
        return CutSettings(
            min_gap_seconds=values[0], keep_after_seconds=values[1], keep_before_seconds=values[2],
            search_seconds=values[3], trim_start=self.trim_start_var.get(), trim_end=self.trim_end_var.get(),
        )

    def _on_find(self) -> None:
        app = self.app
        if self._finding or not app.session.is_loaded or not app.events or app.analysis_running:
            return
        settings = self._read_settings()
        if settings is None:
            return
        settings.store_in(app.config)
        try:
            save_config(app.config)
        except OSError:
            pass  # only a preference; it simply isn't remembered

        self._clear_plan()
        self._finding = True
        self._cancel.clear()
        self.find_btn.configure(state="disabled")
        self.cancel_btn.pack(side="left", padx=10)
        self.progress.pack(fill="x", padx=20, pady=(6, 0))
        self.progress.set(0)
        self._set_status("Looking for dead air...", self.colors["accent"], True)

        events = list(app.events)                         # copied here: the worker never sees a list the UI may edit
        metadata = app.metadata
        signature = self._signature()
        threading.Thread(
            target=self._find_worker, args=(events, app.video_path, metadata.fps, metadata.frame_count, settings, signature),
            daemon=True,
        ).start()

    def _find_worker(self, events, video_path, fps, frame_count, settings, signature) -> None:
        def progress(done: int, total: int, message: str) -> None:
            self.app.post_to_main(lambda: self._on_find_progress(done, total, message))

        try:
            plan = plan_cuts(events, video_path, fps, frame_count, settings, progress=progress, should_cancel=self._cancel.is_set)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user, never lost on the thread
            message = str(exc)    # (`exc` itself is unbound again once this block ends, before the UI callback runs)
            self.app.post_to_main(lambda: self._on_find_failed(message))
            return
        self.app.post_to_main(lambda: self._on_find_done(plan, signature))

    def _on_find_progress(self, done: int, total: int, message: str) -> None:
        if not self._finding:
            return
        self.progress.set(done / total if total else 0)
        self._set_status(message, self.colors["accent"], True)

    def _end_finding(self) -> None:
        self._finding = False
        self.cancel_btn.pack_forget()
        self.progress.pack_forget()

    def _on_find_failed(self, message: str) -> None:
        self._end_finding()
        self._set_status(f"Could not look for dead air: {message}", self.colors["danger"], True)
        self._refresh_state()

    def _on_find_done(self, plan: CutPlan, signature) -> None:
        self._end_finding()
        if plan.cancelled:
            self._set_status("Cancelled.", self.colors["text_secondary"], True)
            self._refresh_state()
            return
        self.plan, self._plan_signature = plan, signature
        if not plan.cuts:
            self._set_status(
                f"No dead air to cut: no gap between kills is longer than {plan.settings.min_gap_seconds:g} s.",
                self.colors["text_secondary"], True,
            )
        else:
            self._set_status(
                f"Finished -- {len(plan.cuts)} cut(s) found. Review them below, then create the edit.",
                self.colors["success"], True,
            )
        self._render_plan()
        self._refresh_state()

    # ------------------------------------------------------------------
    # The plan
    # ------------------------------------------------------------------
    def _render_plan(self) -> None:
        for child in self.rows_frame.winfo_children():
            child.destroy()
        self._row_frames.clear()
        self._enabled_vars.clear()
        plan = self.plan
        if plan is None or not plan.cuts:
            self.summary_label.configure(text="")
            return
        for cut in plan.cuts:
            self._build_row(cut)
        self._update_summary()
        first_gap = next((c for c in plan.cuts if c.kind == "gap"), plan.cuts[0])
        self._select(first_gap)

    def _build_row(self, cut: Cut) -> None:
        colors = self.colors
        row = ctk.CTkFrame(self.rows_frame, fg_color=colors["panel_alt"], corner_radius=8, border_width=2, border_color=colors["panel_alt"])
        row.pack(fill="x", pady=3)
        var = tk.BooleanVar(value=cut.enabled)
        self._enabled_vars[cut.number] = var
        ctk.CTkCheckBox(
            row, text="", variable=var, width=24, checkbox_width=20, checkbox_height=20,
            command=lambda c=cut, v=var: self._on_toggle(c, v),
        ).pack(side="left", padx=(12, 4), pady=10)
        text = ctk.CTkFrame(row, fg_color="transparent")
        text.pack(side="left", fill="x", expand=True, padx=(4, 12), pady=6)
        title = ctk.CTkLabel(
            text, text=f"Cut {cut.number} · {cut.title}", font=("Segoe UI", 13, "bold"),
            text_color=colors["text_primary"], anchor="w",
        )
        title.pack(fill="x")
        detail = ctk.CTkLabel(
            text,
            text=f"removes {clock(cut.removed_seconds)}  ({clock(cut.start_seconds)} → {clock(cut.end_seconds)})"
            f"   ·   {cut.seam_text}",
            font=("Segoe UI", 11), text_color=colors["text_secondary"], anchor="w",
        )
        detail.pack(fill="x")
        for widget in (row, text, title, detail):
            widget.bind("<Button-1>", lambda event, c=cut: self._select(c))
        self._row_frames[cut.number] = row

    def _on_toggle(self, cut: Cut, var: tk.BooleanVar) -> None:
        cut.enabled = bool(var.get())
        self._update_summary()
        self._refresh_state()

    def _update_summary(self) -> None:
        plan = self.plan
        if plan is None:
            return
        active = plan.active_cuts
        if not active:
            self.summary_label.configure(text="Every cut is switched off -- nothing would be removed.")
            return
        removed, original, new = plan.removed_seconds, plan.original_seconds, plan.new_seconds
        percent = round(100 * removed / original) if original else 0
        self.summary_label.configure(
            text=f"{len(active)} cut(s)  ·  removing {clock(removed)} of {clock(original)}  →  new length "
            f"{clock(new)}  ({percent}% shorter)"
        )

    # ------------------------------------------------------------------
    # Previewing a join
    # ------------------------------------------------------------------
    def _select(self, cut: Cut) -> None:
        self._stop_playback()
        self._selected = cut
        for number, frame in self._row_frames.items():
            frame.configure(border_color=self.colors["accent"] if number == cut.number else self.colors["panel_alt"])
        self.preview_caption.configure(text=f"Cut {cut.number}: {cut.title}")
        self.preview_label.configure(image=None, text="Loading...")
        self._preview_token += 1
        token = self._preview_token
        video_path, fps = self.plan.video_path, self.plan.fps
        before_frame = cut.removed_first - 1 if cut.removed_first > 0 else None
        after_frame = cut.removed_last + 1 if cut.removed_last + 1 < self.plan.frame_count else None
        threading.Thread(
            target=self._preview_worker, args=(token, video_path, before_frame, after_frame), daemon=True,
        ).start()
        self._refresh_state()

    def _preview_worker(self, token: int, video_path: str, before_frame, after_frame) -> None:
        before = extract_frame(video_path, before_frame) if before_frame is not None else None
        after = extract_frame(video_path, after_frame) if after_frame is not None else None
        self.app.post_to_main(lambda: self._show_still(token, before, after))

    def _show_still(self, token: int, before, after) -> None:
        if token != self._preview_token or self._selected is None:
            return
        tiles = []
        for frame in (before, after):
            if frame is None:
                tiles.append(np.zeros((STILL_HEIGHT, STILL_WIDTH, 3), np.uint8))
                continue
            scale = min(STILL_WIDTH / frame.shape[1], STILL_HEIGHT / frame.shape[0])
            small = cv2.resize(frame, (int(frame.shape[1] * scale), int(frame.shape[0] * scale)), interpolation=cv2.INTER_AREA)
            tile = np.zeros((STILL_HEIGHT, STILL_WIDTH, 3), np.uint8)
            tile[:small.shape[0], :small.shape[1]] = small
            tiles.append(tile)
        divider = np.full((STILL_HEIGHT, 6, 3), (57, 92, 255), np.uint8)   # accent, BGR
        sheet = np.hstack([tiles[0], divider, tiles[1]])
        image = _to_image(sheet, STILL_WIDTH * 2 + 6, STILL_HEIGHT)
        self.preview_label.configure(image=image, text="")
        self.preview_label.image = image
        cut = self._selected
        left = "last frame kept" if before is not None else "(start of the video)"
        right = "first frame after the cut" if after is not None else "(end of the video)"
        self.preview_caption.configure(text=f"Cut {cut.number}: {cut.title}   —   {left}   |   {right}")

    def _on_play(self) -> None:
        cut = self._selected
        if cut is None or cut.kind != "gap" or self.plan is None:
            return
        self._stop_playback()
        self.play_btn.configure(state="disabled")
        self.preview_label.configure(image=None, text="Loading the join...")
        token = self._preview_token
        video_path, fps = self.plan.video_path, self.plan.fps
        first, second = cut.removed_first - 1, cut.removed_last + 1
        threading.Thread(target=self._play_worker, args=(token, video_path, first, second, fps), daemon=True).start()

    def _play_worker(self, token, video_path, last_kept, first_kept, fps) -> None:
        frames, split = read_seam_frames(video_path, last_kept, first_kept, fps)
        self.app.post_to_main(lambda: self._start_playback(token, frames, split))

    def _start_playback(self, token: int, frames: list, split: int) -> None:
        if token != self._preview_token or self._selected is None:
            return
        if len(frames) < 2:
            self.preview_label.configure(image=None, text="Could not read the footage around this cut.")
            self._refresh_state()
            return
        self._play_frames, self._play_split, self._play_position = frames, split, 0
        self._play_next()

    def _play_next(self) -> None:
        self._play_job = None
        if self._play_position >= len(self._play_frames):
            self.preview_caption.configure(text=f"Cut {self._selected.number}: {self._selected.title}")
            self._show_still_again()
            return
        frame = self._play_frames[self._play_position]
        image = _to_image(frame, STILL_WIDTH * 2 + 6, STILL_HEIGHT)
        self.preview_label.configure(image=image, text="")
        self.preview_label.image = image
        before = self._play_position < self._play_split
        self.preview_caption.configure(text="BEFORE THE CUT" if before else "AFTER THE CUT — the join just happened")
        self._play_position += 1
        self._play_job = self.after(PLAY_FRAME_MS, self._play_next)

    def _show_still_again(self) -> None:
        if self._selected is not None and self.plan is not None:
            self._select(self._selected)

    def _stop_playback(self) -> None:
        if self._play_job is not None:
            try:
                self.after_cancel(self._play_job)
            except tk.TclError:
                pass
            self._play_job = None
        self._play_frames = []

    def shutdown(self) -> None:
        """Called by MainWindow.shutdown(): stop the playback timer and any running search."""
        self._cancel.set()
        self._stop_playback()

    # ------------------------------------------------------------------
    # Creating the edit
    # ------------------------------------------------------------------
    def _on_create(self) -> None:
        if self._creating or not self._plan_is_current():
            return
        segments = self.plan.keep_segments()
        if not segments:
            return
        self._creating = True
        self.create_btn.configure(state="disabled")
        self.result_label.configure(text="Creating the cut timeline in DaVinci Resolve...", text_color=self.colors["accent"])
        stem = os.path.splitext(os.path.basename(self.plan.video_path))[0]
        threading.Thread(
            target=self._create_worker, args=(self.plan.video_path, segments, f"BF5 cut - {stem}"), daemon=True,
        ).start()

    def _create_worker(self, video_path: str, segments: List[tuple], name: str) -> None:
        try:
            resolve = get_resolve()
            project = get_current_project(resolve)
            timeline = get_current_timeline(project)
            result = create_cut_timeline(project, timeline, video_path, segments, name)
            self.app.post_to_main(lambda: self._on_create_done(result, None))
        except (ResolveConnectionError, ResolveCutError) as exc:
            message = str(exc)
            self.app.post_to_main(lambda: self._on_create_done(None, message))
        except Exception as exc:  # noqa: BLE001
            message = f"Unexpected error while talking to Resolve: {exc}"
            self.app.post_to_main(lambda: self._on_create_done(None, message))

    def _on_create_done(self, result, error: Optional[str]) -> None:
        self._creating = False
        colors = self.colors
        if error is not None:
            self.result_label.configure(text=f"Could not create the timeline: {error}", text_color=colors["danger"])
        elif result.verified:
            self.result_label.configure(
                text=f"✓ TIMELINE CREATED — \"{result.timeline_name}\": {result.placed_clips} clip(s), "
                f"{clock(result.placed_frames / self.plan.fps)} long. Resolve now has it open.",
                text_color=colors["success"],
            )
        elif result.verification_error is not None:
            self.result_label.configure(
                text=f"Timeline \"{result.timeline_name}\" was built, but it couldn't be checked "
                f"({result.verification_error}). Look at it in DaVinci Resolve.", text_color=colors["text_secondary"],
            )
        elif result.off_by_about_one_frame_per_clip:
            difference = result.frame_difference
            self.result_label.configure(
                text=f"✓ Timeline \"{result.timeline_name}\" was created with all {result.placed_clips} clip(s). Resolve placed it "
                f"{abs(difference)} frame(s) {'longer' if difference > 0 else 'shorter'} than planned in total "
                "(about one frame at each join) -- not noticeable in the edit.",
                text_color=colors["success"],
            )
        else:
            self.result_label.configure(
                text=f"Timeline \"{result.timeline_name}\" was built, but Resolve reports {result.placed_clips} clip(s) / "
                f"{result.placed_frames} frames where {result.expected_clips} / {result.expected_frames} were planned. "
                "Check the joins in Resolve.", text_color=colors["danger"],
            )
        self._refresh_state()

    def _on_save_list(self) -> None:
        if not self._plan_is_current():
            return
        try:
            output_dir = get_output_dir(self.plan.video_path)
            csv_path, json_path = write_cut_list(self.plan, output_dir)
        except OSError as exc:
            self.result_label.configure(text=f"Could not save the cut list: {exc}", text_color=self.colors["danger"])
            return
        self.result_label.configure(
            text=f"Saved {os.path.basename(csv_path)} and {os.path.basename(json_path)} in {output_dir}",
            text_color=self.colors["success"],
        )
