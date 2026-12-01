"""
ui/bookmark_settings.py
-----------------------
BOOKMARK SETTINGS: everything that decides how the kills are found and where the bookmarks land, on the BOOKMARKING
page itself (these used to be on SETTINGS):

    bookmark time        how many seconds BEFORE the kill each bookmark is placed (2.5 s / 3.3 s quick picks)
    detection confidence how sure the app must be that something is a skull
    frame sampling       how many video frames it looks at
    multiple skulls      treat skulls that appear together as one kill
    marker name/colour   how the bookmark looks in DaVinci Resolve

Every setting has a "!" that opens a plain-words explanation underneath it. Changes apply at once and are saved a
moment later, exactly as they were on SETTINGS (the debounced save lives on the SETTINGS page and is reused).
"""

from __future__ import annotations

import math
import tkinter as tk
from typing import Optional

import customtkinter as ctk

import core.calibration_store as calibration_store
import ui.devtools as devtools
import ui.dialogs as dialogs
from core import app_log
from data.config import MARKER_COLORS, MARKER_NAME_MAX_LENGTH
from ui.help_mark import HelpMark

QUICK_LEAD_INS = (("AT THE KILL", 0.0), ("2.5 s BEFORE", 2.5), ("3.3 s BEFORE", 3.3))
_SAVE_DELAY_MS = 500

HELP_LEAD_IN = (
    "Normally a bookmark lands at the moment the skull first appears. Type 2.5 and every bookmark lands 2.5 seconds "
    "earlier, so when you jump to it in DaVinci Resolve you see the build-up to the kill, not just the kill. "
    "0 puts it exactly on the kill. A minus number (for example -1) puts it after the kill instead."
)
HELP_CONFIDENCE = (
    "How sure the app must be that something on screen is a skull. Higher means fewer wrong bookmarks, but a "
    "blurry or half-hidden skull can be missed. Lower catches more skulls, but it may bookmark things that are "
    "not kills. If you are not sure, leave it where it is."
)
HELP_SAMPLING = (
    "How many frames of the video the app looks at. 'Every 1 frame' checks every single frame: the most careful, "
    "but the slowest. 'Every 10 frames' checks one in ten: much faster, and usually fine because a skull stays on "
    "screen for a moment."
)
HELP_MULTI = (
    "Turn this on when two skulls can show up together (a double kill): they are bookmarked as one kill with "
    "two skulls. Turn it off and only the clearest skull is kept."
)
HELP_MARKER_NAME = "The name written on every bookmark in DaVinci Resolve, for example 'Kill'. It is what you see when you hover over the flag."
HELP_MARKER_COLOUR = "The colour of the bookmark flag on your Resolve timeline, so the kills are easy to spot among your other markers."


def _format_seconds(value: float) -> str:
    return f"{value:g}"


class BookmarkSettingsPanel(ctk.CTkFrame):
    def __init__(self, parent, app, colors: dict):
        super().__init__(parent, fg_color=colors["panel"], corner_radius=10)
        self.app = app
        self.colors = colors
        self._syncing = False
        self._save_job = None
        self._save_failure_shown = False
        self.help_marks: list = []

        title_row = ctk.CTkFrame(self, fg_color="transparent", height=0)
        title_row.pack(fill="x", padx=18, pady=(14, 0))
        heading = ctk.CTkLabel(title_row, text="BOOKMARK SETTINGS", font=("Segoe UI", 13, "bold"), text_color=colors["text_primary"])
        heading.pack(side="left")
        devtools.section_label(title_row, app, colors, "BOOKMARK_SETTINGS", "BOOKMARKING", anchor=heading)
        ctk.CTkLabel(
            self, text="How the kills are found and where the bookmarks go. Click the ! beside a setting for a plain explanation.",
            font=("Segoe UI", 11), text_color=colors["text_secondary"], wraplength=700, justify="left",
        ).pack(anchor="w", padx=18, pady=(2, 6))

        self._build_lead_in()
        self._build_confidence()
        self._build_sampling()
        self._build_multi()
        self._build_marker()
        ctk.CTkFrame(self, fg_color="transparent", height=8).pack()

    # ------------------------------------------------------------------
    # Small builders
    # ------------------------------------------------------------------
    def _holder(self) -> ctk.CTkFrame:
        holder = ctk.CTkFrame(self, fg_color="transparent", height=0)
        holder.pack(fill="x", padx=18, pady=(8, 0))
        return holder

    def _title_with_help(self, holder, text: str, help_text: str):
        row = ctk.CTkFrame(holder, fg_color="transparent", height=0)
        row.pack(fill="x")
        left = ctk.CTkFrame(row, fg_color="transparent", height=0)
        left.pack(side="left")
        ctk.CTkLabel(left, text=text, text_color=self.colors["text_primary"]).pack(side="left")
        mark = HelpMark(left, self.colors, help_text, holder)
        mark.pack(side="left", padx=(8, 0))
        self.help_marks.append(mark)
        return row, mark

    def _schedule_config_save(self) -> None:
        settings = getattr(self.app, "pages", {}).get("SETTINGS")
        if settings is not None:
            settings.schedule_save()

    # ------------------------------------------------------------------
    # Bookmark time
    # ------------------------------------------------------------------
    def _build_lead_in(self) -> None:
        colors = self.colors
        holder = self._holder()
        row, _ = self._title_with_help(holder, "Place each bookmark", HELP_LEAD_IN)
        self.lead_in_var = tk.StringVar(value=_format_seconds(self._lead_in_from_session()))
        self.lead_in_entry = ctk.CTkEntry(row, textvariable=self.lead_in_var, width=70, justify="center")
        self.lead_in_entry.pack(side="left", padx=(12, 0))
        self._entry_border_default = self.lead_in_entry.cget("border_color")
        ctk.CTkLabel(row, text="seconds before the kill", text_color=colors["text_primary"]).pack(side="left", padx=(8, 0))
        devtools.field_label(
            row, self.app, colors, "BOOKMARK_LEAD_IN", lambda: self.lead_in_var.get(), anchor=self.lead_in_entry, side="inside",
        )
        quick = ctk.CTkFrame(holder, fg_color="transparent", height=0)
        quick.pack(fill="x", pady=(8, 0))
        self.quick_buttons = {}
        for text, seconds in QUICK_LEAD_INS:
            identifier = "LEAD_IN_" + text.replace(" ", "_").replace(".", "_")
            self.quick_buttons[seconds] = devtools.dev_button(
                quick, self.app, colors, identifier, "BOOKMARKING", "BOOKMARK_SETTINGS",
                text=text, width=118, height=30, fg_color=colors["panel_alt"], hover_color=colors["accent_dim"],
                text_color=colors["text_primary"], command=lambda s=seconds: self.set_lead_in(s),
                pack_opts={"side": "left", "padx": (0, 8)},
            )
        self.lead_in_status = ctk.CTkLabel(holder, text="", font=("Segoe UI", 11), text_color=colors["text_secondary"], anchor="w")
        self.lead_in_status.pack(fill="x", pady=(6, 0))
        self._show_lead_in_status()
        self.lead_in_var.trace_add("write", lambda *_: self._on_lead_in_typed())

    def _lead_in_from_session(self) -> float:
        value = -self.app.session.bookmark_adjustment_seconds       # stored signed: negative = earlier
        return 0.0 if value == 0 else value                          # never show "-0"

    def _parse_lead_in(self) -> Optional[float]:
        limit = calibration_store.MAX_BOOKMARK_ADJUSTMENT_SECONDS
        try:
            value = float(self.lead_in_var.get())
        except ValueError:
            return None
        return value if math.isfinite(value) and abs(value) <= limit else None

    def set_lead_in(self, seconds: float) -> None:
        self.lead_in_var.set(_format_seconds(seconds))

    def _on_lead_in_typed(self) -> None:
        if self._syncing:
            return
        value = self._parse_lead_in()
        if value is None:
            self.lead_in_entry.configure(border_color=self.colors["danger"])        # mid-typing or not a usable number:
            self._show_lead_in_status(invalid=True)                                  # keep the last good value in force
            return
        self.lead_in_entry.configure(border_color=self._entry_border_default)
        self.app.session.bookmark_adjustment_seconds = -value
        self._show_lead_in_status()
        self._refresh_send_note()
        self._schedule_calibration_save()

    def _show_lead_in_status(self, invalid: bool = False) -> None:
        if invalid:
            limit = calibration_store.MAX_BOOKMARK_ADJUSTMENT_SECONDS
            self.lead_in_status.configure(text=f"Type a number of seconds between -{limit:g} and {limit:g}, for example 2.5.", text_color=self.colors["danger"])
            return
        value = self._lead_in_from_session()
        if value == 0:
            text = "Bookmarks land exactly when the skull appears."
        elif value > 0:
            text = f"Bookmarks land {value:g} s before the skull appears, so you see how the kill built up."
        else:
            text = f"Bookmarks land {abs(value):g} s after the skull appears."
        self.lead_in_status.configure(text=text, text_color=self.colors["text_secondary"])

    def _refresh_send_note(self) -> None:
        resolve = getattr(self.app, "resolve_section", None)
        if resolve is not None and hasattr(resolve, "refresh"):
            resolve.refresh()

    def _schedule_calibration_save(self) -> None:
        if self._save_job is not None:
            self.after_cancel(self._save_job)
        self._save_job = self.after(_SAVE_DELAY_MS, self.flush_calibration_save)

    def flush_calibration_save(self) -> bool:
        """Writes the bookmark time into the saved calibration now (it is part of it, so the CALIBRATION page and the
        next launch agree). False -- after telling the user once -- if the file could not be written."""
        if self._save_job is not None:
            try:
                self.after_cancel(self._save_job)
            except tk.TclError:
                pass
            self._save_job = None
        try:
            calibration_store.save_region(self.app.session)
        except OSError as exc:
            if not self._save_failure_shown:
                self._save_failure_shown = True
                dialogs.show_error(
                    self.app.root, self.colors, "BOOKMARK TIME NOT SAVED",
                    "The bookmark time works for now, but it could not be written to disk.",
                    why=[str(exc), "The drive may be full or the folder may be read-only."],
                    what_to_do="Free some disk space, then change it again to retry.",
                )
            return False
        self._save_failure_shown = False
        app_log.event("setting.changed", key="bookmark_lead_in_seconds", value=self._lead_in_from_session())
        return True

    # ------------------------------------------------------------------
    # Detection
    # ------------------------------------------------------------------
    def _slider(self, holder, from_, to, steps, initial, command) -> ctk.CTkSlider:
        slider = ctk.CTkSlider(
            holder, from_=from_, to=to, number_of_steps=steps, progress_color=self.colors["accent"],
            button_color=self.colors["accent"], button_hover_color=self.colors["accent_hover"], command=command,
        )
        slider.set(initial)
        slider.pack(fill="x", pady=(4, 2))
        return slider

    def _build_confidence(self) -> None:
        holder = self._holder()
        row, _ = self._title_with_help(holder, "Detection confidence", HELP_CONFIDENCE)
        config = self.app.config
        self.confidence_value_label = ctk.CTkLabel(row, text=f"{round(config.confidence_threshold * 100)}%", text_color=self.colors["accent"], font=("Segoe UI", 13, "bold"))
        self.confidence_value_label.pack(side="right")
        devtools.field_label(
            row, self.app, self.colors, "CONFIDENCE_THRESHOLD", lambda: self.confidence_value_label.cget("text"),
            anchor=self.confidence_value_label, side="left",
        )
        self.confidence_slider = self._slider(holder, 0.50, 0.99, 49, config.confidence_threshold, self._on_confidence_changed)

    def _on_confidence_changed(self, value: float) -> None:
        self.app.config.confidence_threshold = round(value, 2)
        self.confidence_value_label.configure(text=f"{round(value * 100)}%")
        self._schedule_config_save()

    def _build_sampling(self) -> None:
        holder = self._holder()
        row, _ = self._title_with_help(holder, "Frame sampling", HELP_SAMPLING)
        config = self.app.config
        self.sampling_value_label = ctk.CTkLabel(row, text=f"Every {config.frame_sampling} frame(s)", text_color=self.colors["accent"], font=("Segoe UI", 13, "bold"))
        self.sampling_value_label.pack(side="right")
        devtools.field_label(
            row, self.app, self.colors, "FRAME_SAMPLING", lambda: self.sampling_value_label.cget("text"),
            anchor=self.sampling_value_label, side="left",
        )
        self.sampling_slider = self._slider(holder, 1, 10, 9, config.frame_sampling, self._on_sampling_changed)

    def _on_sampling_changed(self, value: float) -> None:
        n = max(1, int(round(value)))
        self.app.config.frame_sampling = n
        self.sampling_value_label.configure(text=f"Every {n} frame(s)")
        self._schedule_config_save()

    def _build_multi(self) -> None:
        holder = self._holder()
        row = ctk.CTkFrame(holder, fg_color="transparent", height=0)
        row.pack(fill="x")
        self.multi_skull_var = tk.BooleanVar(value=self.app.config.multiple_skull_detection)
        ctk.CTkCheckBox(
            row, text="Multiple skull detection", variable=self.multi_skull_var, text_color=self.colors["text_primary"],
            command=self._on_multi_changed,
        ).pack(side="left")
        mark = HelpMark(row, self.colors, HELP_MULTI, holder)
        mark.pack(side="left", padx=(8, 0))
        self.help_marks.append(mark)

    def _on_multi_changed(self) -> None:
        self.app.config.multiple_skull_detection = self.multi_skull_var.get()
        self._schedule_config_save()

    # ------------------------------------------------------------------
    # The bookmark in Resolve
    # ------------------------------------------------------------------
    def _build_marker(self) -> None:
        colors = self.colors
        config = self.app.config
        holder = self._holder()
        row, _ = self._title_with_help(holder, "Marker name", HELP_MARKER_NAME)
        self.marker_name_var = tk.StringVar(value=config.marker_name)
        entry = ctk.CTkEntry(row, textvariable=self.marker_name_var, width=160)
        entry.pack(side="right")
        devtools.field_label(row, self.app, colors, "MARKER_NAME", lambda: self.marker_name_var.get(), anchor=entry, side="left")

        holder2 = self._holder()
        row2, _ = self._title_with_help(holder2, "Marker colour", HELP_MARKER_COLOUR)
        self.marker_color_var = tk.StringVar(value=config.marker_color)
        ctk.CTkOptionMenu(row2, values=MARKER_COLORS, variable=self.marker_color_var, width=160).pack(side="right")
        self.marker_name_var.trace_add("write", lambda *_: self._on_marker_changed())
        self.marker_color_var.trace_add("write", lambda *_: self._on_marker_changed())

    def _on_marker_changed(self) -> None:
        self.app.config.marker_name = self.marker_name_var.get().strip()[:MARKER_NAME_MAX_LENGTH] or "Kill"
        self.app.config.marker_color = self.marker_color_var.get()
        self._schedule_config_save()

    # ------------------------------------------------------------------
    # Page hooks
    # ------------------------------------------------------------------
    def refresh(self) -> None:
        """Shows the current values again -- the CALIBRATION page changes the bookmark time too."""
        value = self._lead_in_from_session()
        self._syncing = True
        try:
            self.lead_in_var.set(_format_seconds(value))
        finally:
            self._syncing = False
        self.lead_in_entry.configure(border_color=self._entry_border_default)
        self._show_lead_in_status()

    def shutdown(self) -> None:
        """Window closing: write a bookmark time that is still waiting for its delayed save."""
        if self._save_job is not None:
            self.flush_calibration_save()
