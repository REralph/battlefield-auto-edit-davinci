"""
ui/pages/settings_page.py
----------------------------
SETTINGS tab: only what is not about bookmarking -- Developer Mode (and Save Settings). Everything that
decides how kills are found and where the bookmarks go lives on the BOOKMARKING page: its settings
(ui/bookmark_settings.py) and the calibration (ui/manage_calibration_dialog.py). This page keeps the
debounced config save those settings share (schedule_save / flush_pending_save).
"""

from __future__ import annotations

import dataclasses
import tkinter as tk

import customtkinter as ctk

from core import app_log
import ui.devtools as devtools
import ui.dialogs as dialogs
from data.config import save_config
from ui.dialogs import InfoIcon

_SAVE_DELAY_MS = 400  # a slider drag fires many events; write the settings once it settles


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
