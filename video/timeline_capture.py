"""
video/timeline_capture.py
----------------------------
An edited timeline read as if it were one video: every frame comes from whichever recording the timeline shows there.
It has the parts of cv2.VideoCapture the readers use (set / grab / read / release), so the Short rules work on an edit
exactly as they do on a recording. Nothing is written.
"""

from __future__ import annotations

import bisect

import cv2
import numpy as np

SEEK_BEYOND = 150            # no further ahead than this, stepping forward is quicker than seeking


class TimelineCapture:
    def __init__(self, pieces, open_video=cv2.VideoCapture):
        """`pieces` have `path`, `start`, `frames` and `source_at(frame)` (resolve/project_link.Piece)."""
        self.pieces = sorted(pieces, key=lambda piece: piece.start)
        self._starts = [piece.start for piece in self.pieces]
        self.frames = max((piece.start + piece.frames for piece in self.pieces), default=0)
        self.position = 0
        self._open = open_video
        self._videos: dict = {}          # path -> [capture, the frame it reads next]
        self._shape = (1080, 1920, 3)

    def isOpened(self) -> bool:  # noqa: N802 - cv2's name
        return bool(self.pieces)

    def set(self, prop, value) -> bool:
        if prop != cv2.CAP_PROP_POS_FRAMES:
            return False
        self.position = max(0, int(value))
        return True

    def grab(self) -> bool:
        if self.position >= self.frames:
            return False
        self.position += 1
        return True

    def read(self):
        if self.position >= self.frames:
            return False, None
        at, self.position = self.position, self.position + 1
        index = bisect.bisect_right(self._starts, at) - 1
        piece = self.pieces[index] if index >= 0 else None
        if piece is None or at >= piece.start + piece.frames:
            return True, np.zeros(self._shape, np.uint8)          # nothing is on the timeline there
        ok, frame = self._frame(piece.path, piece.source_at(at))
        if ok and frame is not None:
            self._shape = frame.shape
        return ok, frame

    def _frame(self, path: str, wanted: int):
        video = self._videos.get(path)
        if video is None:
            video = self._videos[path] = [self._open(path), 0]
        capture, upcoming = video
        ahead = wanted - upcoming
        if 0 <= ahead <= SEEK_BEYOND:
            for _ in range(ahead):
                if not capture.grab():
                    break
        else:
            capture.set(cv2.CAP_PROP_POS_FRAMES, wanted)
        video[1] = wanted + 1
        return capture.read()

    def release(self) -> None:
        for capture, _upcoming in self._videos.values():
            capture.release()
        self._videos = {}
