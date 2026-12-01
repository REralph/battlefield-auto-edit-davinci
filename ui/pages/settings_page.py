"""
ui/pages/settings_page.py
----------------------------
SETTINGS tab: calibration management and Developer Mode. The settings that
decide how kills are found and where the bookmarks go (detection confidence,
frame sampling, multiple skulls, marker name/colour, the bookmark time) moved to
the BOOKMARKING page (ui/bookmark_settings.py); this page keeps the debounced
config save they share (schedule_save / flush_pending_save).
"""

from __future__ import annotations

import dataclasses
import os
import tkinter as tk

import customtkinter as ctk

import core.calibration_store as calibration_store
from core import app_log
import ui.devtools as devtools
import ui.dialogs as dialogs
from data.config import save_config
from ui.dialogs import InfoIcon

_SAVE_DELAY_MS = 400  # a slider drag fires many events; write the settings once it settles


def _open_in_explorer(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    os.startfile(path)


class SettingsPage(ctk.CTkFrame):
    def __init__(self, master, app, colors: dict):
        super().__init__(master, fg_color=colors["bg"])
        self.app = app
        self.colors = colors
        self._save_job = None
        self._save_failure_shown = False
        self._logged_config = dataclasses.asdict(app.config)   # what the log already knows, to record only real changes
        self._build()

    def _section(self, text: str, ref_id: str = "", pady=(18, 6)) -> ctk.CTkLabel:
        """A section heading; `ref_id` also gives it a reference code, shown right after the heading."""
        heading = ctk.CTkLabel(
            self.scroll, text=text, font=("Segoe UI", 13, "bold"), text_color=self.colors["text_secondary"]
        )
        heading.pack(anchor="w", padx=8, pady=pady)
        if ref_id:
            devtools.section_label(self.scroll, self.app, self.colors, ref_id, "SETTINGS", anchor=heading)
        return heading

    def _build(self) -> None:
        colors = self.colors
        config = self.app.config

        ctk.CTkLabel(
            self, text="SETTINGS", font=("Segoe UI", 22, "bold"), text_color=colors["text_primary"]
        ).pack(anchor="w", padx=28, pady=(24, 4))
        devtools.page_label(self, self.app, colors, "SETTINGS")

        self.scroll = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.scroll.pack(fill="both", expand=True, padx=20, pady=(0, 10))

        moved = ctk.CTkFrame(self.scroll, fg_color=colors["panel"], corner_radius=10)
        moved.pack(fill="x", padx=8, pady=(8, 4))
        ctk.CTkLabel(
            moved, text="The bookmarking settings moved to the BOOKMARKING tab",
            font=("Segoe UI", 13, "bold"), text_color=colors["text_primary"],
        ).pack(anchor="w", padx=16, pady=(12, 2))
        ctk.CTkLabel(
            moved,
            text="Detection confidence, frame sampling, multiple skulls, the marker name and colour, and how many seconds "
            "before the kill each bookmark goes are now at the bottom of the BOOKMARKING page, next to the button that uses them.",
            text_color=colors["text_secondary"], font=("Segoe UI", 11), wraplength=560, justify="left",
        ).pack(anchor="w", padx=16, pady=(0, 6))
        devtools.dev_button(
            moved, self.app, colors, "GO_TO_BOOKMARK_SETTINGS", "SETTINGS", "MOVED_SETTINGS",
            text="OPEN BOOKMARKING", fg_color=colors["accent"], hover_color=colors["accent_hover"],
            command=lambda: self.app.show_page("BOOKMARKING"), pack_opts={"anchor": "w", "padx": 16, "pady": (0, 14)},
        )

        self._section("CALIBRATION", "CALIBRATION_MANAGEMENT")
        ctk.CTkLabel(
            self.scroll, text="Inspect the saved detection area and reference image, or reset the calibration entirely.",
            text_color=colors["text_secondary"], wraplength=460, justify="left",
        ).pack(anchor="w", padx=8)
        devtools.dev_button(
            self.scroll, self.app, colors, "MANAGE_CALIBRATION", "SETTINGS", "CALIBRATION_MANAGEMENT",
            text="MANAGE CALIBRATION", fg_color=colors["panel_alt"], hover_color=colors["accent_dim"],
            text_color=colors["text_primary"], command=self._open_manage_calibration, width=180,
            pack_opts={"padx": 8, "pady": (8, 4), "anchor": "w"},
        )

        self._section("DEVELOPER MODE", "DEVELOPER_MODE")
        dev_row = ctk.CTkFrame(self.scroll, fg_color="transparent")
        dev_row.pack(fill="x", padx=8, pady=(0, 4))
        ctk.CTkLabel(dev_row, text="Developer Mode", text_color=colors["text_primary"]).pack(side="left")
        InfoIcon(
            dev_row, colors, "Developer Mode",
            "Shows the extra diagnostic panels used for troubleshooting (RESOLVE diagnostics, "
            "the TEST GOLD breakdown). For the small numbered reference codes use the REF CODES switch "
            "at the top right of the window instead.",
        ).pack(side="left", padx=(4, 0))
        self.developer_mode_var = tk.BooleanVar(value=config.developer_mode)
        ctk.CTkSwitch(
            dev_row, text="", variable=self.developer_mode_var, progress_color=colors["accent"],
            command=self._on_developer_mode_changed,
        ).pack(side="right")
        ctk.CTkLabel(
            self.scroll,
            text="Extra diagnostic panels. (Reference codes: the REF CODES switch, top right.)",
            text_color=colors["text_secondary"], font=("Segoe UI", 11), wraplength=460, justify="left",
        ).pack(anchor="w", padx=8, pady=(0, 12))

        devtools.dev_button(
            self.scroll, self.app, colors, "SAVE_SETTINGS", "SETTINGS", "SETTINGS_ACTIONS",
            text="Save Settings", fg_color=colors["accent"], hover_color=colors["accent_hover"],
            command=self._save, width=180, height=36, pack_opts={"padx": 8, "pady": 24, "anchor": "w"},
        )

    # ------------------------------------------------------------------
    # Every control applies to app.config the moment it changes (so what you see is what the next
    # analysis/send uses, whether or not you press Save Settings) and is written to disk shortly
    # after the last change.
    # ------------------------------------------------------------------
    def _on_developer_mode_changed(self) -> None:
        self.app.config.developer_mode = self.developer_mode_var.get()
        self.flush_pending_save(force=True)
        self.app.refresh_developer_mode()

    def _save(self) -> None:
        if self.flush_pending_save(force=True):
            dialogs.show_info(self.app.root, self.colors, "Settings Saved", "Your settings have been saved.")

    # ------------------------------------------------------------------
    def schedule_save(self) -> None:
        """Writes the settings shortly after the last change (the BOOKMARKING page's settings use this too)."""
        self._schedule_save()

    def _schedule_save(self) -> None:
        if self._save_job is not None:
            self.after_cancel(self._save_job)
        self._save_job = self.after(_SAVE_DELAY_MS, self.flush_pending_save)

    def flush_pending_save(self, force: bool = False) -> bool:
        """Writes the settings now if a change is waiting for its delayed save (or `force`), and
        cancels that scheduled write. With nothing pending it does nothing, so closing the window
        never rewrites an unchanged file. Returns False -- after telling the user once -- if the
        file couldn't be written; the settings stay applied in memory."""
        if self._save_job is None and not force:
            return True
        if self._save_job is not None:
            self.after_cancel(self._save_job)
            self._save_job = None
        try:
            save_config(self.app.config)
        except OSError as exc:
            if not self._save_failure_shown:
                self._save_failure_shown = True
                dialogs.show_error(
                    self.app.root, self.colors, "SETTINGS COULD NOT BE SAVED",
                    "Your settings are active for this session, but they could not be written to disk.",
                    why=[str(exc), "The drive may be full or the folder may be read-only."],
                    what_to_do="Free some disk space, then change a setting again to retry.",
                )
            return False
        self._save_failure_shown = False
        self._log_changed_settings()
        return True

    def _log_changed_settings(self) -> None:
        current = dataclasses.asdict(self.app.config)
        for key, value in current.items():
            if self._logged_config.get(key) != value:
                app_log.event("setting.changed", key=key, value=value)
        self._logged_config = current

    def refresh(self) -> None:
        pass

    def _open_manage_calibration(self) -> None:
        ManageCalibrationDialog(self.app.root, self.app, self.colors)


class ManageCalibrationDialog(ctk.CTkToplevel):
    """MANAGE CALIBRATION: a separate, deliberately out-of-the-way screen for inspecting or
    resetting the permanent calibration -- an everyday recovery action, not part of the
    guided workflow. Operates directly on `app.session` (the one shared AppSession), so any
    change here is immediately visible on CALIBRATE too."""

    def __init__(self, master, app, colors: dict):
        super().__init__(master)
        self.colors = colors
        self.app = app
        self._reference_tk_image = None

        self._reset_armed = False
        self._reset_job = None
        self.title("Manage Calibration")
        self.configure(fg_color=colors["bg"])
        self.resizable(False, False)
        self.transient(master)
        self.grab_set()

        ctk.CTkLabel(
            self, text="CURRENT CALIBRATION", font=("Segoe UI", 15, "bold"), text_color=colors["text_primary"]
        ).pack(padx=24, pady=(20, 10), anchor="w")

        session = app.session
        region_ok = bool(session.detection_region)
        ctk.CTkLabel(
            self, text=f"{'✓' if region_ok else '✕'} Skull detection area"
            + (f"  (X={session.detection_region[0]}, Y={session.detection_region[1]}, "
               f"W={session.detection_region[2]}, H={session.detection_region[3]})" if region_ok else ""),
            text_color=colors["success"] if region_ok else colors["danger"], wraplength=420, justify="left",
        ).pack(padx=24, anchor="w")

        reference_count = len(session.reference_images)
        reference_ok = reference_count > 0
        labels = ", ".join(ref.label for ref in session.reference_images)
        ctk.CTkLabel(
            self, text=f"{'✓' if reference_ok else '✕'} Skull reference image(s)"
            + (f"  ({labels})" if reference_ok else ""),
            text_color=colors["success"] if reference_ok else colors["danger"], wraplength=420, justify="left",
        ).pack(padx=24, pady=(4, 10), anchor="w")
        ctk.CTkLabel(
            self, text="Manage reference images and test footage on the CALIBRATE page.",
            text_color=colors["text_secondary"], font=("Segoe UI", 11),
        ).pack(padx=24, pady=(0, 10), anchor="w")

        devtools.dev_button(
            self, app, colors, "OPEN_CALIBRATION_FOLDER", "SETTINGS", "MANAGE_CALIBRATION",
            text="OPEN CALIBRATION FOLDER", fg_color=colors["panel_alt"], hover_color=colors["accent_dim"],
            text_color=colors["text_primary"], command=lambda: _open_in_explorer(calibration_store.CALIBRATION_DIR),
            pack_opts={"padx": 24, "pady": 4, "fill": "x"}, button_pack_opts={"fill": "x"},
        )
        self.reset_btn = devtools.dev_button(
            self, app, colors, "RESET_CALIBRATION", "SETTINGS", "MANAGE_CALIBRATION",
            text="RESET CALIBRATION", fg_color=colors["panel_alt"], hover_color=colors["danger"],
            text_color=colors["text_primary"], command=self._reset,
            pack_opts={"padx": 24, "pady": (4, 20), "fill": "x"}, button_pack_opts={"fill": "x"},
        )

    def _reset(self) -> None:
        """First click turns the button into a confirmation (no pop-up); a second click within a few seconds
        does the reset, otherwise it quietly goes back."""
        if not self._reset_armed:
            self._reset_armed = True
            self.reset_btn.configure(
                text="CLICK AGAIN TO CONFIRM \u2014 clears the saved area, references and test footage",
                fg_color=self.colors["danger"],
            )
            self._reset_job = self.after(6000, self._disarm_reset)
            return
        self._disarm_reset()
        self._do_reset()

    def _disarm_reset(self) -> None:
        if self._reset_job is not None:
            try:
                self.after_cancel(self._reset_job)
            except tk.TclError:
                pass
            self._reset_job = None
        self._reset_armed = False
        try:
            self.reset_btn.configure(text="RESET CALIBRATION", fg_color=self.colors["panel_alt"])
        except tk.TclError:
            pass  # the window is closing

    def destroy(self) -> None:
        if self._reset_job is not None:
            try:
                self.after_cancel(self._reset_job)
            except tk.TclError:
                pass
            self._reset_job = None
        super().destroy()

    def _do_reset(self) -> None:
        app_log.event("calibration.reset")
        calibrate_page = self.app.pages.get("CALIBRATE")
        if calibrate_page is not None:
            calibrate_page.release_preview()  # Windows can't delete a clip this page still has open
        failure = None
        try:
            calibration_store.reset()
        except OSError as exc:
            failure = exc  # some files may be gone, some not: keep going so memory matches the disk
        session = self.app.session
        session.detection_region = None
        session.calibration_video_width = session.calibration_video_height = 0
        session.reference_images = []
        session.bookmark_adjustment_seconds = 0.0
        if calibrate_page is not None:
            calibrate_page.on_calibration_reset()
        self.destroy()
        if failure is not None:
            dialogs.show_error(
                self.app.root, self.colors, "RESET INCOMPLETE",
                "The calibration was cleared in the app, but some files could not be deleted.",
                why=[str(failure), "Another program may have one of them open."],
                what_to_do="Close anything using the calibration folder, then reset again (or delete the files by hand).",
            )
