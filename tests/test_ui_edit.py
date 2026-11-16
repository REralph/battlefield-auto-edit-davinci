"""The EDIT tab, driven through the real MainWindow with a synthetic first-person clip and a fake Resolve."""

import os
import threading
import unittest
from unittest import mock

from data.config import load_config
from data.detection import Event
from resolve.resolve_controller import ResolveConnectionError
from tests import helpers
from tests.test_dead_air import FakeClip, FakeCutProject, FakeFolder, FakeMediaPool
from tests.ui_base import UiTestCase
from video.dead_air import CutPlan, CutSettings

FPS = 30.0


def pan(t):
    # left turn to 7.9 s, right turn to 11 s, still to 44 s, right turn to 47.5 s, then left
    if t < 7.9:
        return -3.0
    if t < 11.0:
        return 3.0
    if t < 44.0:
        return 0.0
    if t < 47.5:
        return 3.0
    return -3.0


def kill(number, start, end):
    return Event(event_number=number, timestamp_seconds=start, frame_number=int(start * FPS), timecode="", event_end_seconds=end)


class EditPageCase(UiTestCase):
    def setUp(self):
        super().setUp()
        import ui.pages.edit_page as edit_page
        self.edit_page_module = edit_page
        self.page = self.app.pages["EDIT"]
        self.video = os.path.join(self.state_dir, "session.avi")
        helpers.write_motion_clip(self.video, 60, pan, fps=FPS)
        self.out_dir = os.path.join(self.state_dir, "output")
        os.makedirs(self.out_dir)

        self.pool = FakeMediaPool(FakeFolder([FakeClip(self.video)]))
        self.project = FakeCutProject(self.pool)
        for name, value in (
            ("get_current_project", lambda resolve: self.project),
            ("get_output_dir", lambda path: self.out_dir),
        ):
            patcher = mock.patch.object(edit_page, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def load(self, with_events=True):
        self.app.session.load_video(self.video)
        if with_events:
            self.app.events = [kill(1, 5, 6), kill(2, 52, 53)]
        self.app.show_page("EDIT")
        self.pump(0.2)

    def small_settings(self):
        self.page.min_gap_var.set("10")
        self.page.keep_after_var.set("2")
        self.page.keep_before_var.set("2")
        self.page.search_var.set("4")
        self.page.trim_start_var.set(False)
        self.page.trim_end_var.set(False)

    def find(self):
        self.small_settings()
        self.page._on_find()
        self.wait_for(lambda: self.page.plan is not None, 60, "the dead-air search")
        self.pump(0.3)


class NavigationAndStates(EditPageCase):
    def test_edit_is_a_tab_between_workflow_and_calibrate(self):
        import ui.main_window as main_window
        self.assertEqual(main_window.NAV_ITEMS[:3], ["WORKFLOW", "EDIT", "CALIBRATE"])
        self.assertIn("EDIT", self.app.nav_buttons)
        self.app.nav_buttons["EDIT"].invoke()
        self.pump(0.2)
        self.assertTrue(self.page.winfo_ismapped())
        self.assertEqual(self.app.current_page_name, "EDIT")

    def test_without_a_video_it_explains_what_to_do_and_cannot_start(self):
        self.app.show_page("EDIT")
        self.pump(0.2)
        self.assertEqual(str(self.page.find_btn.cget("state")), "disabled")
        self.assertIn("Load a video", self.page.status_label.cget("text"))
        self.assertEqual(str(self.page.create_btn.cget("state")), "disabled")

    def test_with_a_video_but_no_kills_it_says_so(self):
        self.load(with_events=False)
        self.assertEqual(str(self.page.find_btn.cget("state")), "disabled")
        self.assertIn("No kills", self.page.status_label.cget("text"))

    def test_with_kills_it_is_ready(self):
        self.load()
        self.assertEqual(str(self.page.find_btn.cget("state")), "normal")
        self.assertIn("2 kill(s) ready", self.page.status_label.cget("text"))

    def test_the_page_fits_the_smallest_window(self):
        self.root.geometry("1150x780")
        self.load()
        self.pump(0.4)
        page_right = self.page.winfo_rootx() + self.page.winfo_width()
        for widget in (self.page.find_btn, self.page.create_btn, self.page.save_list_btn, self.page.preview_label):
            right = widget.winfo_rootx() + widget.winfo_width()
            self.assertLessEqual(right, page_right, f"{widget} runs off the right edge")


class FindingDeadAir(EditPageCase):
    def test_finding_dead_air_builds_a_plan_with_a_seamless_join(self):
        self.load()
        self.find()
        plan = self.page.plan
        self.assertEqual(len(plan.cuts), 1)
        cut = plan.cuts[0]
        self.assertEqual(cut.kind, "gap")
        self.assertIsNotNone(cut.seam)
        out_word, in_word = [part.strip() for part in cut.seam.description.split("→")]
        self.assertEqual(out_word, in_word, "the camera keeps doing the same thing across the cut")
        self.assertEqual(len(self.page._row_frames), 1)
        self.assertIn("1 cut(s)", self.page.summary_label.cget("text"))
        self.assertIn("shorter", self.page.summary_label.cget("text"))
        self.assertEqual(str(self.page.create_btn.cget("state")), "normal")
        self.assertEqual(str(self.page.save_list_btn.cget("state")), "normal")
        self.assertIn("Finished", self.page.status_label.cget("text"))

    def test_the_settings_are_remembered(self):
        self.load()
        self.find()
        self.assertEqual(self.app.config.edit_min_gap_seconds, 10.0)
        saved = load_config()
        self.assertEqual((saved.edit_keep_after_seconds, saved.edit_search_seconds, saved.edit_trim_start), (2.0, 4.0, False))

    def test_a_field_that_is_not_a_number_is_refused_with_a_message(self):
        self.load()
        self.small_settings()
        self.page.min_gap_var.set("soon")
        self.page._on_find()
        self.pump(0.2)
        self.assertIsNone(self.page.plan)
        self.assertIn("Cut gaps longer than", self.page.status_label.cget("text"))
        self.assertIn("needs a number", self.page.status_label.cget("text"))
        self.assertFalse(self.page._finding)

    def test_out_of_range_numbers_are_clamped_and_shown_as_clamped(self):
        self.load()
        self.small_settings()
        self.page.min_gap_var.set("1")           # below the 5 s minimum
        self.page.keep_before_var.set("9999")    # above the 120 s maximum
        settings = self.page._read_settings()
        self.assertEqual((settings.min_gap_seconds, settings.keep_before_seconds), (5.0, 120.0))
        self.assertEqual((self.page.min_gap_var.get(), self.page.keep_before_var.get()), ("5", "120"))

    def test_no_long_gaps_is_reported_plainly(self):
        self.load()
        self.small_settings()
        self.page.min_gap_var.set("600")
        self.page._on_find()
        self.wait_for(lambda: self.page.plan is not None, 30, "the search")
        self.pump(0.2)
        self.assertEqual(self.page.plan.cuts, [])
        self.assertIn("No dead air to cut", self.page.status_label.cget("text"))
        self.assertEqual(str(self.page.create_btn.cget("state")), "disabled")

    def test_a_second_press_while_searching_is_ignored(self):
        self.load()
        gate, started = threading.Event(), threading.Event()
        calls = []

        def slow_plan(*args, **kwargs):
            calls.append(1)
            started.set()
            gate.wait(10)
            return CutPlan(self.video, FPS, 1800, CutSettings())

        with mock.patch.object(self.edit_page_module, "plan_cuts", slow_plan):
            self.small_settings()
            self.page._on_find()
            self.wait_for(started.is_set, 5, "the search to start")
            self.page._on_find()
            self.assertEqual(str(self.page.find_btn.cget("state")), "disabled")
            gate.set()
            self.wait_for(lambda: not self.page._finding, 10, "the search to end")
        self.assertEqual(len(calls), 1)

    def test_cancel_stops_the_search_and_says_so(self):
        self.load()
        started = threading.Event()

        def endless_plan(events, video, fps, frames, settings, progress=None, should_cancel=None):
            started.set()
            while not should_cancel():
                threading.Event().wait(0.02)
            return CutPlan(video, fps, frames, settings, cancelled=True)

        with mock.patch.object(self.edit_page_module, "plan_cuts", endless_plan):
            self.small_settings()
            self.page._on_find()
            self.wait_for(started.is_set, 5, "the search to start")
            self.pump(0.2)
            self.assertTrue(self.page.cancel_btn.winfo_ismapped())
            self.page.cancel_btn.invoke()
            self.wait_for(lambda: not self.page._finding, 10, "the search to stop")
        self.pump(0.2)
        self.assertIsNone(self.page.plan)
        self.assertEqual(self.page.status_label.cget("text"), "Cancelled.")
        self.assertFalse(self.page.cancel_btn.winfo_ismapped())

    def test_a_search_that_crashes_reports_the_reason(self):
        self.load()

        def broken(*args, **kwargs):
            raise RuntimeError("decoder exploded")

        with mock.patch.object(self.edit_page_module, "plan_cuts", broken):
            self.small_settings()
            self.page._on_find()
            self.wait_for(lambda: not self.page._finding, 10, "the failure to be reported")
        self.pump(0.2)
        self.assertIn("decoder exploded", self.page.status_label.cget("text"))
        self.assertEqual(str(self.page.find_btn.cget("state")), "normal", "can try again")

    def test_changing_the_kills_makes_the_old_plan_stale(self):
        self.load()
        self.find()
        self.assertIsNotNone(self.page.plan)
        self.app.events = self.app.events + [kill(3, 58, 59)]
        self.app.show_page("WORKFLOW")
        self.app.show_page("EDIT")
        self.pump(0.2)
        self.assertIsNone(self.page.plan)
        self.assertIn("changed", self.page.status_label.cget("text"))
        self.assertEqual(str(self.page.create_btn.cget("state")), "disabled")
        self.assertEqual(self.page._row_frames, {})


class ReviewingTheCuts(EditPageCase):
    def test_switching_a_cut_off_updates_the_totals_and_the_footage_kept(self):
        self.load()
        self.find()
        plan = self.page.plan
        before = plan.keep_segments()
        self.page._enabled_vars[plan.cuts[0].number].set(False)
        self.page._on_toggle(plan.cuts[0], self.page._enabled_vars[plan.cuts[0].number])
        self.assertEqual(plan.keep_segments(), [(0, plan.frame_count - 1)])
        self.assertNotEqual(plan.keep_segments(), before)
        self.assertIn("switched off", self.page.summary_label.cget("text"))
        self.assertEqual(str(self.page.create_btn.cget("state")), "disabled", "with every cut off there is nothing to create")
        self.page._enabled_vars[plan.cuts[0].number].set(True)
        self.page._on_toggle(plan.cuts[0], self.page._enabled_vars[plan.cuts[0].number])
        self.assertEqual(str(self.page.create_btn.cget("state")), "normal")

    def test_selecting_a_cut_shows_the_frames_either_side_of_the_join(self):
        self.load()
        self.find()
        self.wait_for(lambda: self.page.preview_label.cget("text") == "" and self.page.preview_label.cget("image"), 15, "the still")
        self.assertIn("last frame kept", self.page.preview_caption.cget("text"))
        self.assertIn("first frame after the cut", self.page.preview_caption.cget("text"))
        self.assertEqual(str(self.page.play_btn.cget("state")), "normal")

    def test_playing_the_join_shows_before_then_after_then_returns_to_the_stills(self):
        self.load()
        self.find()
        self.wait_for(lambda: self.page.preview_label.cget("text") == "" and self.page.preview_label.cget("image"), 15, "the still")
        self.page._on_play()
        captions = []
        self.wait_for(lambda: captions.append(self.page.preview_caption.cget("text")) or "AFTER" in captions[-1], 20, "playback to reach the join")
        self.assertTrue(any(c == "BEFORE THE CUT" for c in captions))
        self.wait_for(lambda: self.page._play_job is None and "last frame kept" in self.page.preview_caption.cget("text"),
                      20, "playback to finish and the stills to return")

    def test_selecting_another_cut_while_one_is_loading_does_not_show_the_stale_one(self):
        self.load()
        self.find()
        cut = self.page.plan.cuts[0]
        self.page._select(cut)
        token = self.page._preview_token
        self.page._select(cut)
        self.assertGreater(self.page._preview_token, token)
        self.page._show_still(token, None, None)       # the older load arrives late
        self.assertNotIn("last frame kept", self.page.preview_caption.cget("text"))


class CreatingTheEdit(EditPageCase):
    def test_create_builds_a_new_timeline_in_resolve_from_the_kept_footage(self):
        self.load()
        self.find()
        segments = self.page.plan.keep_segments()
        self.page._on_create()
        self.wait_for(lambda: "TIMELINE CREATED" in self.page.result_label.cget("text"), 20, "the timeline")
        self.assertIn("session", self.page.result_label.cget("text"))
        infos = self.pool.calls[0][2]
        self.assertEqual([(i["startFrame"], i["endFrame"]) for i in infos], segments)
        self.assertEqual(self.pool.calls[0][1], "BF5 cut - session")
        self.assertEqual(str(self.page.create_btn.cget("state")), "normal")

    def test_a_one_frame_per_join_difference_is_explained_calmly_not_as_a_failure(self):
        self.load()
        self.find()
        self.pool.off_by = 1                      # Resolve treats the end frame differently: 1 frame per clip
        self.page._on_create()
        self.wait_for(lambda: not self.page._creating, 20, "the result")
        self.pump(0.1)
        text = self.page.result_label.cget("text")
        self.assertIn("frame(s) shorter than planned", text)
        self.assertIn("not noticeable", text)
        self.assertNotIn("Check the joins", text)

    def test_a_timeline_with_the_wrong_number_of_clips_is_flagged(self):
        self.load()
        self.find()
        original = self.pool._build
        self.pool._build = lambda infos: original(infos[:-1]) if len(infos) > 1 else original([])   # a clip went missing
        self.page._on_create()
        self.wait_for(lambda: not self.page._creating, 20, "the result")
        self.pump(0.1)
        self.assertIn("Check the joins", self.page.result_label.cget("text"))

    def test_resolve_not_running_gives_the_reason_and_changes_nothing(self):
        self.load()
        self.find()

        def not_running():
            raise ResolveConnectionError("DaVinci Resolve does not appear to be running.")

        with mock.patch.object(self.edit_page_module, "get_resolve", not_running):
            self.page._on_create()
            self.wait_for(lambda: "Could not create" in self.page.result_label.cget("text"), 20, "the failure message")
        self.assertIn("does not appear to be running", self.page.result_label.cget("text"))
        self.assertEqual(self.pool.calls, [])

    def test_a_recording_missing_from_resolve_is_explained(self):
        self.load()
        self.find()
        self.pool.root.clips = []
        self.page._on_create()
        self.wait_for(lambda: "Could not create" in self.page.result_label.cget("text"), 20, "the failure message")
        self.assertIn("Media Pool", self.page.result_label.cget("text"))

    def test_a_second_create_while_one_runs_is_ignored(self):
        self.load()
        self.find()
        gate = threading.Event()
        original = self.edit_page_module.create_cut_timeline

        def slow(*args, **kwargs):
            gate.wait(10)
            return original(*args, **kwargs)

        with mock.patch.object(self.edit_page_module, "create_cut_timeline", slow):
            self.page._on_create()
            self.page._on_create()
            gate.set()
            self.wait_for(lambda: "TIMELINE CREATED" in self.page.result_label.cget("text"), 20, "the timeline")
        self.assertEqual([c[0] for c in self.pool.calls], ["from_clips"], "built once")

    def test_the_cut_list_is_saved_beside_the_other_results(self):
        self.load()
        self.find()
        self.page._on_save_list()
        self.assertIn("Saved cut_list.csv", self.page.result_label.cget("text"))
        self.assertTrue(os.path.exists(os.path.join(self.out_dir, "cut_list.csv")))
        self.assertTrue(os.path.exists(os.path.join(self.out_dir, "cut_plan.json")))

    def test_a_full_drive_when_saving_the_list_is_reported(self):
        self.load()
        self.find()
        with mock.patch.object(self.edit_page_module, "write_cut_list", side_effect=OSError("There is not enough space on the disk")):
            self.page._on_save_list()
        self.assertIn("not enough space", self.page.result_label.cget("text"))

    def test_nothing_is_written_to_the_original_video(self):
        self.load()
        before = os.path.getsize(self.video), os.path.getmtime(self.video)
        self.find()
        self.page._on_create()
        self.wait_for(lambda: "TIMELINE CREATED" in self.page.result_label.cget("text"), 20, "the timeline")
        self.assertEqual((os.path.getsize(self.video), os.path.getmtime(self.video)), before)

    def test_shutdown_stops_a_search_and_playback(self):
        self.load()
        self.find()
        self.page.shutdown()
        self.assertTrue(self.page._cancel.is_set())
        self.assertIsNone(self.page._play_job)


if __name__ == "__main__":
    unittest.main()
