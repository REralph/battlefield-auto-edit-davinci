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
from tkinter import filedialog
from typing import List, Optional

import customtkinter as ctk
import cv2
import numpy as np
from PIL import Image

import ui.devtools as devtools
from core import app_log
from data.config import (
    EDIT_KEEP_RANGE, EDIT_MIN_GAP_RANGE, EDIT_SEARCH_RANGE, save_config,
)
from data.export import get_output_dir, output_dir_path
from resolve.resolve_controller import (
    ResolveConnectionError, ResolveCutError, ResolveRenderError, create_cut_timeline, find_timeline_by_name,
    get_current_project, get_resolve, render_timeline_to_file,
)
from ui.help_mark import EyeMark
from video.dead_air import (
    MIN_REMOVED_SECONDS, Cut, CutPlan, CutSettings, plan_cuts, read_seam_frames, write_cut_list,
)
from video.video_probe import extract_frame

MODE_LABELS = {"cut_only": "ONLY CUT", "delete": "CUT AND DELETE"}
EXPLAIN_MODE = (
    "ONLY CUT: DaVinci Resolve gets a copy of your recording split at every cut, like pressing Ctrl+B there, with the "
    "quiet pieces coloured orange. Nothing is taken out -- you delete the ones you want (right-click > Ripple Delete "
    "closes the gap). CUT AND DELETE: the quiet pieces are left out for you."
)
STILL_WIDTH = 320
STILL_HEIGHT = 180
PLAY_FRAME_MS = 33


def clock(seconds: float) -> str:
    """0:07, 12:05 or 1:02:09 -- whole seconds, no leading zero on the largest unit."""
    total = max(0, int(round(seconds)))
    hours, rest = divmod(total, 3600)
    minutes, secs = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{secs:02d}" if hours else f"{minutes}:{secs:02d}"


def file_size(num_bytes: int) -> str:
    size = float(num_bytes)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1024 or unit == "GB":
            return f"{int(size)} B" if unit == "B" else f"{size:.1f} {unit}"
        size /= 1024
    return f"{size:.1f} GB"


def _to_image(frame_bgr: np.ndarray, width: int, height: int) -> ctk.CTkImage:
    """A BGR frame, fitted inside width x height (aspect kept), as a CTkImage."""
    scale = min(width / frame_bgr.shape[1], height / frame_bgr.shape[0])
    size = (max(1, int(frame_bgr.shape[1] * scale)), max(1, int(frame_bgr.shape[0] * scale)))
    resized = cv2.resize(frame_bgr, size, interpolation=cv2.INTER_AREA)
    pil = Image.fromarray(cv2.cvtColor(resized, cv2.COLOR_BGR2RGB))
    return ctk.CTkImage(light_image=pil, dark_image=pil, size=pil.size)


class EditPage(ctk.CTkFrame):
    def __init__(self, master, app, colors: dict, standalone: bool = True):
        # Embedded (standalone=False) -> transparent, no page title, no scroll area of its own.
        super().__init__(master, fg_color=colors["bg"] if standalone else "transparent")
        self.app = app
        self.colors = colors
        self.standalone = standalone
        self._accepted = False            # the cuts must be accepted before the edit is built or rendered

        self.plan: Optional[CutPlan] = None
        self._plan_signature = None
        self._finding = False
        self._cancel = threading.Event()
        self._creating = False
        self._rendering = False
        self._render_cancel = threading.Event()
        self._built_segments = None       # the kept footage the last cut timeline was built from ...
        self._built_name = None           # ... and its name, so a render can reuse it while it is still right
        self._render_notes = ""           # what to add to the render's outcome about the timeline built for it
        self._last_default_dir = ""
        self._selected: Optional[Cut] = None
        self._preview_token = 0           # a newer selection makes an older, slower preview load stale
        self._play_job = None
        self._play_frames: list = []
        self._play_split = 0
        self._play_position = 0
        self._row_frames: dict = {}
        self._enabled_vars: dict = {}
        self._status_sticky = False       # a result/error message stays until the next search; hints never overwrite it
        self._threads: List[threading.Thread] = []   # workers still running; shutdown() waits briefly for them
        self._build()

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _build(self) -> None:
        colors = self.colors
        if self.standalone:
            ctk.CTkLabel(
                self, text="EDITING", font=("Segoe UI", 22, "bold"), text_color=colors["text_primary"]
            ).pack(anchor="w", padx=28, pady=(24, 0))
        devtools.page_label(self, self.app, colors, "EDIT")
        ctk.CTkLabel(
            self, text="Cut the dead air between your kills and join the footage where the camera is doing the "
            "same thing on both sides.", font=("Segoe UI", 12), text_color=colors["text_secondary"],
            wraplength=900, justify="left",
        ).pack(anchor="w", padx=28 if self.standalone else 0, pady=(0, 6))

        if self.standalone:
            self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
            self.scroll.pack(fill="both", expand=True, padx=20, pady=(0, 10))
        else:
            self.scroll = ctk.CTkFrame(self, fg_color="transparent")
            self.scroll.pack(fill="x")

        self._build_settings_card()
        self._build_plan_card()
        self._build_create_card()

    def _card(self, title: str, ref_id: str) -> ctk.CTkFrame:
        card = ctk.CTkFrame(self.scroll, fg_color=self.colors["panel"], corner_radius=10)
        card.pack(fill="x", padx=8 if self.standalone else 0, pady=(0, 12))
        heading = ctk.CTkLabel(
            card, text=title, font=("Segoe UI", 14, "bold"), text_color=self.colors["text_primary"]
        )
        heading.pack(anchor="w", padx=20, pady=(14, 8))
        devtools.section_label(card, self.app, self.colors, ref_id, "EDIT", anchor=heading)
        return card

    def _number_row(self, card, label: str, unit: str, ref_id: str, explain, initial: float) -> tk.StringVar:
        holder = ctk.CTkFrame(card, fg_color="transparent", height=0)      # the eye opens its words under the row
        holder.pack(fill="x", padx=20, pady=3)
        row = ctk.CTkFrame(holder, fg_color="transparent")
        row.pack(fill="x")
        ctk.CTkLabel(row, text=label, width=230, anchor="w", text_color=self.colors["text_primary"]).pack(side="left")
        var = tk.StringVar(value=f"{initial:g}")
        entry = ctk.CTkEntry(row, textvariable=var, width=80, justify="center")
        entry.pack(side="left")
        ctk.CTkLabel(row, text=unit, text_color=self.colors["text_secondary"]).pack(side="left", padx=(8, 0))
        eye = EyeMark(row, self.colors, explain, holder, wraplength=760)
        eye.pack(side="left", padx=(10, 0))
        self.eye_marks.append(eye)
        var.trace_add("write", lambda *_: self._refresh_eyes())
        devtools.field_label(row, self.app, self.colors, ref_id, lambda: var.get(), anchor=entry, side="inside")
        return var

    # ---- what each number does, in very simple words, using the numbers as typed ----
    def _refresh_eyes(self) -> None:
        for eye in self.eye_marks:
            if eye.is_open:
                eye.refresh_text()

    @staticmethod
    def _typed(var) -> Optional[float]:
        try:
            value = float(var.get().strip())
        except ValueError:
            return None
        return value if math.isfinite(value) and value >= 0 else None

    def _explain_min_gap(self) -> str:
        gap, after, before = (self._typed(v) for v in (self.min_gap_var, self.keep_after_var, self.keep_before_var))
        if gap is None:
            return "Type a number of seconds."
        text = (f"Two kills {gap:g} seconds apart or less: nothing is cut, you keep it all. "
                f"More than {gap:g} seconds apart: the quiet part in the middle gets cut.")
        if after is not None and before is not None and after + before + MIN_REMOVED_SECONDS > gap:
            text += (f" But you also keep {after:g} s after a kill and {before:g} s before the next one, so two kills really "
                     f"have to be more than about {after + before + MIN_REMOVED_SECONDS:.0f} seconds apart before anything is cut.")
        return text

    def _explain_keep_after(self) -> str:
        value = self._typed(self.keep_after_var)
        if value is None:
            return "Type a number of seconds."
        return f"After a kill, the next {value:g} seconds stay in. A cut can only start after that."

    def _explain_keep_before(self) -> str:
        value = self._typed(self.keep_before_var)
        if value is None:
            return "Type a number of seconds."
        return f"The {value:g} seconds before the next kill stay in, so you see it coming. A cut always ends before that."

    def _explain_search(self) -> str:
        value = self._typed(self.search_var)
        if value is None:
            return "Type a number of seconds."
        if value == 0:
            return "0: the cut is made exactly at the times above. It does not look for a turn."
        return (f"Each cut may move up to {value:g} seconds further into the quiet part, looking for a moment where you are "
                "turning the same way on both sides -- best in the middle of a turn. Delete the quiet piece and the two "
                "halves of the turn join up, so it looks like one movement. If nothing matches well, it looks a bit further.")

    def _explain_reload(self) -> str:
        after = self._typed(self.keep_after_var)
        kept = "your 'Keep after each kill' seconds" if after is None else f"{after:g} seconds after a kill"
        return ("The app watches your ammo numbers after each kill. When rounds leave the small number and appear in the big "
                "one, that is a reload: the cut waits until it is done, then looks for a turn. "
                f"It still keeps at least {kept}. No reload seen (or you are in a vehicle): it cuts as usual.")

    def _build_settings_card(self) -> None:
        colors, config = self.colors, self.app.config
        card = self._card("DEAD AIR", "DEAD_AIR_SETTINGS")
        self.eye_marks: List[EyeMark] = []
        self.min_gap_var = self._number_row(
            card, "Cut when kills are further apart than", "seconds", "EDIT_MIN_GAP",
            self._explain_min_gap, config.edit_min_gap_seconds,
        )
        self.keep_after_var = self._number_row(
            card, "Keep after each kill", "seconds", "EDIT_KEEP_AFTER", self._explain_keep_after, config.edit_keep_after_seconds,
        )
        self.keep_before_var = self._number_row(
            card, "Keep before the next kill", "seconds", "EDIT_KEEP_BEFORE", self._explain_keep_before, config.edit_keep_before_seconds,
        )
        self.search_var = self._number_row(
            card, "Look for a matching moment within", "seconds", "EDIT_SEARCH", self._explain_search, config.edit_search_seconds,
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

        reload_holder = ctk.CTkFrame(card, fg_color="transparent", height=0)
        reload_holder.pack(fill="x", padx=20, pady=(8, 0))
        reload_row = ctk.CTkFrame(reload_holder, fg_color="transparent")
        reload_row.pack(fill="x")
        self.after_reload_var = tk.BooleanVar(value=config.edit_after_reload)
        reload_box = ctk.CTkCheckBox(
            reload_row, text="Wait for my reload before cutting", variable=self.after_reload_var,
            text_color=colors["text_primary"],
        )
        reload_box.pack(side="left")
        self.reload_eye = EyeMark(reload_row, colors, self._explain_reload, reload_holder, wraplength=760)
        self.reload_eye.pack(side="left", padx=(10, 0))
        self.eye_marks.append(self.reload_eye)
        devtools.field_label(
            reload_row, self.app, colors, "EDIT_AFTER_RELOAD", lambda: "on" if self.after_reload_var.get() else "off",
            anchor=self.reload_eye, side="right",
        )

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

        self.rows_frame = ctk.CTkFrame(card, fg_color="transparent", height=0)   # empty until a plan exists
        self.rows_frame.pack(fill="x", padx=20, pady=(0, 8))

        accept_row = ctk.CTkFrame(card, fg_color="transparent")
        accept_row.pack(fill="x", padx=20, pady=(0, 14))
        self.accept_btn = devtools.dev_button(
            accept_row, self.app, colors, "ACCEPT_CUTS", "EDIT", "CUT_PLAN",
            text="ACCEPT THESE CUTS", fg_color=colors["accent"], hover_color=colors["accent_hover"],
            font=("Segoe UI", 13, "bold"), height=34, corner_radius=8, command=self._on_accept,
            pack_opts={"side": "left"},
        )
        self.accept_label = ctk.CTkLabel(
            accept_row, text="", text_color=colors["text_secondary"], anchor="w", justify="left", wraplength=640,
        )
        self.accept_label.pack(side="left", padx=(14, 0))

    def _build_create_card(self) -> None:
        colors = self.colors
        card = self._card("CREATE THE EDIT", "CREATE_EDIT")
        mode_holder = ctk.CTkFrame(card, fg_color="transparent", height=0)
        mode_holder.pack(fill="x", padx=20, pady=(0, 6))
        mode_row = ctk.CTkFrame(mode_holder, fg_color="transparent")
        mode_row.pack(fill="x")
        ctk.CTkLabel(mode_row, text="The quiet pieces", width=130, anchor="w", text_color=colors["text_primary"]).pack(side="left")
        self.mode_buttons = ctk.CTkSegmentedButton(
            mode_row, values=list(MODE_LABELS.values()), command=self._on_mode_changed, height=34, font=("Segoe UI", 12, "bold"),
            selected_color=colors["accent"], selected_hover_color=colors["accent_hover"],
            unselected_color=colors["panel_alt"], unselected_hover_color=colors["border"], text_color=colors["text_primary"],
        )
        self.mode_buttons.pack(side="left")
        self.mode_buttons.set(MODE_LABELS[self.app.config.edit_mode])
        self.mode_eye = EyeMark(mode_row, colors, EXPLAIN_MODE, mode_holder, wraplength=760)
        self.mode_eye.pack(side="left", padx=(10, 0))
        devtools.field_label(
            mode_row, self.app, colors, "EDIT_MODE", lambda: self.mode_buttons.get(), anchor=self.mode_buttons, side="right",
        )
        self.create_note = ctk.CTkLabel(
            card, text="", text_color=colors["text_secondary"], font=("Segoe UI", 11), wraplength=900, justify="left", anchor="w",
        )
        self.create_note.pack(fill="x", padx=20)

        folder_row = ctk.CTkFrame(card, fg_color="transparent")
        folder_row.pack(fill="x", padx=20, pady=(10, 0))
        ctk.CTkLabel(
            folder_row, text="Save the video in", width=130, anchor="w", text_color=colors["text_primary"],
        ).pack(side="left")
        self.render_dir_var = tk.StringVar(value="")
        folder_entry = ctk.CTkEntry(folder_row, textvariable=self.render_dir_var, width=520)
        folder_entry.pack(side="left")
        devtools.field_label(
            folder_row, self.app, colors, "EDIT_RENDER_FOLDER", lambda: self.render_dir_var.get(),
            anchor=folder_entry, side="inside",
        )
        self.browse_btn = devtools.dev_button(
            folder_row, self.app, colors, "BROWSE_RENDER_FOLDER", "EDIT", "CREATE_EDIT",
            text="BROWSE", fg_color=colors["panel_alt"], hover_color=colors["accent_dim"],
            text_color=colors["text_primary"], height=30, width=90, command=self._on_browse,
            pack_opts={"side": "left", "padx": 10},
        )

        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=20, pady=(10, 4))
        self.create_btn = devtools.dev_button(
            buttons, self.app, colors, "CREATE_CUT_TIMELINE", "EDIT", "CREATE_EDIT",
            text="CREATE CUT TIMELINE IN RESOLVE", fg_color=colors["accent"], hover_color=colors["accent_hover"],
            font=("Segoe UI", 13, "bold"), height=34, corner_radius=8, command=self._on_create,
            pack_opts={"side": "left"},
        )
        self.render_btn = devtools.dev_button(
            buttons, self.app, colors, "RENDER_VIDEO_FILE", "EDIT", "CREATE_EDIT",
            text="RENDER VIDEO FILE", fg_color=colors["accent"], hover_color=colors["accent_hover"],
            font=("Segoe UI", 13, "bold"), height=34, corner_radius=8, command=self._on_render,
            pack_opts={"side": "left", "padx": 10},
        )
        self.save_list_btn = devtools.dev_button(
            buttons, self.app, colors, "SAVE_CUT_LIST", "EDIT", "CREATE_EDIT",
            text="SAVE CUT LIST", fg_color=colors["panel_alt"], hover_color=colors["accent_dim"],
            text_color=colors["text_primary"], height=34, command=self._on_save_list,
            pack_opts={"side": "left"},
        )
        self.cancel_render_btn = ctk.CTkButton(
            buttons, text="CANCEL RENDER", fg_color=colors["panel_alt"], hover_color=colors["danger"],
            text_color=colors["text_primary"], height=34, command=self._render_cancel.set,
        )
        self.render_progress = ctk.CTkProgressBar(card, progress_color=colors["accent"])
        self.render_progress.set(0)
        self.result_label = ctk.CTkLabel(
            card, text="", text_color=colors["text_secondary"], justify="left", anchor="w", wraplength=900,
        )
        self.result_label.pack(fill="x", padx=20, pady=(4, 14))
        self.show_folder_btn = ctk.CTkButton(
            card, text="SHOW IN FOLDER", fg_color=colors["panel_alt"], hover_color=colors["accent_dim"],
            text_color=colors["text_primary"], height=30, width=140, command=self._on_show_folder,
        )
        self._rendered_path = None
        self._apply_mode()

    # ------------------------------------------------------------------
    # ONLY CUT / CUT AND DELETE
    # ------------------------------------------------------------------
    def _cut_only(self) -> bool:
        return self.app.config.edit_mode == "cut_only"

    def _on_mode_changed(self, label: str) -> None:
        self.app.config.edit_mode = next(key for key, text in MODE_LABELS.items() if text == label)
        try:
            save_config(self.app.config)
        except OSError:
            pass                                       # only a preference; it simply isn't remembered
        self._apply_mode()
        self.result_label.configure(text="")
        self._update_summary()
        self._refresh_state()

    def _apply_mode(self) -> None:
        cut_only = self._cut_only()
        self.mode_buttons.set(MODE_LABELS[self.app.config.edit_mode])
        self.create_btn.configure(text="CREATE SPLIT TIMELINE IN RESOLVE" if cut_only else "CREATE CUT TIMELINE IN RESOLVE")
        added = " If the recording is not in Resolve's Media Pool yet, it is added for you."
        self.create_note.configure(text=(
            "Your timeline and your recording are never changed. A new timeline is made from your whole recording, split "
            "at every cut (like Ctrl+B) with the quiet pieces coloured orange, for you to delete. Unlocks once you accept "
            "the cuts above." + added if cut_only else
            "Your timeline and your recording are never changed. The cut is built as a separate, new timeline in DaVinci "
            "Resolve (picture and sound together) without the quiet pieces; RENDER VIDEO FILE then renders it to a video "
            "file through Resolve (MP4 / H.264 where Resolve offers it). Both unlock once you accept the cuts above." + added
        ))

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

    def _spawn(self, target, *args) -> None:
        """Runs `target(*args)` on a daemon worker thread, remembering it so shutdown() can wait for it."""
        self._threads = [t for t in self._threads if t.is_alive()]
        thread = threading.Thread(target=target, args=args, daemon=True)
        self._threads.append(thread)
        thread.start()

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
                self._set_status("Upload a video and bookmark its kills first -- the cuts are placed around your kills.", secondary)
            elif not app.events:
                self._set_status("No kills found in this video yet -- bookmark them on the BOOKMARKING tab first.", secondary)
            else:
                self._set_status(f"{len(app.events)} kill(s) ready. Press FIND DEAD AIR.", secondary)
        can_find = app.session.is_loaded and bool(app.events) and not self._finding and not app.analysis_running
        self.find_btn.configure(state="normal" if can_find else "disabled")
        self._sync_render_dir()
        ready = self._plan_is_current() and bool(self.plan.active_cuts) and not self._finding   # nothing to do without a cut
        idle = not self._creating and not self._rendering
        accepted = ready and self._accepted
        self.create_btn.configure(state="normal" if accepted and idle else "disabled")
        self.render_btn.configure(state="normal" if accepted and idle and not self._cut_only() else "disabled")
        self.accept_btn.configure(state="normal" if ready and not self._accepted and idle else "disabled")
        if not ready:
            self.accept_label.configure(text="")
        elif accepted:
            self.accept_label.configure(
                text="\u2713 Accepted. Change a cut or search again and you will be asked to accept again.",
                text_color=self.colors["success"],
            )
        else:
            self.accept_label.configure(
                text="Check the joins above, then accept the cuts. Nothing is built until you do.",
                text_color=self.colors["text_secondary"],
            )
        self.browse_btn.configure(state="normal" if not self._rendering else "disabled")
        self.save_list_btn.configure(state="normal" if ready else "disabled")
        playable = self._selected is not None and self._selected.kind == "gap" and self._selected.seam is not None
        self.play_btn.configure(state="normal" if playable and self._play_job is None else "disabled")

    def _clear_plan(self) -> None:
        self._stop_playback()
        self.plan = None
        self._plan_signature = None
        self._accepted = False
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
        self._built_segments = self._built_name = None
        self._hide_show_folder()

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
            after_reload=self.after_reload_var.get(),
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
        self._spawn(self._find_worker, events, app.video_path, metadata.fps, metadata.frame_count, settings, signature)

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
        app_log.error(f"EDIT: could not look for dead air: {message}")
        self._set_status(f"Could not look for dead air: {message}", self.colors["danger"], True)
        self._refresh_state()

    def _on_find_done(self, plan: CutPlan, signature) -> None:
        self._end_finding()
        if plan.cancelled:
            self._set_status("Cancelled.", self.colors["text_secondary"], True)
            self._refresh_state()
            return
        self.plan, self._plan_signature = plan, signature
        self._accepted = False
        app_log.event(
            "edit.plan", cuts=len(plan.cuts), gaps=sum(1 for c in plan.cuts if c.kind == "gap"),
            removed_seconds=round(plan.removed_seconds), original_seconds=round(plan.original_seconds),
            reloads=sum(1 for c in plan.cuts if c.reload_seconds is not None),
        )
        if not plan.cuts:
            self._set_status(
                f"No dead air to cut: no gap between kills is longer than {plan.settings.min_gap_seconds:g} s.",
                self.colors["text_secondary"], True,
            )
        else:
            reloads = sum(1 for c in plan.cuts if c.reload_seconds is not None)
            seen = f" A reload was seen before {reloads} of them." if reloads else ""
            self._set_status(
                f"Finished -- {len(plan.cuts)} cut(s) found.{seen} Review them below, then create the edit.",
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
            f"   ·   {cut.seam_text}"
            + ("" if cut.reload_seconds is None else f"   ·   reload seen at {clock(cut.reload_seconds)}"),
            font=("Segoe UI", 11), text_color=colors["text_secondary"], anchor="w",
        )
        detail.pack(fill="x")
        for widget in (row, text, title, detail):
            widget.bind("<Button-1>", lambda event, c=cut: self._select(c))
        self._row_frames[cut.number] = row

    def _on_accept(self) -> None:
        if self._creating or self._rendering or not self._plan_is_current() or not self.plan.active_cuts:
            return
        self._accepted = True
        app_log.event("edit.accept", cuts=len(self.plan.active_cuts))
        self._refresh_state()

    def _on_toggle(self, cut: Cut, var: tk.BooleanVar) -> None:
        cut.enabled = bool(var.get())
        self._accepted = False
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
        if self._cut_only():
            quiet = sum(1 for _a, _b, is_quiet in plan.split_segments() if is_quiet)
            self.summary_label.configure(
                text=f"{len(active)} cut(s)  ·  {quiet} quiet piece(s) split off for you to delete ({clock(removed)})  ·  "
                f"delete them all and it is {clock(new)} long ({percent}% shorter)"
            )
            return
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
        self._spawn(self._preview_worker, token, video_path, before_frame, after_frame)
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
        divider = np.full((STILL_HEIGHT, 6, 3), (165, 106, 31), np.uint8)   # accent #1F6AA5, BGR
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
        self._spawn(self._play_worker, token, video_path, first, second, fps)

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

    def shutdown(self, wait: float = 0.5) -> None:
        """Called by MainWindow.shutdown(): stop the playback timer and any running search, then give the worker
        threads up to `wait` seconds each to finish (so none is still holding window objects while the window is
        torn down). A render that is running is deliberately NOT cancelled: it belongs to Resolve, which carries on
        after this window closes -- its watching thread is only given the same short wait, then left to end with
        the program."""
        self._cancel.set()
        self._stop_playback()
        for thread in list(self._threads):
            if thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=wait)
        self._threads = [t for t in self._threads if t.is_alive()]

    # ------------------------------------------------------------------
    # Creating the edit
    # ------------------------------------------------------------------
    def _on_create(self) -> None:
        if self._creating or self._rendering or not self._plan_is_current() or not self._accepted:
            return
        stem = os.path.splitext(os.path.basename(self.plan.video_path))[0]
        if self._cut_only():
            pieces = self.plan.split_segments()
            segments, highlight = [(a, b) for a, b, _q in pieces], [quiet for _a, _b, quiet in pieces]
            name, working = f"BF5 split - {stem}", "Creating the split timeline in DaVinci Resolve..."
        else:
            segments, highlight = self.plan.keep_segments(), None
            name, working = f"BF5 cut - {stem}", "Creating the cut timeline in DaVinci Resolve..."
        if not segments:
            return
        self._creating = True
        self.create_btn.configure(state="disabled")
        self.result_label.configure(text=working, text_color=self.colors["accent"])
        self._spawn(self._create_worker, self.plan.video_path, segments, name, highlight)

    def _create_worker(self, video_path: str, segments: List[tuple], name: str, highlight=None) -> None:
        try:
            resolve = get_resolve()
            project = get_current_project(resolve)
            timeline = project.GetCurrentTimeline()      # may be None: a project with no timeline yet will do
            result = create_cut_timeline(project, timeline, video_path, segments, name, highlight=highlight)
            built = None if highlight is not None else segments       # a split timeline is not one to render
            self.app.post_to_main(lambda: self._on_create_done(result, None, built, split=highlight is not None))
        except (ResolveConnectionError, ResolveCutError) as exc:
            message = str(exc)
            self.app.post_to_main(lambda: self._on_create_done(None, message))
        except Exception as exc:  # noqa: BLE001
            message = f"Unexpected error while talking to Resolve: {exc}"
            self.app.post_to_main(lambda: self._on_create_done(None, message))

    def _on_create_done(self, result, error: Optional[str], segments=None, split: bool = False) -> None:
        self._creating = False
        colors = self.colors
        if error is None and segments:
            self._built_segments, self._built_name = tuple(tuple(s) for s in segments), result.timeline_name
        self._hide_show_folder()
        if error is not None:
            app_log.error(f"EDIT: could not create the timeline: {error}")
            self.result_label.configure(text=f"Could not create the timeline: {error}", text_color=colors["danger"])
        elif split and (result.verified or result.off_by_about_one_frame_per_clip):
            app_log.event("edit.split", pieces=result.placed_clips, quiet=result.quiet_pieces, coloured=result.coloured)
            text = (f"✓ SPLIT TIMELINE CREATED — \"{result.timeline_name}\": your whole recording in {result.placed_clips} pieces. "
                    f"The {result.quiet_pieces} quiet one(s) are coloured orange -- delete the ones you do not want "
                    "(right-click > Ripple Delete closes the gap).")
            if result.coloured < result.quiet_pieces:
                text += (f" Resolve would not colour {result.quiet_pieces - result.coloured} of them: SAVE CUT LIST gives their times.")
            self.result_label.configure(text=text, text_color=colors["success"])
        elif result.verified:
            app_log.event("edit.create", clips=result.placed_clips, ok=True)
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
        if error is None:
            self.result_label.configure(text=self.result_label.cget("text") + self._resolve_notes(result))
        self._refresh_state()

    @staticmethod
    def _resolve_notes(result) -> str:
        """Lines to put under the outcome about what else happened in Resolve (and into the log); "" if nothing."""
        notes = ""
        if result.added_to_media_pool:
            app_log.event("edit.import")
            notes += "\nThe recording was not in Resolve yet, so it was added to the Media Pool."
        if result.frame_rates:
            recording, built = result.frame_rates
            app_log.event("edit.frame_rate_differs", recording=round(recording, 3), timeline=round(built, 3))
            notes += (f"\nHeads up: the new timeline runs at {built:g} fps but your recording is {recording:g} fps. To match "
                      f"them, start a new Resolve project, set its timeline frame rate to {recording:g} and create it there.")
        return notes

    def _on_save_list(self) -> None:
        if not self._plan_is_current():
            return
        try:
            output_dir = get_output_dir(self.plan.video_path)
            csv_path, json_path = write_cut_list(self.plan, output_dir)
        except OSError as exc:
            app_log.error(f"EDIT: could not save the cut list: {exc}")
            self.result_label.configure(text=f"Could not save the cut list: {exc}", text_color=self.colors["danger"])
            return
        app_log.event("edit.save_list", cuts=len(self.plan.active_cuts))
        self.result_label.configure(
            text=f"Saved {os.path.basename(csv_path)} and {os.path.basename(json_path)} in {output_dir}",
            text_color=self.colors["success"],
        )

    # ------------------------------------------------------------------
    # Rendering the cut to a video file (through Resolve's render queue)
    # ------------------------------------------------------------------
    def _default_render_dir(self) -> str:
        return output_dir_path(self.app.video_path) if self.app.video_path else ""

    def _sync_render_dir(self) -> None:
        """Keeps the 'Save the video in' box on the current video's output folder -- unless it was edited."""
        default = self._default_render_dir()
        if self.render_dir_var.get() in ("", self._last_default_dir):
            self.render_dir_var.set(default)
        self._last_default_dir = default

    def _on_browse(self) -> None:
        start = self.render_dir_var.get().strip()
        chosen = filedialog.askdirectory(
            title="Where should the video be saved?", initialdir=start if os.path.isdir(start) else None,
        )
        if chosen:
            self.render_dir_var.set(os.path.normpath(chosen))

    def _on_render(self) -> None:
        if self._creating or self._rendering or not self._plan_is_current() or not self._accepted or self._cut_only():
            return
        segments = self.plan.keep_segments()
        if not segments or not self.plan.active_cuts:
            return
        target_dir = self.render_dir_var.get().strip() or self._default_render_dir()
        if not target_dir:
            return
        stem = os.path.splitext(os.path.basename(self.plan.video_path))[0]
        reuse = self._built_name if self._built_segments == tuple(tuple(s) for s in segments) else None
        self._rendering = True
        self._render_notes = ""
        self._render_cancel.clear()
        self._hide_show_folder()
        self.create_btn.configure(state="disabled")
        self.render_btn.configure(state="disabled")
        self.browse_btn.configure(state="disabled")
        self.cancel_render_btn.pack(side="left", padx=10)
        self.render_progress.set(0)
        self.render_progress.pack(fill="x", padx=20, pady=(6, 0), before=self.result_label)
        self.result_label.configure(
            text="Preparing the render in DaVinci Resolve..." if reuse else "Creating the cut timeline in DaVinci Resolve...",
            text_color=self.colors["accent"],
        )
        self._spawn(self._render_worker, self.plan.video_path, segments, reuse, f"BF5 cut - {stem}", target_dir, f"{stem} - cut")

    def _render_worker(self, video_path, segments, reuse_name, create_name, target_dir, base_name) -> None:
        def progress(percent: float, status: str) -> None:
            self.app.post_to_main(lambda: self._on_render_progress(percent, status))

        try:
            resolve = get_resolve()
            project = get_current_project(resolve)
            timeline = find_timeline_by_name(project, reuse_name) if reuse_name else None
            if timeline is None:
                built = create_cut_timeline(project, project.GetCurrentTimeline(), video_path, segments, create_name)
                if built.placed_clips is not None and built.placed_clips != built.expected_clips:
                    raise ResolveCutError(
                        f"Resolve built the timeline with {built.placed_clips} clip(s) where {built.expected_clips} were "
                        "planned, so it was not rendered. Check it in DaVinci Resolve."
                    )
                timeline = built.timeline
                self.app.post_to_main(lambda: self._note_built(built, segments))
            outcome = render_timeline_to_file(
                project, timeline, target_dir, base_name, on_progress=progress, should_cancel=self._render_cancel.is_set,
            )
            self.app.post_to_main(lambda: self._on_render_done(outcome, None))
        except (ResolveConnectionError, ResolveCutError, ResolveRenderError) as exc:
            message = str(exc)
            self.app.post_to_main(lambda: self._on_render_done(None, message))
        except OSError as exc:
            message = f"Could not use the folder \"{target_dir}\": {exc}"
            self.app.post_to_main(lambda: self._on_render_done(None, message))
        except Exception as exc:  # noqa: BLE001
            message = f"Unexpected error while talking to Resolve: {exc}"
            self.app.post_to_main(lambda: self._on_render_done(None, message))

    def _note_built(self, built, segments) -> None:
        self._built_segments, self._built_name = tuple(tuple(s) for s in segments), built.timeline_name
        self._render_notes = self._resolve_notes(built)

    def _on_render_progress(self, percent: float, status: str) -> None:
        if not self._rendering:
            return
        self.render_progress.set(percent / 100.0)
        label = "Rendering" if status in ("rendering", "starting", "ready", "") else status.capitalize()
        self.result_label.configure(text=f"{label}... {percent:.0f}%", text_color=self.colors["accent"])

    def _on_render_done(self, outcome, error: Optional[str]) -> None:
        self._rendering = False
        self.cancel_render_btn.pack_forget()
        self.render_progress.pack_forget()
        colors = self.colors
        if error is not None:
            cancelled = "cancelled" in error.lower()
            if cancelled:
                app_log.event("edit.render.cancel")
            else:
                app_log.error(f"EDIT: could not render the video: {error}")
            self.result_label.configure(
                text=(error if cancelled else f"Could not render the video: {error}") + self._render_notes,
                text_color=colors["text_secondary"] if cancelled else colors["danger"],
            )
        else:
            self._rendered_path = outcome.path
            app_log.event(
                "edit.render", seconds=round(outcome.seconds_taken), megabytes=round(outcome.size_bytes / 1_000_000),
                format=outcome.format_note,
            )
            self.result_label.configure(
                text=f"\u2713 VIDEO RENDERED \u2014 {os.path.basename(outcome.path)}  \u00b7  {file_size(outcome.size_bytes)}  "
                f"\u00b7  {clock(outcome.seconds_taken)} to render  \u00b7  {outcome.format_note}\n{outcome.path}"
                + self._render_notes,
                text_color=colors["success"],
            )
            self.show_folder_btn.pack(anchor="w", padx=20, pady=(0, 14))
        self._refresh_state()

    def _hide_show_folder(self) -> None:
        self._rendered_path = None
        self.show_folder_btn.pack_forget()

    def _on_show_folder(self) -> None:
        if self._rendered_path and os.path.exists(self._rendered_path):
            os.startfile(os.path.dirname(self._rendered_path))
