"""
data/shorts.py
-----------------
Where each Short starts and ends: the two bookmarks round it. There are three kinds, each its own colour in Resolve.

  WHITE   one kill. A kill with no other within the "join" time gets this clip; kills close together get one each
          as well (where there is room between them), besides the pink or purple clip holding them all
  PINK    kills close together (each within the join time of the one before) that fit in about 20 to 30 seconds
  PURPLE  a kill streak: the kills keep coming, so it is one very long clip from the first shot to after the last reload

  START   halfway through a turn (the screen blurs), about 6 seconds before your first shot of that fight
  END     halfway through a turn the same way, about 4 seconds after your reload

So the end is the first half of a turn and the start is the second half of one: played round again, the turn simply
carries on. This loop comes first: a turn well before or after the wanted time is used to get it. Every clip is also
at least about 15 seconds long, unless dying, coming back in or the ends of the footage leave no room.

Plain rules only. What was on screen around a kill (the ammo counter, the camera's turns) is handed in by a "scene"
(video/short_finder.py reads it from the recording).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

from data.detection import Event

SINGLE, MULTI, STREAK = "single", "multi", "streak"      # the three kinds of clip, in the order they are listed
MULTI_SPAN = 20.0          # kills together, the first to the last within this, are a multi kill; more is a streak
MULTI_LONGEST = 30.0       # a hand-made clip with no colour of ours: longer than this is taken to be a streak
# How far from the wanted moments a turn is looked for, in seconds: the start's turn either side of "before your first
# shot", the end's before / after "after your reload". Near first; wider only while there is no good pair of turns the
# same way, since the loop matters more than the timing.
REACH_NEAR = (3.0, 3.0, 2.0, 5.0)
REACH_FAR = (7.0, 7.0, 4.0, 10.0)
REACH_WIDEST = (15.0, 7.0, 4.0, 16.0)
GOOD_PAIR = 2.4            # two turns the same way whose strengths add up to this need no wider search
LENGTH_SLACK = 2.0         # "at least 15 s, more or less": this much under is as good
SHORT_COST = 0.3           # what each second further under takes off a pair of turns' score
WEAK_COST = 1.0            # what a slower or smaller turn takes off: used when only that gives a loop
WEAK_BLUR = 0.6            # ... it must still be this fast (picture widths a second)
WEAK_SWEEP = 0.15          # ... and slide the picture this far
TIME_COST = 0.1           # what each second away from the wanted moment takes off a turn's score
MISMATCH_COST = 0.8        # what turning at very different speeds at the two ends takes off
FULL_BLUR = 2.5            # a turn this fast (picture widths a second) at its fastest has full marks for blur ...
FULL_SWEEP = 0.8           # ... and one that slides the picture this far (widths) has full marks for size
MIN_SWEEP = 0.25           # a turn that slides the picture less than this is a twitch, not a turn to cut in
SLOWEST_MIDDLE = 0.35      # speeds at the middle of a turn are compared against at least this
FIGHT_GAP = 2.5            # shots this close together belong to one burst of firing
FIGHT_REACH = 8.0          # firing longer before the kill than this is another fight
LAST_SHOT_REACH = 4.0      # no shot this close before a kill: it was not made with this gun (grenade, vehicle)
RELOAD_REACH = 12.0        # a reload later than this after the kill is not "the reload after it"
NO_RELOAD_TAIL = 5.0       # without a reload: end this long after the kill
SHARP = 1.0                # camera movement at least this fast (picture widths a second) blurs the screen
ALIVE_GAP = 2.5            # the ammo counter gone longer than this: a death or spawn screen
MIN_BEFORE_KILL = 2.0      # a kill's own clip needs at least this much before the kill ...
MIN_AFTER_KILL = 1.0       # ... and this much after it
DIED_AFTER_KILL = 0.3      # you went down with the kill: only this much is kept after it
NEIGHBOUR_GAP = 1.0        # a clip stops this far short of the kill beside it
SAME_CLIP = 1.5            # a single-kill clip this close to another at both ends is not listed twice
SLIVER = 0.05              # a gap this small between two stretches already read is not worth reading

READ_BEFORE = 24.0         # how much footage a scene is asked about, round a group of kills
READ_AFTER = 28.0


@dataclass(frozen=True)
class Reading:
    seconds: float
    gun: Optional[int] = None          # rounds in the gun; None: the ammo counter is not on screen
    spare: Optional[int] = None        # rounds in reserve


@dataclass(frozen=True)
class Turn:
    """One sideways turn of the camera, seen whole."""
    seconds: float                     # its middle: half of the picture's slide is done by then
    direction: int                     # +1 turning left, -1 turning right
    peak: float                        # how fast it goes at its fastest (picture widths a second): the blur
    sweep: float                       # how far the picture slides in all (picture widths): how wide the turn is
    speed: float = 0.0                 # how fast it is going at its middle

    @property
    def way(self) -> str:
        return "left" if self.direction > 0 else "right"

    @property
    def strength(self) -> float:
        """0 to 2: fast and wide both count."""
        return min(1.0, self.peak / FULL_BLUR) + min(1.0, self.sweep / FULL_SWEEP)

    @property
    def good(self) -> bool:
        return self.peak >= SHARP and self.sweep >= MIN_SWEEP

    @property
    def usable(self) -> bool:
        """Enough of a turn to loop on, when there is nothing better."""
        return self.peak >= WEAK_BLUR and self.sweep >= WEAK_SWEEP


@dataclass
class Clip:
    first_frame: int                   # in the recording, both inclusive
    last_frame: int
    kills: List[Event]
    fps: float
    start_way: str = ""                # "left" / "right": the start is halfway through a turn that way; "" = no turn
    end_way: str = ""
    looped: bool = False               # both turn the same way, so the end runs into the start
    shot_after: Optional[float] = None       # your first shot comes this long after the start
    reload_before: Optional[float] = None    # the end comes this long after your reload
    back_in: bool = False                    # it starts late: before that you were not playing
    went_down: bool = False                  # it ends early: after that you were not playing
    number: int = 0

    @property
    def start_seconds(self) -> float:
        return self.first_frame / self.fps

    @property
    def end_seconds(self) -> float:
        return (self.last_frame + 1) / self.fps

    @property
    def seconds(self) -> float:
        return (self.last_frame - self.first_frame + 1) / self.fps

    @property
    def combined(self) -> bool:
        return len(self.kills) > 1

    @property
    def turn_start(self) -> bool:
        return bool(self.start_way)

    @property
    def turn_end(self) -> bool:
        return bool(self.end_way)

    @property
    def kind(self) -> str:
        if len(self.kills) == 1:
            return SINGLE
        span = self.kills[-1].timestamp_seconds - self.kills[0].timestamp_seconds
        return MULTI if span <= MULTI_SPAN else STREAK

    @property
    def title(self) -> str:
        first, last = self.kills[0].event_number, self.kills[-1].event_number
        if self.kind == SINGLE:
            return f"Kill #{first}"
        if self.kind == MULTI:
            return f"Kills #{first} to #{last} together"
        return f"Kill streak #{first} to #{last}"

    @property
    def detail(self) -> str:
        """In plain words, why it starts and ends where it does."""
        how = f"Starts halfway through a {self.start_way} turn" if self.start_way else "Starts"
        if self.back_in:
            how += " as soon as you are back in"
        elif self.shot_after is not None:
            how += f", {self.shot_after:.0f} s before your first shot"
        else:
            how += f", {max(0.0, self.kills[0].timestamp_seconds - self.start_seconds):.0f} s before the kill"
        end = f"ends halfway through a {self.end_way} turn" if self.end_way else "ends"
        if self.went_down:
            end += " before you go down"
        elif self.reload_before is not None:
            end += f", {self.reload_before:.0f} s after your reload"
        else:
            end += f", {max(0.0, self.end_seconds - self.kills[-1].timestamp_seconds):.0f} s after the kill"
        loop = f" Both are {self.start_way} turns, so the end runs into the start." if self.looped else ""
        return f"{how}; {end}.{loop}"


# ----------------------------------------------------------------------
# Reading what happened
# ----------------------------------------------------------------------
def shot_times(readings: Sequence[Reading]) -> List[float]:
    """When the number in your gun went down: you were firing."""
    read = [r for r in readings if r.gun is not None]
    shots = []
    for index in range(1, len(read)):
        before, now = read[index - 1], read[index]
        if not 1 <= before.gun - now.gun <= 8 or now.seconds - before.seconds > 1.0:
            continue                   # nothing fired, or a change of weapon
        if before.gun < 5 and not (before.gun - now.gun == 1 and (now.spare or 0) >= 10):
            continue                   # a grenade or gadget count
        if index + 1 < len(read) and read[index + 1].gun == before.gun:
            continue                   # it came straight back: a misread
        shots.append(now.seconds)
    return shots


def firing_start(readings: Sequence[Reading], kill: float) -> Optional[float]:
    """When you started firing in the fight that ended with the kill at `kill`, or None if you were not firing."""
    recent = [s for s in shot_times(readings) if kill - FIGHT_REACH <= s <= kill + 0.5]
    if not recent or kill - recent[-1] > LAST_SHOT_REACH:
        return None
    first = recent[-1]
    for shot in reversed(recent[:-1]):
        if first - shot > FIGHT_GAP:
            break
        first = shot
    return first - 0.25


def _usual(values) -> Optional[int]:
    found = [v for v in values if v is not None]
    return Counter(found).most_common(1)[0][0] if found else None


def reload_time(readings: Sequence[Reading], after: float) -> Optional[float]:
    """The first moment from `after` on at which the number in the gun went up by what the reserve went down. The
    reserve's small digits are often misread on a bright background, so any reading before and any after that add up
    exactly will do."""
    read = [r for r in readings if r.gun is not None]
    for index in range(1, len(read)):
        now = read[index]
        if now.seconds < after:
            continue
        loaded = now.gun - _usual(r.gun for r in read[max(0, index - 4):index])
        if loaded < 3 or not any(now.gun - 8 <= later.gun <= now.gun for later in read[index + 1:index + 40]):
            continue                   # nothing was loaded, or it was one misread frame
        held = {r.spare for r in read[max(0, index - 24):index] if r.spare is not None}
        left = {r.spare for r in read[index:index + 24] if r.spare is not None}
        if any(spare - loaded in left for spare in held):
            return now.seconds
    return None


def alive_span(readings: Sequence[Reading], moment: float) -> Optional[Tuple[float, float]]:
    """From when to when you were playing without a break around `moment`, or None if the ammo counter is not
    there to say (another screen layout)."""
    seen = [r.seconds for r in readings if r.gun is not None]
    if not any(abs(s - moment) <= 2.0 for s in seen):
        return None
    start = seen[0]
    previous = seen[0]
    spans = []
    for second in seen[1:]:
        if second - previous > ALIVE_GAP:
            spans.append((start, previous))
            start = second
        previous = second
    spans.append((start, previous))
    return min(spans, key=lambda s: 0.0 if s[0] <= moment <= s[1] else min(abs(s[0] - moment), abs(s[1] - moment)))


# ----------------------------------------------------------------------
# Choosing where to cut
# ----------------------------------------------------------------------
def _mismatch(first: Turn, second: Turn) -> float:
    """0 (the same speed) to 1 (one of them far faster): how different the two turns feel."""
    quick = max(first.speed, second.speed, SLOWEST_MIDDLE)
    return min(1.0, abs(first.speed - second.speed) / quick)


def runs_into(start: Optional[Turn], end: Optional[Turn]) -> bool:
    """Both turn the same way, so the end's first half and the start's second half make one turn."""
    return start is not None and end is not None and start.direction == end.direction


def _short_of(start: float, end: float, shortest: float) -> float:
    """How many seconds a clip from `start` to `end` is under the shortest wanted, forgiving a little."""
    return max(0.0, shortest - LENGTH_SLACK - (end - start))


def pick_turns(
    starts: Sequence[Turn], ends: Sequence[Turn], wanted: float, target: float, shortest: float = 0.0,
) -> Tuple[Optional[Turn], Optional[Turn]]:
    """(the turn to start in, the turn to end in), either None where there is no turn worth it. A pair turning the same
    way comes first, so the end runs into the start: good turns (fast, wide) with a similar speed at their middles, far
    enough apart for the shortest clip wanted. A few seconds off the wanted moments do not matter much next to that,
    and a weaker turn that loops beats a strong one that does not."""

    def worth(turn: Turn, aim: float) -> float:
        return turn.strength - TIME_COST * abs(turn.seconds - aim) - (0.0 if turn.good else WEAK_COST)

    def pair_worth(pair) -> float:
        start, end = pair
        return (worth(start, wanted) + worth(end, target) - MISMATCH_COST * _mismatch(start, end)
                - SHORT_COST * _short_of(start.seconds, end.seconds, shortest))

    pairs = [(s, e) for s in starts for e in ends if s.usable and e.usable and s.direction == e.direction]
    if pairs:
        return max(pairs, key=pair_worth)
    # no loop to be had: a turn at one end is not worth making the clip shorter than plain timing would
    start = max((t for t in starts if t.good and _short_of(t.seconds, target, shortest)
                 <= _short_of(wanted, target, shortest)), key=lambda t: worth(t, wanted), default=None)
    begins = start.seconds if start else wanted
    end = max((t for t in ends if t.good and _short_of(begins, t.seconds, shortest)
               <= _short_of(begins, target, shortest)), key=lambda t: worth(t, target), default=None)
    return start, end


# ----------------------------------------------------------------------
# Planning the clips
# ----------------------------------------------------------------------
def kill_groups(events: Sequence[Event], together: float) -> List[List[Event]]:
    """The kills in order, those `together` seconds apart or closer side by side."""
    groups: List[List[Event]] = []
    for event in sorted(events, key=lambda e: e.timestamp_seconds):
        if groups and event.timestamp_seconds - groups[-1][-1].timestamp_seconds <= together:
            groups[-1].append(event)
        else:
            groups.append([event])
    return groups


def _span(aim: float, before: float, after: float, lowest: float, highest: float) -> Tuple[float, float]:
    """The stretch from `before` to `after` seconds round `aim`, kept between `lowest` and `highest`, 3 s wide at least."""
    first = min(highest, max(lowest, aim - before))
    return first, min(highest, max(aim + after, first + 3.0))


def _more_turns(scene, found: List[Turn], span: Tuple[float, float], done: Optional[Tuple[float, float]]) -> None:
    """Adds the turns in `span` to `found`, reading only what was not already read as `done`."""
    first, last = span
    parts = [(first, last)] if done is None else [(first, done[0]), (done[1], last)]
    for low, high in parts:
        if high > low:
            found.extend(t for t in scene.turns(low, high) if done is None or not done[0] <= t.seconds <= done[1])


def _settled(start: Optional[Turn], end: Optional[Turn], shortest: float) -> bool:
    """Good enough that looking further would not be worth the reading."""
    return (runs_into(start, end) and start.good and end.good and start.strength + end.strength >= GOOD_PAIR
            and not _short_of(start.seconds, end.seconds, shortest))


def _turns_to_loop(
    scene, wanted, floor, latest, target, low, ceiling, shortest,
) -> Tuple[Optional[Turn], Optional[Turn]]:
    """The turn to start in and the turn to end in. Close to the wanted moments first; wider while there is no good pair
    of turns the same way."""
    starts: List[Turn] = []
    ends: List[Turn] = []
    done_start = done_end = None
    for before_start, after_start, before_end, after_end in (REACH_NEAR, REACH_FAR, REACH_WIDEST):
        span_start = _span(wanted, before_start, after_start, floor, latest)
        span_end = _span(target, before_end, after_end, low, ceiling)
        _more_turns(scene, starts, span_start, done_start)
        _more_turns(scene, ends, span_end, done_end)
        done_start, done_end = span_start, span_end
        start_turn, end_turn = pick_turns(starts, ends, wanted, target, shortest)
        if _settled(start_turn, end_turn, shortest):
            break
    return start_turn, end_turn


def _clip(scene, readings, kills, floor: float, ceiling: float, fps: float, frames: int,
          lead: float, tail: float, shortest: float) -> Optional[Clip]:
    first, last = kills[0].timestamp_seconds, kills[-1].timestamp_seconds
    shot = firing_start(readings, first)
    anchor = shot if shot is not None else first
    living = alive_span(readings, first)
    living_from = None
    if living is not None and living[0] > floor:
        floor = living_from = living[0]
    floor = max(0.0, floor)
    latest = max(floor, min(first - MIN_BEFORE_KILL, anchor))
    asked = anchor - lead                                                # where you asked for it to start

    reload_at = reload_time(readings, last - 0.5)
    if reload_at is not None and reload_at - last > RELOAD_REACH:
        reload_at = None
    target = reload_at + tail if reload_at is not None else last + NO_RELOAD_TAIL
    living = alive_span(readings, last)
    down_at = None
    if living is not None and living[1] < ceiling:
        ceiling = living[1]                                              # it ends before you go down
        if living[1] < readings[-1].seconds - ALIVE_GAP:                 # the counter really went, not just unread
            down_at = living[1]
    ceiling = max(min(ceiling, frames / fps), min(last + DIED_AFTER_KILL, frames / fps))  # the kill is still seen
    low = min(last + MIN_AFTER_KILL, ceiling)
    # long enough: the end later, and where dying or the next kill stops that, the start earlier
    target = min(ceiling, max(low, target, asked + shortest))
    wanted = max(floor, min(asked, target - shortest))
    start_turn, end_turn = _turns_to_loop(scene, wanted, floor, latest, target, low, ceiling, shortest)
    if start_turn is not None:
        start = start_turn.seconds
    else:
        stops = end_turn.seconds if end_turn is not None else target
        start = max(floor, min(wanted, latest, stops - shortest))
    end = end_turn.seconds if end_turn is not None else min(ceiling, max(target, start + shortest))

    first_frame = max(0, int(round(start * fps)))
    # a turn's middle is the last frame shown; a plain end is the moment itself, so the frame before it is the last
    last_frame = min(frames - 1, int(round(end * fps)) - (0 if end_turn is not None else 1))
    if last_frame <= first_frame:
        return None
    return Clip(
        first_frame, last_frame, list(kills), fps,
        start_way=start_turn.way if start_turn is not None else "", end_way=end_turn.way if end_turn is not None else "",
        looped=runs_into(start_turn, end_turn),
        back_in=living_from is not None and start <= living_from + 0.5 and start > asked + 0.5,
        went_down=down_at is not None and end >= down_at - 0.5,
        shot_after=shot - first_frame / fps if shot is not None and shot > first_frame / fps else None,
        reload_before=(last_frame + 1) / fps - reload_at
        if reload_at is not None and reload_at < (last_frame + 1) / fps else None,
    )


def _unread(read: Sequence[Tuple[float, float]], start: float, end: float) -> List[Tuple[float, float]]:
    """The parts of `start`..`end` that are in none of the stretches in `read`."""
    gaps, at = [], start
    for low, high in sorted(read):
        if low >= end:
            break
        if high > at:
            if low > at:
                gaps.append((at, low))
            at = high
    if at < end:
        gaps.append((at, end))
    return [(low, high) for low, high in gaps if high - low > SLIVER]


class _Remembering:
    """A scene that keeps what it has read about turns: the clips of one group look round much the same moments, and no
    footage is read twice for them."""

    def __init__(self, scene):
        self._scene, self._read, self._turns = scene, [], []

    def readings(self, start: float, end: float):
        return self._scene.readings(start, end)

    def turns(self, start: float, end: float) -> List[Turn]:
        for low, high in _unread(self._read, start, end):
            self._turns.extend(self._scene.turns(low, high))
            self._read.append((low, high))
        return [turn for turn in self._turns if start <= turn.seconds <= end]


def _same_clip(first: Clip, second: Clip) -> bool:
    return (abs(first.start_seconds - second.start_seconds) <= SAME_CLIP
            and abs(first.end_seconds - second.end_seconds) <= SAME_CLIP)


def plan_group(
    scene, group: Sequence[Event], previous: Optional[Event], following: Optional[Event], fps: float, frames: int,
    lead: float, tail: float, shortest: float = 0.0,
) -> List[Clip]:
    """The clips for one group of kills: the one holding them all (a kill on its own, kills together, or a streak: see
    Clip.kind) and, for kills close together, a white clip for each kill that has room to stand alone."""
    if fps <= 0 or frames <= 0 or not group:
        return []
    first, last = group[0].timestamp_seconds, group[-1].timestamp_seconds
    readings = scene.readings(max(0.0, first - READ_BEFORE), min(frames / fps, last + READ_AFTER))
    outer_floor = previous.timestamp_seconds + NEIGHBOUR_GAP if previous is not None else 0.0
    outer_ceiling = following.timestamp_seconds - NEIGHBOUR_GAP if following is not None else frames / fps

    scene = _Remembering(scene)        # the group's clip and the first / last kill's own one read the same turns
    joint = _clip(scene, readings, group, outer_floor, outer_ceiling, fps, frames, lead, tail, shortest)
    if len(group) == 1:
        return [joint] if joint else []

    singles = []
    for position, kill in enumerate(group):
        floor = group[position - 1].timestamp_seconds + NEIGHBOUR_GAP if position else outer_floor
        ceiling = group[position + 1].timestamp_seconds - NEIGHBOUR_GAP if position + 1 < len(group) else outer_ceiling
        if kill.timestamp_seconds - floor < MIN_BEFORE_KILL or ceiling - kill.timestamp_seconds < MIN_AFTER_KILL:
            continue                   # too close to its neighbour to stand alone
        if ceiling - floor < shortest:             # not that long between its neighbours: it may show them too
            floor, ceiling = outer_floor, outer_ceiling
        own = _clip(scene, readings, [kill], floor, ceiling, fps, frames, lead, tail, shortest)
        if own is None or any(_same_clip(own, other) for other in ([joint] if joint else []) + singles):
            continue
        singles.append(own)
    return ([joint] if joint else []) + singles


def arrange(clips: Sequence[Clip]) -> List[Clip]:
    """In the order they start (a clip holding several kills before the single one that starts with it), numbered from 1."""
    ordered = sorted(clips, key=lambda c: (c.first_frame, not c.combined, c.last_frame))
    for number, clip in enumerate(ordered, 1):
        clip.number = number
    return ordered
