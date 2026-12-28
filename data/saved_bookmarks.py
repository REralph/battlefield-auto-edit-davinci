"""
data/saved_bookmarks.py
--------------------------
Reads back the result files a scan wrote beside its video (data/export.py writes them), so bookmarks that have been
lost can be sent to Resolve again without scanning the video a second time. Only reads: nothing in the folder is
changed.

detections.json is read first, kill_timestamps.csv if that is missing or damaged. Neither file records where on screen
each skull was, so loaded events carry no boxes (the preview shows the frame without them).
"""

from __future__ import annotations

import csv
import json
import math
import os
from dataclasses import dataclass
from typing import List, Optional

from data.detection import Event, SkullSighting

OUTPUT_SUFFIX = "_BF5AutoMarker_Output"
VIDEO_EXTENSIONS = (".mp4", ".mov", ".mkv", ".avi")
SAVED_FILE_EXTENSIONS = (".json", ".csv", ".txt")   # any file out of a saved folder points at that folder
_JSON_NAME = "detections.json"
_CSV_NAME = "kill_timestamps.csv"
_LOG_NAME = "analysis_log.txt"
_MAX_SKULLS = 50


class SavedBookmarksError(Exception):
    """Why nothing could be loaded, written to be shown to the user as it is."""


@dataclass
class SavedBookmarks:
    folder: str                  # the folder the bookmarks came from
    events: List[Event]          # in time order, numbered from 1
    video_stem: str              # the recording's file name without its extension ("" if it cannot be told)
    video_path: Optional[str]    # the recording itself, if it is still there


def load(path: str) -> SavedBookmarks:
    """`path` is a `..._BF5AutoMarker_Output` folder, a file inside one, or a folder holding exactly one."""
    folder = _saved_folder(path)
    events = _read_events(folder)
    events.sort(key=lambda event: event.timestamp_seconds)
    for number, event in enumerate(events, start=1):
        event.event_number = number
    stem, video_path = _find_video(folder)
    return SavedBookmarks(folder=folder, events=events, video_stem=stem, video_path=video_path)


def _has_data(folder: str) -> bool:
    return any(os.path.isfile(os.path.join(folder, name)) for name in (_JSON_NAME, _CSV_NAME))


def _saved_folder(path: str) -> str:
    path = os.path.abspath(path)
    if os.path.isfile(path):
        path = os.path.dirname(path)
    if not os.path.isdir(path):
        raise SavedBookmarksError("That folder can no longer be found.")
    if _has_data(path):
        return path
    if path.endswith(OUTPUT_SUFFIX):
        raise SavedBookmarksError(
            f"'{os.path.basename(path)}' has no saved bookmarks in it ({_JSON_NAME} and {_CSV_NAME} are missing). "
            "They are written when a scan finishes, so the scan is still running, was cut short, or the files were deleted."
        )
    try:
        inside = [os.path.join(path, name) for name in sorted(os.listdir(path)) if name.endswith(OUTPUT_SUFFIX)]
    except OSError as exc:
        raise SavedBookmarksError(f"That folder could not be opened ({exc}).") from exc
    with_data = [folder for folder in inside if _has_data(folder)]
    if len(with_data) == 1:
        return with_data[0]
    if with_data:
        raise SavedBookmarksError(
            f"There are {len(with_data)} saved scans in that folder. Choose the one ending in {OUTPUT_SUFFIX} "
            "that matches your recording."
        )
    raise SavedBookmarksError(f"No saved bookmarks there. Choose the folder whose name ends in {OUTPUT_SUFFIX}.")


def _read_events(folder: str) -> List[Event]:
    problems = []
    for name, reader in ((_JSON_NAME, _read_json), (_CSV_NAME, _read_csv)):
        path = os.path.join(folder, name)
        if not os.path.isfile(path):
            continue
        try:
            events = [_event_from(row) for row in reader(path)]
        except (OSError, ValueError, TypeError, KeyError, AttributeError, OverflowError, csv.Error):
            problems.append(name)
            continue
        if not events:
            raise SavedBookmarksError("That scan found no kills, so there is nothing to load.")
        return events
    raise SavedBookmarksError(f"The saved file is damaged and could not be read: {', '.join(problems)}.")


def _read_json(path: str) -> list:
    with open(path, "r", encoding="utf-8-sig") as f:
        rows = json.load(f)
    if not isinstance(rows, list):
        raise ValueError("not a list of detections")
    return rows


def _read_csv(path: str) -> list:
    with open(path, "r", newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or "timestamp_seconds" not in reader.fieldnames:
            raise ValueError("not a kill_timestamps file")
        return list(reader)


def _seconds(value) -> Optional[float]:
    if value is None or value == "":
        return None
    seconds = float(value)
    if not math.isfinite(seconds) or seconds < 0:
        raise ValueError(f"not a time: {value!r}")
    return seconds


def _frame(value) -> Optional[int]:
    if value is None or value == "":
        return None
    frame = int(value)
    if frame < 0:
        raise ValueError(f"not a frame number: {value!r}")
    return frame


def _event_from(row: dict) -> Event:
    """One saved row (the JSON and CSV files differ a little in how they write colours and confidence)."""
    timestamp = _seconds(row["timestamp_seconds"])
    frame = _frame(row["frame_number"])
    if timestamp is None or frame is None:
        raise ValueError("a bookmark with no time")

    colours = row.get("colours") or []
    if isinstance(colours, str):
        colours = colours.split(";")
    colours = [str(colour) for colour in colours if str(colour)] or ["Unknown"]
    if row.get("confidence_percent") not in (None, ""):
        confidence = float(row["confidence_percent"]) / 100.0
    else:
        confidence = float(row.get("confidence") or 1.0)
    confidence = min(1.0, max(0.0, confidence))
    count = min(_MAX_SKULLS, max(1, int(row.get("skull_count") or 1)))
    skulls = [
        SkullSighting(
            bbox=(0, 0, 0, 0), shape_confidence=confidence,
            color_name=colours[min(i, len(colours) - 1)], color_confidence=confidence,
        )
        for i in range(count)
    ]

    end_frame = _frame(row.get("event_end_frame"))
    return Event(
        event_number=0, timestamp_seconds=timestamp, frame_number=frame, timecode=str(row.get("timecode") or ""),
        skulls=skulls, detection_type=str(row.get("detection_type") or row.get("type") or "KILL"),
        event_end_frame=end_frame, event_end_seconds=_seconds(row.get("event_end_seconds")),
        confirmation_frame=_frame(row.get("confirmation_frame")),
        confirmation_seconds=_seconds(row.get("confirmation_seconds")),
        # The clearest frame is not saved; halfway through the skull's time on screen is a good one to show.
        best_frame=(frame + end_frame) // 2 if end_frame is not None and end_frame > frame else None,
    )


def _find_video(folder: str):
    """(recording's name without extension, its path or None): beside the folder first, then wherever the scan's own
    log says it was."""
    name = os.path.basename(folder)
    stem = name[: -len(OUTPUT_SUFFIX)] if name.endswith(OUTPUT_SUFFIX) else ""
    parent = os.path.dirname(folder)
    if stem:
        for extension in VIDEO_EXTENSIONS:
            candidate = os.path.join(parent, stem + extension)
            if os.path.isfile(candidate):
                return stem, candidate
    logged = _video_in_log(folder)
    if logged:
        logged_stem = os.path.splitext(os.path.basename(logged))[0]
        if not stem or logged_stem == stem:
            return logged_stem, (os.path.abspath(logged) if os.path.isfile(logged) else None)
    return stem, None


def _video_in_log(folder: str) -> Optional[str]:
    try:
        with open(os.path.join(folder, _LOG_NAME), "r", encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                _, marker, rest = line.partition("] Video: ")
                if marker:
                    return rest.strip() or None
    except OSError:
        pass
    return None
