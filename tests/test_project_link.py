"""
tests/test_project_link.py
-----------------------------
Working from the project open in Resolve: reading the edit as one video, finding the kills on it, the bookmarks
(including ones moved by hand) and saving what is between them.
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

import cv2
import numpy as np

from core import project_kills
from data import saved_bookmarks
from data.detection import Event
from data.export import write_json
from data.shorts import Clip
from resolve import project_link
from resolve.camera_overlay import CameraOverlayError
from resolve.project_link import Link, Piece
from tests import helpers
from tests.test_camera import FakeClip, FakeItem, FakeProject, FakeTimeline, START
from video.timeline_capture import TimelineCapture


def kill(number: int, seconds: float) -> Event:
    return Event(number, seconds, int(seconds * 60), "00:00:00:00", event_end_seconds=seconds + 2)


class Numbered:
    """A pretend video whose every frame says which one it is."""

    def __init__(self, path):
        self.at, self.seeks = 0, 0

    def set(self, _prop, value):
        self.at, self.seeks = int(value), self.seeks + 1
        return True

    def grab(self):
        self.at += 1
        return True

    def read(self):
        frame = np.full((4, 4, 3), self.at % 250, np.uint8)
        self.at += 1
        return True, frame

    def release(self):
        pass


class AnEditReadAsOneVideo(unittest.TestCase):
    PIECES = (Piece("a.mkv", 0, 100, 1000), Piece("a.mkv", 100, 50, 5000), Piece("b.mkv", 160, 40, 20, step=2.0))

    def test_each_frame_comes_from_the_recording_shown_there(self):
        opened = []
        capture = TimelineCapture(self.PIECES, open_video=lambda path: opened.append(path) or Numbered(path))
        self.assertEqual(capture.frames, 200)

        def at(frame):
            capture.set(cv2.CAP_PROP_POS_FRAMES, frame)
            return int(capture.read()[1][0, 0, 0])

        self.assertEqual([at(0), at(99), at(100)], [1000 % 250, 1099 % 250, 5000 % 250])
        self.assertEqual(at(155), 0, "nothing is on the timeline there: black")
        self.assertEqual(at(161), 22, "a sped-up piece")
        self.assertEqual(opened, ["a.mkv", "b.mkv"], "one reader per recording")
        capture.set(cv2.CAP_PROP_POS_FRAMES, 200)
        self.assertFalse(capture.read()[0])
        self.assertFalse(capture.grab())

    def test_kills_are_found_where_their_footage_now_sits(self):
        link = Link("p", "t", 60.0, self.PIECES[:2])
        self.assertEqual(project_link.kills_on_timeline(link, {"a.mkv": [1050, 3000, 5010]}), [50, 110],
                         "the one in the footage that was cut out is gone")
        self.assertEqual(project_link.stretches(link, "a.mkv", pad=0), [(1000, 1099), (5000, 5049)])
        self.assertEqual(project_link.stretches(link, "a.mkv", pad=2000), [(0, 7049)])

    def test_the_playhead_time(self):
        self.assertEqual(project_link.timecode(216000 + 61 * 60 + 5, 60.0), "01:01:01:05")


class InResolve(unittest.TestCase):
    def setUp(self):
        root = helpers.make_temp_dir(self)
        self.recording = os.path.join(root, "match.mkv")
        helpers.write_text(self.recording, "")
        self.project = FakeProject()
        self.game = FakeClip(self.recording)
        self.project.pool.clips.append(self.game)
        self.timeline = FakeTimeline(self.project, "my edit: final")
        self.project.timelines.append(self.timeline)
        self.project.current = self.timeline
        # two pieces of the recording: 100 s to 130 s, then 300 s to 320 s
        self.timeline.tracks[1] = [
            FakeItem(self.game, START, 1800, 6000), FakeItem(self.game, START + 1800, 1200, 18000)]
        self.link = project_link.read_link(self.project, lambda path: False)

    def test_the_open_timeline_is_read(self):
        self.assertEqual((self.link.project, self.link.timeline, self.link.frames), ("Match project", "my edit: final", 3000))
        self.assertEqual(self.link.pieces[1], Piece(self.recording, 1800, 1200, 18000, 1.0))
        self.assertEqual(self.link.recordings, [self.recording])
        self.assertEqual(self.link.folder, os.path.join(os.path.dirname(self.recording), "Shorts", "my edit- final"))

    def test_nothing_to_work_from_is_said(self):
        self.timeline.tracks[1] = []
        with self.assertRaisesRegex(CameraOverlayError, "no video on"):
            project_link.read_link(self.project, lambda path: False)
        self.project.current = None
        with self.assertRaisesRegex(CameraOverlayError, "No timeline is open"):
            project_link.read_link(self.project, lambda path: False)

    def bookmark(self):
        clips = [Clip(100, 699, [kill(1, 5)], 60.0, number=1), Clip(1900, 2399, [kill(2, 33)], 60.0, number=2)]
        return project_link.place_timeline_markers(self.project, self.link, clips)

    def test_bookmarks_go_on_the_edit_and_hand_changes_are_read_back(self):
        self.assertEqual((self.bookmark().added, sorted(self.timeline.markers)), (4, [100, 699, 1900, 2399]))
        moved = self.timeline.markers.pop(100)
        self.timeline.markers[160] = moved                                    # dragged a second later
        self.timeline.AddMarker(2500, "Cream", "SHORT 7 START", "", 1)        # one added by hand...
        self.timeline.AddMarker(2900, "Cream", "short 7 end", "", 1)
        self.timeline.AddMarker(2950, "Cream", "SHORT 8 START", "", 1)        # ...and one with no end
        self.timeline.AddMarker(5, "Red", "Kill", "", 1)
        clips, wrong = project_link.read_bookmarks(self.timeline, 60.0)
        self.assertEqual([(c.number, c.first_frame, c.last_frame) for c in clips],
                         [(1, 160, 699), (2, 1900, 2399), (7, 2500, 2900)])
        self.assertEqual(clips[0].title, "Kill #1")
        self.assertEqual(wrong, ["SHORT 8 has no END bookmark, so it was left out."])

    def test_which_row_a_clip_is_in_is_read_from_its_colour(self):
        many = [Clip(100, 699, [kill(1, 5), kill(2, 9)], 60.0, number=1),
                Clip(1900, 2399, [kill(3, 33)], 60.0, number=2),
                Clip(1000, 2900, [kill(4, 20), kill(5, 34), kill(6, 48)], 60.0, number=3)]
        project_link.place_timeline_markers(self.project, self.link, many)
        clips, _wrong = project_link.read_bookmarks(self.timeline, 60.0)
        self.assertEqual([c.kind for c in clips], ["multi", "single", "streak"])
        self.timeline.AddMarker(8000, "Blue", "SHORT 9 START", "", 1)          # by hand: no colour of ours
        self.timeline.AddMarker(8500, "Blue", "SHORT 9 END", "", 1)
        self.assertEqual(project_link.read_bookmarks(self.timeline, 60.0)[0][-1].kind, "single")

    def test_another_project_on_screen_is_not_touched(self):
        self.project.GetName = lambda: "Something else"
        with self.assertRaisesRegex(CameraOverlayError, "Something else"):
            self.bookmark()
        self.assertEqual(self.timeline.markers, {})

    def save(self):
        asked = []

        def render(project, timeline, folder, name, **more):
            asked.append((timeline.GetName(), name, more["marks"], more["size"]))
            return mock.Mock(path=os.path.join(folder, name + ".mp4"))

        with mock.patch.object(project_link, "render_timeline_to_file", side_effect=render):
            outcome = project_link.save_timeline_clips(
                self.project, self.link, "bottom_left", 0.25, lambda r: None, lambda p: False, 0.0, 0.842)
        return outcome, asked

    def test_saving_renders_between_the_bookmarks_from_a_vertical_copy(self):
        self.bookmark()
        self.timeline.tracks[1][1].properties.update(ZoomX=1.5, ZoomY=1.5)    # a punch-in of your own
        outcome, asked = self.save()
        copy = "my edit: final - SHORT"
        self.assertEqual(asked, [
            (copy, "my edit- final - SHORT 01", (START + 100, START + 699), (1080, 1920)),
            (copy, "my edit- final - SHORT 02", (START + 1900, START + 2399), (1080, 1920)),
        ])
        self.assertEqual((outcome.copy_name, outcome.problem, outcome.without_camera), (copy, "", True))
        made = self.project.timelines[1]
        self.assertEqual([round(i.properties["ZoomX"], 3) for i in made.tracks[1]], [0.842, 1.263])
        self.assertEqual(made.settings["timelineResolutionHeight"], "1920")
        self.assertEqual(self.timeline.settings["timelineResolutionHeight"], "1080", "your edit is unchanged")
        self.assertEqual(self.timeline.tracks[1][0].properties["ZoomX"], 1.0)
        self.assertIs(self.project.current, self.timeline)

    def test_a_timeline_that_is_already_vertical_is_saved_as_it_looks(self):
        self.timeline.settings.update(timelineResolutionWidth="1080", timelineResolutionHeight="1920")
        self.bookmark()
        outcome, asked = self.save()
        self.assertEqual({name for name, *_ in asked}, {"my edit: final"})
        self.assertEqual((outcome.copy_name, len(self.project.timelines)), ("", 1))

    def test_no_bookmarks_means_nothing_to_save(self):
        with self.assertRaisesRegex(CameraOverlayError, "CREATE BOOKMARKS"):
            self.save()


class WhereTheKillsComeFrom(unittest.TestCase):
    def setUp(self):
        self.root = helpers.make_temp_dir(self)
        self.recording = os.path.join(self.root, "match.mkv")
        helpers.write_text(self.recording, "")
        self.link = Link("p", "t", 60.0, (Piece(self.recording, 0, 1800, 6000),))       # 100 s to 130 s

    def find(self, loaded_video=None, events=(), session=None):
        return project_kills.find(self.link, loaded_video, list(events), session, None, lambda *_: None)

    def test_the_bookmarks_in_the_window_come_first(self):
        events, came_from = self.find(self.recording, [kill(1, 110), kill(2, 500)])
        self.assertEqual([(e.event_number, e.frame_number, e.timestamp_seconds) for e in events], [(1, 600, 10.0)])
        self.assertEqual(came_from, ["your bookmarks"])

    def test_then_the_ones_saved_beside_the_recording(self):
        folder = os.path.join(self.root, "match" + saved_bookmarks.OUTPUT_SUFFIX)
        os.makedirs(folder)
        write_json([kill(1, 105), kill(2, 120)], folder)
        events, came_from = self.find()
        self.assertEqual([e.frame_number for e in events], [300, 1200])
        self.assertEqual(came_from, ["your saved bookmarks"])

    def test_otherwise_only_the_footage_on_the_timeline_is_searched(self):
        session = mock.Mock()
        session.is_calibrated.return_value = True
        session.scaled_detection_region.return_value = ((0, 0, 10, 10), False)
        with mock.patch.object(project_kills, "probe_video") as probe, \
                mock.patch.object(project_kills, "scan", return_value=[kill(1, 101)]) as scan:
            probe.return_value = mock.Mock(width=1920, height=1080, fps=60.0)
            events, came_from = self.find(session=session)
        self.assertEqual(scan.call_args.kwargs["frames"], (5970, 7829))
        self.assertEqual([e.frame_number for e in events], [60])
        self.assertEqual(came_from, ["a search of your edit"])

    def test_without_a_skull_set_up_it_says_what_to_do(self):
        session = mock.Mock()
        session.is_calibrated.return_value = False
        with self.assertRaisesRegex(CameraOverlayError, "SKULL SETUP"):
            self.find(session=session)


class PartOfARecordingCanBeSearched(unittest.TestCase):
    def test_the_scan_keeps_to_the_frames_it_is_given(self):
        from data.config import AppConfig
        from video import video_scanner
        from video.video_probe import probe_video

        root = helpers.make_temp_dir(self)
        path = os.path.join(root, "clip.avi")
        writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), 30.0, (64, 48))
        for _ in range(90):
            writer.write(np.zeros((48, 64, 3), np.uint8))
        writer.release()
        looked = []
        detector = mock.Mock(last_rejected=None)
        detector.find_matches.side_effect = lambda frame, threshold: looked.append(1) or []
        config = AppConfig()
        config.frame_sampling = 1
        with mock.patch.object(video_scanner, "build_detector", return_value=detector):
            video_scanner.scan(path, probe_video(path), None, [], config, frames=(30, 49))
        self.assertEqual(len(looked), 20)


if __name__ == "__main__":
    unittest.main()
