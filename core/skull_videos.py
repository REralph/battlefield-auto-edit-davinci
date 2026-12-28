"""
core/skull_videos.py
--------------------
The third SKULL SETUP step: clips in which a kill skull shows. Each clip is watched with the very detector that
bookmarking uses, to learn how long the skull stays on screen. Only those times and one small picture of the skull are
kept (calibration/skull_videos.json); the clip itself is not copied, so it can be moved or deleted afterwards.

The time tells bookmarking what is far too short to be a kill: see video/video_scanner.py.
"""

from __future__ import annotations

import os
import statistics
import uuid
from dataclasses import dataclass, field
from typing import Callable, List, Optional

import cv2

import core.calibration_store as calibration_store
from data.safe_io import as_finite_float, atomic_write_json, read_json_dict
from video.video_probe import probe_video
from video.video_scanner import scan

SAMPLES_PER_SECOND = 30             # how finely a clip is timed
_PICTURE_MARGIN = 8                 # pixels of background kept around the skull in its little picture


class SkullVideoError(Exception):
    """Something the user can fix; the message says what."""


@dataclass
class SkullClip:
    name: str                                       # the clip's file name
    seconds: List[float] = field(default_factory=list)   # how long the skull stayed, once per time it appeared
    picture: str = ""                               # file name of the small picture, in the pictures folder

    @property
    def picture_path(self) -> str:
        return os.path.join(calibration_store.skull_pictures_dir(), self.picture) if self.picture else ""


def load() -> List[SkullClip]:
    """What has been learned so far; a damaged or hand-edited file just loses the entries that make no sense."""
    clips: List[SkullClip] = []
    entries = read_json_dict(calibration_store.skull_videos_path()).get("clips", [])
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict) or not isinstance(entry.get("name"), str):
            continue
        raw = entry.get("seconds")
        seconds = [as_finite_float(value, 0.0) for value in raw] if isinstance(raw, list) else []
        seconds = [value for value in seconds if value > 0]
        picture = entry.get("picture")
        if seconds:
            clips.append(SkullClip(entry["name"], seconds, os.path.basename(picture) if isinstance(picture, str) else ""))
    return clips


def _store(clips: List[SkullClip]) -> None:
    os.makedirs(calibration_store.CALIBRATION_DIR, exist_ok=True)
    atomic_write_json(calibration_store.skull_videos_path(), {
        "clips": [{"name": c.name, "seconds": [round(s, 3) for s in c.seconds], "picture": c.picture} for c in clips],
    })


def on_screen_seconds(clips: Optional[List[SkullClip]] = None) -> Optional[float]:
    """The usual time a skull stays on screen (the middle one of everything seen), or None with no clips yet."""
    every = [value for clip in (load() if clips is None else clips) for value in clip.seconds]
    return float(statistics.median(every)) if every else None


def measure(
    session, path: str, config, progress: Optional[Callable[[float], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> Optional[SkullClip]:
    """Watches one clip. Reads the session but never changes it, so it can run on a worker thread. None if cancelled.
    Raises SkullVideoError when there is nothing to search with or no skull shows."""
    if not session.is_calibrated():
        raise SkullVideoError("Do steps 1 and 2 first: I need a skull image and the search box to find the skull in a video.")
    name = os.path.basename(path)
    try:
        metadata = probe_video(path)
    except Exception as exc:  # noqa: BLE001 - probe_video raises several kinds for a file that is not a video
        raise SkullVideoError(f"'{name}' could not be opened as a video.") from exc

    box, _mismatch = session.scaled_detection_region(metadata.width, metadata.height)
    region = session.search_area(box, metadata.width)
    sampling = max(1, round(metadata.fps / SAMPLES_PER_SECOND)) if metadata.fps else 1
    events = scan(
        path, metadata, region, session.scaled_reference_templates(),
        _with_sampling(config, sampling),
        progress_callback=(lambda percent, *_: progress(percent)) if progress is not None else None,
        should_cancel=should_cancel, colour_reference=session.colour_reference_set(metadata.height),
        trusted_region=box,
    )
    if should_cancel is not None and should_cancel():
        return None
    step = sampling / metadata.fps if metadata.fps else 0.0
    timed = [(event, event.event_end_seconds - event.timestamp_seconds + step)
             for event in events if event.event_end_seconds is not None]
    if not timed:
        raise SkullVideoError(f"I could not find a skull in '{name}'. Check the search box, or add a skull image that looks like the one in it.")
    best_event = max(timed, key=lambda pair: pair[1])[0]
    return SkullClip(name, [seconds for _event, seconds in timed], _save_picture(path, best_event))


def _with_sampling(config, sampling: int):
    import dataclasses
    return dataclasses.replace(config, frame_sampling=sampling)


def _save_picture(path: str, event) -> str:
    """A small picture of the skull as it looked in the clip. "" if it cannot be made -- the times still count."""
    if not event.skulls:
        return ""
    capture = cv2.VideoCapture(path)
    try:
        capture.set(cv2.CAP_PROP_POS_FRAMES, event.best_frame if event.best_frame is not None else event.frame_number)
        ok, frame = capture.read()
    finally:
        capture.release()
    if not ok:
        return ""
    x, y, w, h = event.skulls[0].bbox
    crop = frame[max(0, y - _PICTURE_MARGIN):y + h + _PICTURE_MARGIN, max(0, x - _PICTURE_MARGIN):x + w + _PICTURE_MARGIN]
    encoded, data = cv2.imencode(".png", crop) if crop.size else (False, None)
    if not encoded:
        return ""
    filename = f"{uuid.uuid4().hex[:12]}.png"
    try:
        os.makedirs(calibration_store.skull_pictures_dir(), exist_ok=True)
        data.tofile(os.path.join(calibration_store.skull_pictures_dir(), filename))
    except OSError:
        return ""
    return filename


def add(clip: SkullClip) -> None:
    """Keeps what was learned, replacing an earlier entry for a clip of the same name."""
    clips = load()
    for old in [c for c in clips if c.name == clip.name]:
        _delete_picture(old)
    _store([c for c in clips if c.name != clip.name] + [clip])


def remove(name: str) -> None:
    clips = load()
    for old in [c for c in clips if c.name == name]:
        _delete_picture(old)
    _store([c for c in clips if c.name != name])


def _delete_picture(clip: SkullClip) -> None:
    if clip.picture and os.path.isfile(clip.picture_path):
        try:
            os.remove(clip.picture_path)
        except OSError:
            pass                        # an orphaned thumbnail does no harm
