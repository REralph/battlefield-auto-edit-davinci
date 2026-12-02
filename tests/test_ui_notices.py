"""No pop-ups: messages appear in the in-window banner, are written to the app log, and the app records how it is used."""

import threading
import types
import unittest
from unittest import mock

import core.app_log as app_log
from tests import helpers
from tests.ui_base import UiTestCase


class BannerTests(UiTestCase):
    def log(self):
        try:
            return helpers.read_text(app_log.APP_LOG_PATH)
        except OSError:
            return ""

    def test_nothing_shows_until_there_is_a_message(self):
        self.assertFalse(self.app.notice_bar.winfo_ismapped())
        self.assertEqual(self.toplevels(), [])

    def test_a_message_appears_in_the_window_under_the_top_bar_not_in_a_pop_up(self):
        content_top = self.app.content_frame.winfo_rooty()
        self.app.notify("info", "Settings Saved", "Your settings have been saved.")
        self.pump(0.2)
        self.assertTrue(self.app.notice_bar.winfo_ismapped())
        self.assertIn("SETTINGS SAVED", self.app.notice_label.cget("text"))
        self.assertIn("Your settings have been saved.", self.app.notice_label.cget("text"))
        self.assertEqual(self.toplevels(), [], "no window opened")
        self.assertGreater(self.app.content_frame.winfo_rooty(), content_top, "the page moved down to make room")
        header_bottom = self.app.nav_buttons["UPLOAD"].winfo_rooty() + self.app.nav_buttons["UPLOAD"].winfo_height()
        self.assertGreaterEqual(self.app.notice_bar.winfo_rooty(), header_bottom - 2, "sits directly under the top bar")

    def test_errors_stay_until_dismissed_and_the_close_button_hides_them(self):
        self.app.notify("error", "Boom", "Something failed.")
        self.pump(0.2)
        self.assertIsNone(self.app._notice_job, "no timer: an error is not hidden for you")
        self.app.notice_close.invoke()
        self.pump(0.2)
        self.assertFalse(self.app.notice_bar.winfo_ismapped())
        self.assertFalse(self.app._notice_visible)

    def test_info_and_warning_go_away_by_themselves(self):
        styles = dict(self.app._NOTICE_STYLES)
        styles["info"] = (styles["info"][0], styles["info"][1], 150)
        with mock.patch.object(type(self.app), "_NOTICE_STYLES", styles):
            self.app.notify("info", "Hi", "There")
            self.assertTrue(self.app._notice_visible)
            self.wait_for(lambda: not self.app._notice_visible, 5, "the notice to go away")
        self.assertGreater(self.app._NOTICE_STYLES["warning"][2], 0)

    def test_a_new_message_replaces_the_old_one_and_restarts_the_timer(self):
        self.app.notify("info", "First", "one")
        first_job = self.app._notice_job
        self.app.notify("error", "Second", "two")
        self.assertIn("SECOND", self.app.notice_label.cget("text"))
        self.assertNotIn("FIRST", self.app.notice_label.cget("text"))
        self.assertIsNone(self.app._notice_job, "the info timer was cancelled by the error")
        self.assertIsNotNone(first_job)

    def test_errors_are_red_warnings_amber_info_plain(self):
        colours = {}
        for level in ("error", "warning", "info"):
            self.app.notify(level, "T", "x")
            colours[level] = self.app.notice_label.cget("text_color")
        self.assertEqual(len(set(colours.values())), 3)

    def test_a_message_from_a_worker_thread_reaches_the_banner(self):
        worker = threading.Thread(target=lambda: self.app.notify("error", "From a thread", "still shown"))
        worker.start()
        worker.join()
        self.wait_for(lambda: self.app._notice_visible, 5, "the banner")
        self.assertIn("FROM A THREAD", self.app.notice_label.cget("text"))

    def test_clicking_the_message_copies_its_text(self):
        self.app.notify("error", "Copy me", "full details here")
        self.app._copy_notice()
        self.assertEqual(self.root.clipboard_get(), "Copy me: full details here")


class DialogFunctionsTests(UiTestCase):
    """The old show_error/show_info names, un-mocked: they log, then banner."""

    def test_show_error_logs_a_structured_message_and_shows_the_banner(self):
        self.real_show_error(
            self.root, {}, "VIDEO COULD NOT BE OPENED", "'clip.mkv' could not be opened.",
            why=["The file is damaged.", "Another program is locking it."], what_to_do="Pick a different file.",
        )
        level, title, text = self.app.last_notice
        self.assertEqual((level, title), ("error", "VIDEO COULD NOT BE OPENED"))
        self.assertIn("'clip.mkv' could not be opened.", text)
        self.assertIn("Possible causes: The file is damaged; Another program is locking it.", text)
        self.assertTrue(text.endswith("Pick a different file."))
        logged = helpers.read_text(app_log.APP_LOG_PATH)
        self.assertIn("| ERROR   | VIDEO COULD NOT BE OPENED: 'clip.mkv' could not be opened.", logged)
        self.assertEqual(self.toplevels(), [])

    def test_show_info_shows_the_banner_without_logging_a_problem(self):
        self.real_show_info(self.root, {}, "Calibration Saved", "Calibration saved to the calibration/ folder.")
        self.assertEqual(self.app.last_notice[0], "info")
        try:
            logged = helpers.read_text(app_log.APP_LOG_PATH)
        except OSError:
            logged = ""
        self.assertNotIn("ERROR", logged)

    def test_a_notifier_that_fails_is_logged_not_raised(self):
        import ui.dialogs as dialogs
        dialogs.set_notifier(lambda *a: 1 / 0)
        self.addCleanup(dialogs.set_notifier, self.app.notify)
        self.real_show_error(self.root, {}, "X", "y")           # must not raise
        self.assertIn("Could not show a notice", helpers.read_text(app_log.APP_LOG_PATH))

    def test_with_no_notifier_registered_an_error_is_still_logged(self):
        import ui.dialogs as dialogs
        dialogs.set_notifier(None)
        self.addCleanup(dialogs.set_notifier, self.app.notify)
        self.real_show_error(self.root, {}, "EARLY", "before the window existed")
        self.assertIn("EARLY: before the window existed", helpers.read_text(app_log.APP_LOG_PATH))

    def test_the_info_icon_explains_itself_in_the_banner(self):
        import ui.dialogs as dialogs
        icon = dialogs.InfoIcon(self.root, {"text_secondary": "#999999"}, "Detection confidence", "How closely it must match.")
        self.assertIn("<Button-1>", icon._label.bind(), "clicking the icon is wired up")   # (clicks can't be synthesised on Windows Tk)
        self.real_show_info(self.root, {}, "Detection confidence", "How closely it must match.")   # what a click calls
        self.assertIn("How closely it must match.", self.app.last_notice[2])
        self.assertEqual(self.toplevels(), [])
        icon.destroy()

    def test_the_resolve_not_connected_help_is_a_notice_with_the_steps(self):
        from ui.pages.resolve_page import RESOLVE_HELP
        self.assertIn("press RECONNECT", RESOLVE_HELP)
        for step in ("Open DaVinci Resolve", "project", "timeline", "scripting"):
            self.assertIn(step, RESOLVE_HELP)
        self.assertEqual(self.toplevels(), [])


class FailuresAreBannersNotPopUps(UiTestCase):
    def setUp(self):
        super().setUp()
        import ui.dialogs as dialogs
        # route the callers' dialogs.show_error/show_info to the real implementations for these tests
        for name, real in (("show_error", self.real_show_error), ("show_info", self.real_show_info)):
            patcher = mock.patch.object(dialogs, name, real)
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_video_that_cannot_be_opened_shows_a_banner_and_no_window(self):
        self.app._video_loading = True
        self.app._on_video_load_failed(r"C:\clips\broken.mkv", "could not read frames")
        self.assertEqual(self.app.last_notice[0], "error")
        self.assertIn("broken.mkv", self.app.last_notice[2])
        self.assertEqual(self.toplevels(), [])
        self.assertIn("VIDEO COULD NOT BE OPENED", helpers.read_text(app_log.APP_LOG_PATH))

    def test_a_failed_analysis_shows_a_banner_and_no_window(self):
        self.app._on_analysis_failed("decoder crashed", "Traceback ...")
        self.assertEqual(self.app.last_notice[1], "ANALYSIS STOPPED")
        self.assertEqual(self.toplevels(), [])

    def test_an_error_inside_a_message_handler_is_logged_with_its_traceback_and_shown_once(self):
        self.app.post_to_main(lambda: 1 / 0)
        self.app.post_to_main(lambda: 1 / 0)
        self.pump(0.6)
        logged = helpers.read_text(app_log.APP_LOG_PATH)
        self.assertEqual(logged.count("Error handling 'call' message"), 2, "both failures are logged in full")
        self.assertIn("ZeroDivisionError", logged)
        self.assertEqual(logged.count("| ERROR   | UNEXPECTED ERROR:"), 1, "but only one notice for that kind of failure")
        self.assertEqual(self.app.last_notice[1], "UNEXPECTED ERROR")
        self.assertIn("app_log.txt", self.app.last_notice[2])
        self.assertEqual(self.toplevels(), [])

    def test_resolve_marker_errors_are_listed_inline_and_toggle(self):
        resolve = self.app.resolve_section
        event = types.SimpleNamespace(event_number=3, hms_display="00:01:05")
        result = types.SimpleNamespace(failed_events=[(event, 3900), (event, 3990)])
        resolve._show_send_errors(result)
        self.pump(0.1)
        self.assertEqual(self.toplevels(), [], "no pop-up")
        texts = self.texts(resolve.send_markers_frame)
        self.assertIn("MARKERS THAT COULD NOT BE CREATED", texts)
        self.assertEqual(len({t for t in texts if "Event #3" in t}), 2, "one line per failed marker")
        resolve._show_send_errors(result)                       # press again: hides it
        self.pump(0.1)
        self.assertNotIn("MARKERS THAT COULD NOT BE CREATED", self.texts(resolve.send_markers_frame))


class ResetNeedsTwoClicks(UiTestCase):
    def open_dialog(self):
        from ui.main_window import COLORS
        from ui.manage_calibration_dialog import ManageCalibrationDialog
        dialog = ManageCalibrationDialog(self.root, self.app, COLORS)

        def close():
            try:
                if dialog.winfo_exists():
                    dialog.destroy()
            except Exception:  # noqa: BLE001 - already gone (a reset closes it)
                pass

        self.addCleanup(close)
        self.pump(0.2)
        return dialog

    def test_the_first_click_only_asks_for_confirmation_on_the_button(self):
        dialog = self.open_dialog()
        before = list(self.app.session.reference_images)
        with mock.patch("core.calibration_store.reset") as reset:
            dialog._reset()
            self.assertFalse(reset.called)
        self.assertIn("CLICK AGAIN TO CONFIRM", dialog.reset_btn.cget("text"))
        self.assertEqual(self.app.session.reference_images, before)
        self.assertEqual(len([t for t in self.toplevels() if t is not dialog]), 0, "no confirmation window")

    def test_the_second_click_resets(self):
        dialog = self.open_dialog()
        with mock.patch("core.calibration_store.reset") as reset:
            dialog._reset()
            dialog._reset()
            self.assertTrue(reset.called)
        self.assertIn("calibration.reset", helpers.read_text(app_log.APP_LOG_PATH))

    def test_walking_away_cancels_the_confirmation(self):
        dialog = self.open_dialog()
        dialog._reset()
        dialog._disarm_reset()                  # what the 6-second timer does
        self.assertEqual(dialog.reset_btn.cget("text"), "RESET CALIBRATION")
        with mock.patch("core.calibration_store.reset") as reset:
            dialog._reset()                     # a fresh first click again just arms it
            self.assertFalse(reset.called)


class UsageIsLogged(UiTestCase):
    def log(self):
        return helpers.read_text(app_log.APP_LOG_PATH)

    def test_visiting_pages_is_recorded(self):
        self.app.show_page("SETTINGS")
        self.app.show_page("BOOKMARKING")
        self.assertIn("| EVENT   | page SETTINGS", self.log())
        self.assertIn("| EVENT   | page BOOKMARKING", self.log())

    def test_a_changed_setting_is_recorded_once_it_is_saved_and_an_unchanged_one_is_not(self):
        settings = self.app.pages["SETTINGS"]
        self.app.pages["BOOKMARKING"].settings_panel._on_confidence_changed(0.91)
        settings.flush_pending_save(force=True)
        self.assertIn("setting.changed key=confidence_threshold value=0.91", self.log())
        before = self.log().count("setting.changed")
        settings.flush_pending_save(force=True)
        self.assertEqual(self.log().count("setting.changed"), before)

    def test_closing_the_window_ends_the_session_in_the_log(self):
        self.app._on_close()
        self.assertIn("| SESSION | end pid=", self.log())

    def test_opening_calibration_is_recorded_as_a_page_visit(self):
        self.app.show_page("CALIBRATION")
        self.pump(0.2)
        self.assertIn("| EVENT   | page CALIBRATION", self.log())


if __name__ == "__main__":
    unittest.main()
