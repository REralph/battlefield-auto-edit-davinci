"""The EDIT tab, driven through the real MainWindow with a synthetic first-person clip and a fake Resolve."""

import os
import threading
import time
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
        self.page._on_mode_changed("CUT AND DELETE")      # these tests are about building and rendering the cut edit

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
        self.app.config.edit_search_seconds = 4.0
        self.page.trim_start_var.set(False)
        self.page.trim_end_var.set(False)

    def find(self, accept=True):
        self.small_settings()
        self.page._on_find()
        self.wait_for(lambda: self.page.plan is not None, 60, "the dead-air search")
        self.pump(0.3)
        if accept:
            self.page._on_accept()
            self.pump(0.1)


class NavigationAndStates(EditPageCase):
    def test_editing_is_its_own_tab_and_calibration_is_not_a_tab(self):
        import ui.main_window as main_window
        self.assertEqual(main_window.NAV_ITEMS, ["UPLOAD", "BOOKMARKING", "DELETE DEAD AIR", "EDIT YOUTUBE SHORT", "CAMERA", "SETTINGS"])
        self.assertIn("DELETE DEAD AIR", self.app.nav_buttons)
        self.assertNotIn("CALIBRATION", self.app.nav_buttons)
        self.assertIs(self.page, self.app.pages["EDITING"])
        self.app.show_page("SETTINGS")
        self.pump(0.2)
        self.app.nav_buttons["DELETE DEAD AIR"].invoke()
        self.pump(0.3)
        self.assertEqual(self.app.current_page_name, "DELETE DEAD AIR")
        self.assertTrue(self.page.winfo_ismapped())
        self.assertIn("DELETE DEAD AIR", self.texts(self.page))
    def test_without_a_video_it_explains_what_to_do_and_cannot_start(self):
        self.app.show_page("EDIT")
        self.pump(0.2)
        self.assertEqual(str(self.page.find_btn.cget("state")), "disabled")
        self.assertIn("Upload a video", self.page.status_label.cget("text"))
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


class OnlyCut(EditPageCase):
    def setUp(self):
        super().setUp()
        self.page._on_mode_changed("ONLY CUT")

    def test_the_switch_says_what_it_will_make_and_rendering_waits_for_cut_and_delete(self):
        self.load()
        self.find()
        self.assertEqual(self.page.create_btn.cget("text"), "CREATE SPLIT TIMELINE IN RESOLVE")
        self.assertIn("coloured orange", self.page.mode_explanation.cget("text"))
        self.assertIn("split off for you to delete", self.page.summary_label.cget("text"))
        self.assertEqual(str(self.page.create_btn.cget("state")), "normal")
        self.assertEqual(str(self.page.render_btn.cget("state")), "disabled", "a split timeline is just the whole recording")
        self.page._on_render()
        self.assertFalse(self.page._rendering)
        self.page._on_mode_changed("CUT AND DELETE")
        self.pump(0.1)
        self.assertEqual(self.page.create_btn.cget("text"), "CREATE CUT TIMELINE IN RESOLVE")
        self.assertEqual(str(self.page.render_btn.cget("state")), "normal")

    def test_the_choice_is_remembered(self):
        self.assertEqual(load_config().edit_mode, "cut_only")
        self.page._on_mode_changed("CUT AND DELETE")
        self.assertEqual(load_config().edit_mode, "delete")

    def test_it_builds_the_whole_recording_split_at_each_cut_with_the_quiet_pieces_orange(self):
        self.load()
        self.find()
        pieces = self.page.plan.split_segments()
        self.page._on_create()
        self.wait_for(lambda: not self.page._creating, 30, "the split timeline")
        self.pump(0.2)
        self.assertEqual([c[0] for c in self.pool.calls], ["empty", "append"])
        name, infos = self.pool.calls[0][1], self.pool.calls[1][1]
        self.assertTrue(name.startswith("BF5 split - "))
        self.assertEqual([(i["startFrame"], i["endFrame"]) for i in infos], [(a, b + 1) for a, b, _ in pieces])
        self.assertEqual(infos[0]["startFrame"], 0)
        self.assertEqual(infos[-1]["endFrame"], self.page.plan.frame_count, "nothing is taken out")
        built = self.pool.timelines[-1].GetItemListInTrack("video", 1)
        self.assertEqual([item.colour for item in built], ["Orange" if quiet else None for _a, _b, quiet in pieces])
        text = self.page.result_label.cget("text")
        self.assertIn("SPLIT TIMELINE CREATED", text)
        self.assertIn("coloured orange", text)
        self.assertIsNone(self.page._built_segments, "a split timeline is never taken for a finished cut to render")
        self.dialogs.show_error.assert_not_called()


class TheExplanations(EditPageCase):
    def words(self, index):
        return self.page.explanations[index][0].cget("text")

    def test_every_setting_has_its_explanation_on_show_to_its_right(self):
        self.load()
        self.pump(0.3)
        self.assertEqual(len(self.page.explanations), 6)
        for (label, _explain), cell in zip(self.page.explanations, self.page._control_cells):
            self.assertTrue(label.winfo_ismapped())
            self.assertTrue(label.cget("text"))
            self.assertGreaterEqual(label.winfo_rootx(), cell.winfo_rootx() + cell.winfo_width())
        self.assertTrue(self.page.mode_explanation.winfo_ismapped())
        self.assertGreater(self.page.mode_explanation.winfo_rootx(), self.page.mode_buttons.winfo_rootx())
        self.dialogs.show_info.assert_not_called()

    def test_there_is_no_matching_moment_number_to_set(self):
        self.load()
        shown = " ".join(self.texts(self.page))
        self.assertNotIn("matching moment", shown)
        self.assertFalse(hasattr(self.page, "search_var"))

    def test_they_fit_beside_the_settings_in_the_smallest_window(self):
        self.root.geometry("1150x780")
        self.load()
        self.pump(0.5)
        page_right = self.page.winfo_rootx() + self.page.winfo_width()
        for label in [label for label, _ in self.page.explanations] + [self.page.mode_explanation]:
            self.assertLessEqual(label.winfo_rootx() + label.winfo_width(), page_right)

    def test_the_words_use_the_numbers_as_they_are_typed(self):
        self.load()
        self.page.min_gap_var.set("16")
        self.page.keep_after_var.set("2")
        self.page.keep_before_var.set("3")
        self.assertIn("16 seconds apart or closer stay together", self.words(0))
        self.assertNotIn("only something to cut", self.words(0))
        self.page.min_gap_var.set("30")
        self.assertIn("30 seconds apart or closer", self.words(0), "updates as it is typed")
        self.assertIn("At least 2 seconds after a kill", self.words(1))
        self.assertIn("turn the same way on both sides", self.words(1))
        self.assertIn("The 3 seconds before the next kill", self.words(2))
        self.page.keep_after_var.set("abc")
        self.assertEqual(self.words(1), "Type a number of seconds.")

    def test_it_warns_when_the_kept_seconds_swallow_the_gap(self):
        self.load()
        self.page.min_gap_var.set("15")
        self.page.keep_after_var.set("8")
        self.page.keep_before_var.set("13")
        self.assertIn("from about 23 seconds apart", self.words(0))

    def test_a_box_that_is_unticked_says_what_off_means(self):
        self.load()
        for var, index in ((self.page.trim_start_var, 3), (self.page.trim_end_var, 4), (self.page.after_reload_var, 5)):
            var.set(True)
            self.assertNotIn("Off:", self.words(index))
            var.set(False)
            self.assertIn("Off:", self.words(index))


class TheReviewList(EditPageCase):
    def test_every_two_kills_have_a_row_saying_how_far_apart_and_how_much_is_cut_off(self):
        self.load()
        self.app.events = [kill(1, 5, 6), kill(2, 12, 13), kill(3, 52, 53)]
        self.find()
        shown = " ".join(self.texts(self.page.rows_frame))
        self.assertIn("Kill #1 → kill #2  ·  7 s apart  ·  nothing cut: 10 s apart or closer", shown)
        self.assertRegex(shown, r"Kill #2 → kill #3  ·  40 s apart  ·  cut off 0:\d\d")
        self.assertEqual(len(self.page._row_frames), 1, "only the cut has a switch")

    def test_with_nothing_to_cut_the_rows_still_say_why(self):
        self.load()
        self.app.events = [kill(1, 5, 6), kill(2, 12, 13)]
        self.find(accept=False)
        self.assertIn("No dead air to cut", self.page.status_label.cget("text"))
        self.assertIn("7 s apart  ·  nothing cut", " ".join(self.texts(self.page.rows_frame)))


class WaitingForTheReload(EditPageCase):
    def test_it_is_on_to_begin_with_and_switching_it_off_is_remembered(self):
        self.load()
        self.assertTrue(self.page.after_reload_var.get())
        self.page.after_reload_var.set(False)
        self.find()
        self.assertFalse(self.page.plan.settings.after_reload)
        self.assertFalse(load_config().edit_after_reload)

    def test_a_reload_that_is_seen_moves_the_cut_and_is_said_on_the_page(self):
        import video.dead_air as dead_air
        self.load()
        with mock.patch.object(dead_air, "find_reload", lambda *a, **k: int(15 * FPS)):
            self.find()
        cut = self.page.plan.cuts[0]
        self.assertGreaterEqual(cut.start_seconds, 15.8)
        self.assertIn("A reload was seen before 1 of them", self.page.status_label.cget("text"))
        self.assertIn("reload seen at 0:15", " ".join(self.texts(self.page.rows_frame)))

    def test_with_none_seen_nothing_is_said(self):
        self.load()
        self.find()
        self.assertNotIn("reload", self.page.status_label.cget("text"))
        self.assertNotIn("reload seen", " ".join(self.texts(self.page.rows_frame)))

    def test_its_explanation_is_beside_it(self):
        self.load()
        self.assertIn("waits until the reload is done", self.page.explanations[5][0].cget("text"))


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
        self.assertIn("Cut when kills are further apart than", self.page.status_label.cget("text"))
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


class AcceptingTheCuts(EditPageCase):
    """The edit is only built or rendered once the cuts have been accepted."""

    def test_nothing_can_be_built_until_the_cuts_are_accepted(self):
        self.load()
        self.find(accept=False)
        self.assertEqual(str(self.page.accept_btn.cget("state")), "normal")
        self.assertIn("accept the cuts", self.page.accept_label.cget("text"))
        self.assertEqual(str(self.page.create_btn.cget("state")), "disabled")
        self.assertEqual(str(self.page.render_btn.cget("state")), "disabled")
        self.page._on_create()
        self.page._on_render()
        self.pump(0.3)
        self.assertEqual(self.pool.calls, [], "refused: not accepted")
        self.assertFalse(self.page._creating or self.page._rendering)

    def test_accepting_unlocks_the_edit(self):
        self.load()
        self.find(accept=False)
        self.page.accept_btn.invoke()
        self.pump(0.2)
        self.assertEqual(str(self.page.create_btn.cget("state")), "normal")
        self.assertEqual(str(self.page.render_btn.cget("state")), "normal")
        self.assertEqual(str(self.page.accept_btn.cget("state")), "disabled", "already accepted")
        self.assertIn("Accepted", self.page.accept_label.cget("text"))

    def test_changing_a_cut_asks_for_acceptance_again(self):
        self.load()
        self.find()
        cut = self.page.plan.cuts[0]
        self.assertEqual(str(self.page.create_btn.cget("state")), "normal")
        self.page._enabled_vars[cut.number].set(False)
        self.page._on_toggle(cut, self.page._enabled_vars[cut.number])
        self.page._enabled_vars[cut.number].set(True)
        self.page._on_toggle(cut, self.page._enabled_vars[cut.number])
        self.assertEqual(str(self.page.create_btn.cget("state")), "disabled")
        self.assertEqual(str(self.page.accept_btn.cget("state")), "normal")

    def test_searching_again_asks_for_acceptance_again(self):
        self.load()
        self.find()
        self.assertTrue(self.page._accepted)
        self.find(accept=False)
        self.assertFalse(self.page._accepted)
        self.assertEqual(str(self.page.create_btn.cget("state")), "disabled")

    def test_the_cut_list_can_be_saved_without_accepting(self):
        self.load()
        self.find(accept=False)
        self.assertEqual(str(self.page.save_list_btn.cget("state")), "normal")
        self.page._on_save_list()
        self.assertIn("Saved cut_list.csv", self.page.result_label.cget("text"))

    def test_there_is_nothing_to_accept_without_a_plan_or_with_every_cut_off(self):
        self.load()
        self.assertEqual(str(self.page.accept_btn.cget("state")), "disabled")
        self.find(accept=False)
        cut = self.page.plan.cuts[0]
        self.page._enabled_vars[cut.number].set(False)
        self.page._on_toggle(cut, self.page._enabled_vars[cut.number])
        self.assertEqual(str(self.page.accept_btn.cget("state")), "disabled")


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
        self.assertEqual(str(self.page.create_btn.cget("state")), "disabled", "changed: accept again")
        self.page._on_accept()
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
        infos = self.pool.calls[1][1]
        self.assertEqual([(i["startFrame"], i["endFrame"]) for i in infos], [(a, b + 1) for a, b in segments])
        self.assertEqual(self.pool.calls[0], ("empty", "BF5 cut - session"))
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

    def test_a_recording_missing_from_resolve_is_added_and_the_outcome_says_so(self):
        self.load()
        self.find()
        self.pool.root.clips = []
        self.page._on_create()
        self.wait_for(lambda: "TIMELINE CREATED" in self.page.result_label.cget("text"), 20, "the timeline")
        self.assertIn("added to the Media Pool", self.page.result_label.cget("text"))
        self.assertEqual(self.pool.imports, [[os.path.normpath(self.video)]])
        self.assertIn("it is added for you", self.page.create_note.cget("text"))

    def test_nothing_is_added_or_mentioned_when_resolve_already_has_the_recording(self):
        self.load()
        self.find()
        self.page._on_create()
        self.wait_for(lambda: "TIMELINE CREATED" in self.page.result_label.cget("text"), 20, "the timeline")
        self.assertNotIn("added to the Media Pool", self.page.result_label.cget("text"))
        self.assertEqual(self.pool.imports, [])

    def test_a_recording_resolve_will_not_take_is_explained(self):
        self.load()
        self.find()
        self.pool.root.clips = []
        self.pool.import_mode = "refuses"
        self.page._on_create()
        self.wait_for(lambda: "Could not create" in self.page.result_label.cget("text"), 20, "the failure message")
        self.assertIn("would not add", self.page.result_label.cget("text"))
        self.assertEqual(self.pool.calls, [])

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
        self.assertEqual([c[0] for c in self.pool.calls], ["empty", "append"], "built once")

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

    def test_shutdown_gives_a_running_worker_a_moment_but_never_hangs_on_it(self):
        self.load()
        gate = threading.Event()
        self.page._spawn(gate.wait, 30)
        worker = self.page._threads[-1]
        started = time.time()
        self.page.shutdown(wait=0.2)
        self.assertLess(time.time() - started, 2.0, "a worker that won't finish is not waited for forever")
        self.assertTrue(worker.is_alive())
        gate.set()
        self.page.shutdown(wait=5)
        self.assertFalse(worker.is_alive(), "a worker that finishes in time is waited for")
        self.assertEqual(self.page._threads, [])

    def test_shutdown_stops_a_search_and_playback(self):
        self.load()
        self.find()
        self.page.shutdown()
        self.assertTrue(self.page._cancel.is_set())
        self.assertIsNone(self.page._play_job)



class RenderingTheVideo(EditPageCase):
    def setUp(self):
        super().setUp()
        import resolve.resolve_controller as controller
        patcher = mock.patch.object(controller, "RENDER_POLL_SECONDS", 0.01)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.render_dir = os.path.join(self.state_dir, "videos")
        self.opened = []
        patcher = mock.patch.object(os, "startfile", lambda path: self.opened.append(path), create=True)
        patcher.start()
        self.addCleanup(patcher.stop)

    def render(self, wait=30):
        self.page.render_dir_var.set(self.render_dir)
        self.page._on_render()
        self.wait_for(lambda: not self.page._rendering, wait, "the render to end")
        self.pump(0.2)

    def test_the_save_folder_defaults_to_the_videos_output_folder_and_can_be_changed(self):
        from data.export import output_dir_path
        self.load()
        self.assertEqual(self.page.render_dir_var.get(), output_dir_path(self.video))
        self.page.render_dir_var.set(r"D:\My renders")
        self.page._refresh_state()
        self.assertEqual(self.page.render_dir_var.get(), r"D:\My renders", "an edited folder is not overwritten")

    def test_browse_fills_the_folder_and_cancelling_the_dialog_changes_nothing(self):
        self.load()
        before = self.page.render_dir_var.get()
        with mock.patch.object(self.edit_page_module.filedialog, "askdirectory", return_value=""):
            self.page._on_browse()
        self.assertEqual(self.page.render_dir_var.get(), before)
        with mock.patch.object(self.edit_page_module.filedialog, "askdirectory", return_value="D:/Renders/BF5"):
            self.page._on_browse()
        self.assertEqual(self.page.render_dir_var.get(), os.path.normpath("D:/Renders/BF5"))

    def test_render_is_only_available_with_a_plan_that_has_a_cut(self):
        self.load()
        self.assertEqual(str(self.page.render_btn.cget("state")), "disabled")
        self.find()
        self.assertEqual(str(self.page.render_btn.cget("state")), "normal")
        cut = self.page.plan.cuts[0]
        self.page._enabled_vars[cut.number].set(False)
        self.page._on_toggle(cut, self.page._enabled_vars[cut.number])
        self.assertEqual(str(self.page.render_btn.cget("state")), "disabled")

    def test_render_builds_the_cut_timeline_if_needed_then_renders_it_to_a_file(self):
        self.load()
        self.find()
        self.render()
        text = self.page.result_label.cget("text")
        self.assertIn("VIDEO RENDERED", text)
        self.assertIn("session - cut.mp4", text)
        self.assertIn("MP4 / H.264", text)
        self.assertTrue(os.path.exists(os.path.join(self.render_dir, "session - cut.mp4")))
        self.assertEqual([c[0] for c in self.pool.calls], ["empty", "append"], "one timeline built for it")
        self.assertEqual(self.project.render_calls, ["add", "start"])
        self.assertEqual(self.project.settings_seen[0]["TargetDir"], self.render_dir)
        self.assertTrue(self.page.show_folder_btn.winfo_ismapped())
        self.assertFalse(self.page.cancel_render_btn.winfo_ismapped())
        self.assertFalse(self.page.render_progress.winfo_ismapped())
        self.assertEqual(str(self.page.render_btn.cget("state")), "normal", "can render again")

    def test_rendering_adds_a_missing_recording_and_says_so_under_the_video(self):
        self.load()
        self.find()
        self.pool.root.clips = []
        self.render()
        text = self.page.result_label.cget("text")
        self.assertIn("VIDEO RENDERED", text)
        self.assertIn("added to the Media Pool", text)
        self.render()                                         # the timeline is reused: nothing new to report
        self.assertNotIn("added to the Media Pool", self.page.result_label.cget("text"))
        self.assertEqual(len(self.pool.imports), 1)

    def test_an_already_built_cut_timeline_is_reused_not_built_twice(self):
        self.load()
        self.find()
        self.page._on_create()
        self.wait_for(lambda: not self.page._creating, 20, "the timeline")
        self.pump(0.1)
        self.render()
        self.assertIn("VIDEO RENDERED", self.page.result_label.cget("text"))
        self.assertEqual([c[0] for c in self.pool.calls], ["empty", "append"], "the render used the timeline already made")

    def test_changed_cuts_mean_a_fresh_timeline_not_the_stale_one(self):
        self.load()
        self.find()
        self.page._on_create()
        self.wait_for(lambda: not self.page._creating, 20, "the timeline")
        self.page._built_segments = ((0, 10),)          # as if the timeline had been built from different cuts
        self.render()
        # built again (not reused): the name was taken, so Resolve refused it once and the second try got "(2)"
        self.assertEqual([c[0] for c in self.pool.calls], ["empty", "append", "empty", "empty", "append"])
        self.assertIn("(2)", self.project.pool.timelines[-1].GetName())

    def test_the_progress_bar_and_percentage_show_while_it_renders(self):
        self.load()
        self.find()
        self.project.status_script = [("Rendering", 10), ("Rendering", 40)]    # never completes
        self.page.render_dir_var.set(self.render_dir)
        self.page._on_render()
        self.wait_for(lambda: "40%" in self.page.result_label.cget("text"), 20, "progress to reach 40%")
        self.assertTrue(self.page.render_progress.winfo_ismapped())
        self.assertTrue(self.page.cancel_render_btn.winfo_ismapped())
        self.assertEqual(str(self.page.render_btn.cget("state")), "disabled", "no second render while one runs")
        self.assertEqual(str(self.page.create_btn.cget("state")), "disabled")
        self.assertEqual(str(self.page.browse_btn.cget("state")), "disabled")
        self.page.cancel_render_btn.invoke()
        self.wait_for(lambda: not self.page._rendering, 20, "the render to stop")
        self.pump(0.2)
        self.assertIn("cancelled", self.page.result_label.cget("text"))
        self.assertEqual(self.project.stopped, 1)
        self.assertFalse(self.page.cancel_render_btn.winfo_ismapped())
        self.assertFalse(self.page.show_folder_btn.winfo_ismapped())

    def test_a_second_render_press_while_one_runs_is_ignored(self):
        self.load()
        self.find()
        self.project.status_script = [("Rendering", 10)]
        self.page.render_dir_var.set(self.render_dir)
        self.page._on_render()
        self.page._on_render()
        self.wait_for(lambda: "10%" in self.page.result_label.cget("text"), 20, "the render to start")
        self.page._render_cancel.set()
        self.wait_for(lambda: not self.page._rendering, 20, "the render to stop")
        self.assertEqual(self.project.render_calls, ["add", "start"])

    def test_resolve_not_running_gives_the_reason(self):
        self.load()
        self.find()

        def not_running():
            raise ResolveConnectionError("DaVinci Resolve does not appear to be running.")

        with mock.patch.object(self.edit_page_module, "get_resolve", not_running):
            self.render()
        self.assertIn("Could not render the video", self.page.result_label.cget("text"))
        self.assertIn("does not appear to be running", self.page.result_label.cget("text"))
        self.assertFalse(self.page._rendering)

    def test_a_failed_render_says_so_and_offers_nothing_to_open(self):
        self.load()
        self.find()
        self.project.status_script = [("Rendering", 5), ("Failed", 5)]
        self.render()
        self.assertIn("failed", self.page.result_label.cget("text"))
        self.assertFalse(self.page.show_folder_btn.winfo_ismapped())

    def test_a_folder_that_cannot_be_used_is_explained(self):
        self.load()
        self.find()
        blocker = os.path.join(self.state_dir, "afile")
        helpers.write_text(blocker, "x")
        self.page.render_dir_var.set(os.path.join(blocker, "inside"))     # a folder "inside" a file
        self.page._on_render()
        self.wait_for(lambda: not self.page._rendering, 20, "the failure")
        self.pump(0.2)
        self.assertIn("Could not use the folder", self.page.result_label.cget("text"))

    def test_a_timeline_built_with_the_wrong_number_of_clips_is_not_rendered(self):
        self.load()
        self.find()
        original = self.pool._build
        self.pool._build = lambda infos, name="built": original(infos[:-1] if len(infos) > 1 else [], name)
        self.page.render_dir_var.set(self.render_dir)
        self.page._on_render()
        self.wait_for(lambda: not self.page._rendering, 20, "the refusal")
        self.pump(0.2)
        self.assertIn("was not rendered", self.page.result_label.cget("text"))
        self.assertEqual(self.project.render_calls, [])

    def test_show_in_folder_opens_the_folder_holding_the_video(self):
        self.load()
        self.find()
        self.render()
        self.page._on_show_folder()
        self.assertEqual(self.opened, [self.render_dir])

    def test_a_new_plan_clears_the_old_render_result(self):
        self.load()
        self.find()
        self.render()
        self.assertTrue(self.page.show_folder_btn.winfo_ismapped())
        self.app.events = self.app.events + [kill(3, 58, 59)]
        self.app.show_page("WORKFLOW")
        self.app.show_page("EDIT")
        self.pump(0.2)
        self.assertFalse(self.page.show_folder_btn.winfo_ismapped())
        self.assertEqual(self.page.result_label.cget("text"), "")

    def test_nothing_about_the_original_video_changes_when_rendering(self):
        self.load()
        before = os.path.getsize(self.video), os.path.getmtime(self.video)
        self.find()
        self.render()
        self.assertEqual((os.path.getsize(self.video), os.path.getmtime(self.video)), before)

    def test_file_sizes_read_naturally(self):
        from ui.pages.edit_page import file_size
        self.assertEqual(file_size(0), "0 B")
        self.assertEqual(file_size(1536), "1.5 KB")
        self.assertEqual(file_size(5 * 1024 ** 2), "5.0 MB")
        self.assertEqual(file_size(3 * 1024 ** 3), "3.0 GB")
        self.assertEqual(file_size(5000 * 1024 ** 3), "5000.0 GB")


class CutTheSceneButton(EditPageCase):
    def press(self):
        self.small_settings()
        self.page.lead_min_var.set("5")
        self.page.lead_max_var.set("6")
        self.page.spin_btn.invoke()
        self.wait_for(lambda: self.page.plan is not None, 60, "the cuts")
        self.pump(0.3)

    def test_the_rule_is_written_as_plain_steps_with_the_typed_numbers(self):
        self.load()
        self.page.lead_min_var.set("8")
        self.page.lead_max_var.set("12")
        steps = self.page.spin_words.cget("text")
        for words in ("You get a kill", "reload your gun", "next good spin", "8 seconds before your next kill",
                      "up to 12 seconds", "your best spin"):
            self.assertIn(words, steps)
        self.assertTrue(self.page.spin_words.winfo_ismapped(), "on show without pressing anything")

    def test_the_eye_opens_more_information_inside_the_window(self):
        self.load()
        self.assertFalse(self.page.spin_eye.explanation.winfo_ismapped())
        self.page.spin_eye.invoke()
        self.pump(0.2)
        self.assertTrue(self.page.spin_eye.explanation.winfo_ismapped())
        self.assertIn("your ammo number going down", self.page.spin_eye.explanation.cget("text"))
        self.dialogs.show_info.assert_not_called()

    def test_it_is_off_until_there_are_kills_to_cut_around(self):
        self.app.show_page("EDIT")
        self.pump(0.2)
        self.assertEqual(self.page.spin_btn.cget("state"), "disabled")
        self.load()
        self.assertEqual(self.page.spin_btn.cget("state"), "normal")

    def test_it_fills_the_same_review_list_and_remembers_the_numbers(self):
        self.load()
        self.press()
        self.assertTrue(self.page.plan.settings.spin)
        self.assertTrue(self.page.summary_label.cget("text").startswith("Your way"))
        shown = " ".join(self.texts(self.page.rows_frame))
        self.assertIn("no reload seen", shown)
        self.assertRegex(shown, r"next clip starts [56] s before kill #2")
        self.assertEqual((load_config().edit_lead_min_seconds, load_config().edit_lead_max_seconds), (5.0, 6.0))
        self.assertEqual(self.page.accept_btn.cget("state"), "normal")
        self.assertEqual(self.page.spin_btn.cget("state"), "normal")

    def test_find_dead_air_afterwards_is_the_usual_way_again(self):
        self.load()
        self.press()
        self.find(accept=False)
        self.wait_for(lambda: not self.page.plan.settings.spin, 60, "the usual search")
        self.assertNotIn("Your way", self.page.summary_label.cget("text"))

    def test_a_second_number_smaller_than_the_first_is_raised_to_it(self):
        self.load()
        self.small_settings()
        self.page.lead_min_var.set("15")
        self.page.lead_max_var.set("10")
        settings = self.page._read_settings()
        self.assertEqual((settings.lead_min_seconds, settings.lead_max_seconds), (15.0, 15.0))
        self.assertEqual(self.page.lead_max_var.get(), "15")


if __name__ == "__main__":
    unittest.main()
