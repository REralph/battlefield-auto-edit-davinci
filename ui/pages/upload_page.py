"""
ui/pages/upload_page.py
--------------------------
UPLOAD: the first tab, and deliberately only one thing -- a big box to drag a recording onto (or SELECT VIDEO).
The moment the video has loaded, MainWindow takes you straight to the next tab (BOOKMARKING); see
MainWindow._on_video_loaded().

Under the box, LOAD SAVED BOOKMARKS reads back an earlier scan from its `..._BF5AutoMarker_Output` folder, for when
the bookmarks have been lost (MainWindow.load_saved_bookmarks()). That folder can also be dragged onto the box.
"""

from __future__ import annotations

import os
from tkinter import filedialog

import customtkinter as ctk

import ui.devtools as devtools
from ui.pages.video_page import VideoPage


class UploadPage(ctk.CTkFrame):
    def __init__(self, master, app, colors: dict):
        super().__init__(master, fg_color=colors["bg"])
        self.app = app
        self.colors = colors
        ctk.CTkLabel(
            self, text="UPLOAD", font=("Segoe UI", 22, "bold"), text_color=colors["text_primary"]
        ).pack(anchor="w", padx=28, pady=(24, 0))
        devtools.page_label(self, app, colors, "UPLOAD")
        ctk.CTkLabel(
            self, text="Drag your Battlefield V recording into the box. It opens straight on the next tab once it has loaded.",
            font=("Segoe UI", 12), text_color=colors["text_secondary"],
        ).pack(anchor="w", padx=28, pady=(0, 6))
        self._build_saved_row(colors)        # packed first, against the bottom, so a short window never hides it
        self.video_section = VideoPage(self, app, colors, standalone=False, large=True)
        self.video_section.pack(fill="both", expand=True, padx=28, pady=(8, 8))

    def _build_saved_row(self, colors: dict) -> None:
        panel = ctk.CTkFrame(self, fg_color=colors["panel"], corner_radius=10)
        panel.pack(side="bottom", fill="x", padx=28, pady=(0, 24))
        row = ctk.CTkFrame(panel, fg_color="transparent")
        row.pack(fill="x", padx=18, pady=14)
        self.load_saved_btn = devtools.dev_button(
            row, self.app, colors, "LOAD_SAVED_BOOKMARKS", "UPLOAD", "SAVED_BOOKMARKS",
            text="LOAD SAVED BOOKMARKS", fg_color=colors["button"], hover_color=colors["button_hover"],
            font=("Segoe UI", 14, "bold"), height=40, command=self._on_load_saved, pack_opts={"side": "left"},
        )
        ctk.CTkLabel(
            row, text="Lost your bookmarks? Pick the folder ending in _BF5AutoMarker_Output (it sits beside your "
            "recording). The kills come back without scanning again, ready to send to Resolve.",
            font=("Segoe UI", 12), text_color=colors["text_secondary"], wraplength=640, justify="left", anchor="w",
        ).pack(side="left", padx=(16, 0))

    def _on_load_saved(self) -> None:
        options = {"title": "Choose the folder ending in _BF5AutoMarker_Output", "mustexist": True}
        if self.app.video_path:
            options["initialdir"] = os.path.dirname(self.app.video_path)
        folder = filedialog.askdirectory(**options)
        if folder:
            self.app.load_saved_bookmarks(folder)

    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        if hasattr(self.video_section, "refresh"):
            self.video_section.refresh()
