"""
tests/test_ui_saved_bookmarks.py
-----------------------------------
LOAD SAVED BOOKMARKS on the UPLOAD tab, driven through the real window: pick (or drop) a scan's output folder, get
the kills back, send them to Resolve.
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

from tests import helpers
from tests.test_saved_bookmarks import saved_scan, two_events
from tests.ui_base import UiTestCase


class LoadingSavedBookmarks(UiTestCase):
    def setUp(self):
        super().setUp()
        self.folder = helpers.make_temp_dir(self)

    def real_scan(self, stem: str = "match") -> str:
        """A recording that really opens, and the output folder beside it."""
        frames = [helpers.noise_background((120, 160, 3), seed=i) for i in range(30)]
        helpers.write_clip(os.path.join(self.folder, stem + ".avi"), frames)
        video = os.path.join(self.folder, stem + ".avi")
        out = saved_scan(self.folder, stem=stem, video=False)
        self.assertTrue(os.path.isfile(video))
        return out

    def banner(self) -> str:
        self.assertIsNotNone(self.app.last_notice, "nothing was said")
        return f"{self.app.last_notice[1]}: {self.app.last_notice[2]}"

    def screen(self) -> str:
        return " | ".join(self.texts(self.app._screens["BOOKMARKING"]))

    def pick(self, folder: str) -> None:
        import ui.pages.upload_page as upload_page
        self.app.show_page("UPLOAD")
        with mock.patch.object(upload_page.filedialog, "askdirectory", return_value=folder):
            self.app._screens["UPLOAD"].load_saved_btn.invoke()

    def test_the_button_is_on_the_upload_tab(self):
        self.app.show_page("UPLOAD")
        shown = " | ".join(self.texts(self.app._screens["UPLOAD"]))
        self.assertIn("LOAD SAVED BOOKMARKS", shown)
        self.assertIn("_BF5AutoMarker_Output", shown)

    def test_picking_the_folder_opens_the_recording_and_the_kills(self):
        out = self.real_scan()
        self.pick(out)
        self.wait_for(lambda: self.app.events, message="the saved kills")
        self.pump(0.3)
        self.assertEqual(len(self.app.events), 2)
        self.assertEqual(os.path.basename(self.app.video_path), "match.avi")
        self.assertEqual(self.app.current_page_name, "BOOKMARKING")
        self.assertIn("Loaded 2 saved kills", self.screen())
        self.assertIn("SEND 2 MARKERS TO RESOLVE", self.screen())
        self.assertIn("SEND 2 MARKERS", self.banner())
        self.assertEqual(self.errors, [])

    def test_and_they_can_be_sent_to_resolve(self):
        self.pick(self.real_scan())
        self.wait_for(lambda: self.app.events, message="the saved kills")
        self.app.resolve_section.send_now()
        self.wait_for(lambda: len(self.timeline.markers) == 2, message="both markers in Resolve")
        self.assertEqual(sorted(self.timeline.markers), [8000, 15030])

    def test_the_same_video_already_open_is_not_opened_again(self):
        out = self.real_scan()
        self.pick(out)
        self.wait_for(lambda: self.app.events, message="the saved kills")
        del self.app.events[:]                                   # the bookmarks got erased
        with mock.patch.object(self.app, "start_loading_video") as reload_video:
            self.pick(out)
        reload_video.assert_not_called()
        self.assertEqual(len(self.app.events), 2)

    def test_dropping_the_folder_on_the_box_does_the_same(self):
        out = self.real_scan()
        self.app.show_page("UPLOAD")
        self.app.video_section._handle_selected_path(out)
        self.wait_for(lambda: self.app.events, message="the saved kills")
        self.assertEqual(len(self.app.events), 2)
        self.assertNotIn("Unsupported File", self.error_dialog_titles())

    def test_without_the_recording_the_kills_still_load_and_send(self):
        self.pick(self.real_scan("other"))
        self.wait_for(lambda: self.app.events, message="the first scan")
        gone = saved_scan(helpers.make_temp_dir(self), stem="match", video=False)
        self.pick(gone)
        self.pump(0.3)
        self.assertIsNone(self.app.video_path, "another video must not be paired with these kills")
        self.assertEqual(len(self.app.events), 2)
        self.assertIn("not found", self.banner())
        self.assertIn("SEND 2 MARKERS TO RESOLVE", self.screen())
        for page in ("PREVIEW", "EDITING", "BOOKMARKING"):
            self.app.show_page(page)
            self.pump(0.3)
        self.app.resolve_section.send_now()
        self.wait_for(lambda: len(self.timeline.markers) == 2, message="both markers in Resolve")
        self.assertEqual(self.errors, [])

    def test_a_recording_that_will_not_open_still_gives_the_kills(self):
        out = saved_scan(self.folder)                            # the stand-in .mkv is an empty file
        self.pick(out)
        self.wait_for(lambda: self.app.events, message="the saved kills")
        self.assertEqual(len(self.app.events), 2)
        self.assertIn("could not be opened", self.banner())

    def test_nothing_to_load_is_said_in_the_window_and_nothing_changes(self):
        self.pick(self.folder)
        self.pump(0.3)
        self.assertEqual(self.app.events, [])
        self.assertIn("_BF5AutoMarker_Output", self.banner())
        self.assertEqual(self.app.current_page_name, "UPLOAD")

    def test_closing_the_picker_does_nothing(self):
        self.pick("")
        self.assertEqual(self.app.events, [])
        self.assertIsNone(self.app.last_notice)

    def test_not_while_a_scan_is_running(self):
        out = saved_scan(self.folder)
        self.app.analysis_running = True
        try:
            self.assertFalse(self.app.load_saved_bookmarks(out))
        finally:
            self.app.analysis_running = False
        self.assertEqual(self.app.events, [])

    def test_a_new_video_afterwards_starts_clean(self):
        self.pick(self.real_scan())
        self.wait_for(lambda: self.app.events, message="the saved kills")
        self.assertTrue(self.app.loaded_bookmarks_from)
        other = os.path.join(self.folder, "next.avi")
        helpers.write_clip(other, [helpers.noise_background((120, 160, 3), seed=i) for i in range(30)])
        self.app.start_loading_video(other)
        self.wait_for(lambda: self.app.video_path == other and not self.app.events, message="the new video")
        self.assertIsNone(self.app.loaded_bookmarks_from)


class NoBoxWhereNoneWasRecorded(unittest.TestCase):
    def test_a_loaded_marker_draws_the_frame_untouched(self):
        import numpy as np

        from ui.preview import build_overlay_image

        frame = np.zeros((90, 160, 3), dtype=np.uint8)
        event = two_events()[0]
        event.skulls[0].bbox = (0, 0, 0, 0)
        for box_mode in (False, True):
            self.assertIsNone(build_overlay_image(frame, event, box_mode=box_mode).getbbox(), box_mode)


if __name__ == "__main__":
    unittest.main()
