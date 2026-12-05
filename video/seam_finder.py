"""
video/seam_finder.py
----------------------
Finds a *seamless* place to cut dead air out of a gameplay recording.

Cutting out the boring middle of a gap between two kills leaves two pieces of footage that
simply butt together. If the camera is swinging left in the last frame of the first piece and the
first frame of the second piece is a still view (or swinging right), the cut is obvious. This module
picks the pair of frames -- one near the start of the removable stretch, one near its end -- where
the camera is doing the SAME thing, so the footage reads as one continuous move:

* **Camera motion** (the main signal). Between consecutive sampled frames the whole picture slides by
  some amount; that slide is measured with phase correlation on the middle of the screen (the HUD, the
  minimap and the player's own weapon are cropped away -- they don't move with the world). Averaged over
  a quarter of a second it gives a velocity: turning left, turning right, looking up/down or steady.
  The velocity going OUT of the first piece must match the velocity going INTO the second.
* **Overall look** (a smaller signal). A tiny thumbnail of each frame is compared so the cut doesn't
  jump from a bright sky to a dark corridor if an equally good-motion pair that looks alike exists.
* **A preference for cutting in the middle of a turn**: when the camera is swinging the same way on both
  sides, the two halves of the turn meet at the join and it reads as one movement -- better than joining two
  still moments.
* **A mild preference for removing more** so the cut doesn't slide further than it needs to.

Everything here works on frame indices (the video's own frame grid) and never writes anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

import cv2
import numpy as np

# The part of the screen used to measure camera motion, as fractions (x0, y0, x1, y1): the middle of the
# picture, above the weapon, clear of the minimap / ammo / kill-feed.
MOTION_CROP = (0.15, 0.08, 0.85, 0.62)
MOTION_WIDTH = 224                # the crop is shrunk to this width before measuring
THUMB_SIZE = (16, 9)              # the overall-look thumbnail
VELOCITY_SPAN_SECONDS = 0.3       # how much footage each cut-side velocity is averaged over
TARGET_SAMPLE_HZ = 15.0           # frames per second actually examined (every 4th frame of a 60 fps clip). Reading a
                                  # frame out of the decoder costs ~3x skipping it, so sampling sparsely is what keeps
                                  # a long recording quick; 15 Hz is still plenty to follow a camera turn
MIN_RESPONSE = 0.04               # a phase-correlation peak weaker than this is treated as "no motion known"
STEADY_SPEED = 0.06               # picture slides < this many frame-widths/second  =  "steady"
FLIP_PENALTY = 2.0                # extra cost for pairing opposite turn directions
TURN_SPEED = 2 * STEADY_SPEED     # a sideways swing at least this fast on both sides counts as "mid-turn" ...
TURN_BONUS = 0.8                  # ... and such a pair is preferred over an equally good still-to-still join
APPEARANCE_WEIGHT = 3.0
TIME_WEIGHT = 0.02                # cost per second the seam slides away from the earliest/latest option
MIN_BRIGHTNESS = 0.08             # a frame darker than this (a fade, a loading/death screen) is never a seam
MIN_CONTRAST = 0.04               # ... nor one that is almost a single flat colour
FADE_RATIO = 0.6                  # ... nor one much darker than the typical frame around it (mid-fade)


@dataclass
class WindowTrack:
    """What was measured over one stretch of video: for every examined frame, its index, the picture's
    velocity there (frame-widths per second; + = the world slides right, i.e. the camera turns left),
    how trustworthy that was, and a tiny thumbnail."""
    frames: np.ndarray        # (n,) frame indices that were examined
    step_seconds: float       # time between examined frames
    motion_x: np.ndarray      # (n,) shift between this frame and the previous one, in frame-widths per second
    motion_y: np.ndarray
    response: np.ndarray      # (n,) phase-correlation confidence for that shift
    thumbs: np.ndarray        # (n, THUMB_H*THUMB_W*3) float32 0..1


@dataclass
class SeamChoice:
    """The chosen join: the last frame kept before the cut and the first frame kept after it."""
    last_kept_frame: int
    first_kept_frame: int
    out_velocity: Tuple[float, float]     # camera velocity leaving the first piece (frame-widths/s)
    in_velocity: Tuple[float, float]      # ... and entering the second
    motion_cost: float
    appearance_cost: float
    quality: int                          # 0-100, for display
    description: str                      # e.g. "turning left -> turning left"
    searched: bool = True                 # False = no room to slide, the ends of the removable stretch were used

    @property
    def total_cost(self) -> float:
        return self.motion_cost + self.appearance_cost


def describe_motion(velocity: Tuple[float, float]) -> str:
    """Plain-words camera movement. The world sliding right means the camera is turning left."""
    vx, vy = velocity
    if max(abs(vx), abs(vy)) < STEADY_SPEED:
        return "steady"
    if abs(vx) >= abs(vy):
        return "turning left" if vx > 0 else "turning right"
    return "looking up" if vy > 0 else "looking down"


def sample_stride(fps: float) -> int:
    return max(1, int(round(fps / TARGET_SAMPLE_HZ))) if fps > 0 else 1


# ----------------------------------------------------------------------
# Measuring a stretch of video
# ----------------------------------------------------------------------
def measure_window(
    capture: "cv2.VideoCapture", first_frame: int, last_frame: int, fps: float,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> Optional[WindowTrack]:
    """Decodes frames first_frame..last_frame (inclusive) from an open capture and measures the camera
    motion and a thumbnail for every `sample_stride(fps)`-th one. Returns None if nothing could be read."""
    stride = sample_stride(fps)
    step_seconds = stride / fps if fps > 0 else 1.0 / TARGET_SAMPLE_HZ
    first_frame = max(0, int(first_frame))
    if last_frame < first_frame:
        return None
    capture.set(cv2.CAP_PROP_POS_FRAMES, first_frame)

    indices: List[int] = []
    thumbs: List[np.ndarray] = []
    shifts: List[Tuple[float, float, float]] = []
    previous = None
    window = None
    for index in range(first_frame, last_frame + 1):
        if should_cancel is not None and should_cancel():
            return None
        if (index - first_frame) % stride:
            if not capture.grab():
                break
            continue
        ok, frame = capture.read()
        if not ok or frame is None:
            break
        height, width = frame.shape[:2]
        x0, y0, x1, y1 = MOTION_CROP
        crop = frame[int(y0 * height):int(y1 * height), int(x0 * width):int(x1 * width)]
        crop_h = max(8, int(round(crop.shape[0] * MOTION_WIDTH / max(1, crop.shape[1]))))
        gray = cv2.cvtColor(cv2.resize(crop, (MOTION_WIDTH, crop_h), interpolation=cv2.INTER_AREA), cv2.COLOR_BGR2GRAY)
        gray = gray.astype(np.float32)
        if window is None:
            window = cv2.createHanningWindow((gray.shape[1], gray.shape[0]), cv2.CV_32F)
            # OpenCV's phaseCorrelate reports a constant half-pixel shift for two IDENTICAL images
            # (it would read as a permanent slow left turn), so measure that zero-motion offset once and
            # subtract it from every real measurement.
            (bias_x, bias_y), _ = cv2.phaseCorrelate(gray, gray, window)
        if previous is None:
            shifts.append((0.0, 0.0, 0.0))
        else:
            (dx, dy), response = cv2.phaseCorrelate(previous, gray, window)
            shifts.append((
                (dx - bias_x) / MOTION_WIDTH / step_seconds, (dy - bias_y) / MOTION_WIDTH / step_seconds,
                float(response),
            ))
        previous = gray
        thumbs.append(
            cv2.resize(frame, THUMB_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32).reshape(-1) / 255.0
        )
        indices.append(index)

    if len(indices) < 2:
        return None
    shift_arr = np.array(shifts, dtype=np.float32)
    return WindowTrack(
        frames=np.array(indices, dtype=np.int64), step_seconds=step_seconds,
        motion_x=shift_arr[:, 0], motion_y=shift_arr[:, 1], response=shift_arr[:, 2],
        thumbs=np.stack(thumbs).astype(np.float32),
    )


def _velocities(track: WindowTrack, ending_here: bool) -> np.ndarray:
    """(n, 2) camera velocity averaged over VELOCITY_SPAN_SECONDS either ending at each examined frame
    (the footage leading INTO a cut) or starting at it (the footage coming OUT of a cut), as the median of
    the steps. Unreliable steps (weak correlation peak) count as zero motion; a frame with no data on its far side gets NaN."""
    n = len(track.frames)
    span = max(1, int(round(VELOCITY_SPAN_SECONDS / track.step_seconds)))
    reliable = track.response >= MIN_RESPONSE
    mx = np.where(reliable, track.motion_x, 0.0)
    my = np.where(reliable, track.motion_y, 0.0)
    out = np.full((n, 2), np.nan, dtype=np.float32)
    for k in range(n):
        if ending_here:
            lo, hi = max(1, k - span + 1), k + 1          # step k-span+1 .. k (step 0 has no predecessor)
        else:
            lo, hi = k + 1, min(n, k + 1 + span)           # the steps after frame k
        if hi - lo >= max(1, span // 2):
            # median, not mean: one glitchy step (muzzle flash, an explosion, a hit marker) must not
            # masquerade as the camera's motion
            out[k, 0] = np.median(mx[lo:hi])
            out[k, 1] = np.median(my[lo:hi])
    return out


# ----------------------------------------------------------------------
# Choosing the pair
# ----------------------------------------------------------------------
def _looks_like_gameplay(track: WindowTrack) -> np.ndarray:
    """Per examined frame: False for frames that must never be a join -- near-black (fades, loading and
    death screens), almost flat colour, or far darker than the typical frame in this stretch (mid-fade)."""
    pixels = track.thumbs.reshape(len(track.frames), -1)
    brightness = pixels.mean(axis=1)
    contrast = pixels.std(axis=1)
    typical = float(np.median(brightness))
    return (brightness >= MIN_BRIGHTNESS) & (contrast >= MIN_CONTRAST) & (brightness >= FADE_RATIO * typical)


def choose_seam(
    out_track: WindowTrack, in_track: WindowTrack,
    last_kept_range: Tuple[int, int], first_kept_range: Tuple[int, int],
) -> Optional[SeamChoice]:
    """Best (last kept frame, first kept frame) pair, the first within `last_kept_range` of out_track, the
    second within `first_kept_range` of in_track (both inclusive frame ranges). Lower cost = smoother join."""
    out_velocity = _velocities(out_track, ending_here=True)
    in_velocity = _velocities(in_track, ending_here=False)
    out_ok = (
        (out_track.frames >= last_kept_range[0]) & (out_track.frames <= last_kept_range[1])
        & ~np.isnan(out_velocity[:, 0]) & _looks_like_gameplay(out_track)
    )
    in_ok = (
        (in_track.frames >= first_kept_range[0]) & (in_track.frames <= first_kept_range[1])
        & ~np.isnan(in_velocity[:, 0]) & _looks_like_gameplay(in_track)
    )
    out_idx, in_idx = np.flatnonzero(out_ok), np.flatnonzero(in_ok)
    if len(out_idx) == 0 or len(in_idx) == 0:
        return None

    vo = out_velocity[out_idx]                                    # (No, 2)
    vi = in_velocity[in_idx]                                      # (Ni, 2)
    diff = np.linalg.norm(vo[:, None, :] - vi[None, :, :], axis=2)            # (No, Ni)
    speed = np.maximum(np.linalg.norm(vo, axis=1)[:, None], np.linalg.norm(vi, axis=1)[None, :])
    motion = diff / (0.2 + 0.5 * speed)
    flipped = (
        (vo[:, None, 0] * vi[None, :, 0] < 0)
        & (np.abs(vo[:, None, 0]) > 2 * STEADY_SPEED) & (np.abs(vi[None, :, 0]) > 2 * STEADY_SPEED)
    )
    motion = motion + FLIP_PENALTY * flipped

    to = out_track.thumbs[out_idx]                                # (No, D)
    ti = in_track.thumbs[in_idx]                                  # (Ni, D)
    appearance = np.empty_like(motion)
    for row in range(len(out_idx)):
        appearance[row] = np.abs(ti - to[row]).mean(axis=1)
    appearance = appearance * APPEARANCE_WEIGHT * 4.0

    out_frames = out_track.frames[out_idx].astype(np.float64)
    in_frames = in_track.frames[in_idx].astype(np.float64)
    fps_step = out_track.step_seconds / max(1, int(round(out_track.frames[1] - out_track.frames[0])))  # seconds per frame
    slide = ((out_frames - out_frames.min())[:, None] + (in_frames.max() - in_frames)[None, :]) * fps_step
    mid_turn = (
        (vo[:, None, 0] * vi[None, :, 0] > 0)
        & (np.abs(vo[:, None, 0]) >= TURN_SPEED) & (np.abs(vi[None, :, 0]) >= TURN_SPEED)
        & (np.abs(vo[:, None, 0]) >= np.abs(vo[:, None, 1])) & (np.abs(vi[None, :, 0]) >= np.abs(vi[None, :, 1]))
    )
    total = motion + appearance + TIME_WEIGHT * slide - TURN_BONUS * mid_turn

    row, col = np.unravel_index(int(np.argmin(total)), total.shape)
    v_out = (float(vo[row, 0]), float(vo[row, 1]))
    v_in = (float(vi[col, 0]), float(vi[col, 1]))
    motion_cost, appearance_cost = float(motion[row, col]), float(appearance[row, col])
    quality = int(round(100.0 * float(np.exp(-0.6 * (motion_cost + appearance_cost)))))
    return SeamChoice(
        last_kept_frame=int(out_frames[row]), first_kept_frame=int(in_frames[col]),
        out_velocity=v_out, in_velocity=v_in, motion_cost=motion_cost, appearance_cost=appearance_cost,
        quality=max(0, min(100, quality)), description=f"{describe_motion(v_out)} → {describe_motion(v_in)}",
    )


def find_seam(
    capture: "cv2.VideoCapture", fps: float,
    removable_first: int, removable_last: int, search_frames: int,
    should_cancel: Optional[Callable[[], bool]] = None,
) -> Optional[SeamChoice]:
    """The best seam for removing (part of) frames removable_first..removable_last. The cut may slide inwards
    by up to `search_frames` at each end: the last kept frame is searched in
    [removable_first - 1, removable_first - 1 + search_frames], the first kept frame in
    [removable_last + 1 - search_frames, removable_last + 1]. Returns None if the footage can't be read."""
    lead = int(round(VELOCITY_SPAN_SECONDS * fps)) + sample_stride(fps) * 2
    out_range = (removable_first - 1, removable_first - 1 + search_frames)
    in_range = (removable_last + 1 - search_frames, removable_last + 1)
    out_track = measure_window(capture, out_range[0] - lead, out_range[1], fps, should_cancel)
    in_track = measure_window(capture, in_range[0], in_range[1] + lead, fps, should_cancel)
    if out_track is None or in_track is None:
        return None
    return choose_seam(out_track, in_track, out_range, in_range)
