"""
ui/manage_calibration_dialog.py
-------------------------------
CALIBRATION card (bottom of the BOOKMARKING page) and the MANAGE CALIBRATION window it opens -- they used to be on
SETTINGS, but the calibration is the skull images, the search box and the bookmark time: bookmarking things.

MANAGE CALIBRATION is a deliberately out-of-the-way screen for inspecting or resetting the permanent calibration --
an everyday recovery action, not part of the guided flow. It operates directly on `app.session` (the one shared
AppSession), so any change here is immediately visible on the CALIBRATION page and on this page too.
"""

from __future__ import annotations

import os
import tkinter as tk

import customtkinter as ctk

import core.calibration_store as calibration_store
import ui.devtools as devtools
import ui.dialogs as dialogs
from core import app_log


def _open_in_explorer(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    os.startfile(path)


class CalibrationCard(ctk.CTkFrame):
    """The CALIBRATION section of the BOOKMARKING page: what is saved, and the way into MANAGE CALIBRATION."""

    def __init__(self, parent, app, colors: dict):
        super().__init__(parent, fg_color=colors["panel"], corner_radius=10)
        self.app = app
        self.colors = colors
        heading = ctk.CTkLabel(self, text="CALIBRATION", font=("Segoe UI", 13, "bold"), text_color=colors["text_primary"])
        heading.pack(anchor="w", padx=18, pady=(14, 0))
        devtools.section_label(self, app, colors, "CALIBRATION_MANAGEMENT", "BOOKMARKING", anchor=heading)
        ctk.CTkLabel(
            self, text="Inspect the saved detection area and skull images, or reset the calibration entirely.",
            text_color=colors["text_secondary"], font=("Segoe UI", 11), wraplength=620, justify="left",
        ).pack(anchor="w", padx=18, pady=(2, 0))
        self.manage_btn = devtools.dev_button(
            self, app, colors, "MANAGE_CALIBRATION", "BOOKMARKING", "CALIBRATION_MANAGEMENT",
            text="MANAGE CALIBRATION", fg_color=colors["panel_alt"], hover_color=colors["accent_dim"],
            text_color=colors["text_primary"], command=self._open, width=180,
            pack_opts={"padx": 18, "pady": (8, 14), "anchor": "w"},
        )

    def _open(self) -> None:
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
            self, app, colors, "OPEN_CALIBRATION_FOLDER", "BOOKMARKING", "MANAGE_CALIBRATION",
            text="OPEN CALIBRATION FOLDER", fg_color=colors["panel_alt"], hover_color=colors["accent_dim"],
            text_color=colors["text_primary"], command=lambda: _open_in_explorer(calibration_store.CALIBRATION_DIR),
            pack_opts={"padx": 24, "pady": 4, "fill": "x"}, button_pack_opts={"fill": "x"},
        )
        self.reset_btn = devtools.dev_button(
            self, app, colors, "RESET_CALIBRATION", "BOOKMARKING", "MANAGE_CALIBRATION",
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
        bookmarking = self.app.pages.get("BOOKMARKING")
        if bookmarking is not None:
            bookmarking.on_calibration_reset()       # the skull images, search box and counts shown on this page
        self.destroy()
        if failure is not None:
            dialogs.show_error(
                self.app.root, self.colors, "RESET INCOMPLETE",
                "The calibration was cleared in the app, but some files could not be deleted.",
                why=[str(failure), "Another program may have one of them open."],
                what_to_do="Close anything using the calibration folder, then reset again (or delete the files by hand).",
            )
