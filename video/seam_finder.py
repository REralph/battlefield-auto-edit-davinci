"""
video/seam_finder.py
----------------------
Finds a *seamless* place to cut dead air out of a gameplay recording.

Cutting out the boring middle of a gap between two kills leaves two pieces of footage that
simply butt together. This module picks the pair of frames -- one near the start of the removable
stretch, one near its end -- that makes the two pieces read as one movement. It does what an editor
does by hand:

1. **Cut in the middle of a turn.** Find the turns on both sides (a left turn after the kill, a left turn
   further on, before the next kill), preferring the fastest and the longest ones, and cut inside them:
   the first half of the turn is seen before the join and the second half after it, at a matching speed.
2. **No turn worth using?** Then match whatever the camera is doing (steady to steady, drifting the same
   way), with the overall look of the two frames as a smaller signal.

Camera movement is measured by how far the whole picture slides between consecutive frames (phase
correlation on the middle of the screen: the HUD, the minimap and the weapon are cropped away, as they
don't move with the world). A cut only slides while you stay ALIVE, told by the ammo counter being on screen:
on the death and downed screens the camera swings round by itself, and those are not your turns. If you are
already dead where the quiet stretch starts (or still spawning where it ends), that end is not slid at all. EVERY frame of a 60 fps recording is looked at: in a fast turn the picture
moves too far between sparser samples to be read, and the fast turns are the ones worth cutting on.

Everything here works on frame indices (the video's own frame grid) and never writes anything.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable, List, Optional, Tuple

import cv2
import numpy as np

from video.reload_finder import read_ammo

# The part of the screen used to measure camera motion, as fractions (x0, y0, x1, y1): the middle of the
# picture, above the weapon, clear of the minimap / ammo / kill-feed.
MOTION_CROP = (0.15, 0.08, 0.85, 0.62)
MOTION_WIDTH = 224                # the crop is shrunk to this width before measuring
THUMB_SIZE = (16, 9)              # the overall-look thumbnail
VELOCITY_SPAN_SECONDS = 0.3       # how much footage each cut-side velocity is averaged over
TARGET_SAMPLE_HZ = 60.0           # frames per second actually examined: every frame of a 60 fps recording. At 15 a
                                  # second a fast turn read as almost nothing (measured on real footage)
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

# Turns (speeds in widths of the measured area per second)
TURN_MIN_SPEED = 0.35             # slower than this is drifting, not a turn
TURN_MIN_SECONDS = 0.25           # shorter is a twitch: nothing of it would be seen on either side of a cut
TURN_MIN_SWEEP = 0.15             # the picture must have slid at least this far over the whole turn
TURN_DIP_SECONDS = 0.1            # a hesitation this short does not end a turn
TURN_SMOOTH_SECONDS = 0.15        # one glitchy frame (muzzle flash, explosion) is not a change of direction
FAST_TURN_SPEED = 2.0             # as fast as a turn needs to be to score full marks for speed ...
LONG_TURN_SECONDS = 1.0           # ... and as long as it needs to be for full marks for duration
TURN_HALF_SECONDS = 0.15          # at least this much of the turn is seen on each side of the join
MIN_TURN_STRENGTH = 0.6           # a weaker pair of turns is not worth cutting on
STRONG_TURN_STRENGTH = 1.2        # a pair at least this strong ends the search; weaker, and it is widened
MAX_SPEED_MISMATCH = 0.6          # the two halves must move at comparable speeds
MISMATCH_WEIGHT = 1.0             # what lowers a pair of turns' score: different speeds,
OFF_CENTRE_WEIGHT = 0.5           # cutting away from the middle of the turn,
TURN_LOOK_WEIGHT = 1.0            # two very different pictures,
TURN_TIME_WEIGHT = 0.03           # and each extra second of quiet footage kept to reach it
FAST_WORD_SPEED = 1.2             # when both turns are at least this fast the join is called "fast",
LONG_WORD_SECONDS = 0.6           # ... and when both last this long, "long"
LEAD_SECONDS = 1.0                # measured beyond each search range, so a turn crossing its edge is seen whole
GOOD_ENOUGH_QUALITY = 50          # without a turn: a match below this % makes it look wider
AMMO_EVERY_SECONDS = 0.25         # how often the ammo counter is looked for
DEATH_GAP_SECONDS = 2.5           # the counter gone this long = a death screen; shorter = a weapon switch or glare
AMMO_REACH_SECONDS = 0.75         # past the first / last sighting in a stretch, this much still counts as playing
DEAD_SLIDE_SECONDS = 0.5          # dead at the end of a quiet stretch: the cut stays this close to it

# CUT THE SCENE (leave on your next good spin)
GOOD_SPIN_STRENGTH = 0.9          # a weaker swing is only used when there is nothing better
NEXT_SPIN_SECONDS = 12.0          # spins starting this long after the cut may begin are still "the next one"
MID_SPIN_REACH_SECONDS = 0.1      # cutting on a spin that has no partner: this close to its middle
NO_SPIN_SLIDE_SECONDS = 3.0       # no spin at all: the cut stays this close to where it may begin
MAX_ROUNDS_PER_READING = 8        # the number in the gun falling by more than this at once is a change of weapon
MIN_MAGAZINE = 5                  # a smaller number with little in reserve is a grenade or gadget, not a gun
MIN_RESERVE = 10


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
    ammo: Optional[np.ndarray] = None     # (n,) True where the ammo counter was read (only looked for now and then)
    rounds: Optional[np.ndarray] = None   # (n,) the number in the gun where it was read, -1 elsewhere
    spare: Optional[np.ndarray] = None    # (n,) ... and the number in reserve beside it, -1 where not read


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
    turn: str = ""                        # "left" / "right" when the join is in the middle of a turn
    turn_kind: str = ""                   # "fast", "long", "fast, long" or ""
    turn_strength: float = 0.0
    turn_score: float = 0.0               # strength minus what counts against it: which pair of turns won
    before_seconds: float = 0.0           # how much of the turn is seen before the join ...
    after_seconds: float = 0.0            # ... and after it
    playing: bool = True                  # False = a death or spawn screen at one side of the join
    out_spin: str = ""                    # "left" / "right": left on a spin that had no partner on the other side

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


@dataclass
class Turn:
    """One sideways swing of the camera in a measured stretch."""
    first: int                # sample indices into the track, inclusive
    last: int
    direction: int            # +1 = turning left (the picture slides right), -1 = turning right
    seconds: float
    speed: float              # average, in widths of the measured area per second

    @property
    def strength(self) -> float:
        """Fast counts and long counts; a turn that is both counts most."""
        return min(1.0, self.speed / FAST_TURN_SPEED) + min(1.0, self.seconds / LONG_TURN_SECONDS)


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
    rounds: List[int] = []
    spare: List[int] = []
    ammo_every = max(1, int(round(AMMO_EVERY_SECONDS / step_seconds)))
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
        # a big recording is thinned before the smooth resize: the same answer, five times quicker
        thin = max(1, crop.shape[1] // (MOTION_WIDTH * 4))
        crop = crop[::thin, ::thin]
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
        thin = max(1, width // (THUMB_SIZE[0] * 20))
        thumbs.append(
            cv2.resize(frame[::thin, ::thin], THUMB_SIZE, interpolation=cv2.INTER_AREA).astype(np.float32).reshape(-1) / 255.0
        )
        reading = read_ammo(frame) if index // stride % ammo_every == 0 else None
        rounds.append(-1 if reading is None else reading[0])
        spare.append(-1 if reading is None or reading[1] is None else reading[1])
        indices.append(index)

    if len(indices) < 2:
        return None
    shift_arr = np.array(shifts, dtype=np.float32)
    return WindowTrack(
        frames=np.array(indices, dtype=np.int64), step_seconds=step_seconds,
        motion_x=shift_arr[:, 0], motion_y=shift_arr[:, 1], response=shift_arr[:, 2],
        thumbs=np.stack(thumbs).astype(np.float32), ammo=np.array(rounds, dtype=np.int32) >= 0,
        rounds=np.array(rounds, dtype=np.int32), spare=np.array(spare, dtype=np.int32),
    )


def shot_frames(track: WindowTrack) -> List[int]:
    """The frames at which the number in your gun had gone down: you were firing. A fall of more than a burst's worth
    is a change of weapon, a tiny count with next to nothing in reserve is a grenade or gadget, and a number that
    comes straight back was misread."""
    if track.rounds is None:
        return []
    read = np.flatnonzero(track.rounds >= 0)
    shots = []
    for position in range(1, len(read)):
        before, now = int(track.rounds[read[position - 1]]), int(track.rounds[read[position]])
        if not 1 <= before - now <= MAX_ROUNDS_PER_READING:
            continue
        reserve = -1 if track.spare is None else int(track.spare[read[position]])
        if before < MIN_MAGAZINE and not (before - now == 1 and reserve >= MIN_RESERVE):
            continue
        if (read[position] - read[position - 1]) * track.step_seconds > 1.0:
            continue
        if position + 1 < len(read) and int(track.rounds[read[position + 1]]) == before:
            continue
        shots.append(int(track.frames[read[position]]))
    return shots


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


def _playing(track: WindowTrack) -> Optional[np.ndarray]:
    """Per examined frame: False inside a long stretch without the ammo counter (a death or spawn screen).
    None when it is never seen at all."""
    if track.ammo is None or not track.ammo.any():
        return None
    seen = np.flatnonzero(track.ammo)
    reach = int(round(AMMO_REACH_SECONDS / track.step_seconds))
    playing = np.zeros(len(track.ammo), bool)
    playing[max(0, seen[0] - reach):seen[0] + 1] = True
    playing[seen[-1]:seen[-1] + reach + 1] = True
    for earlier, later in zip(seen, seen[1:]):
        if (later - earlier) * track.step_seconds <= DEATH_GAP_SECONDS:
            playing[earlier:later + 1] = True
    return playing


def _sides(
    out_track: WindowTrack, in_track: WindowTrack,
    last_kept_range: Tuple[int, int], first_kept_range: Tuple[int, int],
) -> Tuple[np.ndarray, np.ndarray, bool]:
    """Which frames of each stretch a join may use, and whether you are playing at both ends of the quiet part.
    Each side starts at its own end of the quiet part and goes inwards only while you stay alive."""
    alive = (_playing(out_track), _playing(in_track))
    known = alive[0] is not None or alive[1] is not None          # the ammo counter is part of this recording
    masks, playing = [], True
    for track, living, (low, high), forwards in (
        (out_track, alive[0], last_kept_range, True), (in_track, alive[1], first_kept_range, False),
    ):
        usable = (track.frames >= low) & (track.frames <= high) & _looks_like_gameplay(track)
        if known:
            inside = np.flatnonzero((track.frames >= low) & (track.frames <= high))
            order = inside if forwards else inside[::-1]           # from the end of the quiet part, inwards
            unbroken = np.zeros(len(track.frames), bool)
            if living is not None and len(order):
                unbroken[order] = np.cumprod(living[order]).astype(bool)
            if unbroken.any():
                usable &= unbroken
            else:                                                  # dead (or spawning) here: do not slide
                end = low if forwards else high
                step = max(1, int(round(track.frames[1] - track.frames[0])))
                near = DEAD_SLIDE_SECONDS * step / track.step_seconds
                usable &= np.abs(track.frames - end) <= near
                playing = False
        masks.append(usable)
    return masks[0], masks[1], playing


# ----------------------------------------------------------------------
# Turns
# ----------------------------------------------------------------------
def _smoothed(track: WindowTrack) -> Tuple[np.ndarray, np.ndarray]:
    """Sideways and up/down velocity per examined frame, each the median of the frames around it. Frames whose
    movement could not be read are left out of the median rather than counted as standing still: fast turns are
    the ones that blur."""
    count = len(track.frames)
    good = track.response >= MIN_RESPONSE
    good[0] = False                                        # the first frame has nothing to be compared with
    half = max(1, int(round(TURN_SMOOTH_SECONDS / track.step_seconds / 2)))
    sideways, upwards = np.zeros(count, np.float32), np.zeros(count, np.float32)
    for k in range(count):
        near = slice(max(0, k - half), k + half + 1)
        readable = good[near]
        if readable.any():
            sideways[k] = np.median(track.motion_x[near][readable])
            upwards[k] = np.median(track.motion_y[near][readable])
    return sideways, upwards


def find_turns(track: WindowTrack) -> List[Turn]:
    """Every sideways swing in the stretch that is fast, long and wide enough to cut on."""
    sideways, upwards = _smoothed(track)
    allowed_dip = int(round(TURN_DIP_SECONDS / track.step_seconds))
    turns: List[Turn] = []
    k, count = 0, len(sideways)
    while k < count:
        if abs(sideways[k]) < TURN_MIN_SPEED:
            k += 1
            continue
        direction = 1 if sideways[k] > 0 else -1
        last = ahead = k
        while ahead + 1 < count:
            speed = sideways[ahead + 1] * direction
            if speed >= TURN_MIN_SPEED:
                ahead += 1
                last = ahead
            elif speed > -TURN_MIN_SPEED and ahead + 1 - last <= allowed_dip:
                ahead += 1
            else:
                break
        part = sideways[k:last + 1] * direction
        seconds = (last - k + 1) * track.step_seconds
        sweep = float(np.clip(part, 0.0, None).sum()) * track.step_seconds
        mostly_sideways = np.abs(sideways[k:last + 1]).sum() >= np.abs(upwards[k:last + 1]).sum()
        if seconds >= TURN_MIN_SECONDS - 1e-9 and sweep >= TURN_MIN_SWEEP and mostly_sideways:
            turns.append(Turn(k, last, direction, seconds, sweep / seconds))
        k = last + 1
    return turns


def _looks_apart(out_thumbs: np.ndarray, in_thumbs: np.ndarray) -> np.ndarray:
    """(No, Ni) average difference between every pair of thumbnails, 0..1."""
    result = np.empty((len(out_thumbs), len(in_thumbs)), np.float32)
    for row in range(len(out_thumbs)):
        result[row] = np.abs(in_thumbs - out_thumbs[row]).mean(axis=1)
    return result


def _turn_seam(
    out_track: WindowTrack, in_track: WindowTrack,
    last_kept_range: Tuple[int, int], first_kept_range: Tuple[int, int],
    out_turns: Optional[List[Turn]] = None, time_weight: float = TURN_TIME_WEIGHT,
) -> Optional[SeamChoice]:
    """The best join in the middle of two turns the same way: its first half before the cut, its second half
    after. `out_turns` limits which turns may be left on. None when there is no pair worth cutting on."""
    out_turns = find_turns(out_track) if out_turns is None else out_turns
    in_turns = find_turns(in_track)
    if not out_turns or not in_turns:
        return None
    out_fine, in_fine, playing = _sides(out_track, in_track, last_kept_range, first_kept_range)
    if not playing:
        return None            # a death screen's swings are not your turns
    out_x, out_y = _smoothed(out_track)
    in_x, in_y = _smoothed(in_track)
    per_frame = out_track.step_seconds / max(1, int(round(out_track.frames[1] - out_track.frames[0])))
    half = max(1, int(round(TURN_HALF_SECONDS / out_track.step_seconds)))

    def covered(speeds: np.ndarray, turn: Turn) -> np.ndarray:
        """For each frame of the turn, how much of the whole swing is done by then (0..1)."""
        done = np.cumsum(np.clip(speeds[turn.first:turn.last + 1] * turn.direction, 0.0, None))
        return done / max(float(done[-1]), 1e-9)

    best: Optional[SeamChoice] = None
    for before in out_turns:
        rows = np.arange(before.first + half, before.last + 1)
        rows = rows[out_fine[rows]]
        if not len(rows):
            continue
        before_done = covered(out_x, before)[rows - before.first]
        for after in in_turns:
            strength = 0.65 * min(before.strength, after.strength) + 0.35 * max(before.strength, after.strength)
            if after.direction != before.direction or strength < MIN_TURN_STRENGTH:
                continue
            cols = np.arange(after.first, after.last - half + 1)
            cols = cols[in_fine[cols]]
            if not len(cols):
                continue
            leaving = np.clip(out_x[rows] * before.direction, 0.0, None)
            entering = np.clip(in_x[np.minimum(cols + 1, len(in_x) - 1)] * after.direction, 0.0, None)
            mismatch = (np.abs(leaving[:, None] - entering[None, :])
                        / np.maximum(np.maximum(leaving[:, None], entering[None, :]), TURN_MIN_SPEED))
            off_centre = (np.abs(before_done - 0.5)[:, None]
                          + np.abs(covered(in_x, after)[cols - after.first] - 0.5)[None, :])
            slide = ((out_track.frames[rows] - last_kept_range[0])[:, None]
                     + (first_kept_range[1] - in_track.frames[cols])[None, :]) * per_frame
            apart = _looks_apart(out_track.thumbs[rows], in_track.thumbs[cols])
            cost = (MISMATCH_WEIGHT * mismatch + OFF_CENTRE_WEIGHT * off_centre
                    + TURN_LOOK_WEIGHT * apart + time_weight * slide)
            cost = np.where(mismatch <= MAX_SPEED_MISMATCH, cost, np.inf)
            row, col = np.unravel_index(int(np.argmin(cost)), cost.shape)
            if not np.isfinite(cost[row, col]):
                continue
            score = strength - float(cost[row, col])
            if best is not None and score <= best.turn_score:
                continue
            i, j = int(rows[row]), int(cols[col])
            v_out = (float(out_x[i]), float(out_y[i]))
            v_in = (float(in_x[min(j + 1, len(in_x) - 1)]), float(in_y[min(j + 1, len(in_y) - 1)]))
            side = "left" if before.direction > 0 else "right"
            words = []
            if min(before.speed, after.speed) >= FAST_WORD_SPEED:
                words.append("fast")
            if min(before.seconds, after.seconds) >= LONG_WORD_SECONDS:
                words.append("long")
            difference = float(np.hypot(v_out[0] - v_in[0], v_out[1] - v_in[1]))
            best = SeamChoice(
                last_kept_frame=int(out_track.frames[i]), first_kept_frame=int(in_track.frames[j]),
                out_velocity=v_out, in_velocity=v_in,
                motion_cost=difference / (0.2 + 0.5 * max(np.hypot(*v_out), np.hypot(*v_in))),
                appearance_cost=float(apart[row, col]) * APPEARANCE_WEIGHT * 4.0,
                quality=int(round(100.0 * (1.0 - 0.6 * float(mismatch[row, col])))),
                description=f"turning {side} → turning {side}",
                turn=side, turn_kind=", ".join(words), turn_strength=float(strength), turn_score=score,
                before_seconds=(i - before.first + 1) * out_track.step_seconds,
                after_seconds=(after.last - j) * in_track.step_seconds,
            )
    return best


def choose_seam(
    out_track: WindowTrack, in_track: WindowTrack,
    last_kept_range: Tuple[int, int], first_kept_range: Tuple[int, int],
) -> Optional[SeamChoice]:
    """Best (last kept frame, first kept frame) pair, the first within `last_kept_range` of out_track, the
    second within `first_kept_range` of in_track (both inclusive frame ranges): in the middle of a turn when
    there is one worth cutting on, otherwise the closest match of the camera's movement."""
    seam = (_turn_seam(out_track, in_track, last_kept_range, first_kept_range)
            or _matched_seam(out_track, in_track, last_kept_range, first_kept_range))
    if seam is not None:
        seam.playing = _sides(out_track, in_track, last_kept_range, first_kept_range)[2]
    return seam


def _up_until(track: WindowTrack, start: int, per_frame: float) -> Optional[int]:
    """The last frame at which the ammo counter was actually read before you went down, going on from `start`.
    None if it is not read at all from there. The camera swings round as you fall: that is not one of your spins."""
    if track.ammo is None or not track.ammo.any():
        return None
    seen = track.frames[track.ammo]
    seen = seen[seen >= start - AMMO_REACH_SECONDS / per_frame]
    if not len(seen):
        return None
    last = int(seen[0])
    for frame in seen[1:]:
        if (frame - last) * per_frame > DEATH_GAP_SECONDS:
            break
        last = int(frame)
    return last


def choose_spin_seam(
    out_track: WindowTrack, in_track: WindowTrack,
    last_kept_range: Tuple[int, int], first_kept_range: Tuple[int, int],
) -> Optional[SeamChoice]:
    """The join for CUT THE SCENE: leave on your NEXT good spin and come back in on your best spin the same way.
    With no spin that way on the other side it still leaves on the next spin, and comes in on the closest match."""
    per_frame = out_track.step_seconds / max(1, int(round(out_track.frames[1] - out_track.frames[0])))
    start = last_kept_range[0]
    up_until = _up_until(out_track, start, per_frame)
    if up_until is not None:
        last_kept_range = (start, max(start, min(last_kept_range[1], up_until)))
    out_fine, _in_fine, playing = _sides(out_track, in_track, last_kept_range, first_kept_range)
    seam = None
    if playing:
        spins = [
            turn for turn in find_turns(out_track)
            if out_fine[turn.first:turn.last + 1].any()
            and out_track.frames[turn.first] <= start + NEXT_SPIN_SECONDS / per_frame
        ]
        spins = [turn for turn in spins if turn.strength >= GOOD_SPIN_STRENGTH] or spins
        for spin in spins:
            seam = _turn_seam(out_track, in_track, last_kept_range, first_kept_range, [spin], 0.0)
            if seam is not None:
                return seam
        if spins:
            usable = np.flatnonzero(out_fine[spins[0].first:spins[0].last + 1]) + spins[0].first
            middle = int(out_track.frames[usable[len(usable) // 2]])
            reach = int(round(MID_SPIN_REACH_SECONDS / per_frame))
            seam = _matched_seam(out_track, in_track, (middle - reach, middle + reach), first_kept_range)
            if seam is not None:
                seam.out_spin = "left" if spins[0].direction > 0 else "right"
    if seam is None:
        end = min(last_kept_range[1], start + int(round(NO_SPIN_SLIDE_SECONDS / per_frame)))
        seam = _matched_seam(out_track, in_track, (start, end), first_kept_range)
    if seam is not None:
        seam.playing = playing
    return seam


def _matched_seam(
    out_track: WindowTrack, in_track: WindowTrack,
    last_kept_range: Tuple[int, int], first_kept_range: Tuple[int, int],
) -> Optional[SeamChoice]:
    """The closest match without a turn to cut on. Lower cost = smoother join."""
    out_velocity = _velocities(out_track, ending_here=True)
    in_velocity = _velocities(in_track, ending_here=False)
    out_fine, in_fine, _playing_now = _sides(out_track, in_track, last_kept_range, first_kept_range)
    out_ok = out_fine & ~np.isnan(out_velocity[:, 0])
    in_ok = in_fine & ~np.isnan(in_velocity[:, 0])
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


def _joined(first: WindowTrack, second: WindowTrack) -> WindowTrack:
    """Two measurements of neighbouring footage as one; where they overlap the first one's numbers are used."""
    keep = second.frames > first.frames[-1]

    def both(name: str) -> np.ndarray:
        return np.concatenate([getattr(first, name), getattr(second, name)[keep]])

    return WindowTrack(
        frames=both("frames"), step_seconds=first.step_seconds, motion_x=both("motion_x"),
        motion_y=both("motion_y"), response=both("response"), thumbs=both("thumbs"),
        ammo=None if first.ammo is None or second.ammo is None else both("ammo"),
        rounds=None if first.rounds is None or second.rounds is None else both("rounds"),
        spare=None if first.spare is None or second.spare is None else both("spare"),
    )


def _better(near: Optional[SeamChoice], far: Optional[SeamChoice]) -> Optional[SeamChoice]:
    """Which of the narrow and the wide search to use. Playing beats a death screen, then a turn beats none."""
    if near is None or far is None:
        return near or far
    if near.playing != far.playing:
        return near if near.playing else far
    if near.turn or far.turn:
        if near.turn and far.turn:
            return far if far.turn_score > near.turn_score else near
        return near if near.turn else far
    if near.quality >= GOOD_ENOUGH_QUALITY:
        return near
    return far if far.total_cost < near.total_cost else near


def find_seam(
    capture: "cv2.VideoCapture", fps: float,
    removable_first: int, removable_last: int, search_frames: int,
    should_cancel: Optional[Callable[[], bool]] = None, wider_frames: int = 0,
) -> Optional[SeamChoice]:
    """The best seam for removing (part of) frames removable_first..removable_last. The cut may slide inwards
    by up to `search_frames` at each end: the last kept frame is searched in
    [removable_first - 1, removable_first - 1 + search_frames], the first kept frame in
    [removable_last + 1 - search_frames, removable_last + 1]. Without a strong turn there, it looks again with
    `wider_frames` (measuring only the extra footage). Returns None if the footage can't be read."""
    stride = sample_stride(fps)
    lead = int(round(LEAD_SECONDS * fps / stride)) * stride
    out_range = (removable_first - 1, removable_first - 1 + search_frames)
    in_range = (removable_last + 1 - search_frames, removable_last + 1)
    out_track = measure_window(capture, out_range[0] - lead, out_range[1] + lead, fps, should_cancel)
    in_track = measure_window(capture, in_range[0] - lead, in_range[1] + lead, fps, should_cancel)
    if out_track is None or in_track is None:
        return None
    seam = choose_seam(out_track, in_track, out_range, in_range)
    # (looking wider cannot help a death screen: the ends of the quiet part stay where they are)
    settled = seam is not None and (not seam.playing or seam.turn_strength >= STRONG_TURN_STRENGTH)
    if wider_frames <= search_frames or settled or (should_cancel is not None and should_cancel()):
        return seam

    extra = (wider_frames - search_frames) // stride * stride
    wide_out = (out_range[0], out_range[1] + extra)
    wide_in = (in_range[0] - extra, in_range[1])
    # each extra piece overlaps what was already measured, so that its own first frame is never used
    more_out = measure_window(
        capture, int(out_track.frames[-1]) - stride * 2, wide_out[1] + lead, fps, should_cancel)
    more_in = measure_window(
        capture, int(in_track.frames[0]) - extra, int(in_track.frames[0]) + stride * 2, fps, should_cancel)
    if more_out is None or more_in is None:
        return seam
    wide = choose_seam(_joined(out_track, more_out), _joined(more_in, in_track), wide_out, wide_in)
    return _better(seam, wide)
