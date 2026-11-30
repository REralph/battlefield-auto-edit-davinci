"""
ui/pages/upload_page.py
--------------------------
UPLOAD: the first tab, and deliberately only one thing -- a big box to drag a recording onto (or SELECT VIDEO).
The moment the video has loaded, MainWindow takes you straight to the next tab (BOOKMARKING); see
MainWindow._on_video_loaded().
"""

from __future__ import annotations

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
        self.video_section = VideoPage(self, app, colors, standalone=False, large=True)
        self.video_section.pack(fill="both", expand=True, padx=28, pady=(8, 28))

    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        if hasattr(self.video_section, "refresh"):
            self.video_section.refresh()
