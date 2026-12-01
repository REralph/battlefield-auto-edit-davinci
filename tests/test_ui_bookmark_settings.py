"""The rebuilt BOOKMARKING page: three one-row sections (start, kills found, send to Resolve), then SKULL SETUP and the
BOOKMARK SETTINGS that used to live on SETTINGS -- each with a "!" that explains it in plain words, right in the page."""

import json
import os
from unittest import mock

import customtkinter as ctk

import core.calibration_store as cs
from tests.test_ui_app import AnalysisReadyCase
from tests.ui_base import UiTestCase
from ui.bookmark_settings import HELP_LEAD_IN, QUICK_LEAD_INS


class BookmarkPageCase(UiTestCase):
    def setUp(self):
        super().setUp()
        self.app.show_page("BOOKMARKING")
        self.pump(0.3)
        self.page = self.app.pages["BOOKMARKING"]
        self.panel = self.page.settings_panel

    def saved_adjustment(self):
        return cs._read_manifest().get("bookmark_adjustment_seconds")

    def buttons(self, widget):
        return {str(w.cget("text")): w for w in self.widgets(widget) if isinstance(w, ctk.CTkButton)}


class PageLayout(BookmarkPageCase):
    def test_the_rows_run_start_then_kills_then_send_then_setup_then_settings(self):
        analyse, resolve = self.page.analyse_section, self.page.resolve_section
        order = [
            analyse.progress_panel.winfo_rooty(), analyse.kills_panel.winfo_rooty(), resolve.send_markers_frame.winfo_rooty(),
            self.page.skull_setup.winfo_rooty(), self.panel.winfo_rooty(),
        ]
        self.assertEqual(order, sorted(order))
        self.assertEqual(len(set(order)), 5)

    def test_the_live_preview_window_is_gone(self):
        self.assertFalse(hasattr(self.page.analyse_section, "live_preview"))
        self.assertNotIn("Waiting for first detection...", " ".join(self.texts(self.page)))

    def test_the_start_row_has_the_start_button_and_the_kills_row_has_a_counter(self):
        self.assertIn("NO VIDEO YET", " ".join(self.texts(self.page.analyse_section.progress_panel)))
        self.assertEqual(self.page.analyse_section.markers_count_label.cget("text"), "0")
        self.assertIn("KILLS FOUND", " ".join(self.texts(self.page.analyse_section.kills_panel)))

    def test_developer_mode_no_longer_adds_a_strip_of_numbers_under_the_page(self):
        self.app.config.developer_mode = True
        self.app.refresh_developer_mode()
        self.pump(0.3)
        from ui import devtools
        strip_chips = [w for w in self.widgets(self.page.analyse_section) if "readout" in str(getattr(w, "_dev_kind", ""))]
        self.assertEqual(strip_chips, [])
        self.assertFalse(hasattr(self.page.analyse_section, "debug_row"))

    def test_the_settings_page_no_longer_holds_the_bookmarking_settings(self):
        settings = self.app.pages["SETTINGS"]
        for name in ("confidence_value_label", "sampling_value_label", "multi_skull_var", "marker_name_var", "marker_color_var"):
            self.assertFalse(hasattr(settings, name), name)
        self.assertEqual([w for w in self.widgets(settings) if isinstance(w, ctk.CTkSlider)], [], "no sliders left here")
        text = " ".join(self.texts(settings))
        self.assertIn("BOOKMARKING", text, "it says where the settings went")
        self.assertIn("MANAGE CALIBRATION", text)


class TheSettingsStillWork(BookmarkPageCase):
    def test_detection_confidence_applies_and_is_saved(self):
        self.panel.confidence_slider.set(0.9)
        self.panel._on_confidence_changed(0.9)
        self.assertEqual(self.app.config.confidence_threshold, 0.9)
        self.assertEqual(self.panel.confidence_value_label.cget("text"), "90%")
        self.assertTrue(self.app.pages["SETTINGS"].flush_pending_save())
        from data.config import load_config
        self.assertEqual(load_config().confidence_threshold, 0.9)

    def test_frame_sampling_applies(self):
        self.panel._on_sampling_changed(7)
        self.assertEqual(self.app.config.frame_sampling, 7)
        self.assertEqual(self.panel.sampling_value_label.cget("text"), "Every 7 frame(s)")

    def test_multiple_skull_detection_applies(self):
        self.panel.multi_skull_var.set(False)
        self.panel._on_multi_changed()
        self.assertFalse(self.app.config.multiple_skull_detection)

    def test_marker_name_and_colour_apply_and_an_empty_name_falls_back_to_kill(self):
        self.panel.marker_name_var.set("Frag")
        self.panel.marker_color_var.set("Cyan")
        self.assertEqual((self.app.config.marker_name, self.app.config.marker_color), ("Frag", "Cyan"))
        self.panel.marker_name_var.set("   ")
        self.assertEqual(self.app.config.marker_name, "Kill")

    def test_the_settings_are_written_to_disk_on_close(self):
        self.panel.marker_name_var.set("Headshot")
        self.app.pages["SETTINGS"].flush_pending_save()
        from data.config import load_config
        self.assertEqual(load_config().marker_name, "Headshot")


class BookmarkTime(BookmarkPageCase):
    def test_it_starts_at_the_saved_value_and_says_so(self):
        self.assertEqual(self.panel.lead_in_var.get(), "0")
        self.assertIn("exactly when the skull appears", self.panel.lead_in_status.cget("text"))

    def test_typing_seconds_before_the_kill_moves_every_bookmark_earlier(self):
        self.panel.lead_in_var.set("2.5")
        self.assertEqual(self.app.session.bookmark_adjustment_seconds, -2.5)
        self.assertIn("2.5 s before the skull appears", self.panel.lead_in_status.cget("text"))

    def test_the_quick_buttons_set_the_common_choices(self):
        buttons = self.buttons(self.panel)
        for text, seconds in QUICK_LEAD_INS:
            with self.subTest(text=text):
                buttons[text].invoke()
                self.assertEqual(self.app.session.bookmark_adjustment_seconds, -seconds if seconds else 0)
        buttons["3.3 s BEFORE"].invoke()
        self.assertEqual(self.panel.lead_in_var.get(), "3.3")
        self.assertEqual(self.app.session.bookmark_adjustment_seconds, -3.3)

    def test_a_minus_number_places_it_after_the_kill(self):
        self.panel.lead_in_var.set("-1")
        self.assertEqual(self.app.session.bookmark_adjustment_seconds, 1.0)
        self.assertIn("1 s after the skull appears", self.panel.lead_in_status.cget("text"))

    def test_something_that_is_not_a_number_keeps_the_last_good_value_and_says_what_to_type(self):
        self.panel.lead_in_var.set("2.5")
        for bad in ("abc", "-", "nan", "inf", "99999"):
            with self.subTest(bad=bad):
                self.panel.lead_in_var.set(bad)
                self.assertEqual(self.app.session.bookmark_adjustment_seconds, -2.5)
                self.assertIn("Type a number of seconds", self.panel.lead_in_status.cget("text"))
        self.panel.lead_in_var.set("3")
        self.assertEqual(self.app.session.bookmark_adjustment_seconds, -3.0)
        self.assertNotIn("Type a number", self.panel.lead_in_status.cget("text"))

    def test_it_is_saved_with_the_calibration(self):
        self.panel.lead_in_var.set("2.5")
        self.assertTrue(self.panel.flush_calibration_save())
        self.assertEqual(self.saved_adjustment(), -2.5)

    def test_the_save_waits_a_moment_and_closing_the_window_does_not_lose_it(self):
        self.panel.lead_in_var.set("3.3")
        self.assertIsNotNone(self.panel._save_job)
        self.panel.shutdown()
        self.assertIsNone(self.panel._save_job)
        self.assertEqual(self.saved_adjustment(), -3.3)

    def test_a_save_that_fails_is_reported_once_and_the_value_still_applies(self):
        with mock.patch.object(cs, "save_region", side_effect=OSError("disk full")):
            self.panel.lead_in_var.set("2.5")
            self.assertFalse(self.panel.flush_calibration_save())
            self.panel.lead_in_var.set("2.6")
            self.panel.flush_calibration_save()
        self.assertEqual(self.app.session.bookmark_adjustment_seconds, -2.6)
        titles = [call.args[2] for call in self.dialogs.show_error.call_args_list]
        self.assertEqual(titles.count("BOOKMARK TIME NOT SAVED"), 1)

    def test_changing_it_updates_the_note_beside_the_send_button(self):
        self.panel.lead_in_var.set("2.5")
        self.pump(0.2)
        note = " ".join(self.texts(self.page.resolve_section.send_markers_frame))
        self.assertIn("2.5 s before", note)

    def test_a_change_made_on_the_calibration_page_shows_here_when_the_page_is_shown(self):
        self.app.session.bookmark_adjustment_seconds = -1.5
        self.app.show_page("BOOKMARKING")
        self.pump(0.2)
        self.assertEqual(self.panel.lead_in_var.get(), "1.5")
        self.assertEqual(self.app.session.bookmark_adjustment_seconds, -1.5, "refreshing must not change the value")

    def test_the_calibration_page_shows_what_was_set_here_and_does_not_call_it_unsaved(self):
        self.panel.lead_in_var.set("2.5")
        self.panel.flush_calibration_save()
        self.app.show_page("CALIBRATION")
        self.pump(0.3)
        calibration = self.app.pages["CALIBRATION"]
        self.assertEqual(calibration.bookmark_adjustment_var.get(), "-2.5")
        self.assertEqual(calibration.bookmark_unsaved_label.cget("text"), "")


class HelpMarks(BookmarkPageCase):
    def test_every_setting_has_a_bang_that_opens_its_explanation_underneath_and_closes_again(self):
        self.assertEqual(len(self.panel.help_marks), 6)
        for mark in self.panel.help_marks:
            with self.subTest(text=mark.explanation.cget("text")[:30]):
                self.assertEqual(mark.cget("text"), "!")
                self.assertFalse(mark.explanation.winfo_ismapped())
                mark.invoke()
                self.pump(0.1)
                self.assertTrue(mark.explanation.winfo_ismapped())
                self.assertGreater(mark.explanation.winfo_rooty(), mark.winfo_rooty(), "it opens underneath")
                mark.invoke()
                self.pump(0.1)
                self.assertFalse(mark.explanation.winfo_ismapped())

    def test_the_explanations_are_short_plain_words_and_nothing_pops_up(self):
        for mark in self.panel.help_marks:
            text = mark.explanation.cget("text")
            self.assertGreater(len(text), 40)
            self.assertLess(len(text), 420, "short enough to read at a glance")
            mark.invoke()
        self.dialogs.show_info.assert_not_called()
        self.dialogs.show_error.assert_not_called()

    def test_the_bookmark_time_explanation_gives_the_2_5_second_example(self):
        self.assertIn("2.5", HELP_LEAD_IN)
        self.assertIn("earlier", HELP_LEAD_IN)


class AfterAnAnalysis(AnalysisReadyCase):
    def test_the_kills_row_shows_the_count_and_review_opens_the_preview(self):
        self.app.show_page("BOOKMARKING")
        self.run_analysis()
        analyse = self.app.analyse_section
        self.assertEqual(analyse.markers_count_label.cget("text"), "2")
        self.assertIn("KILLS FOUND", " ".join(self.texts(analyse.kills_panel)))
        self.assertIn("2 kills", " ".join(self.texts(analyse.progress_panel)))
        buttons = {str(w.cget("text")): w for w in self.widgets(analyse) if isinstance(w, ctk.CTkButton)}
        self.assertEqual(buttons["REVIEW MARKERS"].cget("state"), "normal")
        buttons["REVIEW MARKERS"].invoke()
        self.pump(0.3)
        self.assertTrue(self.app.pages["PREVIEW"].winfo_ismapped())

    def test_the_start_button_is_there_to_go_again_with_other_settings(self):
        self.app.show_page("BOOKMARKING")
        self.run_analysis()
        texts = [str(w.cget("text")) for w in self.widgets(self.app.analyse_section.progress_panel) if isinstance(w, ctk.CTkButton)]
        self.assertIn("BOOKMARK AGAIN", texts)

    def test_the_send_row_is_just_the_button_and_the_note(self):
        self.app.show_page("BOOKMARKING")
        self.run_analysis()
        send = self.app.resolve_section.send_markers_frame
        text = " ".join(self.texts(send))
        self.assertIn("SEND 2 MARKERS TO RESOLVE", text)
        self.assertNotIn("Markers ready", text, "the count is in the kills row")
