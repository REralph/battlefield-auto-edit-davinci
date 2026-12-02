"""
ui/pages/bookmark_page.py
----------------------------
BOOKMARKING: the second tab, top to bottom:

  1. START BOOKMARKING   one row: the button and its progress / result
  2. KILLS FOUND         one row: the count, and REVIEW MARKERS
  3. SEND TO RESOLVE     one row: the button (shaded until there is something to send) and what it will do
  4. SKULL SETUP         a drop-down in two steps (add skull images; upload a screenshot and drag the search box)
  5. BOOKMARK SETTINGS   how the kills are found and where the bookmarks land, each with a "!" explanation
  6. CALIBRATION         what is saved (skull images, search box, bookmark time) and MANAGE CALIBRATION / reset

The top bar carries two small controls: a gear that opens the CALIBRATION page (what the skull looks like, where it
appears, when to place the bookmark) and a status button that shows whether Resolve is connected -- click it to
reconnect.
"""

from __future__ import annotations

import customtkinter as ctk

import ui.devtools as devtools
from ui.pages.analyse_page import AnalysePage
from ui.bookmark_settings import BookmarkSettingsPanel
from ui.manage_calibration_dialog import CalibrationCard
from ui.pages.resolve_page import ResolvePage
from ui.skull_setup_panel import SkullSetupPanel


class BookmarkPage(ctk.CTkFrame):
    def __init__(self, master, app, colors: dict):
        super().__init__(master, fg_color=colors["bg"])
        self.app = app
        self.colors = colors
        devtools.page_label(self, app, colors, "BOOKMARKING")

        top = ctk.CTkFrame(self, fg_color="transparent")
        top.pack(fill="x", padx=28, pady=(22, 6))
        ctk.CTkLabel(
            top, text="BOOKMARKING", font=("Segoe UI", 22, "bold"), text_color=colors["text_primary"]
        ).pack(side="left")

        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=20, pady=(0, 10))

        self.analyse_section = AnalysePage(self.body, app, colors, standalone=False)      # rows 1 and 2
        self.analyse_section.pack(fill="x", padx=8)
        self.resolve_section = ResolvePage(self.body, app, colors, standalone=False, compact=True)   # row 3
        self.resolve_section.pack(fill="x", padx=8)
        # What the skull looks like and where it appears -- two quick steps in a drop-down, open while still missing.
        self.skull_setup = SkullSetupPanel(self.body, app, colors, on_change=self._on_setup_changed)
        self.skull_setup.pack(fill="x", padx=8, pady=(0, 8))
        self.settings_panel = BookmarkSettingsPanel(self.body, app, colors)
        self.settings_panel.pack(fill="x", padx=8, pady=(0, 8))
        self.calibration_card = CalibrationCard(self.body, app, colors)
        self.calibration_card.pack(fill="x", padx=8, pady=(0, 16))

        # Top right, packed after the title so they sit at the right edge: the gear first (rightmost), then the
        # Resolve status button to its left.
        self.gear_btn = devtools.dev_button(
            top, app, colors, "OPEN_CALIBRATION", "BOOKMARKING", "TOP_BAR",
            text="⚙", width=38, height=32, font=("Segoe UI", 20), fg_color=colors["panel_alt"],
            hover_color=colors["border"], text_color=colors["text_secondary"], corner_radius=8,
            command=lambda: app.show_page("CALIBRATION"), pack_opts={"side": "right"},
        )
        self.resolve_status_btn = self.resolve_section.build_status_button(top)

    def on_show(self) -> None:
        self.refresh()

    def _on_setup_changed(self) -> None:
        """A skull image or the search box changed: whether bookmarking can start may have changed with it."""
        self.analyse_section.refresh()

    def on_developer_mode_changed(self) -> None:
        """Developer Mode shows the RESOLVE diagnostics under the send row (the main window tells each page)."""
        self.resolve_section.on_developer_mode_changed()

    def shutdown(self) -> None:
        self.settings_panel.shutdown()      # a bookmark time still waiting for its delayed save is written now

    def on_calibration_reset(self) -> None:
        """RESET CALIBRATION (the card at the bottom) emptied the calibration: show it empty everywhere on this page.
        Nothing is re-adopted from the library here -- a file that could not be deleted is reported by the reset itself."""
        self.skull_setup.refresh(adopt=False)
        self.settings_panel.refresh()
        self.analyse_section.refresh()
        self.resolve_section.refresh()

    def refresh(self) -> None:
        self.skull_setup.refresh()          # the CALIBRATION page may have changed the same things
        self.settings_panel.refresh()
        for section in (self.analyse_section, self.resolve_section):
            if hasattr(section, "refresh"):
                section.refresh()
