"""
video/reload_finder.py
------------------------
Spots when a reload finishes, by reading the ammo counter at the bottom right of a Battlefield V picture:

    31 | 104        big number = rounds in the gun, small number = rounds in reserve

A reload moves rounds from the reserve into the gun, so the two numbers change by exactly the same amount
(13 | 155 -> 31 | 137: 18 in, 18 out). Switching weapons also changes the big number (a rocket's 1 -> a rifle's 31)
but does not add up like that, and neither does picking up ammo. That sum is what is looked for, so a number that is
misread (a bright background behind the faint reserve figure, say) only ever means a reload is missed.

The digits are compared with the ten digits drawn in Bahnschrift, a font that comes with Windows and looks like the
game's. Positions are those of the standard HUD on a 16:9 picture; in a vehicle, or with another HUD layout, nothing
adds up and nothing is reported.
"""

from __future__ import annotations

import os
from collections import Counter
from functools import lru_cache
from typing import Callable, List, Optional, Tuple

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

# The counter's corner of a 16:9 picture, as fractions (x0, y0, x1, y1). It is scaled to CELL before reading, so
# every size below is in pixels of that corner on a 2560x1440 picture.
AMMO_AREA = (0.888, 0.918, 0.956, 0.978)
CELL = (174, 87)
GUN_DIGITS = {"height": (32, 44), "top": (20, 28), "left": (0, 80)}        # the big number
RESERVE_DIGITS = {"height": (15, 21), "top": (31, 37), "left": (86, 132)}  # the small, faint one beside it
# In a tank or plane there is no reserve beside the number: it ends at the far right of the corner, which the
# infantry gun's number never reaches.
VEHICLE_DIGITS = {"height": GUN_DIGITS["height"], "top": GUN_DIGITS["top"], "left": (55, 140), "right": (140, 166)}
GLYPH_SIZE = (20, 32)             # every digit shape is compared at this size (w, h)
MIN_MATCH = 0.45                  # a shape less like every digit than this is not read
SAMPLE_HZ = 4.0                   # readings per second of footage
SETTLED_READINGS = 2              # a number counts once it has been read this many times
FONT_PATH = os.path.join(os.environ.get("WINDIR", r"C:\Windows"), "Fonts", "bahnschrift.ttf")
FONT_WEIGHTS = ("Light", "SemiLight", "Regular")

Reading = Tuple[int, Optional[int]]            # (rounds in the gun, rounds in reserve or None if unreadable)


# ----------------------------------------------------------------------
# Reading one picture
# ----------------------------------------------------------------------
def _shape(mask: np.ndarray) -> np.ndarray:
    """A digit's mask, cropped to the ink, scaled to GLYPH_SIZE's height and ready to be compared (zero mean,
    unit length)."""
    ys, xs = np.nonzero(mask)
    ink = mask[ys.min():ys.max() + 1, xs.min():xs.max() + 1].astype(np.float32)
    width = max(1, min(GLYPH_SIZE[0], int(round(ink.shape[1] * GLYPH_SIZE[1] / ink.shape[0]))))
    ink = cv2.resize(ink, (width, GLYPH_SIZE[1]), interpolation=cv2.INTER_AREA)
    canvas = np.zeros((GLYPH_SIZE[1], GLYPH_SIZE[0]), np.float32)
    left = (GLYPH_SIZE[0] - width) // 2
    canvas[:, left:left + width] = ink
    canvas = cv2.GaussianBlur(canvas, (3, 3), 0.8)
    canvas -= canvas.mean()
    return canvas / (np.linalg.norm(canvas) + 1e-6)


@lru_cache(maxsize=1)
def _templates() -> Tuple[Tuple[str, np.ndarray], ...]:
    """The ten digits in each weight of the font; empty if the font can't be loaded (then nothing is ever read)."""
    found = []
    for weight in FONT_WEIGHTS:
        try:
            font = ImageFont.truetype(FONT_PATH, 120)
            font.set_variation_by_name(weight)
        except (OSError, ValueError, NotImplementedError):
            continue
        for digit in "0123456789":
            picture = Image.new("L", (160, 200), 0)
            ImageDraw.Draw(picture).text((30, 30), digit, font=font, fill=255)
            found.append((digit, _shape((np.array(picture) > 110).astype(np.uint8))))
    return tuple(found)


def can_read() -> bool:
    return bool(_templates())


def _digits(mask: np.ndarray, where: dict) -> Optional[str]:
    """The number written in `mask` in the place described by `where`; None if there is none, or if any shape
    there isn't clearly a digit."""
    count, labels, stats, _ = cv2.connectedComponentsWithStats(mask, 8)
    shapes = []
    for index in range(1, count):
        x, y, w, h, area = (int(v) for v in stats[index])
        if (where["height"][0] <= h <= where["height"][1] and where["top"][0] <= y <= where["top"][1]
                and where["left"][0] <= x <= where["left"][1] and 2 <= w <= h * 0.85 and area > h * 1.5):
            shapes.append((x, (labels[y:y + h, x:x + w] == index).astype(np.uint8)))
    if not 1 <= len(shapes) <= 3:
        return None
    if "right" in where:                                 # the number must end where this counter's numbers end
        ends = max(x + shape.shape[1] for x, shape in shapes)
        if not where["right"][0] <= ends <= where["right"][1]:
            return None
    text = ""
    for _x, shape in sorted(shapes, key=lambda item: item[0]):
        candidate = _shape(shape)
        score, digit = max((float((candidate * template).sum()), name) for name, template in _templates())
        if score < MIN_MATCH:
            return None
        text += digit
    return text


def _counter_corner(frame_bgr: np.ndarray) -> Optional[Tuple[np.ndarray, np.ndarray, np.ndarray]]:
    """(the counter's corner at CELL size, the same in HSV, where it is bright white); None for too small a picture."""
    height, width = frame_bgr.shape[:2]
    x0, y0, x1, y1 = AMMO_AREA
    corner = frame_bgr[int(height * y0):int(height * y1), int(width * x0):int(width * x1)]
    if corner.shape[0] < 20 or corner.shape[1] < 40:
        return None
    if (corner.shape[1], corner.shape[0]) != CELL:
        corner = cv2.resize(corner, CELL, interpolation=cv2.INTER_AREA if corner.shape[1] > CELL[0] else cv2.INTER_CUBIC)
    hsv = cv2.cvtColor(corner, cv2.COLOR_BGR2HSV)
    white = ((hsv[..., 2] > 195) & (hsv[..., 1] < 70)).astype(np.uint8)
    return corner, hsv, white


def read_vehicle_ammo(frame_bgr: np.ndarray) -> Optional[int]:
    """The big number on the tank or plane HUD, or None. Ask this before read_ammo: of a three-figure number there,
    read_ammo sees only the first figure."""
    found = _counter_corner(frame_bgr) if _templates() else None
    if found is None:
        return None
    number = _digits(found[2], VEHICLE_DIGITS)
    return None if number is None else int(number)


def read_ammo(frame_bgr: np.ndarray) -> Optional[Reading]:
    """(rounds in the gun, rounds in reserve or None) from a full video frame; None if the big number can't be read."""
    found = _counter_corner(frame_bgr) if _templates() else None
    if found is None:
        return None
    corner, hsv, white = found
    gun = _digits(white, GUN_DIGITS)
    if gun is None:
        return None
    # The reserve figure is faint, so it is picked out as thin strokes brighter than what is around them.
    gray = cv2.cvtColor(corner, cv2.COLOR_BGR2GRAY)
    strokes = cv2.morphologyEx(gray, cv2.MORPH_TOPHAT, cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11)))
    reserve = ""
    for threshold in (24, 34, 46):
        text = _digits(((strokes > threshold) & (hsv[..., 1] < 120)).astype(np.uint8), RESERVE_DIGITS)
        if text is not None and len(text) > len(reserve):
            reserve = text
    return int(gun), (int(reserve) if reserve else None)


# ----------------------------------------------------------------------
# Following the numbers
# ----------------------------------------------------------------------
class ReloadTracker:
    """Fed the readings of consecutive samples; says when the numbers have just gone through a reload."""

    def __init__(self) -> None:
        self._before: Optional[Reading] = None          # the last number that stayed long enough to count
        self._gun: Optional[int] = None                 # the number showing now ...
        self._since = 0                                 # ... since this frame
        self._count = 0
        self._reserves: Counter = Counter()
        self._reported = False

    def _reserve_now(self) -> Optional[int]:
        if not self._reserves:
            return None
        value, votes = self._reserves.most_common(1)[0]
        return value if votes >= SETTLED_READINGS else None

    def _settle(self) -> None:
        if self._gun is None or self._count < SETTLED_READINGS:
            return                                       # a flicker, or shots going off: not a state of its own
        reserve = self._reserve_now()
        if reserve is None and self._before is not None and self._gun <= self._before[0]:
            reserve = self._before[1]                    # firing leaves the reserve as it was
        self._before = (self._gun, reserve)

    def feed(self, frame: int, reading: Optional[Reading]) -> Optional[int]:
        """The frame a reload finished at, the moment it is certain; otherwise None. Unreadable samples are skipped."""
        if reading is None:
            return None
        gun, reserve = reading
        if gun != self._gun:
            self._settle()
            self._gun, self._since, self._count, self._reported = gun, frame, 0, False
            self._reserves = Counter()
        self._count += 1
        if reserve is not None:
            self._reserves[reserve] += 1
        left = self._reserve_now()
        if (self._reported or self._count < SETTLED_READINGS or left is None
                or self._before is None or self._before[1] is None):
            return None
        loaded, spent = gun - self._before[0], self._before[1] - left
        if loaded > 0 and loaded == spent:
            self._reported = True
            return self._since
        return None


def find_reload(
    capture: "cv2.VideoCapture", fps: float, first_frame: int, last_frame: int, not_before: int = 0,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> Optional[int]:
    """The frame at which the first reload finishing at or after `not_before` shows on the counter, looking from
    `first_frame` (early enough to see the numbers beforehand) to `last_frame`. None if no reload is seen."""
    if fps <= 0 or not can_read():
        return None
    stride = max(1, int(round(fps / SAMPLE_HZ)))
    first_frame = max(0, int(first_frame))
    capture.set(cv2.CAP_PROP_POS_FRAMES, first_frame)
    tracker = ReloadTracker()
    for index in range(first_frame, int(last_frame) + 1):
        if should_cancel is not None and should_cancel():
            return None
        if (index - first_frame) % stride:
            if not capture.grab():
                break
            continue
        ok, frame = capture.read()
        if not ok or frame is None:
            break
        done = tracker.feed(index, read_ammo(frame))
        if done is not None and done >= not_before:
            return done
    return None
