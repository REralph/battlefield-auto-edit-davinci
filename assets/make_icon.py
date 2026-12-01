"""
assets/make_icon.py
-------------------
Draws the app icon -- a chunky faceted "V" (the V of BF5) with a blue bookmark ribbon dropped into its notch (the
tool that bookmarks the kills) -- and writes:

    assets/app_icon.ico   16, 24, 32, 48, 64, 128 and 256 px frames, uncompressed 32-bit (the format Tk and every
                          Windows version read without fuss)
    assets/app_icon.png   the 256 px picture, for the README and for previews
    assets/social_preview.png   1280 x 640 card for GitHub (repo Settings > Social preview): the icon, the name, a tagline

Run it from the project folder to rebuild them:   .venv\\Scripts\\python.exe assets\\make_icon.py
"""

from __future__ import annotations

import os
import struct
import sys

from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
SIZES = (16, 24, 32, 48, 64, 128, 256)

MASTER = 1024
SUPER = 2                                  # drawn at 2x and shrunk, so every edge is smooth

BLUE_TOP, BLUE_BOTTOM = (66, 160, 226), (24, 94, 150)       # the app's accent blue, lit from above
V_LEFT, V_RIGHT = (246, 248, 250), (205, 211, 220)          # two facets of the V


def _gradient(size: int, top: tuple, bottom: tuple) -> Image.Image:
    strip = Image.new("RGB", (1, size))
    for y in range(size):
        t = y / max(1, size - 1)
        strip.putpixel((0, y), tuple(round(a + (b - a) * t) for a, b in zip(top, bottom)))
    return strip.resize((size, size))


def _mask_of(size: int, draw_shape) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    draw_shape(ImageDraw.Draw(mask))
    return mask


def draw_master() -> Image.Image:
    s = MASTER * SUPER

    def p(points):                                        # master coordinates -> supersampled
        return [(x * SUPER, y * SUPER) for x, y in points]

    # the tile: a dark rounded square, a touch lighter at the top, with a hint of accent blue rising from the bottom
    tile_mask = _mask_of(s, lambda d: d.rounded_rectangle((0, 0, s - 1, s - 1), radius=230 * SUPER, fill=255))
    tile = _gradient(s, (44, 47, 54), (19, 21, 25))
    glow = Image.new("RGB", (s, s), (31, 106, 165))
    glow_mask = Image.new("L", (s, s), 0)
    ImageDraw.Draw(glow_mask).ellipse((s * 0.12, s * 0.70, s * 0.88, s * 1.30), fill=105)
    glow_mask = glow_mask.filter(ImageFilter.GaussianBlur(110 * SUPER))          # soft, so it reads as light not a disc
    tile = Image.composite(glow, tile, glow_mask)
    canvas = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    canvas.paste(tile, (0, 0), tile_mask)
    rim = _mask_of(s, lambda d: d.rounded_rectangle((8 * SUPER, 8 * SUPER, s - 1 - 8 * SUPER, s - 1 - 8 * SUPER),
                                                    radius=222 * SUPER, outline=255, width=6 * SUPER))
    canvas.paste(Image.new("RGB", (s, s), (74, 79, 90)), (0, 0), ImageChops.multiply(rim, tile_mask))

    # the V, in two facets so it reads as solid metal rather than a flat sign
    left = [(150, 190), (352, 190), (512, 590), (512, 860), (432, 860)]
    right = [(512, 590), (672, 190), (874, 190), (592, 860), (512, 860)]
    for points, colour in ((left, V_LEFT), (right, V_RIGHT)):
        mask = _mask_of(s, lambda d, pts=points: d.polygon(p(pts), fill=255))
        canvas.paste(Image.new("RGB", (s, s), colour), (0, 0), mask)

    # the bookmark ribbon hanging from the top edge into the V's notch (a swallow-tail at the bottom)
    ribbon = [(450, 0), (574, 0), (574, 452), (512, 380), (450, 452)]
    mask = _mask_of(s, lambda d: d.polygon(p(ribbon), fill=255))
    ribbon_fill = _gradient(s, BLUE_TOP, BLUE_BOTTOM)
    canvas.paste(ribbon_fill, (0, 0), ImageChops.multiply(mask, tile_mask))
    shade = _mask_of(s, lambda d: d.polygon(p([(512, 0), (574, 0), (574, 452), (512, 380)]), fill=255))
    canvas.paste(Image.new("RGB", (s, s), (12, 62, 104)), (0, 0), ImageChops.multiply(ImageChops.multiply(shade, tile_mask), Image.new("L", (s, s), 70)))

    return canvas.resize((MASTER, MASTER), Image.LANCZOS)


def write_ico(path: str, frames: dict) -> None:
    """A .ico of plain 32-bit BMP frames (pixels bottom-up as BGRA, then an all-clear AND mask)."""
    blobs = []
    for size in sorted(frames):
        rgba = frames[size].convert("RGBA")
        pixels = bytearray()
        for y in range(size - 1, -1, -1):
            for x in range(size):
                r, g, b, a = rgba.getpixel((x, y))
                pixels += bytes((b, g, r, a))
        row_bytes = ((size + 31) // 32) * 4
        and_mask = bytes(row_bytes * size)
        header = struct.pack("<IiiHHIIiiII", 40, size, size * 2, 1, 32, 0, len(pixels) + len(and_mask), 0, 0, 0, 0)
        blobs.append((size, header + bytes(pixels) + and_mask))
    out = bytearray(struct.pack("<HHH", 0, 1, len(blobs)))
    offset = 6 + 16 * len(blobs)
    for size, blob in blobs:
        out += struct.pack("<BBBBHHII", size % 256, size % 256, 0, 0, 1, 32, len(blob), offset)
        offset += len(blob)
    for _, blob in blobs:
        out += blob
    with open(path, "wb") as handle:
        handle.write(bytes(out))


def _font(names, size):
    for name in names:
        try:
            return ImageFont.truetype(name, size)
        except OSError:
            continue
    return ImageFont.load_default()


def draw_social_preview(master: Image.Image) -> Image.Image:
    """GitHub's link-card picture: dark, the icon on the left, the name and what it does on the right."""
    width, height = 1280, 640
    card = _gradient(1, (30, 33, 40), (14, 15, 18)).resize((width, height))
    glow = Image.new("RGB", (width, height), (31, 106, 165))
    glow_mask = Image.new("L", (width, height), 0)
    ImageDraw.Draw(glow_mask).ellipse((-200, 120, 760, 820), fill=90)
    card = Image.composite(glow, card, glow_mask.filter(ImageFilter.GaussianBlur(120))).convert("RGBA")
    icon = master.resize((380, 380), Image.LANCZOS)
    card.alpha_composite(icon, (110, 130))
    draw = ImageDraw.Draw(card)
    bold = ["segoeuib.ttf", "arialbd.ttf", "DejaVuSans-Bold.ttf"]
    regular = ["segoeui.ttf", "arial.ttf", "DejaVuSans.ttf"]
    draw.text((560, 190), "BF5 Edit Tool", font=_font(bold, 92), fill=(246, 248, 250, 255))
    draw.text((564, 310), "Bookmark every kill.", font=_font(regular, 44), fill=(160, 205, 240, 255))
    draw.text((564, 370), "Cut the dead air between them.", font=_font(regular, 44), fill=(160, 205, 240, 255))
    draw.text((564, 470), "Python  ·  OpenCV  ·  DaVinci Resolve", font=_font(regular, 30), fill=(150, 156, 166, 255))
    return card.convert("RGB")


def main() -> None:
    master = draw_master()
    frames = {size: master.resize((size, size), Image.LANCZOS) for size in SIZES}
    write_ico(os.path.join(HERE, "app_icon.ico"), frames)
    frames[256].save(os.path.join(HERE, "app_icon.png"))
    draw_social_preview(master).save(os.path.join(HERE, "social_preview.png"))
    print("wrote app_icon.ico (%s), app_icon.png and social_preview.png" % ", ".join(str(s) for s in SIZES))


if __name__ == "__main__":
    sys.exit(main())
