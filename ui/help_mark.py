"""
ui/help_mark.py
---------------
HelpMark: a small "!" beside a setting. Click it and a short explanation in plain words opens right underneath the
setting; click it again to close. Nothing pops up -- the text is part of the page.
"""

from __future__ import annotations

import customtkinter as ctk


class HelpMark(ctk.CTkButton):
    def __init__(self, parent, colors: dict, text: str, holder, wraplength: int = 640, **kwargs):
        """`parent` is the row the "!" sits in; `holder` is the frame that contains that row (and anything under it) --
        the explanation is packed at the bottom of `holder`, so it opens under the setting it belongs to."""
        self.colors = colors
        super().__init__(
            parent, text="!", width=22, height=22, corner_radius=11, font=("Segoe UI", 12, "bold"),
            fg_color=colors["accent_dim"], hover_color=colors["accent"], text_color=colors["text_primary"],
            command=self.toggle, **kwargs,
        )
        self.explanation = ctk.CTkLabel(
            holder, text=text, font=("Segoe UI", 11), text_color=colors["text_secondary"], wraplength=wraplength,
            justify="left", anchor="w",
        )
        self.is_open = False

    def toggle(self) -> None:
        self.set_open(not self.is_open)

    def set_open(self, opened: bool) -> None:
        self.is_open = opened
        if opened:
            self.explanation.pack(fill="x", anchor="w", pady=(2, 8))
        else:
            self.explanation.pack_forget()
        self.configure(fg_color=self.colors["accent"] if opened else self.colors["accent_dim"])
