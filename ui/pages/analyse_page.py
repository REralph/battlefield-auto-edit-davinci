"""
ui/pages/analyse_page.py
----------------------------
The top of the BOOKMARKING page: two one-row sections.

  1. START BOOKMARKING -- the button, and beside it whatever is going on: ready, the progress while it runs (a bar, the
     percentage, the frame it is on, CANCEL), the finished message, or exactly why it cannot start with the button that
     fixes it (GO TO UPLOAD, RELOAD VIDEO, OPEN SKULL SETUP).
  2. KILLS FOUND -- one big number (counting up while it runs) and REVIEW MARKERS, which opens the preview.

SEND TO RESOLVE is the third row (ui/pages/resolve_page.py). There is no live preview window and no strip of
reference numbers here any more.

Never silently shows "Analysing frame 0 / 0" -- MainWindow.check_analysis_readiness() is consulted before a scan is
allowed to start (and on every plain refresh), distinguishing VIDEO LOAD ERROR / VIDEO METADATA ERROR / CALIBRATION
ERROR / READY, so a real problem is reported explicitly with a recovery action instead of ever falling through to a
frozen, meaningless progress display.
"""

from __future__ import annotations

import os

import customtkinter as ctk

import ui.devtools as devtools
import ui.dialogs as dialogs

_ERROR_TITLES = {
    "VIDEO_LOAD_ERROR": "VIDEO LOAD ERROR",
    "VIDEO_METADATA_ERROR": "VIDEO METADATA ERROR",
    "CALIBRATION_ERROR": "CALIBRATION ERROR",
}


class AnalysePage(ctk.CTkFrame):
    def __init__(self, master, app, colors: dict, standalone: bool = True):
        super().__init__(master, fg_color=colors["bg"] if standalone else "transparent")
        self.app = app
        self.colors = colors
        self.standalone = standalone
        self._current_frame_index = 0
        self._current_timestamp_seconds = 0.0
        self._build()

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _build(self) -> None:
        colors = self.colors
        pad = 28 if self.standalone else 0
        if self.standalone:
            ctk.CTkLabel(
                self, text="ANALYSE", font=("Segoe UI", 22, "bold"), text_color=colors["text_primary"]
            ).pack(anchor="w", padx=pad, pady=(24, 4))
            devtools.page_label(self, self.app, colors, "ANALYSE")

        # Row 1: the start button and its status. (Named progress_panel because the rest of the app and the tests know it so.)
        self.progress_panel = ctk.CTkFrame(self, fg_color=colors["panel"], corner_radius=10)
        self.progress_panel.pack(fill="x", padx=pad, pady=(0, 8))
        devtools.section_label(
            self, self.app, colors, "ANALYSIS_STATUS", "ANALYSE", anchor=self.progress_panel, side="inside",
        )

        # Row 2: how many kills.
        self.kills_panel = ctk.CTkFrame(self, fg_color=colors["panel"], corner_radius=10)
        self.kills_panel.pack(fill="x", padx=pad, pady=(0, 8))
        devtools.section_label(
            self, self.app, colors, "KILLS_FOUND", "ANALYSE", anchor=self.kills_panel, side="inside",
        )
        inner = ctk.CTkFrame(self.kills_panel, fg_color="transparent", height=0)
        inner.pack(fill="x", padx=18, pady=12)
        ctk.CTkLabel(
            inner, text="KILLS FOUND", font=("Segoe UI", 13, "bold"), text_color=colors["text_secondary"]
        ).pack(side="left")
        self.markers_count_label = ctk.CTkLabel(
            inner, text="0", font=("Segoe UI", 30, "bold"), text_color=colors["text_primary"]
        )
        self.markers_count_label.pack(side="left", padx=(16, 0))
        devtools.field_label(
            inner, self.app, colors, "DETECTION_COUNT", lambda: self.markers_count_label.cget("text"),
            anchor=self.markers_count_label,
        )
        self.review_btn = devtools.dev_button(
            inner, self.app, colors, "REVIEW_MARKERS", "ANALYSE", "ANALYSIS_CONTROLS",
            text="REVIEW MARKERS", fg_color=colors["button"], hover_color=colors["button_hover"],
            command=lambda: self.app.show_page("PREVIEW"), state="disabled", pack_opts={"side": "right"},
        )
        self._render_ready_idle()

    def _clear_row(self) -> ctk.CTkFrame:
        """Empties row 1 and returns the fresh frame its contents go in."""
        for child in self.progress_panel.winfo_children():
            child.destroy()
        row = ctk.CTkFrame(self.progress_panel, fg_color="transparent", height=0)
        row.pack(fill="x", padx=18, pady=14)
        return row

    def _set_count(self, count: int) -> None:
        self.markers_count_label.configure(text=str(count))
        self.review_btn.configure(state="normal" if count and not self.app.analysis_running else "disabled")

    # ------------------------------------------------------------------
    # Row 1 states: ready, cannot start (with a reason), running, finished
    # ------------------------------------------------------------------
    def _start_button(self, row, text: str = "START BOOKMARKING"):
        return devtools.dev_button(
            row, self.app, self.colors, "ANALYSE_VIDEO", "ANALYSE", "ANALYSIS_CONTROLS",
            text=text, fg_color=self.colors["button"], hover_color=self.colors["button_hover"],
            font=("Segoe UI", 14, "bold"), height=40, command=self._start_analysis, pack_opts={"side": "left"},
        )

    def _status_text(self, row, text: str, colour: str = None, bold: bool = False, wraplength: int = 560) -> ctk.CTkLabel:
        label = ctk.CTkLabel(
            row, text=text, text_color=colour or self.colors["text_secondary"], wraplength=wraplength, justify="left",
            font=("Segoe UI", 13, "bold") if bold else ("Segoe UI", 12), anchor="w",
        )
        label.pack(side="left", padx=(16, 0))
        return label

    def _video_name(self) -> str:
        return os.path.basename(self.app.video_path) if self.app.video_path else ""

    def _render_ready_idle(self) -> None:
        row = self._clear_row()
        self._start_button(row)
        self._status_text(row, f"✓ Ready -- {self._video_name()}" if self.app.video_path else "✓ Ready", self.colors["success"])

    def _render_cannot_start(self, readiness) -> None:
        row = self._clear_row()
        if readiness.state == "VIDEO_LOAD_ERROR" and not self.app.video_path:
            # Nothing uploaded yet: not an error, just the next step.
            devtools.dev_button(
                row, self.app, self.colors, "GO_TO_UPLOAD", "ANALYSE", "ANALYSIS_CONTROLS",
                text="GO TO UPLOAD", fg_color=self.colors["button"], hover_color=self.colors["button_hover"],
                font=("Segoe UI", 14, "bold"), height=40, command=lambda: self.app.show_page("UPLOAD"), pack_opts={"side": "left"},
            )
            self._status_text(row, "NO VIDEO YET -- drop a recording on the UPLOAD tab and it will open here.", self.colors["text_primary"])
            return

        title = _ERROR_TITLES.get(readiness.state, "ANALYSIS CANNOT START")
        if readiness.state in ("VIDEO_LOAD_ERROR", "VIDEO_METADATA_ERROR"):
            devtools.dev_button(
                row, self.app, self.colors, "RELOAD_VIDEO_ANALYSE", "ANALYSE", "ANALYSIS_CONTROLS",
                text="RELOAD VIDEO", fg_color=self.colors["button"], hover_color=self.colors["button_hover"],
                font=("Segoe UI", 14, "bold"), height=40, command=self._on_reload_video, pack_opts={"side": "left"},
            )
        elif readiness.state == "CALIBRATION_ERROR":
            devtools.dev_button(
                row, self.app, self.colors, "OPEN_SKULL_SETUP", "ANALYSE", "ANALYSIS_CONTROLS",
                text="OPEN SKULL SETUP", fg_color=self.colors["button"], hover_color=self.colors["button_hover"],
                font=("Segoe UI", 14, "bold"), height=40, command=self._on_open_skull_setup, pack_opts={"side": "left"},
            )
            devtools.dev_button(
                row, self.app, self.colors, "GO_TO_CALIBRATE", "ANALYSE", "ANALYSIS_CONTROLS",
                text="OPEN CALIBRATION", fg_color=self.colors["panel_alt"], hover_color=self.colors["border"],
                height=40, command=lambda: self.app.show_page("CALIBRATION"), pack_opts={"side": "left", "padx": (8, 0)},
            )
        frames = self.app.metadata.frame_count if self.app.metadata else 0
        video = self._video_name() or "(none selected)"
        text = f"{title}: {readiness.detail}   (Video: {video}, frames detected: {frames})"
        self._status_text(row, text, self.colors["danger"], wraplength=460)

    def _render_progress_running(self) -> None:
        row = self._clear_row()
        ctk.CTkLabel(
            row, text="BOOKMARKING...", font=("Segoe UI", 13, "bold"), text_color=self.colors["accent"]
        ).pack(side="left")
        self.progress_bar = ctk.CTkProgressBar(row, progress_color=self.colors["accent"])
        self.progress_bar.set(0)
        self.progress_bar.pack(side="left", fill="x", expand=True, padx=(16, 0))
        self.progress_percent_label = ctk.CTkLabel(row, text="--%", width=44, text_color=self.colors["text_secondary"])
        self.progress_percent_label.pack(side="left", padx=(8, 0))
        # Deliberately NOT "frame 0 / 0" -- that literal string is indistinguishable from the real failure state this
        # page exists to catch. A neutral "Starting..." holds the slot until the first genuine progress update.
        self.frame_count_label = ctk.CTkLabel(row, text="Starting...", text_color=self.colors["text_secondary"], width=200, anchor="w")
        self.frame_count_label.pack(side="left", padx=(8, 0))
        devtools.field_label(
            row, self.app, self.colors, "CURRENT_FRAME", lambda: self._current_frame_index, anchor=self.frame_count_label,
        )
        devtools.dev_button(
            row, self.app, self.colors, "CANCEL_ANALYSIS", "ANALYSE", "ANALYSIS_CONTROLS",
            text="CANCEL", fg_color=self.colors["panel_alt"], hover_color=self.colors["danger"],
            text_color=self.colors["text_primary"], command=self.app.cancel_analysis, pack_opts={"side": "left", "padx": (12, 0)},
        )

    def _render_progress_complete(self) -> None:
        count = len(self.app.events)
        row = self._clear_row()
        self._start_button(row, "BOOKMARK AGAIN")
        noun = "kill" if count == 1 else "kills"
        if self.app.loaded_bookmarks_from:
            text = f"✓ Loaded {count} saved {noun}"
        else:
            text = f"✓ Finished -- {count} {noun} found"
        self._status_text(row, text, self.colors["success"], bold=True)
        self._set_count(count)

    # ------------------------------------------------------------------
    # Recovery actions
    # ------------------------------------------------------------------
    def _on_open_skull_setup(self) -> None:
        """Opens the SKULL SETUP drop-down on this page, on whichever step is still missing."""
        from ui.skull_setup_panel import AREA_TAB, IMAGES_TAB
        session = self.app.session
        self.app.skull_setup.expand(IMAGES_TAB if not session.reference_images else AREA_TAB)

    def _on_reload_video(self) -> None:
        if self.app.video_session.reload():
            self._start_analysis()  # retry immediately now that the video is genuinely reloaded
        else:
            dialogs.show_error(
                self.app.root, self.colors, "RELOAD FAILED", "The video could not be reopened.",
                why=["The file may have been moved, renamed, or deleted.", "Another program may be locking it."],
                what_to_do="Drop the video on the UPLOAD tab again.",
            )
            self.refresh()

    # ------------------------------------------------------------------
    # Page hooks
    # ------------------------------------------------------------------
    def on_show(self) -> None:
        if self.app.pending_auto_analysis:
            self.app.pending_auto_analysis = False
            self._start_analysis()
        else:
            self.refresh()

    def _start_analysis(self) -> None:
        readiness = self.app.check_analysis_readiness()
        if not readiness.ready:
            self._render_cannot_start(readiness)
            return

        self._current_frame_index = 0
        self._current_timestamp_seconds = 0.0
        started = self.app.start_analysis()
        if started:
            self._render_progress_running()
            self._set_count(0)
        else:
            self.refresh()

    def refresh(self) -> None:
        if self.app.analysis_running:
            return                                  # the progress row is live: leave it alone
        if self.app.events:
            self._render_progress_complete()
        else:
            readiness = self.app.check_analysis_readiness()
            if readiness.ready:
                self._render_ready_idle()
            else:
                self._render_cannot_start(readiness)
            self._set_count(0)

    def update_progress(self, percent, frame_index: int, events_so_far: int, kills_so_far: int) -> None:
        if not hasattr(self, "progress_bar") or not self.progress_bar.winfo_exists():
            return
        del kills_so_far  # the big counter tracks kills (events), not raw skull count
        self._current_frame_index = frame_index
        fps = self.app.metadata.fps if self.app.metadata else 0.0
        self._current_timestamp_seconds = frame_index / fps if fps else 0.0

        total_frames = self.app.metadata.frame_count if self.app.metadata else 0
        if percent is not None and total_frames > 0:
            if self.progress_bar.cget("mode") != "determinate":
                self.progress_bar.configure(mode="determinate")
            self.progress_bar.set(percent / 100.0)
            self.progress_percent_label.configure(text=f"{percent:.0f}%")
            self.frame_count_label.configure(text=f"frame {frame_index:,} / {total_frames:,}")
        else:
            # Should be rare -- probe_video() falls back to counting frames manually rather than trusting a lying
            # container -- but never freeze on a stale "0/0" display: show real frame progress with an indeterminate bar.
            if self.progress_bar.cget("mode") != "indeterminate":
                self.progress_bar.configure(mode="indeterminate")
            self.progress_percent_label.configure(text="--%")
            self.frame_count_label.configure(text=f"frame {frame_index:,}")

        self.markers_count_label.configure(text=str(events_so_far))

    def on_analysis_complete(self) -> None:
        self._render_progress_complete()

    def on_analysis_failed(self) -> None:
        self.refresh()
