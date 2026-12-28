"""
data/camera.py
-----------------
The video of the player (a webcam recording made while the game was recorded), and where it goes on screen. Plain
arithmetic and file matching only -- resolve/camera_overlay.py does the work in DaVinci Resolve.

Pairing: OBS names a recording after the moment it started ("2026-01-02 10-20-30"). A camera recording started
with it carries the same name (or one a few seconds out) and lives in a folder called "Camera" beside the recordings,
or in whichever folder is chosen on the CAMERA tab.

Placing: DaVinci Resolve's position numbers are not plain pixels (measured in Resolve 21). A Pan of P moves a clip
P x (its width at zoom 1 / the timeline's width) pixels, Tilt the same with heights, and positive Tilt is up. The
camera clip is set to "fit" scaling, so its size at zoom 1 is known.
"""

from __future__ import annotations

import datetime
import os
import re
from dataclasses import dataclass
from typing import List, Optional, Tuple

CORNERS = ("top_left", "top_right", "bottom_left", "bottom_right")
CAMERA_FOLDER_NAME = "Camera"
VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".avi")
MATCH_SECONDS = 10.0          # how far apart two start times may be and still be the same session
SHORT_SIZE = (1080, 1920)     # a vertical Short
LONG_MARGIN = 24              # pixels from the edges in the long video; a Short sits flush in its corner
_STAMP = re.compile(r"(\d{4})-(\d{2})-(\d{2})[ _](\d{2})-(\d{2})-(\d{2})")


@dataclass(frozen=True)
class Layout:
    width: int             # the timeline's size
    height: int
    corner: str            # one of CORNERS
    size: float            # the camera's width as a share of the timeline's width
    margin: int = 0


@dataclass(frozen=True)
class Placement:
    zoom: float                                  # Resolve's ZoomX / ZoomY for a "fit" scaled clip
    pan: float                                   # Resolve's Pan / Tilt
    tilt: float
    box: Tuple[float, float, float, float]       # where it ends up: left, top, right, bottom in timeline pixels


def place(layout: Layout, camera_width: int, camera_height: int) -> Placement:
    fit = min(layout.width / camera_width, layout.height / camera_height)
    base_width, base_height = camera_width * fit, camera_height * fit
    zoom = layout.size * layout.width / base_width
    width, height = base_width * zoom, base_height * zoom
    left = layout.margin if layout.corner.endswith("left") else layout.width - layout.margin - width
    top = layout.margin if layout.corner.startswith("top") else layout.height - layout.margin - height
    pan = (left + width / 2 - layout.width / 2) * layout.width / base_width
    tilt = (layout.height / 2 - (top + height / 2)) * layout.height / base_height
    return Placement(zoom, pan, tilt, (left, top, left + width, top + height))


def recording_time(path: str) -> Optional[datetime.datetime]:
    """The start time in an OBS file name, or None."""
    found = _STAMP.search(os.path.basename(path))
    if not found:
        return None
    try:
        return datetime.datetime(*(int(part) for part in found.groups()))
    except ValueError:
        return None


def _same_path(first: str, second: str) -> bool:
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def _camera_folders(recording_path: str, chosen_folder: str) -> List[Tuple[str, bool]]:
    """(folder, only files with "cam" in the name count). The folder of the recording itself holds other recordings,
    so there a file must say it is the camera."""
    beside = os.path.dirname(os.path.abspath(recording_path))
    folders = [(chosen_folder, False)] if chosen_folder else []
    folders += [
        (os.path.join(beside, CAMERA_FOLDER_NAME), False),
        (os.path.join(os.path.dirname(beside), CAMERA_FOLDER_NAME), False),
        (beside, True),
    ]
    return folders


def find_camera_file(recording_path: str, chosen_folder: str = "") -> Optional[str]:
    """The camera recording that goes with `recording_path`, or None."""
    stem = os.path.splitext(os.path.basename(recording_path))[0].lower()
    started = recording_time(recording_path)
    for folder, must_say_camera in _camera_folders(recording_path, chosen_folder):
        try:
            names = sorted(os.listdir(folder))
        except OSError:
            continue
        best = None
        for name in names:
            other, extension = os.path.splitext(name)
            path = os.path.join(folder, name)
            if extension.lower() not in VIDEO_EXTENSIONS or _same_path(path, recording_path):
                continue
            if must_say_camera and "cam" not in other.lower():
                continue
            if other.lower() == stem:
                apart = 0.0
            else:
                when = recording_time(name)
                if started is None or when is None:
                    continue
                apart = abs((when - started).total_seconds())
            if apart <= MATCH_SECONDS and os.path.isfile(path) and (best is None or apart < best[0]):
                best = (apart, path)
        if best is not None:
            return best[1]
    return None


def is_camera_file(path: str, chosen_folder: str = "") -> bool:
    """Whether a clip on a timeline is camera footage rather than gameplay."""
    if not path:
        return False
    folder = os.path.dirname(os.path.abspath(path))
    if chosen_folder and _same_path(folder, chosen_folder):
        return True
    if os.path.basename(folder).lower() == CAMERA_FOLDER_NAME.lower():
        return True
    return re.search(r"(?<![a-z])(cam|camera)(?![a-z])", os.path.basename(path).lower()) is not None
