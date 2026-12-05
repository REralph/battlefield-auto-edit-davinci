"""Dead-air cutting: the plan (which gaps, how much is kept), the seam finder (does the camera keep doing the
same thing across a join?), the Resolve timeline builder against a fake Resolve, and the cut-list files."""

import csv
import json
import os
import shutil
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np

from data.config import AppConfig
from data.detection import Event
from resolve.resolve_controller import (
    CutTimelineResult, ResolveCutError, ResolveRenderError, create_cut_timeline, find_source_media_item,
    find_timeline_by_name, render_timeline_to_file,
)
from tests import helpers
from video import seam_finder
from video.dead_air import CutPlan, CutSettings, plan_cuts, read_seam_frames, write_cut_list

FPS = 30.0


def kill(number, start, end=None):
    return Event(
        event_number=number, timestamp_seconds=start, frame_number=int(start * FPS), timecode="",
        event_end_seconds=end if end is not None else start + 1.0,
    )


def plan_without_footage(events, frame_count, **settings):
    """The plan with no seam search (search_seconds=0 never opens any footage)."""
    base = dict(search_seconds=0.0)
    base.update(settings)
    return plan_cuts(events, "no-such-video.mp4", FPS, frame_count, CutSettings(**base))


# ----------------------------------------------------------------------
class TheFifteenSecondRule(unittest.TestCase):
    def cuts(self, events, **settings):
        base = dict(min_gap_seconds=15, keep_after_seconds=3, keep_before_seconds=4, trim_start=False, trim_end=False)
        base.update(settings)
        return plan_without_footage(events, 200 * 30, **base).cuts

    def test_kills_fifteen_seconds_apart_or_closer_are_never_cut_apart(self):
        for later in (15.0, 20.0, 24.9, 25.0):
            with self.subTest(later=later):
                self.assertEqual(self.cuts([kill(1, 10, 11), kill(2, later, later + 1)]), [])

    def test_further_apart_than_fifteen_seconds_the_quiet_middle_is_cut(self):
        cuts = self.cuts([kill(1, 10, 11), kill(2, 26, 27)])
        self.assertEqual(len(cuts), 1)
        self.assertEqual((cuts[0].removed_first, cuts[0].removed_last), (int(14 * FPS), int(22 * FPS) - 1))

    def test_the_distance_is_measured_bookmark_to_bookmark(self):
        """A skull that stays on screen a while does not make two kills 'closer' than their bookmarks are."""
        self.assertEqual(len(self.cuts([kill(1, 10, 15), kill(2, 28, 29)], keep_after_seconds=2, keep_before_seconds=2)), 1)

    def test_a_new_setting_starts_at_fifteen_and_only_cut(self):
        self.assertEqual((AppConfig().edit_min_gap_seconds, AppConfig().edit_mode, CutSettings().min_gap_seconds), (15.0, "cut_only", 15.0))
        self.assertEqual(AppConfig.from_dict({"edit_mode": "shred"}).edit_mode, "cut_only")


class SettingsFromBeforeTheRule(unittest.TestCase):
    def setUp(self):
        directory = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, directory, True)
        self.path = os.path.join(directory, "config.json")

    def test_an_older_file_gets_the_new_fifteen_seconds_and_keeps_everything_else(self):
        helpers.write_text(self.path, json.dumps({"edit_min_gap_seconds": 16, "edit_keep_after_seconds": 8, "edit_keep_before_seconds": 13, "marker_name": "Frag"}))
        from data.config import load_config
        config = load_config(self.path)
        self.assertEqual((config.edit_min_gap_seconds, config.edit_keep_after_seconds, config.edit_keep_before_seconds, config.marker_name), (15.0, 8.0, 13.0, "Frag"))

    def test_a_number_chosen_after_the_change_is_kept(self):
        from data.config import load_config, save_config
        save_config(AppConfig(edit_min_gap_seconds=40.0), self.path)
        self.assertEqual(load_config(self.path).edit_min_gap_seconds, 40.0)


class SplitPieces(unittest.TestCase):
    def plan(self):
        return plan_without_footage([kill(1, 40, 41), kill(2, 100, 101), kill(3, 160, 161)], 200 * 30, min_gap_seconds=15, keep_after_seconds=3, keep_before_seconds=4)

    def test_the_pieces_cover_the_whole_recording_with_nothing_missing(self):
        plan = self.plan()
        pieces = plan.split_segments()
        self.assertEqual((pieces[0][0], pieces[-1][1]), (0, plan.frame_count - 1))
        for before, after in zip(pieces, pieces[1:]):
            self.assertEqual(after[0], before[1] + 1)
        quiet = [(a, b) for a, b, is_quiet in pieces if is_quiet]
        self.assertEqual(quiet, [(c.removed_first, c.removed_last) for c in plan.active_cuts])
        kept = [(a, b) for a, b, is_quiet in pieces if not is_quiet]
        self.assertEqual(kept, plan.keep_segments())

    def test_a_cut_switched_off_is_not_split(self):
        plan = self.plan()
        plan.cuts[1].enabled = False
        self.assertEqual(sum(1 for *_x, quiet in plan.split_segments() if quiet), len(plan.cuts) - 1)

    def test_with_no_cuts_the_recording_is_one_piece(self):
        plan = plan_without_footage([kill(1, 10, 11), kill(2, 20, 21)], 25 * 30, min_gap_seconds=15)
        self.assertEqual(plan.split_segments(), [(0, 25 * 30 - 1, False)])


class CuttingMidTurn(unittest.TestCase):
    @staticmethod
    def track(first_frame, velocities):
        n = len(velocities)
        thumbs = np.tile(np.linspace(0.2, 0.8, 16 * 9 * 3, dtype=np.float32), (n, 1))     # every frame looks alike
        return seam_finder.WindowTrack(
            frames=np.arange(first_frame, first_frame + 2 * n, 2, dtype=np.int64), step_seconds=1 / 15,
            motion_x=np.array(velocities, np.float32), motion_y=np.zeros(n, np.float32),
            response=np.ones(n, np.float32), thumbs=thumbs,
        )

    def test_two_halves_of_a_left_turn_are_preferred_over_two_still_moments(self):
        out_track = self.track(0, [0.0] * 20 + [0.5] * 20)          # still, then turning left
        in_track = self.track(1000, [0.5] * 20 + [0.0] * 20)        # turning left, then still
        seam = seam_finder.choose_seam(out_track, in_track, (0, 80), (1000, 1080))
        self.assertEqual(seam.description, "turning left → turning left")

    def test_a_turn_is_never_joined_to_the_opposite_turn_just_to_be_mid_turn(self):
        out_track = self.track(0, [0.0] * 20 + [0.5] * 20)
        in_track = self.track(1000, [-0.5] * 20 + [0.0] * 20)
        seam = seam_finder.choose_seam(out_track, in_track, (0, 80), (1000, 1080))
        self.assertEqual(seam.description, "steady → steady")


class QuietPiecesInResolve(unittest.TestCase):
    def build(self, accepts=True):
        clip = FakeClip("C:/v/rec.mkv")
        pool = FakeMediaPool(FakeFolder([clip]))
        if not accepts:
            real = pool._build

            def build(*args, **kwargs):
                timeline = real(*args, **kwargs)
                for item in timeline._items:
                    item.accepts_colour = False
                return timeline
            pool._build = build
        project = FakeCutProject(pool)
        result = create_cut_timeline(project, FakeCurrentTimeline(), "C:/v/rec.mkv", [(0, 99), (100, 199), (200, 299)], "split", highlight=[False, True, False])
        return pool, result

    def test_only_the_flagged_pieces_are_coloured(self):
        pool, result = self.build()
        self.assertEqual((result.quiet_pieces, result.coloured), (1, 1))
        self.assertEqual([item.colour for item in pool.timelines[-1].GetItemListInTrack("video", 1)], [None, "Orange", None])

    def test_a_resolve_that_will_not_colour_still_gives_the_split_and_says_how_many(self):
        _pool, result = self.build(accepts=False)
        self.assertEqual((result.quiet_pieces, result.coloured, result.placed_clips), (1, 0, 3))

    def test_a_normal_cut_timeline_colours_nothing(self):
        pool = FakeMediaPool(FakeFolder([FakeClip("C:/v/rec.mkv")]))
        result = create_cut_timeline(FakeCutProject(pool), FakeCurrentTimeline(), "C:/v/rec.mkv", [(0, 99)], "cut")
        self.assertEqual((result.quiet_pieces, result.coloured), (0, 0))


class PlanningTests(unittest.TestCase):
    def test_a_long_gap_is_cut_but_the_margins_around_the_kills_stay(self):
        # kill 1 ends at 11 s, kill 2 starts at 71 s: 60 s apart. Keep 3 s after and 4 s before.
        plan = plan_without_footage([kill(1, 10, 11), kill(2, 71, 72)], 100 * 30, trim_start=False, trim_end=False)
        self.assertEqual(len(plan.cuts), 1)
        cut = plan.cuts[0]
        self.assertEqual((cut.kind, cut.after_event, cut.before_event), ("gap", 1, 2))
        self.assertEqual(cut.removed_first, int(14 * FPS))            # 11 + 3 s kept
        self.assertEqual(cut.removed_last, int(67 * FPS) - 1)         # 71 - 4 s kept
        self.assertAlmostEqual(cut.removed_seconds, 53.0, places=2)

    def test_gaps_shorter_than_the_threshold_are_left_alone(self):
        plan = plan_without_footage(
            [kill(1, 10, 11), kill(2, 25, 26), kill(3, 60, 61)], 120 * 30, trim_start=False, trim_end=False,
        )
        self.assertEqual([(c.after_event, c.before_event) for c in plan.cuts], [(2, 3)], "kill 1 -> 2 is only 14 s apart")

    def test_the_threshold_is_adjustable(self):
        events = [kill(1, 10, 11), kill(2, 40, 41)]                    # 29 s apart
        self.assertEqual(len(plan_without_footage(events, 3000, min_gap_seconds=20, trim_start=False, trim_end=False).cuts), 1)
        self.assertEqual(len(plan_without_footage(events, 3000, min_gap_seconds=30, trim_start=False, trim_end=False).cuts), 0)

    def test_footage_before_the_first_and_after_the_last_kill_is_trimmed_on_request(self):
        events = [kill(1, 100, 101), kill(2, 130, 131)]
        total = 300 * 30
        both = plan_without_footage(events, total)
        kinds = [(c.kind, c.removed_first, c.removed_last) for c in both.cuts]
        self.assertEqual(kinds[0], ("start", 0, int(96 * FPS) - 1))                    # keeps 4 s before kill 1
        self.assertEqual(kinds[-1], ("end", int(134 * FPS), total - 1))                # kill 2 ends at 131; keeps 3 s after
        self.assertEqual([c.kind for c in both.cuts], ["start", "gap", "end"], "the 29 s between the kills is over 20 s")
        only_start = plan_without_footage(events, total, trim_end=False)
        self.assertEqual([c.kind for c in only_start.cuts if c.kind != "gap"], ["start"])
        none = plan_without_footage(events, total, trim_start=False, trim_end=False)
        self.assertEqual([c.kind for c in none.cuts if c.kind != "gap"], [])

    def test_a_kill_near_the_very_start_or_end_is_not_trimmed(self):
        plan = plan_without_footage([kill(1, 12, 13), kill(2, 28, 29)], 40 * 30, min_gap_seconds=20)
        self.assertEqual(plan.cuts, [], "12 s before the first kill and 11 s after the last are both under 20 s")

    def test_events_are_used_in_time_order_and_a_manual_event_without_an_end_works(self):
        manual = Event(event_number=9, timestamp_seconds=90.0, frame_number=2700, timecode="")   # no event_end_seconds
        plan = plan_without_footage([manual, kill(1, 10, 11)], 200 * 30, trim_start=False, trim_end=False)
        self.assertEqual([(c.after_event, c.before_event) for c in plan.cuts], [(1, 9)])
        self.assertAlmostEqual(plan.cuts[0].start_seconds, 14.0, places=2)

    def test_no_events_means_no_plan(self):
        self.assertEqual(plan_without_footage([], 3000).cuts, [])

    def test_keep_segments_are_the_footage_between_the_cuts(self):
        plan = plan_without_footage([kill(1, 10, 11), kill(2, 71, 72)], 100 * 30, trim_start=False, trim_end=False)
        cut = plan.cuts[0]
        self.assertEqual(plan.keep_segments(), [(0, cut.removed_first - 1), (cut.removed_last + 1, 100 * 30 - 1)])
        kept = sum(b - a + 1 for a, b in plan.keep_segments())
        self.assertEqual(kept + cut.removed_frames, 100 * 30, "every frame is either kept or removed, none lost or doubled")
        self.assertAlmostEqual(plan.new_seconds + plan.removed_seconds, plan.original_seconds, places=3)

    def test_a_cut_switched_off_keeps_its_footage(self):
        plan = plan_without_footage([kill(1, 10, 11), kill(2, 71, 72)], 100 * 30)
        for cut in plan.cuts:
            cut.enabled = False
        self.assertEqual(plan.keep_segments(), [(0, 100 * 30 - 1)])
        self.assertEqual(plan.removed_seconds, 0.0)

    def test_head_and_tail_trims_leave_no_empty_segments(self):
        plan = plan_without_footage([kill(1, 100, 101), kill(2, 200, 201)], 300 * 30)
        segments = plan.keep_segments()
        self.assertTrue(all(a <= b for a, b in segments))
        self.assertEqual(segments[0][0], int(96 * FPS), "the video now starts 4 s before the first kill")
        self.assertEqual(segments[-1][1], int(204 * FPS) - 1, "and ends 3 s after the last")
        for (a1, b1), (a2, b2) in zip(segments, segments[1:]):
            self.assertLess(b1, a2)

    def test_settings_are_clamped_and_junk_falls_back(self):
        clamped = CutSettings(min_gap_seconds=1, keep_after_seconds=-5, keep_before_seconds=1e9, search_seconds=float("nan")).clamped()
        self.assertEqual(clamped.min_gap_seconds, 5.0)
        self.assertEqual(clamped.keep_after_seconds, 0.0)
        self.assertEqual(clamped.keep_before_seconds, 120.0)
        self.assertEqual(clamped.search_seconds, CutSettings().search_seconds)

    def test_settings_round_trip_through_the_config(self):
        config = AppConfig()
        settings = CutSettings(min_gap_seconds=45, keep_after_seconds=2, keep_before_seconds=6, search_seconds=9,
                               trim_start=False, trim_end=True)
        settings.store_in(config)
        again = AppConfig.from_dict(config.to_dict())
        self.assertEqual(CutSettings.from_config(again), settings)

    def test_a_damaged_config_falls_back_to_the_edit_defaults(self):
        config = AppConfig.from_dict({"edit_min_gap_seconds": "soon", "edit_keep_after_seconds": 1e12, "edit_trim_start": "yes"})
        self.assertEqual(config.edit_min_gap_seconds, 15.0)
        self.assertEqual(config.edit_keep_after_seconds, 120.0)
        self.assertTrue(config.edit_trim_start)

    def test_progress_and_cancel_are_reported(self):
        messages = []
        plan = plan_cuts([kill(1, 10, 11), kill(2, 71, 72)], "no-such-video.mp4", FPS, 3000,
                         CutSettings(search_seconds=0, trim_start=False, trim_end=False),
                         progress=lambda d, t, m: messages.append((d, t)))
        self.assertTrue(messages and messages[-1][0] == messages[-1][1])
        cancelled = plan_cuts([kill(1, 10, 11), kill(2, 71, 72)], "no-such-video.mp4", FPS, 3000,
                              CutSettings(search_seconds=0), should_cancel=lambda: True)
        self.assertTrue(cancelled.cancelled)


# ----------------------------------------------------------------------
class SeamTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="bf5_seam_")
        cls.addClassCleanup(shutil.rmtree, cls.dir, True)

        # The camera: turns LEFT until 7.9 s, then RIGHT until 11 s, then still until 44 s, then turns
        # RIGHT until 47.5 s, then LEFT. (pan < 0 = left.) Two kills: one at 5 s, one at 52 s.
        def pan(t):
            if t < 7.9:
                return -3.0
            if t < 11.0:
                return 3.0
            if t < 44.0:
                return 0.0
            if t < 47.5:
                return 3.0
            return -3.0

        cls.path = os.path.join(cls.dir, "turns.avi")
        helpers.write_motion_clip(cls.path, 60, pan, fps=FPS)
        cls.frame_count = 60 * 30

    def open(self):
        capture = cv2.VideoCapture(self.path)
        self.addCleanup(capture.release)
        return capture

    def test_a_left_turn_reads_as_turning_left_and_a_right_turn_as_turning_right(self):
        capture = self.open()
        left = seam_finder.measure_window(capture, int(2 * FPS), int(4 * FPS), FPS)
        right = seam_finder.measure_window(capture, int(9 * FPS), int(10.5 * FPS), FPS)
        still = seam_finder.measure_window(capture, int(20 * FPS), int(22 * FPS), FPS)
        for track, expected in ((left, "turning left"), (right, "turning right"), (still, "steady")):
            velocity = seam_finder._velocities(track, ending_here=True)
            mid = velocity[len(velocity) // 2]
            self.assertEqual(seam_finder.describe_motion((float(mid[0]), float(mid[1]))), expected)

    def test_the_cut_joins_two_moments_where_the_camera_moves_the_same_way(self):
        capture = self.open()
        # Remove 8 s .. 49 s; the cut may slide up to 4 s into each end.
        seam = seam_finder.find_seam(capture, FPS, int(8 * FPS), int(49 * FPS), int(4 * FPS))
        self.assertIsNotNone(seam)
        first_word, last_word = [part.strip() for part in seam.description.split("\u2192")]
        self.assertEqual(first_word, last_word, f"camera motion must carry on across the join: {seam.description}")
        self.assertNotEqual(first_word, "", seam.description)
        vx_out, vx_in = seam.out_velocity[0], seam.in_velocity[0]
        self.assertGreater(vx_out * vx_in, -1e-6, "never opposite turn directions")
        self.assertGreaterEqual(seam.quality, 60)

    def test_the_obvious_cut_at_the_two_ends_would_have_been_a_visible_jump(self):
        # Cutting right at the kept margins (almost no sliding) joins a still camera to a left turn: a visible
        # lurch. Letting the cut slide finds the right-turn / right-turn pair instead.
        capture = self.open()
        naive = seam_finder.find_seam(capture, FPS, int(8 * FPS), int(49 * FPS), 4)
        smart = seam_finder.find_seam(capture, FPS, int(8 * FPS), int(49 * FPS), int(4 * FPS))
        self.assertIsNotNone(naive)
        self.assertIsNotNone(smart)
        naive_out, naive_in = [part.strip() for part in naive.description.split("→")]
        self.assertNotEqual(naive_out, naive_in, f"the scenario must make the plain cut a mismatch: {naive.description}")
        self.assertGreater(smart.quality, naive.quality + 20)
        self.assertLess(smart.total_cost, naive.total_cost)

    def test_the_seam_stays_inside_the_allowed_window(self):
        capture = self.open()
        seam = seam_finder.find_seam(capture, FPS, int(8 * FPS), int(49 * FPS), int(4 * FPS))
        self.assertGreaterEqual(seam.last_kept_frame, int(8 * FPS) - 1)
        self.assertLessEqual(seam.last_kept_frame, int(8 * FPS) - 1 + int(4 * FPS))
        self.assertGreaterEqual(seam.first_kept_frame, int(49 * FPS) + 1 - int(4 * FPS))
        self.assertLessEqual(seam.first_kept_frame, int(49 * FPS) + 1)

    def test_plan_cuts_uses_the_finder_and_moves_the_cut_inwards_only(self):
        settings = CutSettings(min_gap_seconds=10, keep_after_seconds=2, keep_before_seconds=2, search_seconds=4,
                               trim_start=False, trim_end=False)
        plan = plan_cuts([kill(1, 5, 6), kill(2, 52, 53)], self.path, FPS, self.frame_count, settings)
        self.assertEqual(len(plan.cuts), 1)
        cut = plan.cuts[0]
        self.assertIsNotNone(cut.seam)
        self.assertGreaterEqual(cut.removed_first, int(8 * FPS), "never cuts into the 2 s kept after the kill")
        self.assertLessEqual(cut.removed_last, int(50 * FPS) - 1, "never cuts into the 2 s kept before the next kill")
        self.assertEqual(cut.removed_first, cut.seam.last_kept_frame + 1)
        self.assertEqual(cut.removed_last, cut.seam.first_kept_frame - 1)
        self.assertIn("\u2192", cut.seam_text)

    def test_a_fade_to_black_is_never_chosen_as_the_join(self):
        path = os.path.join(self.dir, "fade.avi")
        # steady camera throughout, but 8-12 s and 44-48 s are near-black (a death screen / fade)
        helpers.write_motion_clip(path, 60, lambda t: 0.0, fps=FPS, dark=[(8, 12), (44, 48)])
        capture = cv2.VideoCapture(path)
        self.addCleanup(capture.release)
        seam = seam_finder.find_seam(capture, FPS, int(8 * FPS), int(49 * FPS), int(8 * FPS))
        self.assertIsNotNone(seam)
        dark = [(int(8 * FPS), int(12 * FPS)), (int(44 * FPS), int(48 * FPS))]
        for name, frame in (("last kept", seam.last_kept_frame), ("first kept", seam.first_kept_frame)):
            self.assertFalse(any(a <= frame < b for a, b in dark), f"{name} frame {frame} is inside a dark stretch")

    def test_all_dark_footage_gives_no_seam_rather_than_a_bad_one(self):
        path = os.path.join(self.dir, "black.avi")
        helpers.write_motion_clip(path, 30, lambda t: 0.0, fps=FPS, dark=[(0, 30)])
        capture = cv2.VideoCapture(path)
        self.addCleanup(capture.release)
        self.assertIsNone(seam_finder.find_seam(capture, FPS, int(8 * FPS), int(25 * FPS), int(3 * FPS)))

    def test_a_clip_that_cannot_be_read_gives_no_seam(self):
        capture = cv2.VideoCapture(os.path.join(self.dir, "missing.avi"))
        self.assertIsNone(seam_finder.find_seam(capture, FPS, 300, 900, 60))

    def test_read_seam_frames_returns_both_pieces_in_order(self):
        frames, split = read_seam_frames(self.path, int(10 * FPS), int(45 * FPS), FPS, seconds=0.5, max_width=96)
        self.assertGreater(split, 3)
        self.assertGreater(len(frames) - split, 3)
        self.assertLessEqual(frames[0].shape[1], 96)
        self.assertEqual(read_seam_frames(os.path.join(self.dir, "nope.avi"), 10, 20, FPS), ([], 0))

    def test_cancelling_stops_a_measurement(self):
        capture = self.open()
        self.assertIsNone(seam_finder.measure_window(capture, 0, 600, FPS, should_cancel=lambda: True))


# ----------------------------------------------------------------------
class FakeClip:
    def __init__(self, path, frames=100000):
        self._props = {"File Path": path, "Frames": str(frames)}

    def GetClipProperty(self, name=None):
        return self._props.get(name, "")


class FakeFolder:
    def __init__(self, clips=(), subfolders=()):
        self.clips, self.subfolders = list(clips), list(subfolders)

    def GetClipList(self):
        return self.clips

    def GetSubFolderList(self):
        return self.subfolders


class FakeTimelineItem:
    def __init__(self, pool_item, frames, accepts_colour=True):
        self._pool_item, self._frames = pool_item, frames
        self.colour = None
        self.accepts_colour = accepts_colour

    def SetClipColor(self, colour):
        if self.accepts_colour:
            self.colour = colour
        return self.accepts_colour

    def GetMediaPoolItem(self):
        return self._pool_item

    def GetDuration(self):
        return self._frames


class FakeBuiltTimeline:
    def __init__(self, items, name="built"):
        self._items = items
        self._name = name

    def GetItemListInTrack(self, kind, index):
        if self._items is RuntimeError:
            raise RuntimeError("Resolve went away")
        return self._items if (kind, index) == ("video", 1) else []

    def GetName(self):
        return self._name


class FakeCurrentTimeline:
    def __init__(self, items=()):
        self._items = list(items)

    def GetTrackCount(self, kind):
        return 1

    def GetItemListInTrack(self, kind, index):
        return self._items


class FakeMediaPool:
    def __init__(self, root, from_clips="ok", existing_names=(), append_ok=True, off_by=0, verify_fails=False,
                 import_mode="ok"):
        self.root = root
        self.import_mode = import_mode          # "ok" | "refuses" | "raises"
        self.imports = []                       # the path lists ImportMedia was asked for
        self.from_clips = from_clips            # "ok" | "raises" | "none"
        self.existing = set(existing_names)
        self.append_ok = append_ok
        self.off_by = off_by                    # Resolve places this many frames fewer per clip
        self.verify_fails = verify_fails
        self.calls = []
        self.current = None
        self.timelines = []

    def GetRootFolder(self):
        return self.root

    def ImportMedia(self, paths):
        self.imports.append(list(paths))
        if self.import_mode == "raises":
            raise RuntimeError("Resolve went away")
        if self.import_mode == "refuses":
            return []
        clips = [FakeClip(path) for path in paths]
        self.root.clips.extend(clips)
        return clips

    def _build(self, infos, name="built"):
        items = [FakeTimelineItem(i["mediaPoolItem"], i["endFrame"] - i["startFrame"] + 1 - self.off_by) for i in infos]
        return FakeBuiltTimeline(RuntimeError if self.verify_fails else items, name)

    def CreateTimelineFromClips(self, name, infos):
        self.calls.append(("from_clips", name, infos))
        if self.from_clips == "raises":
            raise AttributeError("not in this Resolve build")
        if self.from_clips == "none" or name in self.existing:
            return None
        self.existing.add(name)
        timeline = self._build(infos, name)
        self.timelines.append(timeline)
        return timeline

    def CreateEmptyTimeline(self, name):
        self.calls.append(("empty", name))
        if name in self.existing:
            return None
        self.existing.add(name)
        self.current = FakeBuiltTimeline([], name)
        self.timelines.append(self.current)
        return self.current

    def AppendToTimeline(self, infos):
        self.calls.append(("append", infos))
        if not self.append_ok:
            return []
        self.current._items = self._build(infos)._items
        return [object()] * len(infos)


class FakeCutProject:
    """A Resolve project: its media pool, its timelines and a scriptable render queue (Deliver page)."""

    def __init__(self, pool):
        self.pool = pool
        self.current_timeline = None            # what is open on the Edit page before anything is built
        self.set_current = []
        # --- render queue ---
        self.render_formats = {"MP4": "mp4", "QuickTime": "mov"}
        self.render_codecs = {"mp4": {"H.264": "H264", "H.265": "H265"}, "mov": {"ProRes 422": "ProRes422"}}
        self.current_format = {"format": "mov", "codec": "ProRes422"}
        self.set_timeline_ok = True
        self.settings_ok = True
        self.quality_ok = True
        self.job_id = "job-1"
        self.start_ok = True
        self.status_script = [("Rendering", 10), ("Rendering", 55), ("Complete", 100)]
        self.write_output = True
        self.in_progress = True
        self.render_calls = []
        self.settings_seen = []
        self.format_history = []
        self.stopped = 0
        self._status_calls = 0
        self._target = None

    def GetMediaPool(self):
        return self.pool

    def GetCurrentTimeline(self):
        return self.current_timeline

    def SetCurrentTimeline(self, timeline):
        self.set_current.append(timeline)
        return self.set_timeline_ok

    def GetTimelineCount(self):
        return len(self.pool.timelines)

    def GetTimelineByIndex(self, index):
        return self.pool.timelines[index - 1]

    def GetRenderFormats(self):
        return dict(self.render_formats)

    def GetRenderCodecs(self, render_format):
        return dict(self.render_codecs.get(render_format, {}))

    def GetCurrentRenderFormatAndCodec(self):
        return dict(self.current_format)

    def SetCurrentRenderFormatAndCodec(self, render_format, codec):
        self.format_history.append((render_format, codec))
        self.current_format = {"format": render_format, "codec": codec}
        return True

    def SetRenderSettings(self, settings):
        self.settings_seen.append(dict(settings))
        if not self.settings_ok or ("VideoQuality" in settings and not self.quality_ok):
            return False
        self._target = settings
        return True

    def AddRenderJob(self):
        self.render_calls.append("add")
        return self.job_id

    def StartRendering(self, *args, **kwargs):
        self.render_calls.append("start")
        return self.start_ok

    def IsRenderingInProgress(self):
        return self.in_progress

    def StopRendering(self):
        self.stopped += 1

    def GetRenderJobStatus(self, job_id):
        script = self.status_script
        status, percent = script[min(self._status_calls, len(script) - 1)] if script else ("", 0)
        self._status_calls += 1
        if status == "Complete" and self.write_output and self._target:
            extension = self.current_format["format"]
            path = os.path.join(self._target["TargetDir"], f"{self._target['CustomName']}.{extension}")
            with open(path, "wb") as handle:
                handle.write(b"x" * 123456)
        return {"JobStatus": status, "CompletionPercentage": percent} if status else {}


class ResolveCutTests(unittest.TestCase):
    SOURCE = r"C:\Videos\BF5\game.mkv"

    def setUp(self):
        self.clip = FakeClip(self.SOURCE)
        self.segments = [(0, 599), (1200, 1799), (3000, 3299)]

    def make(self, **pool_kwargs):
        pool = FakeMediaPool(FakeFolder([self.clip]), **pool_kwargs)
        return FakeCutProject(pool), pool

    def test_a_new_timeline_is_built_from_the_kept_segments_and_checked_afterwards(self):
        project, pool = self.make()
        result = create_cut_timeline(project, FakeCurrentTimeline(), self.SOURCE, self.segments, "BF5 cut - game")
        self.assertIsInstance(result, CutTimelineResult)
        self.assertTrue(result.verified)
        self.assertEqual((result.placed_clips, result.placed_frames), (3, 600 + 600 + 300))
        kind, name, infos = pool.calls[0]
        self.assertEqual((kind, name), ("from_clips", "BF5 cut - game"))
        self.assertEqual([(i["startFrame"], i["endFrame"]) for i in infos], self.segments)
        self.assertTrue(all(i["mediaPoolItem"] is self.clip for i in infos))

    def test_the_source_clip_is_found_on_the_current_timeline_first(self):
        on_timeline = FakeClip(self.SOURCE.lower())          # Windows paths compare case-insensitively
        timeline = FakeCurrentTimeline([FakeTimelineItem(on_timeline, 10)])
        project = FakeCutProject(FakeMediaPool(FakeFolder([])))
        self.assertIs(find_source_media_item(project, timeline, self.SOURCE), on_timeline)

    def test_the_media_pool_is_searched_including_sub_folders(self):
        deep = FakeClip(self.SOURCE)
        root = FakeFolder([FakeClip(r"C:\other.mkv")], [FakeFolder([], [FakeFolder([deep])])])
        project = FakeCutProject(FakeMediaPool(root))
        self.assertIs(find_source_media_item(project, FakeCurrentTimeline(), self.SOURCE), deep)

    def recording_outside_resolve(self, **pool_kwargs):
        """A recording that really is on disk, and a Resolve project whose Media Pool does not have it."""
        path = os.path.join(helpers.make_temp_dir(self), "game.mkv")
        helpers.write_text(path, "footage")
        pool = FakeMediaPool(FakeFolder([FakeClip(r"C:\other.mkv")]), **pool_kwargs)
        return path, FakeCutProject(pool), pool

    def test_a_recording_that_is_not_in_resolve_is_added_to_the_media_pool(self):
        path, project, pool = self.recording_outside_resolve()
        result = create_cut_timeline(project, FakeCurrentTimeline(), path, self.segments, "cut")
        self.assertEqual(pool.imports, [[os.path.normpath(path)]])
        self.assertTrue(result.added_to_media_pool)
        self.assertTrue(result.verified)
        self.assertTrue(all(i["mediaPoolItem"] is pool.root.clips[-1] for i in pool.calls[0][2]), "built from the new item")

    def test_it_is_added_only_once(self):
        path, project, pool = self.recording_outside_resolve()
        create_cut_timeline(project, FakeCurrentTimeline(), path, self.segments, "cut")
        again = create_cut_timeline(project, FakeCurrentTimeline(), path, self.segments, "cut")
        self.assertEqual(len(pool.imports), 1)
        self.assertFalse(again.added_to_media_pool)

    def test_a_recording_already_in_resolve_is_not_imported(self):
        project, pool = self.make()
        result = create_cut_timeline(project, FakeCurrentTimeline(), self.SOURCE, self.segments, "cut")
        self.assertEqual(pool.imports, [])
        self.assertFalse(result.added_to_media_pool)

    def test_a_project_with_no_timeline_open_will_do(self):
        path, project, _pool = self.recording_outside_resolve()
        self.assertTrue(create_cut_timeline(project, None, path, self.segments, "cut").verified)

    def test_a_recording_resolve_will_not_take_is_explained_and_nothing_is_built(self):
        path, project, pool = self.recording_outside_resolve(import_mode="refuses")
        with self.assertRaises(ResolveCutError) as raised:
            create_cut_timeline(project, FakeCurrentTimeline(), path, self.segments, "x")
        for words in ("game.mkv", "Media Pool", "Remux"):
            self.assertIn(words, str(raised.exception))
        self.assertEqual(pool.calls, [])

    def test_an_import_that_blows_up_is_reported(self):
        path, project, pool = self.recording_outside_resolve(import_mode="raises")
        with self.assertRaisesRegex(ResolveCutError, "Resolve went away"):
            create_cut_timeline(project, FakeCurrentTimeline(), path, self.segments, "x")
        self.assertEqual(pool.calls, [])

    def test_a_recording_that_has_been_moved_is_not_handed_to_resolve(self):
        project = FakeCutProject(FakeMediaPool(FakeFolder([])))
        with self.assertRaisesRegex(ResolveCutError, "game.mkv.*no longer at"):
            create_cut_timeline(project, FakeCurrentTimeline(), self.SOURCE, self.segments, "x")
        self.assertEqual(project.pool.imports, [])

    def test_a_timeline_at_another_frame_rate_is_pointed_out(self):
        for timeline_rate, expected in (("24", (60.0, 24.0)), ("60", None), ("29.97 DF", None)):
            clip = FakeClip(self.SOURCE)
            clip._props["FPS"] = 60.0
            pool = FakeMediaPool(FakeFolder([clip]))
            with mock.patch.object(FakeBuiltTimeline, "GetSetting", lambda self, key, rate=timeline_rate: rate, create=True):
                result = create_cut_timeline(FakeCutProject(pool), FakeCurrentTimeline(), self.SOURCE, self.segments, "cut")
            self.assertEqual(result.frame_rates, expected, timeline_rate)

    def test_nothing_to_keep_is_refused(self):
        project, _ = self.make()
        with self.assertRaises(ResolveCutError):
            create_cut_timeline(project, FakeCurrentTimeline(), self.SOURCE, [], "x")

    def test_a_name_already_in_use_gets_a_number(self):
        project, pool = self.make(existing_names={"BF5 cut - game", "BF5 cut - game (2)"})
        result = create_cut_timeline(project, FakeCurrentTimeline(), self.SOURCE, self.segments, "BF5 cut - game")
        self.assertEqual(result.timeline_name, "BF5 cut - game (3)")

    def test_older_resolve_without_create_from_clips_uses_the_two_step_route(self):
        project, pool = self.make(from_clips="raises")
        result = create_cut_timeline(project, FakeCurrentTimeline(), self.SOURCE, self.segments, "cut")
        self.assertTrue(result.verified)
        self.assertEqual([c[0] for c in pool.calls], ["from_clips", "empty", "append"])
        self.assertEqual(len(project.set_current), 1, "the new timeline is made current before clips are appended")

    def test_a_failed_append_is_reported_not_hidden(self):
        project, _ = self.make(from_clips="raises", append_ok=False)
        with self.assertRaises(ResolveCutError):
            create_cut_timeline(project, FakeCurrentTimeline(), self.SOURCE, self.segments, "cut")

    def test_frames_resolve_reports_short_are_not_called_verified(self):
        project, _ = self.make(off_by=1)          # Resolve placed one frame fewer per clip
        result = create_cut_timeline(project, FakeCurrentTimeline(), self.SOURCE, self.segments, "cut")
        self.assertFalse(result.verified)
        self.assertEqual(result.placed_frames, result.expected_frames - 3)

    def test_a_timeline_that_cannot_be_re_read_is_unverified_not_failed(self):
        project, _ = self.make(verify_fails=True)
        result = create_cut_timeline(project, FakeCurrentTimeline(), self.SOURCE, self.segments, "cut")
        self.assertFalse(result.verified)
        self.assertIn("Resolve went away", result.verification_error)

    def test_segments_past_the_end_of_the_clip_are_clamped(self):
        short = FakeClip(self.SOURCE, frames=1500)
        pool = FakeMediaPool(FakeFolder([short]))
        result = create_cut_timeline(FakeCutProject(pool), FakeCurrentTimeline(), self.SOURCE, self.segments, "cut")
        infos = pool.calls[0][2]
        self.assertEqual([(i["startFrame"], i["endFrame"]) for i in infos], [(0, 599), (1200, 1499)])
        self.assertEqual(result.expected_frames, 600 + 300)


# ----------------------------------------------------------------------
class RenderTests(unittest.TestCase):
    """render_timeline_to_file against a scriptable fake render queue (no waiting: sleep and clock are injected)."""

    def setUp(self):
        self.out = helpers.make_temp_dir(self)
        self.project = FakeCutProject(FakeMediaPool(FakeFolder([])))
        self.timeline = FakeBuiltTimeline([], "BF5 cut - game")
        self.progress = []
        self.now = [0.0]

    def render(self, **kwargs):
        def sleep(seconds):
            self.now[0] += seconds

        kwargs.setdefault("on_progress", lambda percent, status: self.progress.append((percent, status)))
        return render_timeline_to_file(
            self.project, self.timeline, self.out, "game - cut", sleep=sleep, clock=lambda: self.now[0], **kwargs,
        )

    def test_the_timeline_is_rendered_and_the_finished_file_is_found_on_disk(self):
        outcome = self.render()
        self.assertEqual(os.path.basename(outcome.path), "game - cut.mp4")
        self.assertEqual(outcome.size_bytes, 123456)
        self.assertEqual(outcome.format_note, "MP4 / H.264")
        self.assertTrue(os.path.exists(outcome.path))
        self.assertEqual(self.project.render_calls, ["add", "start"])
        self.assertIn(self.timeline, self.project.set_current)

    def test_the_render_settings_ask_for_everything_with_picture_and_sound(self):
        self.render()
        settings = self.project.settings_seen[0]
        self.assertEqual(settings["TargetDir"], self.out)
        self.assertEqual(settings["CustomName"], "game - cut")
        self.assertTrue(settings["SelectAllFrames"] and settings["ExportVideo"] and settings["ExportAudio"])
        self.assertEqual(settings["VideoQuality"], "High")

    def test_mp4_h264_is_selected_and_the_projects_own_format_is_put_back(self):
        self.render()
        self.assertEqual(self.project.format_history[0], ("mp4", "H264"))
        self.assertEqual(self.project.current_format, {"format": "mov", "codec": "ProRes422"}, "restored afterwards")

    def test_progress_is_reported_and_never_goes_backwards(self):
        self.project.status_script = [("Rendering", 10), ("Rendering", 40), ("Rendering", 30), ("Complete", 100)]
        self.render()
        percents = [p for p, _ in self.progress]
        self.assertEqual(percents, sorted(percents))
        self.assertEqual(percents[-1], 100.0)
        self.assertTrue(any(s == "rendering" for _, s in self.progress))

    def test_a_file_that_already_exists_is_never_overwritten(self):
        existing = os.path.join(self.out, "game - cut.mp4")
        helpers.write_text(existing, "precious")
        outcome = self.render()
        self.assertEqual(os.path.basename(outcome.path), "game - cut (2).mp4")
        self.assertEqual(helpers.read_text(existing), "precious")

    def test_without_mp4_h264_the_projects_own_settings_are_used_and_said(self):
        self.project.render_formats = {"QuickTime": "mov"}
        self.project.current_format = {"format": "mov", "codec": "ProRes422"}
        outcome = self.render()
        self.assertIn("project's own render settings", outcome.format_note)
        self.assertEqual(self.project.format_history, [], "nothing was changed")
        self.assertTrue(outcome.path.endswith(".mov"))
        self.assertNotIn("VideoQuality", self.project.settings_seen[0])

    def test_a_quality_setting_this_resolve_refuses_is_dropped_not_fatal(self):
        self.project.quality_ok = False
        outcome = self.render()
        self.assertEqual(len(self.project.settings_seen), 2)
        self.assertNotIn("VideoQuality", self.project.settings_seen[1])
        self.assertTrue(os.path.exists(outcome.path))

    def test_refused_settings_job_or_start_are_each_reported(self):
        self.project.settings_ok = False
        with self.assertRaisesRegex(ResolveRenderError, "refused the render settings"):
            self.render()
        self.project.settings_ok, self.project.job_id = True, ""
        with self.assertRaisesRegex(ResolveRenderError, "render job"):
            self.render()
        self.project.job_id, self.project.start_ok = "job-1", False
        with self.assertRaisesRegex(ResolveRenderError, "start the render"):
            self.render()

    def test_resolve_not_switching_to_the_timeline_is_reported(self):
        self.project.set_timeline_ok = False
        with self.assertRaisesRegex(ResolveRenderError, "switch to the cut timeline"):
            self.render()

    def test_cancelling_stops_resolve_and_restores_the_format(self):
        self.project.status_script = [("Rendering", 20)]
        calls = {"n": 0}

        def cancel_after_two_polls():
            calls["n"] += 1
            return calls["n"] > 2

        with self.assertRaisesRegex(ResolveRenderError, "cancelled"):
            self.render(should_cancel=cancel_after_two_polls)
        self.assertEqual(self.project.stopped, 1)
        self.assertEqual(self.project.current_format, {"format": "mov", "codec": "ProRes422"})

    def test_a_failed_job_is_reported_and_the_format_still_restored(self):
        self.project.status_script = [("Rendering", 5), ("Failed", 5)]
        with self.assertRaisesRegex(ResolveRenderError, "failed"):
            self.render()
        self.assertEqual(self.project.current_format, {"format": "mov", "codec": "ProRes422"})

    def test_a_job_cancelled_inside_resolve_is_reported(self):
        self.project.status_script = [("Rendering", 5), ("Cancelled", 5)]
        with self.assertRaisesRegex(ResolveRenderError, "cancelled in Resolve"):
            self.render()

    def test_complete_without_a_file_on_disk_is_not_success(self):
        self.project.write_output = False
        with self.assertRaisesRegex(ResolveRenderError, "no video named"):
            self.render()

    def test_an_empty_file_is_not_success_either(self):
        self.project.write_output = False
        helpers.write_text(os.path.join(self.out, "game - cut.mp4"), "")
        # the pre-existing empty file makes the stem "taken", so the render targets "game - cut (2)": nothing appears
        with self.assertRaisesRegex(ResolveRenderError, "no video named"):
            self.render()

    def test_a_job_that_never_starts_is_reported_instead_of_waiting_forever(self):
        self.project.status_script = [("Ready", 0)]
        self.project.in_progress = False
        with self.assertRaisesRegex(ResolveRenderError, "never started"):
            self.render()

    def test_missing_status_fields_are_tolerated_until_it_finishes(self):
        self.project.status_script = [("", 0), ("", 0), ("Rendering", 50), ("Complete", 100)]
        self.assertTrue(os.path.exists(self.render().path))

    def test_timelines_are_found_by_name(self):
        pool = self.project.pool
        first, second = FakeBuiltTimeline([], "A"), FakeBuiltTimeline([], "B")
        pool.timelines = [first, second]
        self.assertIs(find_timeline_by_name(self.project, "B"), second)
        self.assertIsNone(find_timeline_by_name(self.project, "C"))

    def test_the_folder_is_created_if_it_does_not_exist(self):
        deeper = os.path.join(self.out, "a", "b")
        outcome = render_timeline_to_file(
            self.project, self.timeline, deeper, "game - cut", sleep=lambda s: None, clock=lambda: 0.0,
        )
        self.assertTrue(outcome.path.startswith(deeper))

    def test_create_cut_timeline_makes_the_new_timeline_current_and_hands_it_back(self):
        clip = FakeClip(r"C:\Videos\BF5\game.mkv")
        project = FakeCutProject(FakeMediaPool(FakeFolder([clip])))
        result = create_cut_timeline(project, FakeCurrentTimeline(), r"C:\Videos\BF5\game.mkv", [(0, 99)], "cut")
        self.assertIs(project.set_current[-1], result.timeline)
        self.assertEqual(result.timeline.GetName(), "cut")


# ----------------------------------------------------------------------
class CutListTests(unittest.TestCase):
    def test_the_cut_list_files_describe_what_was_removed_and_kept(self):
        out = helpers.make_temp_dir(self)
        plan = plan_without_footage([kill(1, 10, 11), kill(2, 71, 72)], 100 * 30, trim_start=False, trim_end=False)
        csv_path, json_path = write_cut_list(plan, os.path.join(out, "nested", "result"))
        with open(csv_path, newline="", encoding="utf-8") as handle:
            rows = list(csv.DictReader(handle))
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["kind"], "gap")
        self.assertEqual(rows[0]["remove_from"], "00:00:14.000")
        with open(json_path, encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(data["frame_count"], 3000)
        self.assertEqual(data["keep_segments"][0]["first_frame"], 0)
        self.assertEqual(len(data["keep_segments"]), 2)
        self.assertAlmostEqual(data["removed_seconds"] + data["new_seconds"], data["original_seconds"], places=2)

    def test_an_empty_plan_still_writes_valid_files(self):
        out = helpers.make_temp_dir(self)
        plan = CutPlan("v.mp4", FPS, 3000, CutSettings())
        csv_path, json_path = write_cut_list(plan, out)
        self.assertTrue(os.path.exists(csv_path))
        with open(json_path, encoding="utf-8") as handle:
            self.assertEqual(json.load(handle)["keep_segments"][0]["first_frame"], 0)


if __name__ == "__main__":
    unittest.main()
