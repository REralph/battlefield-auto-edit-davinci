"""
video/dead_air.py
--------------------
Plans the removal of dead air -- stretches of a recording with no bookmarked kill in them -- and the
seamless cuts that remove it.

    kill ........ long quiet gap ........ kill
    [kill][keep a little after] ✂ ✂ [keep a little before][kill]

Two consecutive kills whose bookmarks are `min_gap_seconds` apart or less are never cut apart. When
they are further apart, everything except `keep_after_seconds` after the first kill and
`keep_before_seconds` before the next one is removable. If a reload follows the first kill
(video/reload_finder.py reads the ammo counter), nothing is removed before it is done. The exact cut points are
then chosen by video/seam_finder.py so the camera keeps doing the same thing across the join (turning left stays
turning left). Optionally the stretch before the very first kill and after the very last one is trimmed too (no join
to match there).

The plan is pure data (frame indices); nothing is written or modified. resolve/resolve_controller.py
turns the kept segments into a NEW timeline, and `write_cut_list()` records them in files.
"""

from __future__ import annotations

import csv
import math
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field
from typing import Callable, List, Optional, Tuple

import cv2

from data.config import EDIT_KEEP_RANGE, EDIT_MIN_GAP_RANGE, EDIT_SEARCH_RANGE, AppConfig
from data.detection import Event, format_seconds
from video.reload_finder import find_reload
from video.seam_finder import SeamChoice, find_seam

# Bounds for the settings (also what the EDIT page clamps its fields to) live in data/config.py.
MIN_GAP_RANGE = EDIT_MIN_GAP_RANGE
KEEP_RANGE = EDIT_KEEP_RANGE
SEARCH_RANGE = EDIT_SEARCH_RANGE
MIN_REMOVED_SECONDS = 2.0          # a cut that would remove less than this isn't worth making
SLIDE_RESERVE_SECONDS = 1.0        # the seam may slide inwards, but always leaves at least this much removed
GOOD_ENOUGH_QUALITY = 50           # below this match %, the search is widened once
WIDEN_FACTOR = 3.0                 # ... to this many times the normal search width
MAX_SEARCH_SECONDS = 20.0
SEAM_WORKERS = 4                   # gaps matched at the same time
RELOAD_LEAD_SECONDS = 3.0          # the ammo counter is read from this long before a kill ...
RELOAD_WAIT_SECONDS = 20.0         # ... until this long after it (longer if more than this is kept anyway)
RELOAD_SETTLE_SECONDS = 0.8        # the cut may start this long after the counter shows the new number


@dataclass
class CutSettings:
    min_gap_seconds: float = 15.0      # bookmarks this far apart or closer: the whole stretch is kept
    keep_after_seconds: float = 3.0    # always keep this much after a kill ends
    keep_before_seconds: float = 4.0   # always keep this much before the next kill starts
    search_seconds: float = 6.0        # how far a cut may slide to find a seamless join
    trim_start: bool = True            # also drop the footage before the first kill
    trim_end: bool = True              # ... and after the last kill
    after_reload: bool = True          # a cut after a kill waits for the reload that follows it

    @staticmethod
    def from_config(config: AppConfig) -> "CutSettings":
        return CutSettings(
            min_gap_seconds=config.edit_min_gap_seconds, keep_after_seconds=config.edit_keep_after_seconds,
            keep_before_seconds=config.edit_keep_before_seconds, search_seconds=config.edit_search_seconds,
            trim_start=config.edit_trim_start, trim_end=config.edit_trim_end, after_reload=config.edit_after_reload,
        ).clamped()

    def store_in(self, config: AppConfig) -> None:
        config.edit_min_gap_seconds = self.min_gap_seconds
        config.edit_keep_after_seconds = self.keep_after_seconds
        config.edit_keep_before_seconds = self.keep_before_seconds
        config.edit_search_seconds = self.search_seconds
        config.edit_trim_start = self.trim_start
        config.edit_trim_end = self.trim_end
        config.edit_after_reload = self.after_reload

    def clamped(self) -> "CutSettings":
        def clamp(value: float, bounds: Tuple[float, float], default: float) -> float:
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                return default
            return min(max(float(value), bounds[0]), bounds[1])

        defaults = CutSettings()
        return CutSettings(
            min_gap_seconds=clamp(self.min_gap_seconds, MIN_GAP_RANGE, defaults.min_gap_seconds),
            keep_after_seconds=clamp(self.keep_after_seconds, KEEP_RANGE, defaults.keep_after_seconds),
            keep_before_seconds=clamp(self.keep_before_seconds, KEEP_RANGE, defaults.keep_before_seconds),
            search_seconds=clamp(self.search_seconds, SEARCH_RANGE, defaults.search_seconds),
            trim_start=bool(self.trim_start), trim_end=bool(self.trim_end), after_reload=bool(self.after_reload),
        )


@dataclass
class Cut:
    """One stretch of footage to remove: frames removed_first..removed_last inclusive."""
    number: int
    kind: str                       # "gap" (between two kills), "start" or "end"
    after_event: Optional[int]      # event_number of the kill before it (None for "start")
    before_event: Optional[int]     # event_number of the kill after it (None for "end")
    removed_first: int
    removed_last: int
    fps: float
    seam: Optional[SeamChoice] = None
    enabled: bool = True
    reload_seconds: Optional[float] = None     # when the reload after the earlier kill showed, if one was seen

    @property
    def removed_frames(self) -> int:
        return self.removed_last - self.removed_first + 1

    @property
    def removed_seconds(self) -> float:
        return self.removed_frames / self.fps

    @property
    def start_seconds(self) -> float:
        return self.removed_first / self.fps

    @property
    def end_seconds(self) -> float:
        return (self.removed_last + 1) / self.fps

    @property
    def title(self) -> str:
        if self.kind == "start":
            return f"Before the first kill (#{self.before_event})"
        if self.kind == "end":
            return f"After the last kill (#{self.after_event})"
        return f"Between kill #{self.after_event} and kill #{self.before_event}"

    @property
    def reload_text(self) -> str:
        return "" if self.reload_seconds is None else f"reload seen at {format_seconds(self.reload_seconds)}"

    @property
    def seam_text(self) -> str:
        if self.kind != "gap":
            return "straight trim (nothing to join)"
        if self.seam is None:
            return "no seam match found — plain cut"
        if not self.seam.searched:
            return f"plain cut — gap too short to search ({self.seam.description})"
        return f"{self.seam.description} · match {self.seam.quality}%"


@dataclass
class CutPlan:
    video_path: str
    fps: float
    frame_count: int
    settings: CutSettings
    cuts: List[Cut] = field(default_factory=list)
    cancelled: bool = False

    @property
    def active_cuts(self) -> List[Cut]:
        return sorted((c for c in self.cuts if c.enabled), key=lambda c: c.removed_first)

    def keep_segments(self) -> List[Tuple[int, int]]:
        """The footage that stays, as inclusive (first_frame, last_frame) pairs in order."""
        segments: List[Tuple[int, int]] = []
        cursor = 0
        for cut in self.active_cuts:
            if cut.removed_first - 1 >= cursor:
                segments.append((cursor, cut.removed_first - 1))
            cursor = max(cursor, cut.removed_last + 1)
        if cursor <= self.frame_count - 1:
            segments.append((cursor, self.frame_count - 1))
        return segments

    def split_segments(self) -> List[Tuple[int, int, bool]]:
        """The WHOLE recording cut into consecutive pieces at every active cut: (first_frame, last_frame, is_quiet),
        in order and with nothing missing -- what the timeline looks like after pressing Ctrl+B at each point, before
        anything is deleted."""
        pieces: List[Tuple[int, int, bool]] = []
        cursor = 0
        for cut in self.active_cuts:
            first, last = max(cursor, cut.removed_first), min(self.frame_count - 1, cut.removed_last)
            if last < first:
                continue
            if first > cursor:
                pieces.append((cursor, first - 1, False))
            pieces.append((first, last, True))
            cursor = last + 1
        if cursor <= self.frame_count - 1:
            pieces.append((cursor, self.frame_count - 1, False))
        return pieces

    @property
    def original_seconds(self) -> float:
        return self.frame_count / self.fps

    @property
    def removed_seconds(self) -> float:
        return sum(c.removed_seconds for c in self.active_cuts)

    @property
    def new_seconds(self) -> float:
        return max(0.0, self.original_seconds - self.removed_seconds)


# ----------------------------------------------------------------------
def _event_end_seconds(event: Event) -> float:
    end = event.event_end_seconds if event.event_end_seconds is not None else event.timestamp_seconds
    return max(end, event.timestamp_seconds)


def plan_cuts(
    events: List[Event], video_path: str, fps: float, frame_count: int, settings: CutSettings,
    progress: Optional[Callable[[int, int, str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> CutPlan:
    """Builds the cut plan. `progress(done, total, message)` is called as gaps are examined (this reads
    footage around each gap to find the seams, so it can take a while on a long recording). Returns a plan
    with whatever was finished if `should_cancel()` turns True; the caller decides what to do with it."""
    settings = settings.clamped()
    plan = CutPlan(video_path=video_path, fps=fps, frame_count=frame_count, settings=settings)
    if fps <= 0 or frame_count <= 0 or not events:
        return plan

    ordered = sorted(events, key=lambda e: e.timestamp_seconds)
    duration = frame_count / fps

    def frame_of(seconds: float) -> int:
        return int(round(seconds * fps))

    # ---- which stretches qualify, before touching any footage ----
    wanted: List[Tuple[str, Optional[Event], Optional[Event], int, int]] = []   # kind, after, before, first, last
    first = ordered[0]
    if settings.trim_start and first.timestamp_seconds >= settings.min_gap_seconds:
        last_removed = frame_of(first.timestamp_seconds - settings.keep_before_seconds) - 1
        if last_removed >= 0 and (last_removed + 1) / fps >= MIN_REMOVED_SECONDS:
            wanted.append(("start", None, first, 0, last_removed))
    for earlier, later in zip(ordered, ordered[1:]):
        if later.timestamp_seconds - earlier.timestamp_seconds <= settings.min_gap_seconds + 1e-6:
            continue                                      # kills close together: keep the whole stretch
        gap_start, gap_end = _event_end_seconds(earlier), later.timestamp_seconds
        removable_first = frame_of(gap_start + settings.keep_after_seconds)
        removable_last = frame_of(gap_end - settings.keep_before_seconds) - 1
        if (removable_last - removable_first + 1) / fps >= MIN_REMOVED_SECONDS:
            wanted.append(("gap", earlier, later, removable_first, removable_last))
    last = ordered[-1]
    tail_start = _event_end_seconds(last)
    if settings.trim_end and duration - tail_start >= settings.min_gap_seconds:
        first_removed = frame_of(tail_start + settings.keep_after_seconds)
        if first_removed <= frame_count - 1 and (frame_count - first_removed) / fps >= MIN_REMOVED_SECONDS:
            wanted.append(("end", last, None, first_removed, frame_count - 1))

    if not wanted:
        return plan

    cuts: List[Cut] = [
        Cut(
            number=index + 1, kind=kind,
            after_event=earlier.event_number if earlier else None,
            before_event=later.event_number if later else None,
            removed_first=removable_first, removed_last=removable_last, fps=fps,
        )
        for index, (kind, earlier, later, removable_first, removable_last) in enumerate(wanted)
    ]
    plan.cuts = cuts
    gap_cuts = [cut for cut in cuts if cut.kind == "gap"]
    if not gap_cuts:
        if progress is not None:
            progress(len(cuts), len(cuts), "Done")
        return plan

    # Each gap is independent and reading footage releases the GIL, so a few gaps are matched at once.
    done = len(cuts) - len(gap_cuts)
    if progress is not None:
        progress(done, len(cuts), f"Matching {len(gap_cuts)} cut(s)...")
    workers = max(1, min(SEAM_WORKERS, os.cpu_count() or 1, len(gap_cuts)))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(_match_gap, cut, wanted[cut.number - 1][1], video_path, fps, settings, should_cancel)
            for cut in gap_cuts
        ]
        for future in as_completed(futures):
            future.result()
            done += 1
            if progress is not None:
                progress(done, len(cuts), f"Matched {done - (len(cuts) - len(gap_cuts))} of {len(gap_cuts)} cuts...")
    plan.cancelled = bool(should_cancel is not None and should_cancel())
    return plan


def _match_gap(cut: Cut, kill: Event, video_path: str, fps: float, settings: CutSettings, should_cancel) -> Cut:
    """One worker's job: open its own reader, wait out a reload after `kill` (the one before the gap) and find
    the seam for the gap."""
    if should_cancel is not None and should_cancel():
        return cut
    capture = cv2.VideoCapture(video_path)
    try:
        if capture.isOpened():
            if settings.after_reload:
                _after_reload(cut, kill, capture, fps, settings, should_cancel)
            _with_seam(cut, capture, fps, settings, should_cancel)
    finally:
        capture.release()
    return cut


def _after_reload(cut: Cut, kill: Event, capture, fps: float, settings: CutSettings, should_cancel) -> Cut:
    """Looks for the first reload that follows `kill` and moves the start of the cut past it, so the footage keeps
    the whole reload and the join is looked for afterwards. The cut only ever starts later, never earlier, and is
    left alone if so little would remain that it isn't worth making."""
    ended = int(round(_event_end_seconds(kill) * fps))
    wait = max(RELOAD_WAIT_SECONDS, settings.keep_after_seconds + settings.search_seconds)
    found = find_reload(
        capture, fps, int(round((kill.timestamp_seconds - RELOAD_LEAD_SECONDS) * fps)),
        min(cut.removed_last, ended + int(round(wait * fps))), not_before=ended, should_cancel=should_cancel,
    )
    if found is None:
        return cut
    cut.reload_seconds = found / fps
    settled = found + int(round(RELOAD_SETTLE_SECONDS * fps))
    if settled > cut.removed_first and (cut.removed_last - settled + 1) / fps >= MIN_REMOVED_SECONDS:
        cut.removed_first = settled
    return cut


def _with_seam(cut: Cut, capture, fps: float, settings: CutSettings, should_cancel) -> Cut:
    """Slides the cut's two ends inwards (never outwards: the footage around the kills stays) to the
    best-matching pair of frames, if the stretch is long enough to leave room to slide."""
    total = cut.removed_frames
    reserve = int(round(SLIDE_RESERVE_SECONDS * fps))
    room = max(0, (total - reserve) // 2)                       # the most each end can slide, together leaving `reserve`
    first_try = min(int(round(settings.search_seconds * fps)), room)
    if first_try < int(round(0.5 * fps)):
        return cut
    seam = find_seam(capture, fps, cut.removed_first, cut.removed_last, first_try, should_cancel)
    # Not a convincing join (or none at all, e.g. the footage after the kill is a death screen)? Look wider
    # before settling: a better join is worth keeping a few more seconds of footage.
    wider = min(int(round(min(settings.search_seconds * WIDEN_FACTOR, MAX_SEARCH_SECONDS) * fps)), room)
    if (seam is None or seam.quality < GOOD_ENOUGH_QUALITY) and wider > first_try * 1.2             and not (should_cancel is not None and should_cancel()):
        second = find_seam(capture, fps, cut.removed_first, cut.removed_last, wider, should_cancel)
        if second is not None and (seam is None or second.total_cost < seam.total_cost):
            seam = second
    if seam is None:
        return cut
    cut.removed_first = seam.last_kept_frame + 1
    cut.removed_last = seam.first_kept_frame - 1
    cut.seam = seam
    return cut


# ----------------------------------------------------------------------
# Records
# ----------------------------------------------------------------------
def cut_list_rows(plan: CutPlan) -> List[dict]:
    rows = []
    for cut in plan.active_cuts:
        rows.append({
            "cut": cut.number, "kind": cut.kind, "between": cut.title,
            "remove_from": format_seconds(cut.start_seconds), "remove_to": format_seconds(cut.end_seconds),
            "removed_seconds": round(cut.removed_seconds, 3),
            "first_removed_frame": cut.removed_first, "last_removed_frame": cut.removed_last,
            "seam": cut.seam_text, "reload": cut.reload_text,
        })
    return rows


def write_cut_list(plan: CutPlan, output_dir: str) -> Tuple[str, str]:
    """Writes cut_list.csv (what was removed) and cut_plan.json (settings + the kept segments, enough to
    rebuild the edit by hand) into `output_dir`. Returns the two paths. Raises OSError on failure."""
    from data.safe_io import atomic_write_json

    os.makedirs(output_dir, exist_ok=True)
    csv_path = os.path.join(output_dir, "cut_list.csv")
    rows = cut_list_rows(plan)
    columns = list(rows[0].keys()) if rows else ["cut", "kind", "between", "remove_from", "remove_to", "removed_seconds"]
    with open(csv_path, "w", newline="", encoding="utf-8") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns)
        writer.writeheader()
        writer.writerows(rows)

    segments = plan.keep_segments()
    atomic_write_json(os.path.join(output_dir, "cut_plan.json"), {
        "video": plan.video_path, "fps": plan.fps, "frame_count": plan.frame_count,
        "settings": asdict(plan.settings),
        "original_seconds": round(plan.original_seconds, 3), "new_seconds": round(plan.new_seconds, 3),
        "removed_seconds": round(plan.removed_seconds, 3),
        "keep_segments": [
            {"first_frame": a, "last_frame": b, "start": format_seconds(a / plan.fps), "end": format_seconds((b + 1) / plan.fps)}
            for a, b in segments
        ],
        "cuts": rows,
    })
    return csv_path, os.path.join(output_dir, "cut_plan.json")


# ----------------------------------------------------------------------
# A short look at a join, for the EDIT page's preview
# ----------------------------------------------------------------------
def read_seam_frames(
    video_path: str, last_kept_frame: int, first_kept_frame: int, fps: float,
    seconds: float = 1.0, max_width: int = 480,
) -> Tuple[list, int]:
    """The footage around a join as small BGR frames: `seconds` leading up to the last kept frame, then
    `seconds` from the first kept frame on. Returns (frames, split) where frames[:split] is the first piece
    and frames[split:] the second -- played in a row it IS the cut. Every other frame at 60 fps is plenty."""
    stride = max(1, int(round(fps / 30.0))) if fps > 0 else 1
    count = max(2, int(seconds * fps))
    capture = cv2.VideoCapture(video_path)
    frames: list = []
    split = 0
    try:
        if not capture.isOpened():
            return [], 0
        for part, (first, last) in enumerate(((last_kept_frame - count + 1, last_kept_frame), (first_kept_frame, first_kept_frame + count - 1))):
            first = max(0, first)
            capture.set(cv2.CAP_PROP_POS_FRAMES, first)
            for index in range(first, last + 1):
                if (index - first) % stride:
                    if not capture.grab():
                        break
                    continue
                ok, frame = capture.read()
                if not ok or frame is None:
                    break
                scale = min(1.0, max_width / frame.shape[1])
                if scale < 1.0:
                    frame = cv2.resize(frame, (int(frame.shape[1] * scale), int(frame.shape[0] * scale)), interpolation=cv2.INTER_AREA)
                frames.append(frame)
            if part == 0:
                split = len(frames)
    finally:
        capture.release()
    return frames, split
