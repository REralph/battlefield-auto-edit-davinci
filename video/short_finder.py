"""
video/short_finder.py
------------------------
Reads from a recording what data/shorts.py needs to place the bookmarks: the ammo counter round each kill
(firing, reloading, being alive) and the camera's turns, each with the exact frame of its middle. Only the footage
near kills is read; nothing is written.
"""

from __future__ import annotations

import os
from bisect import bisect_left, bisect_right
from concurrent.futures import ThreadPoolExecutor, as_completed
from typing import Callable, List, Optional, Sequence, Tuple

import cv2
import numpy as np

from data import shorts
from data.detection import Event
from video.reload_finder import read_ammo, read_vehicle_ammo
from video.seam_finder import _smoothed, find_turns, measure_window

SAMPLE_SECONDS = 0.25          # how often the ammo counter is read
WORKERS = 4                    # recordings are read this many places at once
PIECE_SECONDS = 30.0           # the ammo counter is read in pieces this long
WHOLE_TURN_SECONDS = 1.0       # footage read beyond the stretch asked about, so a turn crossing its edge is seen whole


class SceneReader:
    """One open recording, asked about stretches of it (in seconds)."""

    def __init__(self, capture, fps: float, should_cancel: Optional[Callable[[], bool]] = None):
        self.capture, self.fps, self.should_cancel = capture, fps, should_cancel

    def _cancelled(self) -> bool:
        return self.should_cancel is not None and self.should_cancel()

    def readings(self, start: float, end: float) -> List[shorts.Reading]:
        first, last = max(0, int(start * self.fps)), int(end * self.fps)
        every = max(1, int(round(SAMPLE_SECONDS * self.fps)))
        self.capture.set(cv2.CAP_PROP_POS_FRAMES, first)
        found = []
        for index in range(first, last + 1):
            if self._cancelled():
                break
            if (index - first) % every:
                if not self.capture.grab():
                    break
                continue
            ok, frame = self.capture.read()
            if not ok or frame is None:
                break
            number = read_vehicle_ammo(frame)    # in a tank or plane the number stands elsewhere, with no reserve
            seen = (number, None) if number is not None else read_ammo(frame)
            found.append(shorts.Reading(index / self.fps, *(seen if seen else (None, None))))
        return found

    def turns(self, start: float, end: float) -> List[shorts.Turn]:
        """The turns whose middle falls between `start` and `end` seconds."""
        if end <= start:
            return []
        track = measure_window(
            self.capture, max(0, int((start - WHOLE_TURN_SECONDS) * self.fps)),
            int((end + WHOLE_TURN_SECONDS) * self.fps), self.fps, self.should_cancel)
        if track is None:
            return []
        return [turn for turn in turn_middles(track, self.fps) if start <= turn.seconds <= end]


def turn_middles(track, fps: float) -> List[shorts.Turn]:
    """Every sideways turn seen whole in what was measured, with the frame where half of its slide is done: the
    middle, which is where a clip is cut so that one end's first half and the other's second half make one turn."""
    sideways, _upwards = _smoothed(track)
    found: List[shorts.Turn] = []
    for turn in find_turns(track):
        if turn.first == 0 or turn.last >= len(sideways) - 1:
            continue                   # cut off by the edge of what was measured: its middle is not known
        along = np.clip(sideways[turn.first:turn.last + 1] * turn.direction, 0.0, None)
        done = np.cumsum(along)
        if done[-1] <= 0:
            continue
        middle = int(np.searchsorted(done, 0.5 * done[-1]))
        found.append(shorts.Turn(
            seconds=float(track.frames[turn.first + middle]) / fps, direction=turn.direction,
            peak=float(along.max()), sweep=float(done[-1]) * track.step_seconds, speed=float(along[middle])))
    return found


def _stretches(groups, fps: float, frame_count: int) -> List[Tuple[int, int]]:
    """The footage the ammo counter is wanted from, as (first, last) frames: each frame once, however many kills look at
    it, cut into pieces that can be read at the same time. Every piece starts on a sampled frame."""
    every = max(1, int(round(SAMPLE_SECONDS * fps)))
    wanted = sorted(
        (int(max(0.0, group[0].timestamp_seconds - shorts.READ_BEFORE) * fps) // every * every,
         min(frame_count - 1, int((group[-1].timestamp_seconds + shorts.READ_AFTER) * fps)))
        for group in groups)
    joined: List[List[int]] = []
    for first, last in wanted:
        if joined and first <= joined[-1][1] + 1:
            joined[-1][1] = max(joined[-1][1], last)
        else:
            joined.append([first, last])
    size = max(every, int(PIECE_SECONDS * fps) // every * every)
    return [(at, min(last, at + size - 1)) for first, last in joined for at in range(first, last + 1, size)]


class _CounterKnown(SceneReader):
    """A recording whose ammo counter has been read already: only turns are still read from it."""

    def __init__(self, capture, fps: float, should_cancel, counter: List[shorts.Reading]):
        super().__init__(capture, fps, should_cancel)
        self._counter, self._times = counter, [reading.seconds for reading in counter]

    def readings(self, start: float, end: float) -> List[shorts.Reading]:
        return self._counter[bisect_left(self._times, start - 1e-6):bisect_right(self._times, end + 1e-6)]


def find_clips(
    video_path: str, events: Sequence[Event], fps: float, frame_count: int, lead: float, tail: float, together: float,
    shortest: float = 0.0,
    on_progress: Optional[Callable[[int, int], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
    open_capture: Optional[Callable[[], object]] = None,
) -> List[shorts.Clip]:
    """Every Short clip for these kills, numbered in order. `on_progress(done, total)` counts the pieces of work.
    `open_capture` stands in for opening `video_path` (an edited timeline: video/timeline_capture.py).
    Raises OSError if the recording cannot be opened."""
    groups = shorts.kill_groups(events, together)
    if not groups or fps <= 0 or frame_count <= 0:
        return []
    if open_capture is None and not os.path.isfile(video_path):
        raise OSError("The recording is no longer where it was.")
    stretches = _stretches(groups, fps, frame_count)
    total, done = len(stretches) + len(groups), 0

    def opened(job):
        if should_cancel is not None and should_cancel():
            return []
        capture = open_capture() if open_capture is not None else cv2.VideoCapture(video_path)
        try:
            if not capture.isOpened():
                raise OSError("The recording could not be opened.")
            return job(capture)
        finally:
            capture.release()

    def counter_of(first: int, last: int):
        return lambda capture: SceneReader(capture, fps, should_cancel).readings(
            (first + 0.5) / fps, (last + 0.5) / fps)

    def clips_of(position: int, counter: List[shorts.Reading]):
        return lambda capture: shorts.plan_group(
            _CounterKnown(capture, fps, should_cancel, counter), groups[position],
            groups[position - 1][-1] if position else None,
            groups[position + 1][0] if position + 1 < len(groups) else None,
            fps, frame_count, lead, tail, shortest,
        )

    def results(pool, jobs) -> list:
        nonlocal done
        found: list = []
        for finished in as_completed([pool.submit(opened, job) for job in jobs]):
            found.extend(finished.result())
            done += 1
            if on_progress is not None:
                on_progress(done, total)
        return found

    workers = max(1, min(WORKERS, os.cpu_count() or 1))
    with ThreadPoolExecutor(max_workers=workers) as pool:
        counter = sorted(
            results(pool, [counter_of(first, last) for first, last in stretches]), key=lambda r: r.seconds)
        clips = results(pool, [clips_of(position, counter) for position in range(len(groups))])
    return [] if should_cancel is not None and should_cancel() else shorts.arrange(clips)
