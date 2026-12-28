"""
tests/test_shorts.py
-----------------------
The bookmarks: the three kinds of clip and where each starts and ends (data/shorts.py), what is read from the footage
for it (video/short_finder.py), and putting them into a pretend Resolve and saving the clips (resolve/short_export.py).
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

import numpy as np

from data import shorts
from data.detection import Event
from data.shorts import Reading, Turn
from resolve import short_export
from resolve.camera_overlay import CameraOverlayError
from tests import helpers
from tests.test_camera import FakeClip, FakeItem, FakeProject, FakeTimeline, START
from video import short_finder
from video.short_finder import turn_middles

FPS = 60.0
FRAMES = 60 * 600


def kill(number: int, seconds: float) -> Event:
    return Event(number, seconds, int(seconds * 60), "00:00:00:00", event_end_seconds=seconds + 2)


def readings(start: float, end: float, shots=(), reload_at=None, dead=(), gun=30, spare=150):
    """The ammo counter every quarter second: a round fewer at each time in `shots`, loaded back to 30 from the
    reserve at `reload_at`, and not on screen inside each (from, to) of `dead`."""
    found, moment, reloaded = [], start, False
    while moment <= end:
        fired = sum(1 for shot in shots if shot <= moment + 1e-9)
        loaded, held = gun - fired, spare
        if reload_at is not None and moment >= reload_at:
            loaded, held, reloaded = gun, spare - fired, True
        if any(low <= moment <= high for low, high in dead):
            found.append(Reading(moment))
        else:
            found.append(Reading(moment, loaded, held))
        moment += 0.25
    return found


def turn(seconds, direction, peak=2.0, sweep=0.6, speed=1.5):
    """A good turn (the numbers are picture widths: how fast at its fastest, how far it slides, speed at its middle)."""
    return Turn(seconds, direction, peak, sweep, speed)


class Scene:
    def __init__(self, shots=(), reload_at=None, dead=(), turns=()):
        self.shots, self.reload_at, self.dead, self.all_turns = shots, reload_at, dead, list(turns)
        self.asked = []                # every (from, until) the footage was asked about for turns

    def readings(self, start, end):
        return readings(start, end, self.shots, self.reload_at, self.dead)

    def turns(self, start, end):
        self.asked.append((start, end))
        return [t for t in self.all_turns if start <= t.seconds <= end]


def plan(scene, *seconds, together=16.0, lead=6.0, tail=4.0, shortest=0.0):
    events = [kill(number, at) for number, at in enumerate(seconds, 1)]
    groups = shorts.kill_groups(events, together)
    clips = []
    for position, group in enumerate(groups):
        clips += shorts.plan_group(
            scene, group, groups[position - 1][-1] if position else None,
            groups[position + 1][0] if position + 1 < len(groups) else None, FPS, FRAMES, lead, tail, shortest)
    return shorts.arrange(clips)


class ReadingTheAmmoCounter(unittest.TestCase):
    def test_firing_is_the_number_going_down(self):
        shown = readings(0, 10, shots=(5.0, 5.25, 5.5, 8.0))
        self.assertEqual(shorts.shot_times(shown), [5.0, 5.25, 5.5, 8.0])
        self.assertEqual(shorts.firing_start(shown, 5.5), 4.75)

    def test_a_kill_without_gunfire_near_it_has_no_firing_start(self):
        self.assertIsNone(shorts.firing_start(readings(0, 20, shots=(3.0,)), 15.0))

    def test_a_reload_is_the_gun_up_by_what_the_reserve_went_down(self):
        self.assertEqual(shorts.reload_time(readings(0, 20, shots=(5.0, 5.25, 5.5, 5.75), reload_at=8.0), 5.0), 8.0)
        self.assertIsNone(shorts.reload_time(readings(0, 20, shots=(5.0, 5.25, 5.5, 5.75)), 5.0))

    def test_misread_reserve_numbers_do_not_hide_it(self):
        shown = readings(0, 20, shots=(5.0, 5.25, 5.5, 5.75), reload_at=8.0)
        shown = [Reading(r.seconds, r.gun, 1 if 6.0 <= r.seconds < 9.0 else r.spare) for r in shown]
        self.assertIsNotNone(shorts.reload_time(shown, 5.0))

    def test_alive_is_the_counter_being_there(self):
        shown = readings(0, 30, dead=((0, 9.9), (20.1, 30)))
        self.assertEqual(shorts.alive_span(shown, 15.0), (10.0, 20.0))
        self.assertIsNone(shorts.alive_span([Reading(t) for t in range(30)], 15.0), "no counter: nothing to go on")


class WhereAClipStartsAndEnds(unittest.TestCase):
    FIRING = (100.0, 100.25, 100.5, 100.75, 101.0)          # the first shot is at 99.75: 6 s earlier is 93.75

    def test_it_starts_and_ends_halfway_through_turns_the_same_way(self):
        scene = Scene(self.FIRING, reload_at=103.0, turns=[
            turn(93.8, 1), turn(96.0, -1, peak=3.0, sweep=0.8), turn(107.4, 1), turn(109.0, -1, peak=1.2, sweep=0.3)])
        (clip,) = plan(scene, 101.0)
        self.assertEqual(clip.first_frame, round(93.8 * 60), "the middle of the turn is the first frame shown")
        self.assertEqual(clip.last_frame, round(107.4 * 60), "... and the middle of the other is the last")
        self.assertEqual((clip.start_way, clip.end_way, clip.looped), ("left", "left", True))
        self.assertIn("Starts halfway through a left turn, 6 s before your first shot", clip.detail)
        self.assertIn("ends halfway through a left turn, 4 s after your reload", clip.detail)
        self.assertIn("Both are left turns, so the end runs into the start.", clip.detail)

    def test_a_good_pair_near_the_wanted_moments_means_nothing_further_away_is_read(self):
        scene = Scene(self.FIRING, reload_at=103.0, turns=[turn(93.8, 1), turn(107.4, 1)])
        plan(scene, 101.0)
        self.assertTrue(scene.asked)
        self.assertGreaterEqual(min(a for a, _ in scene.asked), 93.75 - 3.0 - 0.01)
        self.assertLessEqual(max(b for _, b in scene.asked), 107.0 + 5.0 + 0.01)

    def test_turns_further_off_are_used_when_nothing_near_runs_into_the_start(self):
        scene = Scene(self.FIRING, reload_at=103.0, turns=[turn(88.0, -1), turn(114.5, -1), turn(107.4, 1)])
        (clip,) = plan(scene, 101.0)
        self.assertAlmostEqual(clip.start_seconds, 88.0, places=1)
        self.assertAlmostEqual(clip.end_seconds, 114.5, delta=0.02)
        self.assertEqual((clip.start_way, clip.end_way, clip.looped), ("right", "right", True))

    def test_a_pair_the_same_way_beats_a_better_turn_the_other_way(self):
        scene = Scene(self.FIRING, reload_at=103.0, turns=[
            turn(93.8, 1, peak=3.0, sweep=0.8), turn(107.4, -1, peak=3.0, sweep=0.8), turn(108.0, 1, peak=1.2, sweep=0.4)])
        (clip,) = plan(scene, 101.0)
        self.assertEqual((clip.start_way, clip.end_way, clip.looped), ("left", "left", True))
        self.assertAlmostEqual(clip.end_seconds, 108.0, delta=0.02)

    def test_without_a_matching_pair_each_end_still_takes_its_best_turn(self):
        (clip,) = plan(Scene(self.FIRING, reload_at=103.0, turns=[turn(93.8, 1), turn(107.4, -1)]), 101.0)
        self.assertEqual((clip.start_way, clip.end_way, clip.looped), ("left", "right", False))
        self.assertNotIn("runs into", clip.detail)

    def test_a_weak_flick_is_not_a_turn_to_cut_in(self):
        weak = [turn(93.8, 1, peak=0.5), turn(107.4, 1, sweep=0.1)]
        (clip,) = plan(Scene(self.FIRING, reload_at=103.0, turns=weak), 101.0)
        self.assertFalse(clip.turn_start or clip.turn_end)
        self.assertAlmostEqual(clip.start_seconds, 93.75, places=1)

    def test_without_a_turn_it_still_leaves_six_seconds_and_four_after_the_reload(self):
        (clip,) = plan(Scene(self.FIRING, reload_at=103.0), 101.0)
        self.assertAlmostEqual(clip.start_seconds, 93.75, places=1)
        self.assertAlmostEqual(clip.end_seconds, 107.0, places=1)
        self.assertFalse(clip.turn_start or clip.turn_end)
        self.assertIn("Starts, 6 s before your first shot; ends, 4 s after your reload.", clip.detail)

    def test_it_starts_when_you_are_back_in_after_a_death(self):
        (clip,) = plan(Scene(self.FIRING, dead=((0, 97.9),)), 101.0)
        self.assertAlmostEqual(clip.start_seconds, 98.0, places=1)
        self.assertIn("as soon as you are back in", clip.detail)

    def test_it_does_not_start_in_a_turn_from_before_you_were_back_in(self):
        scene = Scene(self.FIRING, dead=((0, 97.9),), turns=[turn(95.0, 1), turn(99.0, 1)])
        (clip,) = plan(scene, 101.0)
        self.assertGreaterEqual(clip.start_seconds, 98.0)

    def test_it_ends_before_you_go_down(self):
        (clip,) = plan(Scene(self.FIRING, dead=((102.6, 200),)), 101.0)
        self.assertLessEqual(clip.end_seconds, 102.6)
        self.assertGreaterEqual(clip.end_seconds, 101.3, "the kill itself is still in it")
        self.assertIn("before you go down", clip.detail)
        self.assertNotIn("before you go down", plan(Scene(self.FIRING), 101.0)[0].detail)

    def test_a_kill_without_your_gun_starts_six_seconds_before_it(self):
        (clip,) = plan(Scene(), 200.0)
        self.assertAlmostEqual(clip.start_seconds, 194.0, places=1)
        self.assertAlmostEqual(clip.end_seconds, 205.0, places=1)
        self.assertIn("before the kill", clip.detail)

    def test_the_ends_of_the_recording_are_not_overrun(self):
        first, last = plan(Scene(), 3.0, 598.0)
        self.assertEqual(first.first_frame, 0)
        self.assertEqual(last.last_frame, FRAMES - 1)


class LongEnoughAndLooping(unittest.TestCase):
    FIRING = WhereAClipStartsAndEnds.FIRING

    def test_a_clip_is_at_least_fifteen_seconds(self):
        (clip,) = plan(Scene(), 200.0, shortest=15.0)
        self.assertEqual((clip.start_seconds, clip.seconds), (194.0, 15.0))

    def test_where_dying_ends_it_early_it_starts_earlier_instead(self):
        (clip,) = plan(Scene(self.FIRING, dead=((102.6, 200),)), 101.0, shortest=15.0)
        self.assertLessEqual(clip.end_seconds, 102.6)
        self.assertAlmostEqual(clip.seconds, 15.0, delta=0.1)

    def test_with_no_room_either_side_the_clip_is_just_shorter(self):
        (clip,) = plan(Scene(self.FIRING, dead=((0, 97.9), (102.6, 200))), 101.0, shortest=15.0)
        self.assertGreaterEqual(clip.start_seconds, 98.0)
        self.assertLess(clip.seconds, 6.0)

    def test_two_loops_the_long_enough_one_is_taken(self):
        turns = [turn(197.0, 1), turn(207.5, 1), turn(191.0, -1), turn(212.0, -1)]
        self.assertAlmostEqual(plan(Scene(turns=turns), 200.0)[0].start_seconds, 197.0, places=1)
        (clip,) = plan(Scene(turns=turns), 200.0, shortest=15.0)
        self.assertEqual((clip.start_seconds, clip.start_way), (191.0, "right"))
        self.assertAlmostEqual(clip.end_seconds, 212.0, delta=0.02)

    def test_the_loop_is_looked_for_fifteen_seconds_further_out(self):
        scene = Scene(self.FIRING, reload_at=103.0, turns=[turn(80.0, 1), turn(121.0, 1)])
        (clip,) = plan(scene, 101.0)
        self.assertEqual((clip.start_seconds, clip.looped), (80.0, True))
        self.assertAlmostEqual(clip.end_seconds, 121.0, delta=0.02)

    def test_a_weaker_turn_that_loops_beats_no_loop(self):
        scene = Scene(self.FIRING, reload_at=103.0, turns=[
            turn(93.8, 1, peak=0.8, sweep=0.2), turn(107.4, 1, peak=0.8, sweep=0.2),
            turn(108.0, -1, peak=3.0, sweep=0.8)])
        (clip,) = plan(scene, 101.0)
        self.assertEqual((clip.start_way, clip.end_way, clip.looped), ("left", "left", True))

    def test_a_strong_loop_further_out_beats_a_weak_one_near(self):
        scene = Scene(self.FIRING, reload_at=103.0, turns=[
            turn(93.8, 1, peak=0.8, sweep=0.2), turn(107.4, 1, peak=0.8, sweep=0.2),
            turn(88.0, -1), turn(114.5, -1)])
        (clip,) = plan(scene, 101.0)
        self.assertEqual((clip.start_way, clip.looped), ("right", True))

    def test_multi_or_streak_is_how_far_apart_the_kills_are_not_how_long_the_clip_is(self):
        turns = [turn(80.0, 1), turn(140.0, 1)]
        clip = plan(Scene(turns=turns), 100.0, 110.0)[0]
        self.assertEqual(clip.kind, shorts.MULTI)
        self.assertEqual(plan(Scene(), 100.0, 115.0, 130.0)[0].kind, shorts.STREAK)

    def test_without_a_loop_a_turn_is_not_worth_a_short_clip(self):
        scene = Scene(turns=[turn(194.0, 1), turn(204.0, -1)])
        (clip,) = plan(scene, 200.0, shortest=15.0)
        self.assertEqual((clip.start_way, clip.end_way), ("left", ""))
        self.assertAlmostEqual(clip.seconds, 15.0, delta=0.1)
        self.assertEqual(plan(scene, 200.0)[0].end_way, "right", "with no shortest length it cuts in that turn")

    def test_no_footage_is_read_twice_for_one_group(self):
        scene = Scene()
        plan(scene, 100.0, 107.0, 114.0, 121.0, shortest=15.0)
        asked = sorted(scene.asked)
        for (_, until), (from_, _) in zip(asked, asked[1:]):
            self.assertLessEqual(until, from_ + 1e-9)

    def test_a_kill_beside_another_may_show_it_to_be_long_enough(self):
        clips = plan(Scene(), 100.0, 107.0, shortest=15.0)
        self.assertTrue(all(clip.seconds >= 13.0 for clip in clips), [c.seconds for c in clips])
        self.assertEqual(sorted(clip.kind for clip in clips), [shorts.MULTI, shorts.SINGLE, shorts.SINGLE])


class TheThreeKindsOfClip(unittest.TestCase):
    def test_a_kill_on_its_own_is_a_normal_one(self):
        (clip,) = plan(Scene(), 100.0)
        self.assertEqual((clip.kind, clip.title), (shorts.SINGLE, "Kill #1"))

    def test_kills_close_together_are_a_multi_clip_of_up_to_thirty_seconds_and_each_is_also_a_normal_one(self):
        clips = plan(Scene(), 100.0, 107.0, 300.0)
        self.assertEqual([(c.kind, c.title) for c in clips], [
            (shorts.MULTI, "Kills #1 to #2 together"), (shorts.SINGLE, "Kill #1"), (shorts.SINGLE, "Kill #2"),
            (shorts.SINGLE, "Kill #3")])
        self.assertEqual([c.number for c in clips], [1, 2, 3, 4])
        together, first, second = clips[0], clips[1], clips[2]
        self.assertLessEqual(together.seconds, shorts.MULTI_LONGEST)
        self.assertLessEqual(together.start_seconds, 100.0 - 5)
        self.assertGreaterEqual(together.end_seconds, 107.0 + 4)
        self.assertLessEqual(first.end_seconds, 106.0, "the first one's own clip stops short of the second kill")
        self.assertGreaterEqual(second.start_seconds, 101.0)

    def test_kills_that_keep_coming_are_a_long_streak_end_to_end_and_each_is_also_a_normal_one(self):
        clips = plan(Scene(), 100.0, 114.0, 128.0, 142.0, 400.0)
        streak, *others = clips
        self.assertEqual((streak.kind, streak.title), (shorts.STREAK, "Kill streak #1 to #4"))
        self.assertGreater(streak.seconds, shorts.MULTI_LONGEST)
        self.assertLessEqual(streak.start_seconds, 100.0 - 5)
        self.assertGreaterEqual(streak.end_seconds, 142.0 + 4)
        self.assertEqual([(c.kind, c.title) for c in others], [(shorts.SINGLE, f"Kill #{n}") for n in range(1, 6)])

    def test_kills_too_close_to_stand_alone_are_only_in_the_clip_holding_them_all(self):
        clips = plan(Scene(), 100.0, 101.0)
        self.assertEqual([c.title for c in clips], ["Kills #1 to #2 together"])
        three = plan(Scene(), 100.0, 102.0, 104.0)
        self.assertEqual((three[0].kind, three[0].title), (shorts.MULTI, "Kills #1 to #3 together"))
        self.assertNotIn("Kill #3", [c.title for c in three], "no room before it for a clip of its own")

    def test_sixteen_seconds_apart_is_together_seventeen_is_not(self):
        self.assertEqual([c.kind for c in plan(Scene(), 100.0, 116.0)], [shorts.MULTI, shorts.SINGLE, shorts.SINGLE])
        self.assertEqual([c.kind for c in plan(Scene(), 100.0, 117.0)], [shorts.SINGLE, shorts.SINGLE])

    def test_how_close_is_adjustable(self):
        self.assertEqual(len(plan(Scene(), 100.0, 112.0, together=8.0)), 2)
        self.assertEqual(plan(Scene(), 100.0, 112.0, together=15.0)[0].title, "Kills #1 to #2 together")

    def test_the_same_stretch_of_footage_is_not_read_twice_for_one_group(self):
        scene = Scene(turns=[turn(94.0, 1), turn(112.0, 1)])
        plan(scene, 100.0, 107.0)
        self.assertEqual(len(scene.asked), len(set((round(a, 3), round(b, 3)) for a, b in scene.asked)))


class TheCounterInATank(unittest.TestCase):
    def test_it_stands_in_for_the_infantry_counter(self):
        class Capture:
            def set(self, *_):
                return True

            def grab(self):
                return True

            def read(self):
                return True, np.zeros((1440, 2560, 3), np.uint8)

        with mock.patch.object(short_finder, "read_ammo", return_value=None), \
                mock.patch.object(short_finder, "read_vehicle_ammo", return_value=31):
            found = short_finder.SceneReader(Capture(), FPS).readings(0.0, 1.0)
        self.assertEqual([(r.gun, r.spare) for r in found], [(31, None)] * 5)


class FindingTheClips(unittest.TestCase):
    def test_the_counter_is_read_once_however_many_kills_look_at_the_footage(self):
        sampled, shown = [], []

        class Capture:
            at = 0

            def isOpened(self):
                return True

            def set(self, _what, frame):
                self.at = int(frame)

            def grab(self):
                self.at += 1
                return True

            def read(self):
                sampled.append(self.at)
                self.at += 1
                return True, np.zeros((4, 4, 3), np.uint8)

            def release(self):
                pass

        with mock.patch.object(short_finder, "read_ammo", return_value=None), \
                mock.patch.object(short_finder, "read_vehicle_ammo", return_value=None), \
                mock.patch.object(short_finder, "measure_window", return_value=None):
            clips = short_finder.find_clips(
                "", [kill(1, 100.0), kill(2, 130.0), kill(3, 400.0)], FPS, FRAMES, 6.0, 4.0, 16.0, 15.0,
                on_progress=lambda done, total: shown.append((done, total)), open_capture=Capture)
        self.assertEqual([c.title for c in clips], ["Kill #1", "Kill #2", "Kill #3"])
        self.assertEqual(len(sampled), len(set(sampled)), "kills 1 and 2 share most of their footage")
        wanted = (158 - 76) + (428 - 376)           # seconds: round kills 1 and 2 together, and round kill 3
        self.assertAlmostEqual(len(sampled), wanted * 4, delta=4)
        self.assertEqual(shown[-1][0], shown[-1][1])
        self.assertEqual([done for done, _ in shown], list(range(1, len(shown) + 1)))


class TheTurnMiddles(unittest.TestCase):
    @staticmethod
    def track(speeds):
        """A measured stretch of 600 frames at 60 per second where the picture slides at `speeds` (frame -> speed)."""
        sideways = np.zeros(600, np.float32)
        for frames, speed in speeds:
            sideways[frames] = speed
        return mock.Mock(
            frames=np.arange(600), motion_x=sideways, motion_y=np.zeros(600, np.float32),
            response=np.ones(600, np.float32), step_seconds=1 / 60.0)

    def test_the_middle_is_where_half_the_slide_is_done(self):
        # one turn left that is fast to begin with and then slows, and a steady one right
        track = self.track([(slice(200, 210), 4.0), (slice(210, 230), 1.0), (slice(400, 430), -1.5)])
        left, right = turn_middles(track, 60.0)
        self.assertEqual((left.direction, right.direction), (1, -1))
        self.assertTrue(200 <= left.seconds * 60 <= 212, "much of the slide is done early: the middle is near the start")
        self.assertAlmostEqual(right.seconds * 60, 415, delta=3)
        self.assertGreater(left.peak, 3.0)
        self.assertGreater(right.sweep, 0.5)
        self.assertEqual(right.way, "right")

    def test_a_slow_drift_and_a_turn_cut_off_by_the_edge_are_not_turns(self):
        track = self.track([(slice(100, 130), 0.2), (slice(590, 600), 3.0)])
        self.assertEqual(turn_middles(track, 60.0), [])

    def test_fast_and_wide_scores_higher(self):
        self.assertGreater(turn(1, 1, peak=3.0, sweep=1.0).strength, turn(1, 1, peak=1.2, sweep=0.3).strength)
        self.assertTrue(turn(1, 1).good)
        self.assertFalse(turn(1, 1, peak=0.5).good)
        self.assertFalse(turn(1, 1, sweep=0.1).good)


class InResolve(unittest.TestCase):
    def setUp(self):
        root = helpers.make_temp_dir(self)
        self.recording = os.path.join(root, "match.mkv")
        helpers.write_text(self.recording, "")
        self.project = FakeProject()
        self.timeline = FakeTimeline(self.project, "match timeline")
        self.project.timelines.append(self.timeline)
        self.project.current = self.timeline
        # the recording from 10 s on
        self.timeline.tracks[1] = [FakeItem(FakeClip(self.recording), START, 60 * 300, 600)]
        # a multi kill, a kill on its own and a streak, all on the part of the recording that is on the timeline
        found = plan(Scene(), 100.0, 107.0, 200.0, 230.0, 244.0, 258.0)
        wanted = ("Kills #1 to #2 together", "Kill #3", "Kill streak #4 to #6")
        self.clips = shorts.arrange([next(c for c in found if c.title == title) for title in wanted])

    def test_each_kind_of_clip_has_its_own_colour_round_it(self):
        self.assertEqual([c.kind for c in self.clips], [shorts.MULTI, shorts.SINGLE, shorts.STREAK])
        self.timeline.markers[5] = {"color": "Red", "name": "Kill", "customData": ""}
        outcome = short_export.place_markers(self.project, self.recording, self.clips, 60.0)
        self.assertEqual((outcome.added, outcome.wanted, outcome.off_timeline), (6, 6, 0))
        ours = {f: m for f, m in self.timeline.markers.items() if m["customData"].startswith("bf5short")}
        for clip, colour in zip(self.clips, ("Pink", "Cream", "Purple")):
            for frame in (clip.first_frame, clip.last_frame):
                self.assertEqual(ours[frame - 600]["color"], colour, clip.title)
        self.assertEqual(ours[self.clips[0].first_frame - 600]["name"], "SHORT 1 START (Kills #1 to #2 together)")
        self.assertEqual(ours[self.clips[2].last_frame - 600]["name"], "SHORT 3 END (Kill streak #4 to #6)")
        short_export.place_markers(self.project, self.recording, self.clips, 60.0)
        self.assertEqual(len(self.timeline.markers), 7, "pressing again replaces them, and leaves the red one")

    def test_the_kind_is_read_back_from_the_colour(self):
        marker = {"color": "Pink"}
        self.assertEqual(short_export.kind_of_marker(marker, 10.0), shorts.MULTI)
        self.assertEqual(short_export.kind_of_marker({"color": "Purple"}, 5.0), shorts.STREAK)
        self.assertEqual(short_export.kind_of_marker({"color": "Cream"}, 99.0), shorts.SINGLE)
        self.assertEqual(short_export.kind_of_marker({"color": "Blue"}, 99.0), shorts.STREAK, "a hand-made one: by length")
        self.assertEqual(short_export.kind_of_marker({"color": "Blue"}, 12.0), shorts.SINGLE)

    def test_two_clips_starting_on_one_frame_sit_side_by_side(self):
        same = [shorts.Clip(6600, 7200, [kill(1, 110.0)], 60.0, number=1),
                shorts.Clip(6600, 7300, [kill(2, 111.0)], 60.0, number=2)]
        short_export.place_markers(self.project, self.recording, same, 60.0)
        starts = sorted(f for f, m in self.timeline.markers.items() if m["customData"].endswith(":start"))
        self.assertEqual(starts, [6000, 6001])

    def test_a_timeline_without_the_recording_is_refused(self):
        self.timeline.tracks[1] = []
        with self.assertRaisesRegex(CameraOverlayError, "does not have match.mkv on it"):
            short_export.place_markers(self.project, self.recording, self.clips, 60.0)

    def test_footage_that_was_cut_away_is_counted(self):
        self.timeline.tracks[1] = [FakeItem(FakeClip(self.recording), START, 60 * 40, 60 * 90)]      # 90 s to 130 s
        outcome = short_export.place_markers(self.project, self.recording, plan(Scene(), 100.0, 300.0), 60.0)
        self.assertEqual((outcome.added, outcome.off_timeline), (2, 2))

    def save(self, render):
        with mock.patch.object(short_export, "render_timeline_to_file", side_effect=render):
            return short_export.save_clips(
                self.project, self.recording, self.clips, short_export.shorts_folder(self.recording), "bottom_left",
                0.25, lambda r: None, lambda p: False, 0.0, 0.842)

    def test_every_clip_is_rendered_vertical_into_the_shorts_folder(self):
        asked = []

        def render(project, timeline, folder, name, **more):
            asked.append((timeline.GetName(), folder, name, more["size"], timeline.settings["timelineResolutionHeight"]))
            return mock.Mock(path=os.path.join(folder, name + ".mp4"))

        outcome = self.save(render)
        self.assertEqual((len(outcome.files), outcome.wanted, outcome.problem), (3, 3, ""))
        self.assertTrue(outcome.without_camera)
        folder = os.path.join(os.path.dirname(self.recording), "Shorts", "match")
        self.assertEqual(asked[0], ("match - SHORT 01", folder, "match - SHORT 01", (1080, 1920), "1920"))
        self.assertIs(self.project.current, self.timeline, "the timeline that was open is open again")
        self.assertEqual(
            self.project.render_settings, {"FormatWidth": 1920, "FormatHeight": 1080, "SelectAllFrames": True})

    def test_a_render_that_fails_is_said_and_stops(self):
        def render(*_args, **_more):
            raise short_export.ResolveRenderError("Resolve would not start the render.")

        outcome = self.save(render)
        self.assertEqual((outcome.files, outcome.problem), ([], "Resolve would not start the render."))
        self.assertIs(self.project.current, self.timeline)


if __name__ == "__main__":
    unittest.main()
