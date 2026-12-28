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

CUT THE SCENE (`CutSettings.spin`) is the second way, the one the player described: leave only after the reload, on the
next good spin; come back `lead_min_seconds` before the next kill -- up to `lead_max_seconds` while they are shooting --
on their best spin.

The plan is pure data (frame indices); nothing is written or modified. resolve/resolve_controller.py
turns the kept segments into a NEW timeline, and `write_cut_list()` records them in files.
"""

from __future__ import annotations

import csv
import math
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass, field, replace
from typing import Callable, List, Optional, Tuple

import cv2

from data.config import EDIT_KEEP_RANGE, EDIT_MIN_GAP_RANGE, EDIT_SEARCH_RANGE, AppConfig
from data.detection import Event, format_seconds
from video.reload_finder import SAMPLE_HZ, find_reload, read_ammo
from video.seam_finder import (
    DEATH_GAP_SECONDS, LEAD_SECONDS, NEXT_SPIN_SECONDS, SeamChoice, choose_spin_seam, find_seam, measure_window,
    shot_frames,
)

# Bounds for the settings (also what the EDIT page clamps its fields to) live in data/config.py.
MIN_GAP_RANGE = EDIT_MIN_GAP_RANGE
KEEP_RANGE = EDIT_KEEP_RANGE
SEARCH_RANGE = EDIT_SEARCH_RANGE
MIN_REMOVED_SECONDS = 2.0          # a cut that would remove less than this isn't worth making
SLIDE_RESERVE_SECONDS = 1.0        # the seam may slide inwards, but always leaves at least this much removed
WIDEN_FACTOR = 3.0                 # ... to this many times the normal search width
MAX_SEARCH_SECONDS = 20.0
RUN_UP_SECONDS = 4.0               # a clip moved past a death screen still shows this much before its kill, if it can
DEATH_LOOK_SECONDS = 1.25          # no ammo counter this far either side of a clip's start = it starts on a death screen
SEAM_WORKERS = 4                   # gaps matched at the same time
RELOAD_LEAD_SECONDS = 3.0          # the ammo counter is read from this long before a kill ...
RELOAD_WAIT_SECONDS = 20.0         # ... until this long after it (longer if more than this is kept anyway)
RELOAD_SETTLE_SECONDS = 0.8        # the cut may start this long after the counter shows the new number
SPIN_RELOAD_WAIT_SECONDS = 30.0    # CUT THE SCENE waits for a reload this long after a kill
SHOT_MARGIN_SECONDS = 0.5          # ... and brings the next clip in this long before the first shot
SPIN_DEATH_LOOK_SECONDS = 0.5      # ... and is stricter about starting on the spawn fly-in: the counter must be this near


@dataclass
class CutSettings:
    min_gap_seconds: float = 16.0      # bookmarks this far apart or closer: the whole stretch is kept
    keep_after_seconds: float = 3.0    # always keep this much after a kill ends
    keep_before_seconds: float = 4.0   # always keep this much before the next kill starts
    search_seconds: float = 6.0        # how far a cut may slide to find a seamless join
    trim_start: bool = True            # also drop the footage before the first kill
    trim_end: bool = True              # ... and after the last kill
    after_reload: bool = True          # a cut after a kill waits for the reload that follows it
    spin: bool = False                 # CUT THE SCENE instead of FIND DEAD AIR (which button, so not remembered)
    lead_min_seconds: float = 10.0     # CUT THE SCENE: the next clip starts this long before its kill ...
    lead_max_seconds: float = 15.0     # ... or up to this long while you are shooting

    @staticmethod
    def from_config(config: AppConfig) -> "CutSettings":
        return CutSettings(
            min_gap_seconds=config.edit_min_gap_seconds, keep_after_seconds=config.edit_keep_after_seconds,
            keep_before_seconds=config.edit_keep_before_seconds, search_seconds=config.edit_search_seconds,
            trim_start=config.edit_trim_start, trim_end=config.edit_trim_end, after_reload=config.edit_after_reload,
            lead_min_seconds=config.edit_lead_min_seconds, lead_max_seconds=config.edit_lead_max_seconds,
        ).clamped()

    def store_in(self, config: AppConfig) -> None:
        config.edit_min_gap_seconds = self.min_gap_seconds
        config.edit_keep_after_seconds = self.keep_after_seconds
        config.edit_keep_before_seconds = self.keep_before_seconds
        config.edit_search_seconds = self.search_seconds
        config.edit_trim_start = self.trim_start
        config.edit_trim_end = self.trim_end
        config.edit_after_reload = self.after_reload
        config.edit_lead_min_seconds = self.lead_min_seconds
        config.edit_lead_max_seconds = self.lead_max_seconds

    def clamped(self) -> "CutSettings":
        def clamp(value: float, bounds: Tuple[float, float], default: float) -> float:
            if not isinstance(value, (int, float)) or not math.isfinite(value):
                return default
            return min(max(float(value), bounds[0]), bounds[1])

        defaults = CutSettings()
        lead_min = clamp(self.lead_min_seconds, KEEP_RANGE, defaults.lead_min_seconds)
        return CutSettings(
            spin=bool(self.spin), lead_min_seconds=lead_min,
            lead_max_seconds=max(lead_min, clamp(self.lead_max_seconds, KEEP_RANGE, defaults.lead_max_seconds)),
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
    skipped_death_seconds: Optional[float] = None      # how much death / spawn screen the next clip was moved past
    apart_seconds: Optional[float] = None      # for a "gap": how far apart its two bookmarks are
    spin: bool = False                         # made by CUT THE SCENE
    lead_seconds: Optional[float] = None       # ... how long before its kill the next clip starts
    shooting: bool = False                     # ... and whether shooting brought it in earlier
    dropped_reason: str = ""                   # ... or why there turned out to be nothing to cut after all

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
    def row_title(self) -> str:
        """The first words of this cut's row in the review list: which two kills, and how far apart they are."""
        if self.kind == "start":
            return f"Before the first kill (#{self.before_event})"
        if self.kind == "end":
            return f"After the last kill (#{self.after_event})"
        apart = "" if self.apart_seconds is None else f"  ·  {self.apart_seconds:.0f} s apart"
        return f"Kill #{self.after_event} → kill #{self.before_event}{apart}"

    @property
    def reload_text(self) -> str:
        return "" if self.reload_seconds is None else f"reload seen at {format_seconds(self.reload_seconds)}"

    @property
    def death_text(self) -> str:
        if self.skipped_death_seconds is None:
            return ""
        return f"next clip starts when you are back in ({self.skipped_death_seconds:.0f} s of death screen skipped)"

    @property
    def lead_text(self) -> str:
        if self.lead_seconds is None:
            return ""
        why = ""
        if self.skipped_death_seconds is not None:
            why = " (when you are back in: you were on a death or spawn screen)"
        elif self.shooting:
            why = " (you were shooting, so it starts earlier)"
        return f"next clip starts {self.lead_seconds:.0f} s before kill #{self.before_event}{why}"

    @property
    def seam_text(self) -> str:
        if self.kind != "gap":
            return "straight trim (nothing to join)"
        if self.seam is None:
            return "no seam match found — plain cut"
        if not self.seam.searched:
            return f"plain cut — gap too short to search ({self.seam.description})"
        if self.seam.turn:
            kind = f"{self.seam.turn_kind} " if self.seam.turn_kind else ""
            return (f"{self.seam.description} · cut mid-way through a {kind}turn: {self.seam.before_seconds:.1f} s "
                    f"of it before the cut, {self.seam.after_seconds:.1f} s after")
        if not self.seam.playing:
            return "plain cut · you are on a death or spawn screen here, so there is no turn to use"
        if self.seam.out_spin:
            side = self.seam.out_spin
            if self.seam.description.endswith(f"turning {side}"):
                return (f"cut on your spin to the {side}, carried on by a smaller turn the same way · "
                        f"match {self.seam.quality}%")
            return (f"cut on your spin to the {side} · no {side} turn to join it to, closest match used · "
                    f"match {self.seam.quality}%")
        nowhere = "no spin to cut on" if self.spin else "no turn to cut on nearby"
        return f"{nowhere} · {self.seam.description} · match {self.seam.quality}%"


@dataclass
class KillPair:
    """Two kills one after the other, and what the plan does between them: a `cut`, or a `reason` for none."""
    after_event: int
    before_event: int
    apart_seconds: float               # bookmark to bookmark
    cut: Optional[Cut] = None
    reason: str = ""                   # why nothing is cut between them (empty when there is a cut)


@dataclass
class CutPlan:
    video_path: str
    fps: float
    frame_count: int
    settings: CutSettings
    cuts: List[Cut] = field(default_factory=list)
    cancelled: bool = False
    pairs: List[KillPair] = field(default_factory=list)    # every two kills in a row, cut between them or not

    def review_rows(self) -> List[Tuple[str, object]]:
        """What the review list shows, in the order it happens in the recording: ("cut", Cut) for every cut and
        ("kept", KillPair) for two kills nothing is cut between."""
        rows: List[Tuple[str, object]] = [("cut", cut) for cut in self.cuts if cut.kind == "start"]
        for pair in self.pairs:
            rows.append(("cut", pair.cut) if pair.cut is not None else ("kept", pair))
        rows.extend(("cut", cut) for cut in self.cuts if cut.kind == "end")
        return rows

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
    kept_before = settings.lead_min_seconds if settings.spin else settings.keep_before_seconds
    wanted: List[Tuple[str, Optional[Event], Optional[Event], int, int]] = []   # kind, after, before, first, last
    first = ordered[0]
    if settings.trim_start and first.timestamp_seconds >= settings.min_gap_seconds:
        last_removed = frame_of(first.timestamp_seconds - kept_before) - 1
        if last_removed >= 0 and (last_removed + 1) / fps >= MIN_REMOVED_SECONDS:
            wanted.append(("start", None, first, 0, last_removed))
    gap_pairs: dict = {}                                  # position in `wanted` -> the KillPair that cut belongs to
    for earlier, later in zip(ordered, ordered[1:]):
        pair = KillPair(earlier.event_number, later.event_number, later.timestamp_seconds - earlier.timestamp_seconds)
        plan.pairs.append(pair)
        if pair.apart_seconds <= settings.min_gap_seconds + 1e-6:
            pair.reason = f"{settings.min_gap_seconds:g} s apart or closer, so they stay together"
            continue                                      # kills close together: keep the whole stretch
        gap_start, gap_end = _event_end_seconds(earlier), later.timestamp_seconds
        removable_first = frame_of(gap_start + settings.keep_after_seconds)
        removable_last = frame_of(gap_end - kept_before) - 1
        if (removable_last - removable_first + 1) / fps >= MIN_REMOVED_SECONDS:
            gap_pairs[len(wanted)] = pair
            wanted.append(("gap", earlier, later, removable_first, removable_last))
        else:
            pair.reason = (f"nothing left to cut after keeping {settings.keep_after_seconds:g} s after the first and "
                           f"{kept_before:g} s before the next")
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
    for position, pair in gap_pairs.items():
        pair.cut = cuts[position]
        cuts[position].apart_seconds = pair.apart_seconds
    # CUT THE SCENE reads the footage for the two ends of the recording too: reload, shooting
    to_read = [cut for cut in cuts if cut.kind == "gap" or settings.spin]
    if not to_read:
        if progress is not None:
            progress(len(cuts), len(cuts), "Done")
        return plan

    # Each cut is independent and reading footage releases the GIL, so a few are matched at once.
    done = len(cuts) - len(to_read)
    if progress is not None:
        progress(done, len(cuts), f"Matching {len(to_read)} cut(s)...")
    workers = max(1, min(SEAM_WORKERS, os.cpu_count() or 1, len(to_read)))
    match = _match_spin if settings.spin else _match_gap
    with ThreadPoolExecutor(max_workers=workers) as pool:
        futures = [
            pool.submit(
                match, cut, wanted[cut.number - 1][1], wanted[cut.number - 1][2], video_path, fps, settings,
                should_cancel,
            )
            for cut in to_read
        ]
        for future in as_completed(futures):
            future.result()
            done += 1
            if progress is not None:
                progress(done, len(cuts), f"Matched {done - (len(cuts) - len(to_read))} of {len(to_read)} cuts...")
    _forget_dropped(plan)
    plan.cancelled = bool(should_cancel is not None and should_cancel())
    return plan


def _forget_dropped(plan: CutPlan) -> None:
    """Takes out the cuts that turned out to have nothing to cut, and says why on their pair of kills."""
    for pair in plan.pairs:
        if pair.cut is not None and pair.cut.dropped_reason:
            pair.reason, pair.cut = pair.cut.dropped_reason, None
    plan.cuts = [cut for cut in plan.cuts if not cut.dropped_reason]
    for number, cut in enumerate(plan.cuts, 1):
        cut.number = number


def _match_spin(
    cut: Cut, kill: Optional[Event], next_kill: Optional[Event], video_path: str, fps: float, settings: CutSettings,
    should_cancel,
) -> Cut:
    """CUT THE SCENE for one stretch. Leaving: only after the reload that follows `kill`, on the next good spin.
    Coming back: `lead_min_seconds` before `next_kill`, earlier (up to `lead_max_seconds`) while shooting, on the best
    spin. `kill` is None for the start of the recording and `next_kill` for its end."""
    cut.spin = True
    if should_cancel is not None and should_cancel():
        return cut

    def frames(seconds: float) -> int:
        return int(round(seconds * fps))

    capture = cv2.VideoCapture(video_path)
    try:
        if not capture.isOpened():
            return cut
        start = cut.removed_first
        earliest = latest = None
        if next_kill is not None:
            kill_frame = frames(next_kill.timestamp_seconds)
            earliest = max(0, kill_frame - frames(settings.lead_max_seconds))
            latest = max(0, kill_frame - frames(settings.lead_min_seconds))

        if kill is not None:                                        # 1. the reload
            ended = frames(_event_end_seconds(kill))
            until = ended + frames(SPIN_RELOAD_WAIT_SECONDS)
            found = find_reload(
                capture, fps, frames(kill.timestamp_seconds - RELOAD_LEAD_SECONDS),
                until if latest is None else min(until, latest), not_before=ended, should_cancel=should_cancel,
            )
            if found is not None:
                cut.reload_seconds = found / fps
                start = max(start, found + frames(RELOAD_SETTLE_SECONDS))

        if next_kill is None:                                       # the end: nothing to join on to
            if (cut.removed_last - start + 1) / fps >= MIN_REMOVED_SECONDS:
                cut.removed_first = start
            else:
                cut.dropped_reason = "your reload is right at the end of the recording"
            return cut

        lead = frames(LEAD_SECONDS)                                 # 2. where the next clip may start
        into = measure_window(capture, earliest - lead, latest + lead, fps, should_cancel)
        if into is None:
            return cut
        shots = [at for at in shot_frames(into) if earliest <= at <= latest + frames(1.0)]
        if shots:
            cut.shooting = True
            latest = min(latest, max(shots[0] - frames(SHOT_MARGIN_SECONDS), earliest + frames(SHOT_MARGIN_SECONDS)))

        screen = Cut(1, "gap", None, None, 0, latest - 1, fps)      # ... not on a death or spawn screen
        _past_death_screen(
            screen, next_kill, capture, fps,
            replace(settings, keep_before_seconds=settings.lead_min_seconds, search_seconds=0.0), should_cancel,
            look_seconds=SPIN_DEATH_LOOK_SECONDS,
        )
        if screen.skipped_death_seconds is not None:
            cut.skipped_death_seconds, cut.shooting = screen.skipped_death_seconds, False
            earliest = screen.removed_last + 1
            latest = earliest + frames(0.3)                          # as soon as you are back, so the run-up is kept
            into = measure_window(capture, earliest - lead, latest + lead, fps, should_cancel)
            if into is None:
                return cut

        if (latest - start) / fps < MIN_REMOVED_SECONDS:
            waited = "after your reload " if cut.reload_seconds is not None else ""
            cut.dropped_reason = (f"{waited}there is nothing left to cut before the next clip starts "
                                  f"({(kill_frame - latest) / fps:.0f} s before kill #{next_kill.event_number})")
            return cut

        if kill is None:                                            # the start: nothing to join on to
            cut.removed_last = latest - 1
            cut.lead_seconds = (kill_frame - latest) / fps
            return cut

        reserve = frames(SLIDE_RESERVE_SECONDS)                     # 3. the join
        limit = max(earliest - reserve, (start + latest - reserve) // 2)      # the two sides never cross
        out_last = max(start - 1, min(start + frames(NEXT_SPIN_SECONDS + 2.0), limit))
        out = measure_window(capture, start - 1 - lead, out_last + lead, fps, should_cancel)
        if out is None:
            return cut
        in_first = min(latest, max(earliest, out_last + 1 + reserve))
        seam = choose_spin_seam(out, into, (start - 1, out_last), (in_first, latest))
        if seam is None:
            cut.removed_first, cut.removed_last = start, latest - 1
        else:
            cut.removed_first, cut.removed_last = seam.last_kept_frame + 1, seam.first_kept_frame - 1
            cut.seam = seam
        cut.lead_seconds = (kill_frame - cut.removed_last - 1) / fps
    finally:
        capture.release()
    return cut


def _match_gap(
    cut: Cut, kill: Event, next_kill: Event, video_path: str, fps: float, settings: CutSettings, should_cancel,
) -> Cut:
    """One worker's job: open its own reader, wait out a reload after `kill` (the one before the gap), move past a
    death screen before `next_kill` and find the seam for the gap."""
    if should_cancel is not None and should_cancel():
        return cut
    capture = cv2.VideoCapture(video_path)
    try:
        if capture.isOpened():
            if settings.after_reload:
                _after_reload(cut, kill, capture, fps, settings, should_cancel)
            _past_death_screen(cut, next_kill, capture, fps, settings, should_cancel)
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


def _past_death_screen(
    cut: Cut, next_kill: Event, capture, fps: float, settings: CutSettings, should_cancel,
    look_seconds: float = DEATH_LOOK_SECONDS,
) -> Cut:
    """If the clip before `next_kill` would open on a death, downed or spawn screen (no ammo counter), the cut
    carries on until you are back in: up to the search width further, so there is a turn to look for, but still
    leaving some run-up to the kill and never past going down again. The cut only ever ends later, and is left alone
    when the counter is never seen (another HUD, or a vehicle)."""
    starts = cut.removed_last + 1
    reach = int(round(look_seconds * fps))
    until = int(round(next_kill.timestamp_seconds * fps))
    run_up = int(round(min(RUN_UP_SECONDS, settings.keep_before_seconds) * fps))
    room = int(round(settings.search_seconds * fps))
    stride = max(1, int(round(fps / SAMPLE_HZ)))
    first = max(0, starts - reach)
    capture.set(cv2.CAP_PROP_POS_FRAMES, first)
    back = last = None              # the first and the latest sighting of the counter since the screen
    sightings = 0
    for index in range(first, until + 1):
        if should_cancel is not None and should_cancel():
            return cut
        if (index - first) % stride:
            if not capture.grab():
                break
            continue
        ok, frame = capture.read()
        if not ok or frame is None:
            break
        if sightings >= 2 and (index > min(back + room, until - run_up) or (index - last) / fps > DEATH_GAP_SECONDS):
            break
        if read_ammo(frame) is None:
            if sightings < 2:
                back, sightings = None, 0       # one reading alone can be a fluke on a death screen
            continue
        if index <= starts + reach:
            return cut                          # you are playing where the clip starts
        back = index if back is None else back
        last, sightings = index, sightings + 1
    if sightings < 2:
        return cut
    cut.skipped_death_seconds = (back - starts) / fps
    cut.removed_last = max(back, min(last, until - run_up)) - 1
    return cut


def playing_start(video_path: str, fps: float, start_frame: int, kill: Event, settings: CutSettings) -> int:
    """Where a clip that would start at `start_frame` should really start, so that it does not open on a death or
    spawn screen: the same frame while you are playing there (or if the footage can't be read), later if not."""
    capture = cv2.VideoCapture(video_path)
    try:
        if not capture.isOpened():
            return start_frame
        cut = Cut(1, "gap", None, None, 0, start_frame - 1, fps)
        _past_death_screen(cut, kill, capture, fps, replace(settings, search_seconds=0.0), None)
        return cut.removed_last + 1
    finally:
        capture.release()


def _with_seam(cut: Cut, capture, fps: float, settings: CutSettings, should_cancel) -> Cut:
    """Slides the cut's two ends inwards (never outwards: the footage around the kills stays) to the
    best-matching pair of frames, if the stretch is long enough to leave room to slide."""
    total = cut.removed_frames
    reserve = int(round(SLIDE_RESERVE_SECONDS * fps))
    room = max(0, (total - reserve) // 2)                       # the most each end can slide, together leaving `reserve`
    first_try = min(int(round(settings.search_seconds * fps)), room)
    if first_try < int(round(0.5 * fps)):
        return cut
    # Without a strong turn that close (or any join at all, e.g. the footage after the kill is a death screen)
    # it looks wider: a good turn is worth keeping a few more seconds of footage.
    wider = min(int(round(min(settings.search_seconds * WIDEN_FACTOR, MAX_SEARCH_SECONDS) * fps)), room)
    seam = find_seam(
        capture, fps, cut.removed_first, cut.removed_last, first_try, should_cancel,
        wider_frames=wider if wider > first_try * 1.2 else 0,
    )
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
            "seam": cut.seam_text, "reload": cut.reload_text, "death_screen": cut.death_text,
            "next_clip": cut.lead_text,
            "kills_apart_seconds": "" if cut.apart_seconds is None else round(cut.apart_seconds, 1),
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
