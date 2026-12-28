"""
ui/help_mark.py
---------------
HelpMark: a small "!" beside a setting. Click it and a short explanation in plain words opens right underneath the
setting; click it again to close. Nothing pops up -- the text is part of the page.

EyeMark: the same, with an eye on the button, for "show me how this will cut": its words are worked out from the
numbers as they are typed.
"""

from __future__ import annotations

from typing import Callable, Union

import customtkinter as ctk
from PIL import Image, ImageDraw


class HelpMark(ctk.CTkButton):
    def __init__(self, parent, colors: dict, text: str, holder, wraplength: int = 640, **kwargs):
        """`parent` is the row the "!" sits in; `holder` is the frame that contains that row (and anything under it) --
        the explanation is packed at the bottom of `holder`, so it opens under the setting it belongs to."""
        self.colors = colors
        super().__init__(
            parent, text="!", width=22, height=22, corner_radius=11, font=("Segoe UI", 12, "bold"),
            fg_color=colors["accent_dim"], hover_color=colors["button_hover"], text_color=colors["text_primary"],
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
        self.configure(fg_color=self.colors["button_lit"] if opened else self.colors["accent_dim"])


def _eye_picture() -> ctk.CTkImage:
    """A white eye, drawn (an emoji would not render reliably in Tk)."""
    size = 128
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    top = [(8 + i, 64 - 34 * (1 - ((i - 56) / 56) ** 2)) for i in range(0, 113, 4)]
    bottom = [(8 + i, 64 + 34 * (1 - ((i - 56) / 56) ** 2)) for i in range(112, -1, -4)]
    draw.line(top + bottom + top[:1], fill=(235, 238, 242, 255), width=11, joint="curve")
    draw.ellipse((44, 44, 84, 84), fill=(235, 238, 242, 255))
    return ctk.CTkImage(light_image=image, dark_image=image, size=(17, 17))


class EyeMark(HelpMark):
    def __init__(self, parent, colors: dict, text: Union[str, Callable[[], str]], holder, wraplength: int = 640, **kwargs):
        self._text_source = text
        super().__init__(parent, colors, text if isinstance(text, str) else "", holder, wraplength=wraplength, **kwargs)
        self._picture = _eye_picture()
        self.configure(text="", image=self._picture, width=30)

    def refresh_text(self) -> None:
        if callable(self._text_source):
            self.explanation.configure(text=self._text_source())

    def set_open(self, opened: bool) -> None:
        if opened:
            self.refresh_text()
        super().set_open(opened)
