"""
resolve/short_export.py
--------------------------
The Short clips in DaVinci Resolve: two bookmarks round each one on the timeline you have open, and every clip
rendered to its own vertical video file. The colour says which kind it is (data/shorts.py): a kill on its own is white,
kills together are pink, a kill streak is purple. Resolve has no white marker colour; "Cream" is its palest.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Sequence

from data import camera
from data.shorts import MULTI, MULTI_LONGEST, SINGLE, STREAK
from resolve.camera_overlay import CameraOverlayError, _pieces, build_short_from_recording
from resolve.resolve_controller import ResolveRenderError, find_timeline_by_name, render_timeline_to_file

MARKER_COLOURS = {SINGLE: "Cream", MULTI: "Pink", STREAK: "Purple"}
_KIND_OF = {colour: kind for kind, colour in MARKER_COLOURS.items()}
MARKER_TAG = "bf5short"          # how this app knows its own bookmarks again
SHORTS_FOLDER = "Shorts"
_NAMED = re.compile(r"^\s*SHORT\s+(\d+)\s+(START|END)\b\s*(?:\((.*)\))?", re.IGNORECASE)


@dataclass
class MarkerOutcome:
    added: int                   # really on the timeline, read back
    wanted: int
    off_timeline: int = 0        # clip ends whose footage is not on this timeline
    timeline_name: str = ""


@dataclass
class SaveOutcome:
    folder: str
    files: List[str] = field(default_factory=list)
    wanted: int = 0
    problem: str = ""            # why it stopped, if it did
    without_camera: bool = False
    copy_name: str = ""          # the vertical copy of your edit the clips were rendered from, if one was made
    notes: List[str] = field(default_factory=list)   # bookmarks that could not be used


def shorts_folder(recording: str) -> str:
    stem = os.path.splitext(os.path.basename(recording))[0]
    return os.path.join(os.path.dirname(os.path.abspath(recording)), SHORTS_FOLDER, stem)


def _same_file(first: str, second: str) -> bool:
    return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))


def _float(value, default: float) -> float:
    try:
        return float(value) or default
    except (TypeError, ValueError):
        return default


def _place_of(pieces, frame: int, recording_fps: float, timeline_fps: float, timeline_start: int) -> Optional[int]:
    """Where `frame` of the recording sits on the timeline, counted from the timeline's first frame."""
    for piece in pieces:
        along = int(round((frame - int(piece.item.GetSourceStartFrame())) * timeline_fps / recording_fps))
        if 0 <= along < int(piece.item.GetDuration()):
            return int(piece.item.GetStart()) - timeline_start + along
    return None


def place_markers(project, recording: str, clips: Sequence, recording_fps: float) -> MarkerOutcome:
    """A START and END bookmark for every clip on the timeline open in Resolve, coloured by kind. The ones put there
    before are replaced; other markers are left alone. Raises CameraOverlayError when there is nowhere to put them."""
    timeline = project.GetCurrentTimeline()
    if timeline is None:
        raise CameraOverlayError("No timeline is open in Resolve. Open the one with your recording, then try again.")
    pieces = [piece for piece in _pieces(timeline) if _same_file(piece.path, recording)]
    if not pieces:
        raise CameraOverlayError(
            f"\"{timeline.GetName()}\" does not have {os.path.basename(recording)} on it. Open the timeline of that "
            f"recording in Resolve, then try again."
        )
    timeline_fps = _float(timeline.GetSetting("timelineFrameRate"), recording_fps)
    start = int(timeline.GetStartFrame())
    _removed, taken = clear_markers(timeline)
    return write_markers(
        timeline, clips, taken, lambda frame: _place_of(pieces, frame, recording_fps, timeline_fps, start))


def kind_of_marker(marker, seconds: float) -> str:
    """Which kind of clip a bookmark says it starts, by its colour (so changing the colour in Resolve moves the clip
    to another row). A colour that is none of ours: a clip longer than a multi kill can be is a streak."""
    found = _KIND_OF.get(str((marker or {}).get("color", "")))
    return found or (STREAK if seconds > MULTI_LONGEST else SINGLE)


def bookmark_name(marker) -> Optional[tuple]:
    """(clip number, "START" or "END", title) if this marker is one end of a Short, else None."""
    marker = marker or {}
    found = _NAMED.match(str(marker.get("name", "")))
    if found:
        return int(found.group(1)), found.group(2).upper(), found.group(3) or ""
    tag = str(marker.get("customData", "")).split(":")          # renamed by hand: the app's own tag still says
    if len(tag) == 3 and tag[0] == MARKER_TAG and tag[1].isdigit() and tag[2] in ("start", "end"):
        return int(tag[1]), tag[2].upper(), ""
    return None


def clear_markers(timeline) -> tuple:
    """Takes our bookmarks off `timeline`, leaving every other marker. (how many went, frames still in use)."""
    removed, taken = 0, set()
    for frame, marker in dict(timeline.GetMarkers() or {}).items():
        if bookmark_name(marker):
            timeline.DeleteMarkerAtFrame(frame)
            removed += 1
        else:
            taken.add(int(frame))
    return removed, taken


def remove_markers(project) -> tuple:
    """Takes our bookmarks off the timeline open in Resolve. (how many went, that timeline's name)."""
    timeline = project.GetCurrentTimeline()
    if timeline is None:
        raise CameraOverlayError("No timeline is open in Resolve.")
    return clear_markers(timeline)[0], timeline.GetName()


def write_markers(timeline, clips: Sequence, taken: set, place: Callable[[int], Optional[int]]) -> MarkerOutcome:
    """Each clip's two bookmarks. `place` turns a clip's frame into a frame of this timeline (None: not on it)."""
    outcome = MarkerOutcome(0, 2 * len(clips), timeline_name=timeline.GetName())
    for clip in clips:
        for end, frame in (("START", clip.first_frame), ("END", clip.last_frame)):
            spot = place(frame)
            if spot is None:
                outcome.off_timeline += 1
                continue
            while spot in taken:          # one marker to a frame: clips that start together sit side by side
                spot += 1
            taken.add(spot)
            timeline.AddMarker(
                spot, MARKER_COLOURS[clip.kind], f"SHORT {clip.number} {end} ({clip.title})", clip.detail, 1,
                f"{MARKER_TAG}:{clip.number}:{end.lower()}",
            )
    outcome.added = sum(1 for marker in (timeline.GetMarkers() or {}).values() if bookmark_name(marker))
    return outcome


def save_clips(
    project, recording: str, clips: Sequence, folder: str, corner: str, size: float,
    camera_for: Callable[[str], Optional[str]], is_camera: Callable[[str], bool], lag_seconds: float, zoom: float,
    on_progress: Optional[Callable[[int, int, float], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> SaveOutcome:
    """Each clip as a vertical Short (your zoom, your camera where there is footage of you) rendered into `folder`.
    Each is also left in the project as a timeline, so it can be adjusted; the timeline you had open is reopened."""
    outcome = SaveOutcome(folder, wanted=len(clips))
    stem = os.path.splitext(os.path.basename(recording))[0]
    before = project.GetCurrentTimeline()
    outcome.without_camera = not camera_for(recording)
    try:
        for index, clip in enumerate(clips):
            if should_cancel is not None and should_cancel():
                outcome.problem = "Stopped."
                break
            name = f"{stem} - SHORT {clip.number:02d}"
            if on_progress is not None:
                on_progress(index, len(clips), 0.0)
            built = build_short_from_recording(
                project, recording, clip.first_frame, clip.last_frame, name, corner, size, camera_for, is_camera,
                lag_seconds, zoom)
            timeline = find_timeline_by_name(project, built.timeline_name)
            rendered = render_timeline_to_file(
                project, timeline, folder, name, size=camera.SHORT_SIZE, should_cancel=should_cancel,
                on_progress=None if on_progress is None else
                (lambda percent, _status, index=index: on_progress(index, len(clips), percent)),
            )
            outcome.files.append(rendered.path)
    except (CameraOverlayError, ResolveRenderError) as exc:
        outcome.problem = str(exc)
    finally:
        if before is not None:
            project.SetCurrentTimeline(before)
            reset_render_settings(project, before)
    return outcome


def reset_render_settings(project, timeline) -> None:
    """The Deliver page was set to a vertical picture (and maybe part of a timeline) for the Shorts: put it back."""
    try:
        width = int(timeline.GetSetting("timelineResolutionWidth"))
        height = int(timeline.GetSetting("timelineResolutionHeight"))
        project.SetRenderSettings({"FormatWidth": width, "FormatHeight": height, "SelectAllFrames": True})
    except Exception:  # noqa: BLE001 - only tidying up
        pass
