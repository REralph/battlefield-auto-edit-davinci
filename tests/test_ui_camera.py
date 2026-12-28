"""
tests/test_ui_camera.py
--------------------------
The CAMERA and EDIT YOUTUBE SHORT tabs through the real window, against a pretend Resolve.
"""

from __future__ import annotations

import os
import unittest
from unittest import mock

from data.config import load_config
from data.detection import Event
from data.export import write_json
from data.saved_bookmarks import OUTPUT_SUFFIX
from data.shorts import Clip, arrange
from resolve.short_export import MarkerOutcome, SaveOutcome
from tests import helpers
from tests.test_camera import FakeClip, FakeItem, FakeProject, FakeTimeline, START
from tests.ui_base import UiTestCase


def kill(number: int, seconds: float) -> Event:
    return Event(number, seconds, int(seconds * 60), "00:00:00:00", event_end_seconds=seconds + 2)


class TheCameraTab(UiTestCase):
    def setUp(self):
        super().setUp()
        import ui.pages.camera_page as camera_page
        self.camera_page = camera_page
        root = helpers.make_temp_dir(self)
        self.recording = os.path.join(root, helpers.recording_name("10-20-30"))
        os.makedirs(os.path.join(root, "Camera"))
        self.camera_file = os.path.join(root, "Camera", helpers.recording_name("10-20-30"))
        for path in (self.recording, self.camera_file):
            helpers.write_text(path, "")
        self.project = FakeProject()
        game = FakeClip(self.recording)
        self.project.pool.clips.append(game)
        timeline = FakeTimeline(self.project, "Timeline 1")
        timeline.tracks[1] = [FakeItem(game, START, 600, 1000)]
        self.project.timelines.append(timeline)
        self.project.current = timeline
        patcher = mock.patch.object(camera_page, "get_current_project", lambda resolve: self.project)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app.show_page("EDIT YOUTUBE SHORT")
        self.pump(0.3)
        self.short = self.app._screens["EDIT YOUTUBE SHORT"]
        self.app.show_page("CAMERA")
        self.pump(0.3)
        self.page = self.app._screens["CAMERA"]

    def press(self, kind: str) -> str:
        page = self.short if kind == "short" else self.page
        page.build_buttons[kind].invoke()
        self.wait_for(lambda: not page._busy, message="Resolve to finish")
        self.pump(0.2)
        return page.status_labels[kind].cget("text")

    def test_each_layout_has_its_button_explanation_and_picture(self):
        shown = " | ".join(self.texts(self.page))
        for expected in ("ADD CAMERA TO LONG VIDEO", "Your own timeline is not changed", "ammo count", "Camera lag",
                         "EDIT YOUTUBE SHORT"):
            self.assertIn(expected, shown)
        self.assertNotIn("MAKE SHORT WITH CAMERA", shown)
        shorts = " | ".join(self.texts(self.short))
        for expected in ("MAKE SHORT WITH CAMERA", "black strip under the gameplay", "BOOKMARKS"):
            self.assertIn(expected, shorts)
        for page, kind in ((self.page, "long"), (self.short, "short")):
            self.assertEqual(page.previews[kind].image.cget("size"), self.camera_page.PREVIEW_SIZES[kind])
        self.assertEqual(self.app.nav_tabs.get(), "CAMERA")

    def test_the_picture_shows_the_camera_where_it_will_be(self):
        draw = self.camera_page.draw_preview
        accent = (255, 0, 0)
        long = draw("long", None, "bottom_right", 0.25, 0.842, "#FF0000")
        self.assertEqual(long.getpixel((250, 140)), accent)
        self.assertNotEqual(long.getpixel((40, 140)), accent)
        short = draw("short", None, "bottom_left", 0.25, 0.842, "#FF0000")
        self.assertEqual(short.getpixel((6, 250)), accent)
        self.assertNotEqual(short.getpixel((120, 250)), accent)

    def test_the_controls_are_remembered(self):
        self.page.value_labels["long_size+"].invoke()
        self.short.value_labels["short_zoom-"].invoke()
        self.page.value_labels["lag+"].invoke()
        self.short._set_corner("short", "Top right")
        saved = load_config()
        self.assertEqual(saved.camera_long_size, 0.30)
        self.assertEqual(saved.camera_short_zoom, 0.841)
        self.assertEqual(saved.camera_lag_seconds, 0.05)
        self.assertEqual(saved.camera_short_corner, "top_right")
        self.assertEqual(self.page.value_labels["long_size"].cget("text"), "30%")
        self.assertEqual(self.short.value_labels["short_zoom"].cget("text"), "0.841")

    def test_the_long_button_makes_the_copy_and_says_so(self):
        said = self.press("long")
        self.assertIn('Made "Timeline 1 - LONG with camera"', said)
        self.assertIn("1 piece.", said)
        self.assertEqual(len(self.project.current.tracks[2]), 1)
        self.assertEqual(self.page.build_buttons["long"].cget("state"), "normal")
        self.assertEqual(self.errors, [])

    def test_the_short_button_makes_a_vertical_one(self):
        self.assertIn("SHORT with camera", self.press("short"))
        self.assertEqual(self.project.current.settings["timelineResolutionHeight"], "1920")

    def test_a_problem_is_written_under_the_button_not_popped_up(self):
        os.remove(self.camera_file)
        self.assertIn("No camera footage found", self.press("long"))
        self.assertEqual(self.error_dialog_titles(), [])
        self.assertEqual(len(self.project.timelines), 1)
        self.assertIn("none there", self.press("short"))

    def test_a_file_chosen_by_hand_is_used(self):
        os.remove(self.camera_file)
        chosen = os.path.join(helpers.make_temp_dir(self), "holiday.mp4")
        helpers.write_text(chosen, "")
        with mock.patch.object(self.camera_page.filedialog, "askopenfilename", return_value=chosen):
            self.page.value_labels["CAMERA_FILE"].invoke()
        self.assertIn("holiday.mp4", self.page.found_label.cget("text"))
        self.assertIn("Your camera is on 1 piece", self.press("long"))
        self.assertEqual(self.project.pool.imported, [os.path.normpath(chosen)])
        self.assertEqual(self.short.camera_choice()[0]("any.mkv"), os.path.normpath(chosen), "Shorts use it too")
        self.page.value_labels["CAMERA_AUTOMATIC"].invoke()
        self.assertNotIn("holiday", self.page.found_label.cget("text"))


class TheShortTabsKills(UiTestCase):
    def setUp(self):
        super().setUp()
        root = helpers.make_temp_dir(self)
        self.recording = os.path.join(root, "match.mkv")
        helpers.write_text(self.recording, "")
        self.project = FakeProject()
        import ui.pages.camera_page as camera_page
        patcher = mock.patch.object(camera_page, "get_current_project", lambda resolve: self.project)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.page = self.app._screens["EDIT YOUTUBE SHORT"]

    def load(self, *kill_seconds, with_video: bool = True):
        from types import SimpleNamespace
        if with_video:
            self.app.session.video_path = self.recording
            self.app.session.metadata = SimpleNamespace(fps=60.0, frame_count=36000)
        self.app.events = [kill(number, seconds) for number, seconds in enumerate(kill_seconds, 1)]
        self.app.show_page("EDIT YOUTUBE SHORT")
        self.page.refresh()
        self.pump(0.3)

    def find(self, clips=None, send: bool = False):
        """Presses CREATE BOOKMARKS (and, with `send`, SEND TO RESOLVE), the reading of the footage standing in."""
        import ui.pages.short_page as short_page
        events = self.app.events
        clips = clips if clips is not None else arrange(
            [Clip(int((e.timestamp_seconds - 8) * 60), int((e.timestamp_seconds + 5) * 60) - 1, [e], 60.0)
             for e in events])
        with mock.patch.object(short_page, "find_clips", return_value=clips) as finder, \
                mock.patch.object(short_page, "place_markers") as place:
            place.return_value = MarkerOutcome(2 * len(clips), 2 * len(clips), timeline_name="match timeline")
            self.page.find_button.invoke()
            self.wait_for(lambda: not self.page._busy and not self.page._finding, message="the clips")
            self.pump(0.3)
            if send:
                self.page.send_button.invoke()
                self.wait_for(lambda: not self.page._busy, message="the bookmarks")
                self.pump(0.3)
        return finder, place

    def each_clip(self):
        """Presses SHOW EACH CLIP: the short summary becomes a row per clip."""
        self.page.list_button.invoke()
        self.pump(0.2)

    def shown(self) -> str:
        return " | ".join(self.texts(self.page))

    def test_with_no_kills_it_says_where_to_get_them(self):
        self.app.show_page("EDIT YOUTUBE SHORT")
        self.pump(0.2)
        self.assertEqual(self.page.clip_buttons, [])
        self.assertIn("No kills yet", self.shown())
        self.page.find_button.invoke()
        self.assertIn("No kills yet", self.page.status_labels["find"].cget("text"))

    def test_the_three_parts_are_there(self):
        self.load(100)
        for expected in ("1  BOOKMARKS", "2  SAVE THE CLIPS", "3  SHORT LAYOUT", "CREATE BOOKMARKS",
                         "SAVE ALL CLIPS", "Cream", "PINK", "PURPLE"):
            self.assertIn(expected, self.shown())
        self.assertFalse(self.page.send_button.winfo_ismapped(), "nothing to send yet")

    def test_create_finds_the_clips_and_sends_nothing_yet(self):
        self.load(100, 300)
        finder, place = self.find()
        self.assertEqual(finder.call_args.args[4:], (6.0, 4.0, 16.0, 15.0))
        self.assertEqual(place.call_count, 0)
        said = self.page.status_labels["find"].cget("text")
        self.assertIn("2 clips from 2 kills", said)
        self.assertIn("Press SEND TO RESOLVE", said)
        self.assertTrue(self.page.send_button.winfo_ismapped())
        self.assertIs(self.page.send_button.master.master, self.page.find_row, "beside CREATE BOOKMARKS")
        self.assertEqual(self.page.clip_buttons, [], "a short summary, not the whole list")
        self.assertIn("1:32    4:52", self.shown())

    def test_send_to_resolve_puts_the_bookmarks_on_the_timeline(self):
        self.load(100, 300)
        _finder, place = self.find(send=True)
        self.assertEqual(place.call_count, 1)
        self.assertIn("4 bookmarks are on \"match timeline\"", self.page.status_labels["send"].cget("text"))

    def test_each_clip_has_its_own_row_when_asked(self):
        self.load(100, 300)
        self.find()
        self.each_clip()
        self.assertEqual(len(self.page.clip_buttons), 2)
        self.assertIn("1. Kill #1\n1:32 to 1:45  ·  13 s", self.shown())
        self.assertEqual(self.page.list_button.cget("text"), "SHOW LESS")
        self.each_clip()
        self.assertEqual(self.page.clip_buttons, [])

    def test_the_clips_are_in_three_rows_by_kind(self):
        self.load(100, 107, 200, 300, 314, 328)
        events = self.app.events
        clips = arrange([
            Clip(5000, 6200, [events[0], events[1]], 60.0, number=1),       # 20 s, two kills: multi
            Clip(11000, 12000, [events[2]], 60.0, number=2),                # a kill on its own
            Clip(17000, 20000, [events[3], events[4], events[5]], 60.0, number=3),      # kills over 28 s: streak
        ])
        self.find(clips)
        self.each_clip()
        shown = self.shown()
        order = [shown.index(text) for text in (
            "NORMAL KILLS  ·  white  ·  1", "2. Kill #3", "MULTI KILLS  ·  pink  ·  1", "1. Kills #1 to #2 together",
            "KILL STREAKS  ·  purple  ·  1", "3. Kill streak #4 to #6")]
        self.assertEqual(order, sorted(order), "white row, then pink, then purple")
        self.assertEqual(len(self.page.clip_buttons), 3)
        self.assertEqual(self.page.clip_buttons[0], self.page._button_of[2], "buttons are in the order shown")

    def test_a_row_with_nothing_in_it_says_so(self):
        self.load(100)
        self.find()
        empty = [w for w in self.page.list_frame.winfo_children() if type(w).__name__ == "CTkLabel" and w.cget("text") == "None"]
        self.assertEqual(len(empty), 2, "no multi kills and no streaks")

    def test_changing_a_number_forgets_the_clips_it_no_longer_matches(self):
        self.load(100)
        self.find()
        self.page.value_labels["short_lead-"].invoke()
        self.pump(0.2)
        self.assertEqual(self.page.clips, [])
        self.assertEqual(load_config().short_lead_seconds, 5.0)

    def test_a_button_makes_a_vertical_timeline_of_just_that_clip(self):
        self.load(100, 300)
        self.find()
        self.each_clip()
        self.page.clip_buttons[1].invoke()
        self.wait_for(lambda: not self.page._busy, message="Resolve to finish")
        self.pump(0.2)
        timeline = self.project.current
        self.assertEqual(timeline.GetName(), "match - SHORT 02")
        self.assertEqual(timeline.settings["timelineResolutionHeight"], "1920")
        piece = timeline.tracks[1][0]
        self.assertEqual((piece.source_start, piece.duration), (292 * 60, 13 * 60))
        self.assertEqual(piece.properties["ZoomX"], 0.842)
        self.assertEqual(len(self.project.timelines), 1, "no copy of it is left lying about")
        self.assertIn('Made "match - SHORT 02"', self.page.status_labels["one"].cget("text"))
        self.assertEqual(self.page.clip_buttons[1].cget("text"), "✓ MADE IN RESOLVE")
        self.assertIn("2 clips from 2 kills", self.page.status_labels["find"].cget("text"), "the other lines stay")
        self.assertEqual(self.error_dialog_titles(), [])

    def test_saving_every_clip_says_where_they_went(self):
        import ui.pages.short_page as short_page
        self.load(100, 300)
        self.page.save_button.invoke()
        self.assertIn("CREATE BOOKMARKS first", self.page.status_labels["save"].cget("text"))
        self.find()
        folder = os.path.join(os.path.dirname(self.recording), "Shorts", "match")
        with mock.patch.object(short_page, "save_clips") as save:
            save.return_value = SaveOutcome(folder, files=["a.mp4", "b.mp4"], wanted=2, without_camera=True)
            self.page.save_button.invoke()
            self.wait_for(lambda: not self.page._busy, message="the clips to save")
            self.pump(0.2)
        said = self.page.status_labels["save"].cget("text")
        self.assertIn(f"Saved 2 clips to {folder}", said)
        self.assertIn("gameplay only", said)
        self.assertEqual(save.call_args.args[3], folder)
        self.assertFalse(self.page.save_stop_button.winfo_ismapped())

    def test_a_recording_that_has_gone_is_said_in_the_window(self):
        self.load(100)
        os.remove(self.recording)
        self.page.find_button.invoke()
        self.pump(0.2)
        self.assertIn("no longer where it was", self.page.status_labels["find"].cget("text"))
        self.assertEqual(self.project.timelines, [])


class TheShortTabFromYourProject(UiTestCase):
    """USE THE PROJECT I HAVE OPEN: no video is uploaded; everything works from the timeline in Resolve."""

    def setUp(self):
        super().setUp()
        root = helpers.make_temp_dir(self)
        self.recording = os.path.join(root, "match.mkv")
        helpers.write_text(self.recording, "")
        folder = os.path.join(root, "match" + OUTPUT_SUFFIX)
        os.makedirs(folder)
        write_json([kill(1, 110), kill(2, 310), kill(3, 500)], folder)         # the third is in cut-out footage
        self.project = FakeProject()
        game = FakeClip(self.recording)
        self.project.pool.clips.append(game)
        self.timeline = FakeTimeline(self.project, "my edit")
        self.timeline.tracks[1] = [FakeItem(game, START, 1800, 6000), FakeItem(game, START + 1800, 1200, 18000)]
        self.project.timelines.append(self.timeline)
        self.project.current = self.timeline
        import ui.pages.camera_page as camera_page
        patcher = mock.patch.object(camera_page, "get_current_project", lambda resolve: self.project)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.app.show_page("EDIT YOUTUBE SHORT")
        self.pump(0.3)
        self.page = self.app._screens["EDIT YOUTUBE SHORT"]

    def settle(self):
        self.pump(0.2)
        self.wait_for(lambda: not self.page._busy and not self.page._finding, message="the tab to finish")
        self.pump(0.3)

    def press(self, button):
        button.invoke()
        self.settle()

    def said(self, key: str) -> str:
        return self.page.status_labels[key].cget("text")

    def create(self):
        import ui.pages.short_page as short_page

        def finder(_name, events, fps, _frames, *_numbers, **more):
            self.assertIsNotNone(more["open_capture"], "the edit is read, not a file")
            return arrange([Clip(e.frame_number - 120, e.frame_number + 179, [e], fps) for e in events])

        with mock.patch.object(short_page, "find_clips", side_effect=finder):
            self.press(self.page.find_button)

    def test_connecting_shows_which_project_it_is(self):
        self.assertFalse(self.page.disconnect_button.winfo_ismapped())
        self.press(self.page.connect_button)
        shown = self.page.link_label.cget("text")
        for expected in ('Connected to the project "Match project"', "Timeline: my edit", "match.mkv", "2 pieces",
                         "0:50 long"):
            self.assertIn(expected, shown)
        self.assertTrue(self.page.disconnect_button.winfo_ismapped())
        self.assertIn("CREATE BOOKMARKS", self.said("find"))
        self.press(self.page.disconnect_button)
        self.assertIsNone(self.page.link)
        self.assertIn("Not connected", self.page.link_label.cget("text"))

    def test_bookmarks_are_made_on_your_edit_and_you_can_jump_to_them(self):
        self.press(self.page.connect_button)
        self.create()
        self.assertIn("2 clips from 2 kills. 0 of them loop (⟲). Kills from your saved bookmarks.", self.said("find"))
        self.assertEqual(self.timeline.markers, {}, "nothing is sent until you press SEND TO RESOLVE")
        self.press(self.page.send_button)
        self.assertIn('4 bookmarks are on "my edit"', self.said("send"))
        self.assertEqual(sorted(self.timeline.markers), [480, 779, 2280, 2579])
        self.press(self.page.list_button)
        self.assertEqual(self.page.clip_buttons[0].cget("text"), "SHOW IN RESOLVE")
        self.press(self.page.clip_buttons[1])
        self.assertEqual(self.timeline.playhead, "01:00:38:00")
        self.assertIn("01:00:38:00", self.said("one"))
        self.assertIn("2 clips from 2 kills", self.said("find"), "the other lines stay")

    def test_bookmarks_already_there_are_listed_and_can_be_taken_off(self):
        self.timeline.AddMarker(10, "Cream", "SHORT 1 START (Kill #1)", "", 1)
        self.timeline.AddMarker(310, "Cream", "SHORT 1 END (Kill #1)", "", 1)
        self.timeline.AddMarker(20, "Red", "Kill", "", 1)
        self.press(self.page.connect_button)
        self.press(self.page.list_button)
        self.assertEqual(len(self.page.clip_buttons), 1)
        self.assertIn("1 clip already bookmarked", self.said("find"))
        self.assertFalse(self.page.send_button.winfo_ismapped(), "they are on the timeline already")
        self.press(self.page.remove_button)
        self.assertEqual(sorted(self.timeline.markers), [20], "only ours go")
        self.assertIn('Took 2 bookmarks off "my edit"', self.said("send"))
        self.assertEqual(self.page.clip_buttons, [])

    def test_saving_before_sending_asks_you_to_send_first(self):
        import ui.pages.short_page as short_page
        self.press(self.page.connect_button)
        self.create()
        with mock.patch.object(short_page, "save_timeline_clips") as save:
            self.press(self.page.save_button)
        self.assertEqual(save.call_count, 0)
        self.assertIn("Press SEND TO RESOLVE first", self.said("save"))

    def test_nothing_is_sent_to_a_timeline_cut_since_the_clips_were_found(self):
        self.press(self.page.connect_button)
        self.create()
        self.timeline.tracks[1].pop(0)
        self.press(self.page.send_button)
        self.assertEqual(self.timeline.markers, {})
        self.assertIn("has been edited since CREATE BOOKMARKS", self.said("send"))

    def test_save_all_renders_what_is_between_the_bookmarks(self):
        import ui.pages.short_page as short_page
        self.press(self.page.connect_button)
        folder = self.page.link.folder
        with mock.patch.object(short_page, "save_timeline_clips") as save:
            save.return_value = SaveOutcome(folder, files=["a.mp4"], wanted=1, copy_name="my edit - SHORT",
                                            notes=["SHORT 2 has no END bookmark, so it was left out."])
            self.press(self.page.save_button)
        self.assertEqual(save.call_args.args[1], self.page.link)
        for expected in (f"Saved 1 clip to {folder}", 'vertical copy, "my edit - SHORT"', "SHORT 2 has no END"):
            self.assertIn(expected, self.said("save"))

    def test_a_problem_from_resolve_is_said_in_the_window(self):
        self.project.current = None
        self.press(self.page.connect_button)
        self.assertIn("No timeline is open", self.said("link"))
        self.assertIsNone(self.page.link)
        self.press(self.page.find_button)
        self.assertIn("No kills yet", self.said("find"), "not connected, so it still wants an uploaded video")
        self.assertEqual(self.error_dialog_titles(), [])


if __name__ == "__main__":
    unittest.main()
