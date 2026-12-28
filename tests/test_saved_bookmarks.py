"""
tests/test_saved_bookmarks.py
--------------------------------
Reading a finished scan back from its output folder (data/saved_bookmarks.py): what is accepted, what comes back, and
what is said when there is nothing to load.
"""

from __future__ import annotations

import os
import shutil
import unittest

from data import saved_bookmarks
from data.detection import Event, SkullSighting
from data.export import AnalysisLogger, get_output_dir, write_csv, write_json, write_txt
from tests import helpers


def two_events():
    white = SkullSighting(bbox=(10, 20, 30, 30), shape_confidence=0.86, color_name="White", color_confidence=0.9)
    gold = SkullSighting(bbox=(50, 20, 30, 30), shape_confidence=0.9, color_name="Gold", color_confidence=0.9)
    return [
        Event(1, 133.333, 8000, "00:02:13:20", skulls=[white], event_end_frame=8020, event_end_seconds=133.667,
              confirmation_frame=8050, confirmation_seconds=134.167, best_frame=8004),
        Event(2, 250.5, 15030, "00:04:10:30", skulls=[white, gold, gold], event_end_frame=15100, event_end_seconds=251.667),
    ]


def saved_scan(folder: str, events=None, stem: str = "match", video: bool = True) -> str:
    """A recording (an empty stand-in) and the output folder a scan of it writes. Returns the output folder."""
    video_path = os.path.join(folder, stem + ".mkv")
    if video:
        helpers.write_text(video_path, "")
    out = get_output_dir(video_path)
    events = two_events() if events is None else events
    AnalysisLogger(out).log(f"Video: {video_path}")
    write_csv(events, out)
    write_txt(events, out)
    write_json(events, out)
    return out


class WhatComesBack(unittest.TestCase):
    def setUp(self):
        self.folder = helpers.make_temp_dir(self)

    def assert_matches_the_scan(self, events):
        original = two_events()
        self.assertEqual([e.event_number for e in events], [1, 2])
        for loaded, was in zip(events, original):
            self.assertAlmostEqual(loaded.timestamp_seconds, was.timestamp_seconds, places=3)
            self.assertEqual(loaded.frame_number, was.frame_number)
            self.assertEqual(loaded.timecode, was.timecode)
            self.assertEqual(loaded.skull_count, was.skull_count)
            self.assertEqual(loaded.colors, was.colors)
            self.assertAlmostEqual(loaded.confidence, was.confidence, delta=0.01)
            self.assertAlmostEqual(loaded.event_end_seconds, was.event_end_seconds, places=3)

    def test_the_kills_come_back_as_they_were_saved(self):
        out = saved_scan(self.folder)
        saved = saved_bookmarks.load(out)
        self.assert_matches_the_scan(saved.events)
        self.assertEqual(saved.folder, out)
        self.assertEqual(saved.video_stem, "match")
        self.assertEqual(saved.video_path, os.path.join(self.folder, "match.mkv"))

    def test_the_preview_gets_a_frame_from_while_the_skull_was_up_and_no_box(self):
        event = saved_bookmarks.load(saved_scan(self.folder)).events[0]
        self.assertEqual(event.preview_frame, 8010)
        self.assertEqual(event.skulls[0].bbox, (0, 0, 0, 0))

    def test_the_csv_is_used_when_the_json_is_gone_or_damaged(self):
        out = saved_scan(self.folder)
        helpers.write_text(os.path.join(out, "detections.json"), "{ half a fi")
        self.assert_matches_the_scan(saved_bookmarks.load(out).events)
        os.remove(os.path.join(out, "detections.json"))
        self.assert_matches_the_scan(saved_bookmarks.load(out).events)

    def test_a_file_inside_the_folder_or_the_folder_holding_it_will_do(self):
        out = saved_scan(self.folder)
        for picked in (os.path.join(out, "detections.json"), os.path.join(out, "analysis_log.txt"), self.folder):
            self.assertEqual(saved_bookmarks.load(picked).folder, out, picked)

    def test_a_recording_that_is_gone_is_said_to_be_gone(self):
        saved = saved_bookmarks.load(saved_scan(self.folder, video=False))
        self.assertIsNone(saved.video_path)
        self.assertEqual(saved.video_stem, "match")
        self.assertEqual(len(saved.events), 2)

    def test_a_moved_folder_still_finds_the_recording_its_log_names(self):
        out = saved_scan(self.folder)
        elsewhere = helpers.make_temp_dir(self)
        moved = shutil.move(out, elsewhere)
        self.assertEqual(saved_bookmarks.load(moved).video_path, os.path.join(self.folder, "match.mkv"))

    def test_loading_changes_nothing_in_the_folder(self):
        out = saved_scan(self.folder)

        def snapshot():
            contents = {}
            for name in os.listdir(out):
                with open(os.path.join(out, name), "rb") as f:
                    contents[name] = f.read()
            return contents

        before = snapshot()
        saved_bookmarks.load(out)
        self.assertEqual(snapshot(), before)


class WhatIsSaidWhenThereIsNothing(unittest.TestCase):
    def setUp(self):
        self.folder = helpers.make_temp_dir(self)

    def refusal(self, path: str) -> str:
        with self.assertRaises(saved_bookmarks.SavedBookmarksError) as caught:
            saved_bookmarks.load(path)
        return str(caught.exception)

    def test_only_the_log_is_left(self):
        out = saved_scan(self.folder)
        for name in ("detections.json", "kill_timestamps.csv", "kill_timestamps.txt"):
            os.remove(os.path.join(out, name))
        self.assertIn("has no saved bookmarks", self.refusal(out))

    def test_a_folder_with_no_scan_in_it(self):
        self.assertIn("_BF5AutoMarker_Output", self.refusal(self.folder))
        self.assertIn("can no longer be found", self.refusal(os.path.join(self.folder, "nowhere")))

    def test_two_scans_side_by_side_ask_for_one_of_them(self):
        saved_scan(self.folder, stem="first")
        saved_scan(self.folder, stem="second")
        self.assertIn("2 saved scans", self.refusal(self.folder))

    def test_a_scan_that_found_nothing(self):
        self.assertIn("found no kills", self.refusal(saved_scan(self.folder, events=[])))

    def test_damaged_files_never_load_half_a_list(self):
        out = saved_scan(self.folder)
        bad = '[{"timestamp_seconds": 1.0, "frame_number": 60}, {"timestamp_seconds": "nan", "frame_number": 90}]'
        helpers.write_text(os.path.join(out, "detections.json"), bad)
        helpers.write_text(os.path.join(out, "kill_timestamps.csv"), "something,else\n1,2\n")
        message = self.refusal(out)
        self.assertIn("damaged", message)
        self.assertIn("detections.json", message)


if __name__ == "__main__":
    unittest.main()
