"""
ui/pages/edit_page.py
------------------------
EDIT tab: cut the dead air out of a recording.

Between two bookmarked kills there is often a long stretch where nothing happens. This page finds every
gap longer than a threshold, removes all of it except a little footage after the first kill and before the
next one, and chooses the cut points so the camera is doing the same thing on both sides of the join
(turning left stays turning left -- see video/seam_finder.py). Nothing is changed in place: the result is
a NEW timeline in DaVinci Resolve built from the footage that stays, and/or a cut list file.

CUT THE SCENE is the second way to find the cuts, the player's own: leave after the reload on the next good spin, come
back 10 to 15 seconds before the next kill on the best spin. Both fill the same review list.

    FIND DEAD AIR  ->  review the cuts (switch any off, look at the join, play it)  ->  CREATE CUT TIMELINE

Every setting has its explanation written beside it (using the numbers as typed), and the review list has a row for
every two kills: how far apart they are and how much is cut off between them, or why nothing is.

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
from data.config import EDIT_KEEP_RANGE, EDIT_MIN_GAP_RANGE, save_config
from data.export import get_output_dir, output_dir_path
from ui.help_mark import EyeMark
from resolve.resolve_controller import (
    ResolveConnectionError, ResolveCutError, ResolveRenderError, create_cut_timeline, find_timeline_by_name,
    get_current_project, get_resolve, render_timeline_to_file,
)
from video.dead_air import (
    MIN_REMOVED_SECONDS, Cut, CutPlan, CutSettings, plan_cuts, read_seam_frames, write_cut_list,
)
from video.video_probe import extract_frame

MODE_LABELS = {"cut_only": "ONLY CUT", "delete": "CUT AND DELETE"}
EXPLAIN_MODE = (
    "ONLY CUT: Resolve gets your whole recording split at every cut (like Ctrl+B), quiet pieces coloured orange, and "
    "you delete them (right-click > Ripple Delete closes the gap).\nCUT AND DELETE: the quiet pieces are left out for you."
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
                self, text="DELETE DEAD AIR", font=("Segoe UI", 22, "bold"), text_color=colors["text_primary"]
            ).pack(anchor="w", padx=28, pady=(24, 0))
        devtools.page_label(self, self.app, colors, "EDIT")
        ctk.CTkLabel(
            self, text="Cuts the dead air between your kills and joins the footage in the middle of a turn.",
            text_color=colors["text_secondary"],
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

    def _setting(self, explain) -> ctk.CTkFrame:
        """The next line of the settings table: returns the cell for its control (left). What `explain()` says is
        written beside it on the right, always on show."""
        line = len(self.explanations)
        cell = ctk.CTkFrame(self.settings_table, fg_color="transparent")
        cell.grid(row=line, column=0, sticky="w", pady=6)
        words = ctk.CTkLabel(
            self.settings_table, text="", font=("Segoe UI", 12), text_color=self.colors["text_secondary"],
            justify="left", anchor="w", wraplength=380,
        )
        words.grid(row=line, column=1, sticky="ew", padx=(18, 0), pady=6)
        self.explanations.append((words, explain))
        self._control_cells.append(cell)
        return cell

    def _number_row(self, label: str, unit: str, ref_id: str, explain, initial: float) -> tk.StringVar:
        cell = self._setting(explain)
        ctk.CTkLabel(cell, text=label, width=240, anchor="w", text_color=self.colors["text_primary"]).pack(side="left")
        var = tk.StringVar(value=f"{initial:g}")
        entry = ctk.CTkEntry(cell, textvariable=var, width=70, justify="center")
        entry.pack(side="left")
        ctk.CTkLabel(cell, text=unit, text_color=self.colors["text_secondary"]).pack(side="left", padx=(8, 0))
        var.trace_add("write", lambda *_: self._refresh_explanations())
        devtools.field_label(cell, self.app, self.colors, ref_id, lambda: var.get(), anchor=entry, side="inside")
        return var

    def _check_row(self, label: str, initial: bool, explain):
        cell = self._setting(explain)
        var = tk.BooleanVar(value=initial)
        box = ctk.CTkCheckBox(cell, text=label, variable=var, text_color=self.colors["text_primary"])
        box.pack(side="left")
        var.trace_add("write", lambda *_: self._refresh_explanations())
        return var, box, cell

    def _refresh_explanations(self) -> None:
        if not self._explanations_ready:
            return                                         # still building: not every number exists yet
        for words, explain in self.explanations:
            words.configure(text=explain())

    def _fit_explanations(self, _event=None) -> None:
        """Wraps the explanations to the room left beside the controls, so a narrow window never cuts them off."""
        controls = max((cell.winfo_reqwidth() for cell in self._control_cells), default=0)
        room = self.settings_table.winfo_width() - controls
        if room <= 1:
            return
        wrap = max(180, int(room / ctk.ScalingTracker.get_widget_scaling(self)) - 30)
        if abs(wrap - self._wrap) < 8:
            return
        self._wrap = wrap
        for words, _explain in self.explanations:
            words.configure(wraplength=wrap)

    # ---- what each setting does, in very simple words, using the numbers as typed ----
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
        text = (f"Kills {gap:g} seconds apart or closer stay together: nothing is cut between them. "
                f"Only kills further apart than that get a cut.")
        if after is not None and before is not None and after + before + MIN_REMOVED_SECONDS > gap:
            text += (f" You also keep {after:g} s after a kill and {before:g} s before the next, so there is only something "
                     f"to cut from about {after + before + MIN_REMOVED_SECONDS:.0f} seconds apart.")
        return text

    def _explain_keep_after(self) -> str:
        value = self._typed(self.keep_after_var)
        if value is None:
            return "Type a number of seconds."
        return (f"At least {value:g} seconds after a kill always stay. Then I look for a turn the same way on both sides "
                "and cut in the middle of it, so it looks like one turn.")

    def _explain_keep_before(self) -> str:
        value = self._typed(self.keep_before_var)
        if value is None:
            return "Type a number of seconds."
        return (f"The {value:g} seconds before the next kill stay, so you see it coming. If you are on a death or spawn "
                "screen then, the clip starts when you are back in.")

    def _explain_trim_start(self) -> str:
        before = self._typed(self.keep_before_var)
        if not self.trim_start_var.get():
            return "Off: everything before your first kill stays."
        kept = "the seconds you keep before a kill" if before is None else f"the last {before:g} seconds"
        return f"Cuts off the start of the recording, keeping {kept} before your first kill."

    def _explain_trim_end(self) -> str:
        after = self._typed(self.keep_after_var)
        if not self.trim_end_var.get():
            return "Off: everything after your last kill stays."
        kept = "the seconds you keep after a kill" if after is None else f"{after:g} seconds"
        return f"Cuts off the end of the recording, keeping {kept} after your last kill."

    def _explain_reload(self) -> str:
        if not self.after_reload_var.get():
            return "Off: a reload makes no difference to where the cut goes."
        return ("If you reload after a kill (seen from your ammo numbers), the cut waits until the reload is done, "
                "then looks for the turn.")

    # ---- CUT THE SCENE, said the way the player said it ----
    def _explain_spin(self) -> str:
        low, high = (self._typed(v) for v in (self.lead_min_var, self.lead_max_var))
        if low is None or high is None:
            return "Type a number of seconds."
        return ("1.  You get a kill.\n"
                "2.  I wait until you reload your gun.\n"
                "3.  On your next good spin, I cut.\n"
                "4.  The boring part is gone.\n"
                f"5.  I come back {low:g} seconds before your next kill. Still shooting then? I come back earlier, up to "
                f"{max(low, high):g} seconds before.\n"
                "6.  I join on your best spin, turning the same way.")

    def _more_about_spin(self) -> str:
        after, gap = self._typed(self.keep_after_var), self._typed(self.min_gap_var)
        wait = "" if after is None else f" (at least {after:g} s after the kill)"
        close = "" if gap is None else f"\n\nKills {gap:g} s apart or closer are never cut apart."
        return (f"No reload (you died, or did not need one)? I still cut{wait}.\n\n"
                "No spin the same way on both sides? I take the closest match, and the cut below says so. Watch that one.\n\n"
                "You were dead or spawning? I come back when you are playing again, even if that is later.\n\n"
                "Shooting means your own gun: your ammo number going down. I do not listen to the sound."
                f"{close}\n\n"
                "\"Keep before the next kill\" and the reload box above are for FIND DEAD AIR only.")

    def _build_spin_section(self, card) -> None:
        colors, config = self.colors, self.app.config
        ctk.CTkFrame(card, fg_color=colors["border"], height=1).pack(fill="x", padx=20, pady=(12, 10))
        heading = ctk.CTkLabel(
            card, text="OR CUT THE SCENE YOUR WAY", font=("Segoe UI", 14, "bold"), text_color=colors["text_primary"],
        )
        heading.pack(anchor="w", padx=20, pady=(0, 6))
        self.spin_table = ctk.CTkFrame(card, fg_color="transparent")
        self.spin_table.pack(fill="x", padx=20)
        self.spin_table.grid_columnconfigure(1, weight=1)
        left = self.spin_controls = ctk.CTkFrame(self.spin_table, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nw")
        right = ctk.CTkFrame(self.spin_table, fg_color="transparent")
        right.grid(row=0, column=1, sticky="new", padx=(18, 0))

        numbers = ctk.CTkFrame(left, fg_color="transparent")
        numbers.pack(anchor="w", pady=(0, 10))
        self.lead_min_var = tk.StringVar(value=f"{config.edit_lead_min_seconds:g}")
        self.lead_max_var = tk.StringVar(value=f"{config.edit_lead_max_seconds:g}")
        for words, var, ref_id in (
            ("Come back", self.lead_min_var, "EDIT_LEAD_MIN"), ("to", self.lead_max_var, "EDIT_LEAD_MAX"),
        ):
            ctk.CTkLabel(numbers, text=words, text_color=colors["text_primary"]).pack(side="left", padx=(0, 8))
            entry = ctk.CTkEntry(numbers, textvariable=var, width=52, justify="center")
            entry.pack(side="left", padx=(0, 8))
            devtools.field_label(
                numbers, self.app, colors, ref_id, lambda v=var: v.get(), anchor=entry, side="inside",
            )
        ctk.CTkLabel(numbers, text="s before the kill", text_color=colors["text_primary"]).pack(side="left")
        self.spin_btn = devtools.dev_button(
            left, self.app, colors, "CUT_THE_SCENE", "EDIT", "DEAD_AIR_SETTINGS",
            text="CUT THE SCENE", fg_color=colors["button"], hover_color=colors["button_hover"],
            font=("Segoe UI", 13, "bold"), height=34, corner_radius=8, command=lambda: self._on_find(spin=True),
            pack_opts={"anchor": "w"},
        )

        self.spin_words = ctk.CTkLabel(
            right, text="", font=("Segoe UI", 13), text_color=colors["text_primary"], justify="left", anchor="w",
            wraplength=380,
        )
        self.spin_words.pack(fill="x", anchor="w")
        more = ctk.CTkFrame(right, fg_color="transparent")
        more.pack(anchor="w", pady=(6, 0))
        self.spin_eye = EyeMark(more, colors, self._more_about_spin, right, wraplength=380)
        self.spin_eye.pack(side="left")
        ctk.CTkLabel(
            more, text="More information", font=("Segoe UI", 12), text_color=colors["text_secondary"],
        ).pack(side="left", padx=(8, 0))
        for var in (self.lead_min_var, self.lead_max_var, self.keep_after_var, self.min_gap_var):
            var.trace_add("write", lambda *_: self._refresh_spin_words())
        self._refresh_spin_words()
        self.spin_table.bind("<Configure>", self._fit_spin_words)

    def _refresh_spin_words(self) -> None:
        self.spin_words.configure(text=self._explain_spin())
        self.spin_eye.refresh_text()

    def _fit_spin_words(self, _event=None) -> None:
        room = self.spin_table.winfo_width() - self.spin_controls.winfo_reqwidth()
        if room <= 1:
            return
        wrap = max(180, int(room / ctk.ScalingTracker.get_widget_scaling(self)) - 30)
        if abs(wrap - int(self.spin_words.cget("wraplength"))) < 8:
            return
        self.spin_words.configure(wraplength=wrap)
        self.spin_eye.explanation.configure(wraplength=wrap)

    def _build_settings_card(self) -> None:
        colors, config = self.colors, self.app.config
        card = self._card("DEAD AIR", "DEAD_AIR_SETTINGS")
        self.explanations: list = []                 # (label beside a setting, the function that words it)
        self._control_cells: list = []
        self._explanations_ready = False
        self._wrap = 380
        self.settings_table = ctk.CTkFrame(card, fg_color="transparent")
        self.settings_table.pack(fill="x", padx=20)
        self.settings_table.grid_columnconfigure(1, weight=1)

        self.min_gap_var = self._number_row(
            "Cut when kills are further apart than", "seconds", "EDIT_MIN_GAP",
            self._explain_min_gap, config.edit_min_gap_seconds,
        )
        self.keep_after_var = self._number_row(
            "Keep after each kill", "seconds", "EDIT_KEEP_AFTER", self._explain_keep_after, config.edit_keep_after_seconds,
        )
        self.keep_before_var = self._number_row(
            "Keep before the next kill", "seconds", "EDIT_KEEP_BEFORE", self._explain_keep_before, config.edit_keep_before_seconds,
        )
        self.trim_start_var, _box, _cell = self._check_row(
            "Also trim before the first kill", config.edit_trim_start, self._explain_trim_start,
        )
        self.trim_end_var, _box, _cell = self._check_row(
            "Also trim after the last kill", config.edit_trim_end, self._explain_trim_end,
        )
        self.after_reload_var, reload_box, reload_cell = self._check_row(
            "Wait for my reload before cutting", config.edit_after_reload, self._explain_reload,
        )
        devtools.field_label(
            reload_cell, self.app, colors, "EDIT_AFTER_RELOAD", lambda: "on" if self.after_reload_var.get() else "off",
            anchor=reload_box, side="inside",
        )
        self._explanations_ready = True
        self._refresh_explanations()
        self.settings_table.bind("<Configure>", self._fit_explanations)

        buttons = ctk.CTkFrame(card, fg_color="transparent")
        buttons.pack(fill="x", padx=20, pady=(14, 4))
        self.find_btn = devtools.dev_button(
            buttons, self.app, colors, "FIND_DEAD_AIR", "EDIT", "DEAD_AIR_SETTINGS",
            text="FIND DEAD AIR", fg_color=colors["button"], hover_color=colors["button_hover"],
            font=("Segoe UI", 13, "bold"), height=34, corner_radius=8, command=self._on_find,
            pack_opts={"side": "left"},
        )
        self.cancel_btn = ctk.CTkButton(
            buttons, text="CANCEL", fg_color=colors["panel_alt"], hover_color=colors["danger"],
            text_color=colors["text_primary"], height=34, width=90, command=self._cancel.set,
        )
        status_box = ctk.CTkFrame(card, fg_color="transparent")
        status_box.pack(fill="x", padx=20)
        self.status_label = ctk.CTkLabel(
            status_box, text="", text_color=colors["text_secondary"], justify="left", anchor="w", wraplength=900,
        )
        self.status_label.pack(fill="x", pady=(2, 0))
        self.progress = ctk.CTkProgressBar(status_box, progress_color=colors["accent"])
        self.progress.set(0)
        self._build_spin_section(card)
        ctk.CTkFrame(card, fg_color="transparent", height=14).pack()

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
            text="ACCEPT THESE CUTS", fg_color=colors["button"], hover_color=colors["button_hover"],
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
        mode_row = ctk.CTkFrame(card, fg_color="transparent")
        mode_row.pack(fill="x", padx=20, pady=(0, 8))
        ctk.CTkLabel(mode_row, text="The quiet pieces", width=130, anchor="w", text_color=colors["text_primary"]).pack(side="left")
        self.mode_buttons = ctk.CTkSegmentedButton(
            mode_row, values=list(MODE_LABELS.values()), command=self._on_mode_changed, height=34, font=("Segoe UI", 12, "bold"),
            selected_color=colors["button_lit"], selected_hover_color=colors["button_hover"],
            unselected_color=colors["panel_alt"], unselected_hover_color=colors["border"], text_color=colors["text_primary"],
        )
        self.mode_buttons.pack(side="left")
        self.mode_buttons.set(MODE_LABELS[self.app.config.edit_mode])
        self.mode_explanation = ctk.CTkLabel(
            mode_row, text=EXPLAIN_MODE, font=("Segoe UI", 12), text_color=colors["text_secondary"],
            justify="left", anchor="w", wraplength=440,
        )
        self.mode_explanation.pack(side="left", fill="x", expand=True, padx=(18, 0))
        devtools.field_label(
            mode_row, self.app, colors, "EDIT_MODE", lambda: self.mode_buttons.get(), anchor=self.mode_buttons, side="inside",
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
            text="CREATE CUT TIMELINE IN RESOLVE", fg_color=colors["button"], hover_color=colors["button_hover"],
            font=("Segoe UI", 13, "bold"), height=34, corner_radius=8, command=self._on_create,
            pack_opts={"side": "left"},
        )
        self.render_btn = devtools.dev_button(
            buttons, self.app, colors, "RENDER_VIDEO_FILE", "EDIT", "CREATE_EDIT",
            text="RENDER VIDEO FILE", fg_color=colors["button"], hover_color=colors["button_hover"],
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
            "Your own timeline and recording are never changed: a new timeline is made. Unlocks once you accept the cuts "
            "above." + added if cut_only else
            "Your own timeline and recording are never changed: a new timeline is made, and RENDER VIDEO FILE can turn it "
            "into a video (MP4 / H.264 where Resolve offers it). Both unlock once you accept the cuts above." + added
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
        self.spin_btn.configure(state="normal" if can_find else "disabled")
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
            ("Cut when kills are further apart than", self.min_gap_var, EDIT_MIN_GAP_RANGE),
            ("Keep after each kill", self.keep_after_var, EDIT_KEEP_RANGE),
            ("Keep before the next kill", self.keep_before_var, EDIT_KEEP_RANGE),
            ("Come back ... before the kill (first number)", self.lead_min_var, EDIT_KEEP_RANGE),
            ("Come back ... before the kill (second number)", self.lead_max_var, EDIT_KEEP_RANGE),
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
        if values[4] < values[3]:                         # "15 to 10" means the same as "15 to 15"
            values[4] = values[3]
            self.lead_max_var.set(f"{values[4]:g}")
        return CutSettings(
            lead_min_seconds=values[3], lead_max_seconds=values[4],
            min_gap_seconds=values[0], keep_after_seconds=values[1], keep_before_seconds=values[2],
            search_seconds=self.app.config.edit_search_seconds,
            trim_start=self.trim_start_var.get(), trim_end=self.trim_end_var.get(),
            after_reload=self.after_reload_var.get(),
        )

    def _on_find(self, spin: bool = False) -> None:
        app = self.app
        if self._finding or not app.session.is_loaded or not app.events or app.analysis_running:
            return
        settings = self._read_settings()
        if settings is None:
            return
        settings.spin = spin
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
        self.progress.pack(fill="x", pady=(6, 0))
        self.progress.set(0)
        self.spin_btn.configure(state="disabled")
        self._set_status("Cutting the scene your way..." if spin else "Looking for dead air...", self.colors["accent"], True)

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
            reloads=sum(1 for c in plan.cuts if c.reload_seconds is not None), spin=plan.settings.spin,
            on_a_spin=sum(1 for c in plan.cuts if c.seam is not None and (c.seam.turn or c.seam.out_spin)),
        )
        if not plan.cuts:
            self._set_status(
                "No dead air to cut. The list below says why for each pair of kills.", self.colors["text_secondary"], True,
            )
        else:
            reloads = sum(1 for c in plan.cuts if c.reload_seconds is not None)
            seen = f" A reload was seen before {reloads} of them." if reloads else ""
            if plan.settings.spin:
                joins = [c for c in plan.cuts if c.kind == "gap"]
                spins = sum(1 for c in joins if c.seam is not None and (c.seam.turn or c.seam.out_spin))
                seen += f" {spins} of {len(joins)} join(s) leave on one of your spins." if joins else ""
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
        if plan is None:
            self.summary_label.configure(text="")
            return
        for kind, entry in plan.review_rows():
            if kind == "cut":
                self._build_row(entry)
            else:
                self._build_kept_row(entry)
        if not plan.cuts:
            self.summary_label.configure(text="")
            return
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
            text, text=f"Cut {cut.number}  ·  {cut.row_title}  ·  cut off {clock(cut.removed_seconds)}",
            font=("Segoe UI", 13, "bold"), text_color=colors["text_primary"], anchor="w",
        )
        title.pack(fill="x")
        reload = "" if cut.reload_seconds is None else f"   ·   reload seen at {clock(cut.reload_seconds)}"
        if cut.spin and cut.after_event is not None and cut.reload_seconds is None:
            reload = "   ·   no reload seen"
        coming_back = cut.lead_text or cut.death_text
        detail = ctk.CTkLabel(
            text, justify="left",
            text=f"from {clock(cut.start_seconds)} to {clock(cut.end_seconds)}"
            f"   ·   {cut.seam_text}{reload}"
            + (f"\n{coming_back}" if coming_back else ""),
            font=("Segoe UI", 11), text_color=colors["text_secondary"], anchor="w",
        )
        detail.pack(fill="x")
        for widget in (row, text, title, detail):
            widget.bind("<Button-1>", lambda event, c=cut: self._select(c))
        self._row_frames[cut.number] = row

    def _build_kept_row(self, pair) -> None:
        """Two kills with nothing cut between them: how far apart they are, and why."""
        ctk.CTkLabel(
            self.rows_frame,
            text=f"Kill #{pair.after_event} → kill #{pair.before_event}  ·  {pair.apart_seconds:.0f} s apart  ·  "
            f"nothing cut: {pair.reason}",
            font=("Segoe UI", 11), text_color=self.colors["text_secondary"], anchor="w", justify="left",
        ).pack(fill="x", padx=48, pady=1)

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
        way = "Your way  ·  " if plan.settings.spin else ""
        if self._cut_only():
            quiet = sum(1 for _a, _b, is_quiet in plan.split_segments() if is_quiet)
            self.summary_label.configure(
                text=f"{way}{len(active)} cut(s)  ·  {quiet} quiet piece(s) split off for you to delete ({clock(removed)})  ·  "
                f"delete them all and it is {clock(new)} long ({percent}% shorter)"
            )
            return
        self.summary_label.configure(
            text=f"{way}{len(active)} cut(s)  ·  removing {clock(removed)} of {clock(original)}  →  new length "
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
        if error is None:
            app_log.event(
                "edit.timeline", split=split, planned_pieces=result.expected_clips, placed_pieces=result.placed_clips,
                planned_frames=result.expected_frames, placed_frames=result.placed_frames,
            )
            if not (result.verified or result.off_by_about_one_frame_per_clip or result.verification_error):
                app_log.error(
                    f"EDIT: Resolve built {result.placed_clips} of {result.expected_clips} pieces "
                    f"({result.placed_frames} of {result.expected_frames} frames)"
                )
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
