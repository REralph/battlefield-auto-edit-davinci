"""
resolve/project_link.py
--------------------------
Working from the project you already have open in Resolve instead of an uploaded video: what is on the open timeline,
the bookmarks on it, and saving what is between each pair from your edit as it is now.

The timeline you edit is never cut or retimed here. Saving a horizontal edit makes a vertical COPY of it (the same copy
MAKE SHORT WITH CAMERA makes) and renders from that; an edit that is already vertical is rendered as it looks.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Callable, Dict, List, Optional, Sequence, Tuple

from data import camera
from data.shorts import SINGLE
from resolve.camera_overlay import SHORT, CameraOverlayError, _number, _pieces, build_camera_timeline
from resolve.resolve_controller import ResolveRenderError, find_timeline_by_name, render_timeline_to_file
from resolve.short_export import (
    SHORTS_FOLDER, MarkerOutcome, SaveOutcome, bookmark_name, clear_markers, kind_of_marker, reset_render_settings,
    write_markers,
)

_UNSAFE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


@dataclass(frozen=True)
class Piece:
    """One stretch of a recording on the timeline."""
    path: str
    start: int                 # on the timeline, counted from the timeline's first frame
    frames: int
    source_start: int          # the recording's frame shown at `start`
    step: float = 1.0          # recording frames per timeline frame (not 1 when slowed or sped up)

    def source_at(self, frame: int) -> int:
        return int(round(self.source_start + (frame - self.start) * self.step))

    def place_of(self, source_frame: int) -> Optional[int]:
        along = int(round((source_frame - self.source_start) / self.step))
        return self.start + along if 0 <= along < self.frames else None


@dataclass(frozen=True)
class Link:
    """The timeline the tab is working from."""
    project: str
    timeline: str
    fps: float
    pieces: Tuple[Piece, ...]

    @property
    def frames(self) -> int:
        return max(piece.start + piece.frames for piece in self.pieces)

    @property
    def recordings(self) -> List[str]:
        return list(dict.fromkeys(piece.path for piece in self.pieces))

    @property
    def folder(self) -> str:
        """Where this edit's clips are saved: beside its (first) recording, in a folder named after the timeline."""
        name = _UNSAFE.sub("-", self.timeline).strip(" .") or "timeline"
        return os.path.join(os.path.dirname(os.path.abspath(self.recordings[0])), SHORTS_FOLDER, name)


@dataclass
class Bookmarked:
    """One clip as its two bookmarks say it is."""
    number: int
    first_frame: int           # on the timeline, counted from its first frame; both ends inclusive
    last_frame: int
    fps: float
    title: str
    detail: str = "Already on your timeline."
    kind: str = SINGLE                 # by the colour of its START bookmark: white, pink or purple

    @property
    def start_seconds(self) -> float:
        return self.first_frame / self.fps

    @property
    def end_seconds(self) -> float:
        return (self.last_frame + 1) / self.fps

    @property
    def seconds(self) -> float:
        return (self.last_frame - self.first_frame + 1) / self.fps


def read_link(project, is_camera: Callable[[str], bool]) -> Link:
    """What is on the timeline open in Resolve. Raises CameraOverlayError when there is nothing to work from."""
    timeline = project.GetCurrentTimeline()
    if timeline is None:
        raise CameraOverlayError("No timeline is open in Resolve. Open the one you are editing, then try again.")
    name = timeline.GetName()
    gameplay = [found for found in _pieces(timeline) if not is_camera(found.path)]
    if not gameplay:
        raise CameraOverlayError(f"There is no video on \"{name}\". Open the timeline you are editing in Resolve.")
    base_track = min(found.track for found in gameplay)
    fps = _number(timeline.GetSetting("timelineFrameRate"), 60.0) or 60.0
    origin = int(timeline.GetStartFrame())

    pieces, gone = [], []
    for found in (found for found in gameplay if found.track == base_track):
        if not os.path.isfile(found.path):
            gone.append(os.path.basename(found.path))
            continue
        item = found.item
        rate = _number(item.GetMediaPoolItem().GetClipProperty("FPS"), fps) or fps
        frames, source = int(item.GetDuration()), int(item.GetSourceStartFrame())
        used = int(item.GetSourceEndFrame()) - source
        step = rate / fps
        if frames > 0 and abs(used / rate - frames / fps) > 0.1:      # slowed or sped up
            step = used / frames
        if frames > 0 and step > 0:
            pieces.append(Piece(found.path, int(item.GetStart()) - origin, frames, source, step))
    if not pieces:
        raise CameraOverlayError(
            f"The recording on \"{name}\" is not where Resolve says it is ({', '.join(dict.fromkeys(gone))}).")
    return Link(project.GetName(), name, fps, tuple(sorted(pieces, key=lambda piece: piece.start)))


def kills_on_timeline(link: Link, kill_frames: Dict[str, Sequence[int]]) -> List[int]:
    """Where on the timeline each kill shows. `kill_frames` is, per recording, the frames kills are at in it; kills in
    footage that was cut out are not there."""
    found = set()
    for piece in link.pieces:
        for source in kill_frames.get(piece.path, ()):
            spot = piece.place_of(source)
            if spot is not None:
                found.add(spot)
    return sorted(found)


def stretches(link: Link, path: str, pad: int = 30) -> List[Tuple[int, int]]:
    """The parts of a recording that are on the timeline, as (first, last) frames, overlapping ones joined."""
    wanted = sorted(
        (max(0, piece.source_start - pad), piece.source_at(piece.start + piece.frames - 1) + pad)
        for piece in link.pieces if piece.path == path
    )
    joined: List[Tuple[int, int]] = []
    for first, last in wanted:
        if joined and first <= joined[-1][1] + 1:
            joined[-1] = (joined[-1][0], max(joined[-1][1], last))
        else:
            joined.append((first, last))
    return joined


# ----------------------------------------------------------------------
# The bookmarks
# ----------------------------------------------------------------------
def _linked(project, link: Link):
    """The connected timeline, opened if another one is on screen."""
    if project.GetName() != link.project:
        raise CameraOverlayError(
            f"Resolve now has the project \"{project.GetName()}\" open, not \"{link.project}\". Press "
            "USE THE PROJECT I HAVE OPEN to switch to it.")
    timeline = project.GetCurrentTimeline()
    if timeline is None or timeline.GetName() != link.timeline:
        timeline = find_timeline_by_name(project, link.timeline)
        if timeline is None:
            raise CameraOverlayError(
                f"\"{link.timeline}\" is no longer in the project. Press USE THE PROJECT I HAVE OPEN again.")
        project.SetCurrentTimeline(timeline)
    return timeline


def _moved(timeline, link: Link) -> bool:
    """Has any of the footage the clips were found in been cut or moved since it was read?"""
    origin = int(timeline.GetStartFrame())
    now = {
        (found.path, int(found.item.GetStart()) - origin, int(found.item.GetDuration()),
         int(found.item.GetSourceStartFrame()))
        for found in _pieces(timeline)
    }
    return any((piece.path, piece.start, piece.frames, piece.source_start) not in now for piece in link.pieces)


def place_timeline_markers(project, link: Link, clips: Sequence) -> MarkerOutcome:
    """A START and END bookmark for every clip on the connected timeline, replacing the earlier ones."""
    timeline = _linked(project, link)
    if _moved(timeline, link):
        raise CameraOverlayError(
            f"\"{link.timeline}\" has been edited since CREATE BOOKMARKS, so they would land in the wrong places. "
            "Press CREATE BOOKMARKS again.")
    _removed, taken = clear_markers(timeline)
    return write_markers(timeline, clips, taken, lambda frame: frame if 0 <= frame < link.frames else None)


def read_bookmarks(timeline, fps: float) -> Tuple[List[Bookmarked], List[str]]:
    """(the clips the bookmarks on `timeline` mark out, what is wrong with any that do not pair up). Bookmarks moved by
    hand, or added by hand as "SHORT 7 START" and "SHORT 7 END", count like the app's own."""
    ends: Dict[int, Dict[str, Tuple[int, str, dict]]] = {}
    for frame, marker in dict(timeline.GetMarkers() or {}).items():
        named = bookmark_name(marker)
        if named:
            number, end, title = named
            ends.setdefault(number, {})[end] = (int(frame), title, marker)
    clips, wrong = [], []
    for number in sorted(ends):
        pair = ends[number]
        if len(pair) < 2:
            missing = "END" if "START" in pair else "START"
            wrong.append(f"SHORT {number} has no {missing} bookmark, so it was left out.")
            continue
        first, last = sorted((pair["START"][0], pair["END"][0]))
        if last <= first:
            wrong.append(f"SHORT {number} starts and ends in the same place, so it was left out.")
            continue
        clips.append(Bookmarked(
            number, first, last, fps, pair["START"][1] or f"Clip {number}",
            kind=kind_of_marker(pair["START"][2], (last - first + 1) / fps)))
    return clips, wrong


def timecode(frame: int, fps: float) -> str:
    rate = max(1, int(round(fps)))
    seconds, frames = divmod(max(0, int(frame)), rate)
    return f"{seconds // 3600:02d}:{seconds // 60 % 60:02d}:{seconds % 60:02d}:{frames:02d}"


def go_to(project, link: Link, spot: int) -> str:
    """Puts Resolve's playhead on `spot` of the connected timeline, and says where that is."""
    timeline = _linked(project, link)
    where = timecode(int(timeline.GetStartFrame()) + spot, link.fps)
    if not timeline.SetCurrentTimecode(where):
        raise CameraOverlayError("Resolve would not move the playhead. Open the Edit or Cut page and try again.")
    return where


# ----------------------------------------------------------------------
# Saving
# ----------------------------------------------------------------------
def save_timeline_clips(
    project, link: Link, corner: str, size: float, camera_for: Callable[[str], Optional[str]],
    is_camera: Callable[[str], bool], lag_seconds: float, zoom: float,
    on_progress: Optional[Callable[[int, int, float], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> SaveOutcome:
    """Renders what is between each pair of bookmarks on the connected timeline, as it looks now."""
    timeline = _linked(project, link)
    marked, wrong = read_bookmarks(timeline, link.fps)
    if not marked:
        raise CameraOverlayError(" ".join(wrong) or (
            f"There are no bookmarks on \"{link.timeline}\" yet. Press CREATE BOOKMARKS, then SEND TO RESOLVE."))
    outcome = SaveOutcome(link.folder, wanted=len(marked), notes=wrong)
    width = _number(timeline.GetSetting("timelineResolutionWidth"))
    height = _number(timeline.GetSetting("timelineResolutionHeight"))
    stem = os.path.basename(link.folder)
    try:
        source = timeline
        if height <= width:
            outcome.without_camera = not any(camera_for(recording) for recording in link.recordings)
            built = build_camera_timeline(
                project, SHORT, corner, size, camera_for, is_camera, lag_seconds, zoom, keep_zoom=True)
            source = find_timeline_by_name(project, built.timeline_name)
            outcome.copy_name = built.timeline_name
        origin = int(source.GetStartFrame())
        for index, clip in enumerate(marked):
            if should_cancel is not None and should_cancel():
                outcome.problem = "Stopped."
                break
            if on_progress is not None:
                on_progress(index, len(marked), 0.0)
            rendered = render_timeline_to_file(
                project, source, outcome.folder, f"{stem} - SHORT {clip.number:02d}", size=camera.SHORT_SIZE,
                marks=(origin + clip.first_frame, origin + clip.last_frame), should_cancel=should_cancel,
                on_progress=None if on_progress is None else
                (lambda percent, _status, index=index: on_progress(index, len(marked), percent)),
            )
            outcome.files.append(rendered.path)
    except (CameraOverlayError, ResolveRenderError) as exc:
        outcome.problem = str(exc)
    finally:
        project.SetCurrentTimeline(timeline)
        reset_render_settings(project, timeline)
    return outcome
