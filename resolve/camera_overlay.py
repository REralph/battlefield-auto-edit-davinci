"""
resolve/camera_overlay.py
----------------------------
Puts the video of the player over the gameplay in DaVinci Resolve.

The timeline open in Resolve is never changed. It is duplicated, and the camera goes on the top video track of the
copy, cut to match every piece of gameplay underneath. Two kinds of copy:

  long   the same shape as the timeline, camera in a corner
  short  vertical 1080x1920: the gameplay fills the height and is then zoomed out, camera in a corner

Tried out in Resolve 21 (tests/test_camera.py has a fake that behaves the same way): DuplicateTimeline() copies a
timeline, TimelineItem.GetSourceStartFrame() says where a piece starts inside its recording, and AppendToTimeline()
takes trackIndex / recordFrame / mediaType=1 (picture only) with an EXCLUSIVE endFrame. See data/camera.py for how
Pan and Tilt behave.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional

from data import camera
from resolve.resolve_controller import (
    ResolveCutError, create_cut_timeline, find_source_media_item, find_timeline_by_name, import_source_media_item,
)

LONG, SHORT = "long", "short"
_SCALE_FIT = 2                       # TimelineItem "Scaling": fit (resolve.SCALE_FIT)
_PICTURE_ONLY = 1                    # AppendToTimeline "mediaType"
_SUFFIX = re.compile(r" - (LONG|SHORT)( with camera)?( \(\d+\))?$")


class CameraOverlayError(Exception):
    """Why nothing was built, written to be shown to the user as it is."""


@dataclass
class OverlayResult:
    kind: str
    timeline_name: str
    gameplay_pieces: int = 0
    camera_pieces: int = 0                   # really on the camera track afterwards
    expected_camera_pieces: int = 0
    missing: List[str] = field(default_factory=list)   # recordings with no camera file
    outside: int = 0                         # pieces the camera recording does not reach
    retimed: int = 0                         # slowed or sped-up pieces: the camera runs at normal speed there
    not_set: int = 0                         # size / position changes Resolve refused
    skipped_seconds: float = 0.0             # death screen left off the front of a kill's Short


@dataclass
class _Piece:
    item: object
    track: int
    path: str


def _clip_path(item) -> str:
    """The file behind a timeline item ("" for titles, generators and the like)."""
    try:
        pool_item = item.GetMediaPoolItem()
        return (pool_item.GetClipProperty("File Path") or "") if pool_item is not None else ""
    except Exception:  # noqa: BLE001 - not a file clip
        return ""


def _pieces(timeline) -> List[_Piece]:
    found = []
    for track in range(1, int(timeline.GetTrackCount("video")) + 1):
        for item in timeline.GetItemListInTrack("video", track) or []:
            path = _clip_path(item)
            if os.path.splitext(path)[1].lower() in camera.VIDEO_EXTENSIONS:
                found.append(_Piece(item, track, path))
    return found


def _number(value, default: float = 0.0) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _resolution(pool_item) -> tuple:
    found = re.match(r"\s*(\d+)\s*x\s*(\d+)", str(pool_item.GetClipProperty("Resolution") or ""))
    return (int(found.group(1)), int(found.group(2))) if found else (1920, 1080)


def _duplicate(project, timeline, name: str):
    for attempt in range(1, 30):
        wanted = name if attempt == 1 else f"{name} ({attempt})"
        if find_timeline_by_name(project, wanted) is None:
            copy = timeline.DuplicateTimeline(wanted)
            if copy is not None:
                return copy, wanted
    raise CameraOverlayError("Resolve would not make a copy of the timeline.")


def _make_vertical(timeline) -> None:
    width, height = camera.SHORT_SIZE
    for key, value in (
        ("useCustomSettings", "1"), ("timelineResolutionWidth", str(width)),
        ("timelineResolutionHeight", str(height)), ("timelineInputResMismatchBehavior", "scaleToCrop"),
    ):
        timeline.SetSetting(key, value)
    if str(timeline.GetSetting("timelineResolutionWidth")) != str(width) \
            or str(timeline.GetSetting("timelineResolutionHeight")) != str(height):
        raise CameraOverlayError("Resolve would not turn the copy into a vertical (1080 x 1920) timeline.")


def _set(item, key: str, value) -> bool:
    try:
        return bool(item.SetProperty(key, value))
    except Exception:  # noqa: BLE001 - counted and reported
        return False


def _zoomed(item, key: str, zoom: float) -> float:
    """The Short's zoom on top of whatever zoom the piece already has (once: a piece already at it stays there)."""
    try:
        own = _number(item.GetProperty(key), 1.0) or 1.0
    except Exception:  # noqa: BLE001 - cannot be read: take it as not zoomed
        own = 1.0
    return own if abs(own - zoom) < 0.005 else own * zoom


def build_camera_timeline(
    project, kind: str, corner: str, size: float, camera_for: Callable[[str], Optional[str]],
    is_camera: Callable[[str], bool], lag_seconds: float = 0.0, gameplay_zoom: float = 1.0, copy_first: bool = True,
    keep_zoom: bool = False,
) -> OverlayResult:
    """Copies the timeline open in Resolve into a `kind` (LONG or SHORT) version with the camera on it.
    (`copy_first=False` lays it out in place: only for a timeline this app has just made itself.)
    `keep_zoom` is for an edit that already has zooms of its own: they are scaled by the Short's zoom, not replaced.

    `camera_for(recording)` gives the camera file for a recording (or None), `is_camera(path)` says whether a clip
    already on the timeline is camera footage. A SHORT is still made when there is no camera footage at all (the
    vertical, zoomed gameplay is useful on its own); a LONG version without it would be a plain copy, so that is
    refused."""
    timeline = project.GetCurrentTimeline()
    if timeline is None:
        raise CameraOverlayError("No timeline is open in Resolve. Open the one with your gameplay, then try again.")
    name = timeline.GetName()
    width = int(_number(timeline.GetSetting("timelineResolutionWidth")))
    height = int(_number(timeline.GetSetting("timelineResolutionHeight")))
    if kind == LONG and height > width:
        raise CameraOverlayError(f"\"{name}\" is vertical (a Short). Open your normal timeline for the long video.")

    gameplay = [piece for piece in _pieces(timeline) if not is_camera(piece.path)]
    if not gameplay:
        raise CameraOverlayError(f"There is no gameplay recording on \"{name}\". Open your gameplay timeline in Resolve.")
    base_track = min(piece.track for piece in gameplay)
    recordings = list(dict.fromkeys(piece.path for piece in gameplay if piece.track == base_track))
    files = {recording: camera_for(recording) for recording in recordings}
    missing = [os.path.basename(recording) for recording, found in files.items() if not found]
    if kind == LONG and len(missing) == len(recordings):
        raise CameraOverlayError(
            f"No camera footage found for {', '.join(missing)}. It should be in a folder called "
            f"\"{camera.CAMERA_FOLDER_NAME}\" beside your recordings, named like the recording (or choose it on this tab)."
        )

    # Everything that can fail on the camera files happens before the copy is made, so a failure leaves nothing behind.
    clips = {}
    for found in dict.fromkeys(path for path in files.values() if path):
        try:
            clips[found] = find_source_media_item(project, timeline, found) or import_source_media_item(project, found)
        except ResolveCutError as exc:
            raise CameraOverlayError(str(exc)) from exc

    if copy_first:
        wanted = f"{_SUFFIX.sub('', name)} - {kind.upper()}" + (" with camera" if clips else "")
        copy, used_name = _duplicate(project, timeline, wanted)
    else:
        copy, used_name = timeline, name
    if not project.SetCurrentTimeline(copy):
        raise CameraOverlayError(f"Resolve made \"{used_name}\" but would not open it.")
    result = OverlayResult(kind, used_name, missing=missing)

    old = [piece.item for piece in _pieces(copy) if is_camera(piece.path)]
    if old and not copy.DeleteClips(old, False):
        raise CameraOverlayError(f"Resolve would not remove the earlier camera clips from \"{used_name}\".")
    gameplay = [piece for piece in _pieces(copy) if not is_camera(piece.path)]
    if kind == SHORT:
        _make_vertical(copy)
        width, height = camera.SHORT_SIZE
        for piece in gameplay:
            for key in ("ZoomX", "ZoomY"):
                value = _zoomed(piece.item, key, gameplay_zoom) if keep_zoom else gameplay_zoom
                result.not_set += not _set(piece.item, key, value)
    base = [piece for piece in gameplay if piece.track == base_track]
    result.gameplay_pieces = len(base)
    if not clips:
        return result

    track = int(copy.GetTrackCount("video"))
    if track <= base_track or copy.GetItemListInTrack("video", track):
        if not copy.AddTrack("video"):
            raise CameraOverlayError(f"Resolve would not add a track for the camera to \"{used_name}\".")
        track = int(copy.GetTrackCount("video"))

    timeline_fps = _number(copy.GetSetting("timelineFrameRate"), 60.0) or 60.0
    infos, sizes = [], {}
    for piece in base:
        found = files.get(piece.path)
        if not found:
            continue
        clip = clips[found]
        recording = piece.item.GetMediaPoolItem()
        game_fps = _number(recording.GetClipProperty("FPS"), timeline_fps) or timeline_fps
        camera_fps = _number(clip.GetClipProperty("FPS"), timeline_fps) or timeline_fps
        camera_frames = int(_number(clip.GetClipProperty("Frames")))
        duration = int(piece.item.GetDuration())
        source_start = int(piece.item.GetSourceStartFrame())
        source_seconds = (int(piece.item.GetSourceEndFrame()) - source_start) / game_fps
        if abs(source_seconds - duration / timeline_fps) > 0.1:
            result.retimed += 1

        first = int(round((source_start / game_fps + lag_seconds) * camera_fps))
        length = int(round(duration / timeline_fps * camera_fps))
        record = int(piece.item.GetStart())
        if first < 0:                    # the camera had not started yet: leave that bit empty
            record += int(round(-first / camera_fps * timeline_fps))
            length += first
            first = 0
        if camera_frames:
            length = min(length, camera_frames - first)
        if length <= 0:
            result.outside += 1
            continue
        infos.append({
            "mediaPoolItem": clip, "startFrame": first, "endFrame": first + length, "mediaType": _PICTURE_ONLY,
            "trackIndex": track, "recordFrame": record,
        })
        sizes[record] = _resolution(clip)

    result.expected_camera_pieces = len(infos)
    if infos:
        media_pool = project.GetMediaPool()
        media_pool.AppendToTimeline(infos)
        there = {int(item.GetStart()) for item in copy.GetItemListInTrack("video", track) or []}
        for info in infos:                       # anything Resolve left out of the batch, one at a time
            if info["recordFrame"] not in there:
                media_pool.AppendToTimeline([info])

    margin = 0 if kind == SHORT else camera.LONG_MARGIN
    layout = camera.Layout(width, height, corner, size, margin)
    placed = copy.GetItemListInTrack("video", track) or []
    result.camera_pieces = len(placed)
    for item in placed:
        spot = camera.place(layout, *sizes.get(int(item.GetStart()), (1920, 1080)))
        result.not_set += sum(
            not _set(item, key, value) for key, value in (
                ("Scaling", _SCALE_FIT), ("ZoomX", spot.zoom), ("ZoomY", spot.zoom),
                ("Pan", spot.pan), ("Tilt", spot.tilt),
            )
        )
    return result


def build_short_from_recording(
    project, recording: str, first_frame: int, last_frame: int, name: str, corner: str, size: float,
    camera_for: Callable[[str], Optional[str]], is_camera: Callable[[str], bool], lag_seconds: float = 0.0,
    gameplay_zoom: float = 1.0,
) -> OverlayResult:
    """One stretch of a recording as a finished Short: a new timeline called `name` holding just those frames, made
    vertical, zoomed, with the camera on it. Nothing already in the project is changed."""
    found = camera_for(recording)
    try:
        if found:                     # taken into Resolve first, so a bad camera file leaves no half-made timeline
            find_source_media_item(project, None, found) or import_source_media_item(project, found)
        made = create_cut_timeline(project, project.GetCurrentTimeline(), recording, [(first_frame, last_frame)], name)
    except ResolveCutError as exc:
        raise CameraOverlayError(str(exc)) from exc
    current = project.GetCurrentTimeline()
    if current is None or current.GetName() != made.timeline_name:
        raise CameraOverlayError(f"Resolve made \"{made.timeline_name}\" but would not open it.")
    return build_camera_timeline(
        project, SHORT, corner, size, camera_for, is_camera, lag_seconds, gameplay_zoom, copy_first=False,
    )
