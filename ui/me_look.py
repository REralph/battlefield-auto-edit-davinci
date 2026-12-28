"""
ui/me_look.py
----------------
The look the window shares with the user's ME app: a plain black page (no background animation), sections split by
thin white neon lines instead of boxes, glass buttons, and tabs that are an icon over a word, the one you are on
glowing.
"""

from __future__ import annotations

import tkinter as tk
from typing import Callable, Optional

import customtkinter as ctk
from PIL import Image, ImageDraw, ImageFilter, ImageFont

COLORS = {
    "bg": "#000000",
    "panel": "#000000",              # a section has no box: a neon line says where it ends
    "panel_alt": "#17181D",          # the glass of inputs, inner boxes and quiet buttons
    "border": "#2C2E36",
    "text_primary": "#F2F2F4",
    "text_secondary": "#AAAEB6",
    "accent": "#AEBBFF",             # bars, sliders, highlighted words
    "accent_hover": "#C8D1FF",
    "accent_dim": "#232741",
    "button": "#1F2027",             # glass buttons ...
    "button_hover": "#31333E",
    "button_lit": "#3A3D4B",         # ... and the choice that is on
    "button_edge": "#43464F",
    "success": "#4BE34B",
    "danger": "#FF5C63",
}
TICK_GREEN = "#39FF14"
NEON = (0xE4, 0xEE, 0xFF)            # the snowy white of the lines
# How bright each pixel row of a line is, from its middle outwards: a thin bright rim with a soft haze round it.
_LINE_ROWS = (0.50, 0.24, 0.13, 0.05)
_FADE = 24                           # a line fades out over this much at both ends
_EMOJI_FONT = "C:/Windows/Fonts/seguiemj.ttf"
_LOGO_FONT = "C:/Windows/Fonts/seguibl.ttf"


def apply_theme() -> None:
    """Makes every widget drawn from here on wear the look; a widget's own colours still win."""
    def both(colour: str):
        return [colour, colour]

    theme = ctk.ThemeManager.theme
    black, glass, edge = COLORS["bg"], COLORS["panel_alt"], COLORS["button_edge"]
    button, hover, lit = COLORS["button"], COLORS["button_hover"], COLORS["button_lit"]
    text, accent, track = COLORS["text_primary"], COLORS["accent"], COLORS["border"]
    for widget, values in {
        "CTk": {"fg_color": black},
        "CTkToplevel": {"fg_color": black},
        "CTkFrame": {"fg_color": black, "top_fg_color": black, "border_color": track},
        "CTkButton": {"fg_color": button, "hover_color": hover, "border_color": edge, "text_color": text},
        "CTkEntry": {"fg_color": glass, "border_color": edge, "text_color": text},
        "CTkTextbox": {"fg_color": glass, "border_color": edge, "text_color": text},
        "CTkOptionMenu": {"fg_color": button, "button_color": hover, "button_hover_color": lit, "text_color": text},
        "CTkComboBox": {"fg_color": glass, "border_color": edge, "button_color": hover, "button_hover_color": lit},
        "CTkCheckBox": {"fg_color": glass, "border_color": edge, "hover_color": hover, "checkmark_color": TICK_GREEN},
        "CTkRadioButton": {"fg_color": accent, "border_color": edge, "hover_color": hover},
        "CTkSwitch": {"progress_color": accent, "fg_color": track},
        "CTkSlider": {"fg_color": track, "progress_color": accent, "button_color": "#FFFFFF",
                      "button_hover_color": accent},
        "CTkProgressBar": {"fg_color": button, "progress_color": accent},
        "CTkSegmentedButton": {"fg_color": glass, "selected_color": lit, "selected_hover_color": hover,
                               "unselected_color": glass, "unselected_hover_color": hover},
        "CTkScrollbar": {"button_color": track, "button_hover_color": edge},
        "CTkScrollableFrame": {"label_fg_color": black},
    }.items():
        for key, colour in values.items():
            if widget in theme and key in theme[widget]:
                theme[widget][key] = both(colour)
    theme["CTkButton"]["corner_radius"] = 12
    theme["CTkButton"]["border_width"] = 1
    theme["CTkCheckBox"]["corner_radius"] = 7


def _shade(strength: float) -> str:
    return "#{:02x}{:02x}{:02x}".format(*(round(channel * strength) for channel in NEON))


class NeonLine(tk.Canvas):
    """A thin white neon line with a soft haze, fading out at both ends."""

    def __init__(self, master, scale: float = 1.0):
        self._step = max(1, int(round(scale)))
        super().__init__(
            master, height=(2 * len(_LINE_ROWS) - 1) * self._step, bg=COLORS["bg"], highlightthickness=0, bd=0)
        self._drawn = 0
        self.bind("<Configure>", self._draw)

    def _draw(self, event) -> None:
        width = event.width
        if width == self._drawn or width <= 1:
            return
        self._drawn = width
        self.delete("all")
        fade = min(_FADE * self._step, width // 2)
        pieces = 8
        middle = len(_LINE_ROWS) - 1
        for row in range(2 * len(_LINE_ROWS) - 1):
            strength = _LINE_ROWS[abs(row - middle)]
            top, bottom = row * self._step, (row + 1) * self._step
            self.create_rectangle(fade, top, width - fade, bottom, fill=_shade(strength), width=0)
            for piece in range(pieces):
                left, right = fade * piece // pieces, fade * (piece + 1) // pieces
                colour = _shade(strength * (piece + 0.5) / pieces)
                self.create_rectangle(left, top, right, bottom, fill=colour, width=0)
                self.create_rectangle(width - right, top, width - left, bottom, fill=colour, width=0)


def add_line(panel) -> None:
    """A neon line along the bottom of `panel`, once."""
    if getattr(panel, "_neon_line", None) is None:
        try:
            scale = ctk.ScalingTracker.get_widget_scaling(panel)
        except Exception:  # noqa: BLE001 - only the line's thickness
            scale = 1.0
        panel._neon_line = NeonLine(panel, scale)
        panel._neon_line.place(relx=0, rely=1.0, relwidth=1.0, anchor="sw")


def split_sections(widget, inside: bool = False) -> None:
    """Gives every section of a page under `widget` its line. A section is a rounded frame in the panel colour that
    is not itself inside one."""
    for child in widget.winfo_children():
        section = False
        if isinstance(child, ctk.CTkFrame) and not isinstance(child, ctk.CTkScrollableFrame) and not inside:
            try:
                section = child.cget("fg_color") == COLORS["panel"] and child.cget("corner_radius") >= 8
            except (ValueError, TypeError):
                section = False
            if section and child.winfo_manager() in ("pack", "grid"):
                add_line(child)
        split_sections(child, inside or section)


# ----------------------------------------------------------------------
# The top bar
# ----------------------------------------------------------------------
def _glowing(layer: Image.Image, colour, radius: int, strength: float) -> Image.Image:
    alpha = layer.getchannel("A").filter(ImageFilter.GaussianBlur(radius))
    halo = Image.new("RGBA", layer.size, colour + (0,))
    halo.putalpha(alpha.point(lambda a: min(255, int(a * strength))))
    return Image.alpha_composite(halo, layer)


def _image(picture: Image.Image, height: int) -> ctk.CTkImage:
    size = (round(picture.width * height / picture.height), height)
    return ctk.CTkImage(light_image=picture, dark_image=picture, size=size)


def icon(emoji: str, glow: bool) -> Optional[ctk.CTkImage]:
    """A colour emoji as a picture (Tk itself draws them in black and white), or None without the font."""
    try:
        font = ImageFont.truetype(_EMOJI_FONT, 96)
        wide = Image.new("RGBA", (256, 256), (0, 0, 0, 0))
        ImageDraw.Draw(wide).text((128, 128), emoji, font=font, anchor="mm", embedded_color=True)
        left, top, right, bottom = wide.getbbox()
        side = max(right - left, bottom - top) + 36          # room for the glow round the glyph
        across, down = (left + right) // 2, (top + bottom) // 2
        layer = wide.crop((across - side // 2, down - side // 2, across + side // 2, down + side // 2))
        if glow:
            layer = _glowing(layer, (0x6E, 0x9B, 0xFF), 12, 2.2)
        return _image(layer, 30)
    except (OSError, ValueError):
        return None


def logo(word: str) -> Optional[ctk.CTkImage]:
    """The purple neon word at the left of the top bar."""
    try:
        font = ImageFont.truetype(_LOGO_FONT, 76)
        width = int(font.getlength(word)) + 48
        layer = Image.new("RGBA", (width, 128), (0, 0, 0, 0))
        ImageDraw.Draw(layer).text((width // 2, 64), word, font=font, anchor="mm", fill=(0xD9, 0xB8, 0xFF, 255))
        layer = _glowing(layer, (0xA8, 0x45, 0xFF), 11, 2.0)
        return _image(layer, 44)
    except (OSError, ValueError):
        return None


class MeTabs(ctk.CTkFrame):
    """The tabs: an icon over a word, the current one bright with a glow. Used like CTkSegmentedButton
    (`get()`, `set()`, `command`)."""

    def __init__(self, master, values, icons: dict, command: Callable[[str], None]):
        super().__init__(master, fg_color=COLORS["bg"], corner_radius=0)
        self._command, self._value = command, None
        self._buttons_dict, self._pictures = {}, {}
        for name in values:
            self._pictures[name] = (icon(icons.get(name, ""), False), icon(icons.get(name, ""), True))
            button = ctk.CTkButton(
                self, text=name, image=self._pictures[name][0], compound="top", width=20, height=54,
                fg_color=COLORS["bg"], hover_color=COLORS["panel_alt"], border_width=0, corner_radius=14,
                text_color=COLORS["text_secondary"], font=("Segoe UI", 11), command=lambda n=name: self._pressed(n),
            )
            button.pack(side="left", padx=3)
            self._buttons_dict[name] = button

    def _pressed(self, name: str) -> None:
        self.set(name)
        self._command(name)

    def get(self) -> Optional[str]:
        return self._value

    def set(self, name: str) -> None:
        if name == self._value or name not in self._buttons_dict:
            return
        for other, button in self._buttons_dict.items():
            on = other == name
            button.configure(
                image=self._pictures[other][1 if on else 0],
                text_color=COLORS["text_primary"] if on else COLORS["text_secondary"],
                font=("Segoe UI", 11, "bold" if on else "normal"),
            )
        self._value = name
