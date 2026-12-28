"""
core/project_kills.py
------------------------
The kills on an edited timeline, without uploading anything. For each recording the edit uses, the first of:

  1. the bookmarks loaded in the window now, if they are that recording's
  2. the bookmarks a scan saved beside the recording
  3. a scan of just the parts of the recording that are on the timeline (needs SKULL SETUP)
"""

from __future__ import annotations

import os
from typing import Callable, Dict, List, Optional, Tuple

import core.skull_videos as skull_videos
from data import saved_bookmarks
from data.detection import Event
from resolve.camera_overlay import CameraOverlayError
from resolve.project_link import Link, kills_on_timeline, stretches
from video.video_probe import probe_video, seconds_to_timecode
from video.video_scanner import scan


def _same_file(first: str, second: str) -> bool:
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def _saved(path: str) -> Optional[List[int]]:
    stem = os.path.splitext(os.path.basename(path))[0]
    folder = os.path.join(os.path.dirname(os.path.abspath(path)), stem + saved_bookmarks.OUTPUT_SUFFIX)
    if not os.path.isdir(folder):
        return None
    try:
        return [event.frame_number for event in saved_bookmarks.load(folder).events]
    except saved_bookmarks.SavedBookmarksError:
        return None


def _scan_parts(
    session, config, path: str, parts, progress: Callable[[float], None],
    should_cancel: Optional[Callable[[], bool]],
) -> List[int]:
    if not session.is_calibrated():
        raise CameraOverlayError(
            f"I have no saved bookmarks for {os.path.basename(path)}, and cannot look for kills until the skull is set "
            "up (BOOKMARKING, SKULL SETUP).")
    metadata = probe_video(path)
    box, _mismatch = session.scaled_detection_region(metadata.width, metadata.height)
    region = session.search_area(box, metadata.width)
    total = sum(last - first + 1 for first, last in parts) or 1
    done, found = 0, []
    for first, last in parts:
        if should_cancel is not None and should_cancel():
            break
        events = scan(
            path, metadata, region, session.scaled_reference_templates(), config, should_cancel=should_cancel,
            colour_reference=session.colour_reference_set(metadata.height), trusted_region=box,
            usual_seconds=skull_videos.on_screen_seconds(), frames=(first, last),
            progress_callback=lambda _percent, frame, *_, first=first, done=done: progress((done + frame - first) / total),
        )
        found += [event.frame_number for event in events]
        done += last - first + 1
    return found


def find(
    link: Link, loaded_video: Optional[str], loaded_events, session, config,
    progress: Callable[[str, float], None], should_cancel: Optional[Callable[[], bool]] = None,
) -> Tuple[List[Event], List[str]]:
    """(the kills as events in timeline time, where they came from in plain words)."""
    frames: Dict[str, List[int]] = {}
    came_from: List[str] = []
    for path in link.recordings:
        name = os.path.basename(path)
        if loaded_video and loaded_events and _same_file(path, loaded_video):
            frames[path] = [event.frame_number for event in loaded_events]
            came_from.append("your bookmarks")
            continue
        saved = _saved(path)
        if saved is not None:
            frames[path] = saved
            came_from.append("your saved bookmarks")
            continue
        frames[path] = _scan_parts(
            session, config, path, stretches(link, path), lambda share, name=name: progress(name, share), should_cancel)
        came_from.append("a search of your edit")
    events = [
        Event(number, spot / link.fps, spot, seconds_to_timecode(spot / link.fps, link.fps))
        for number, spot in enumerate(kills_on_timeline(link, frames), 1)
    ]
    return events, list(dict.fromkeys(came_from))
