"""The SKULL SETUP drop-down on BOOKMARKING: add skull images, upload a screenshot, drag the search box -- all with
messages inside the panel (no pop-ups), nothing changing mid-analysis, and the page reacting to what changes."""

import os
import types
from unittest import mock

import customtkinter as ctk
import cv2

import core.calibration_store as cs
import core.skull_setup as skull_setup
from tests import helpers
from tests.ui_base import UiTestCase
from ui import skull_setup_panel
from ui.main_window import COLORS
from ui.skull_setup_panel import AREA_TAB, IMAGES_TAB, VIDEOS_TAB, SkullSetupPanel

SHOT_W, SHOT_H = 1280, 720


class SetupPanelCase(UiTestCase):
    def setUp(self):
        super().setUp()
        self.app.show_page("BOOKMARKING")
        self.pump(0.3)
        self.panel = self.app.skull_setup
        self.files = os.path.join(self.state_dir, "uploads")
        os.makedirs(self.files)

    def make_image(self, name, colour=helpers.GOLD_BGR, size=240, canvas=400):
        path = os.path.join(self.files, name)
        cv2.imwrite(path, helpers.make_reference_image(colour, size=size, canvas=canvas))
        return path

    def make_screenshot(self, with_skull=True, name="screenshot.png"):
        shot = helpers.noise_background((SHOT_H, SHOT_W, 3), 5)
        if with_skull:
            helpers.draw_skull(shot, 1000, 200, 44, helpers.GOLD_BGR, background=(5, 5, 5))
        path = os.path.join(self.files, name)
        cv2.imwrite(path, shot)
        return path

    def add_images(self, *paths):
        with mock.patch.object(skull_setup_panel.filedialog, "askopenfilenames", return_value=tuple(paths)):
            self.panel._on_add_images()
        self.pump(0.2)

    def upload_screenshot(self, path):
        with mock.patch.object(skull_setup_panel.filedialog, "askopenfilename", return_value=path):
            self.panel._on_upload_screenshot()
        self.pump(0.2)

    def drag_box(self, x, y, w, h):
        fit = self.panel._fit
        start, end = (round(x * fit), round(y * fit)), (round((x + w) * fit), round((y + h) * fit))
        self.panel._on_press(types.SimpleNamespace(x=start[0], y=start[1]))
        self.panel._on_drag(types.SimpleNamespace(x=end[0], y=end[1]))
        self.panel._on_release(types.SimpleNamespace(x=end[0], y=end[1]))
        self.wait_for(lambda: not self.panel._working, 60, "the skull to be measured")
        self.pump(0.2)

    def result_text(self, label):
        return str(label.cget("text"))

    def assert_box(self, actual, expected, tolerance=2):
        """A box dragged on the (zoomed-out) screenshot lands within a couple of real pixels of where it was aimed."""
        self.assertIsNotNone(actual)
        for got, want in zip(actual, expected):
            self.assertAlmostEqual(got, want, delta=tolerance)


class TheDropDown(SetupPanelCase):
    def test_it_sits_above_the_action_rows_and_starts_shut(self):
        page = self.app.pages["BOOKMARKING"]
        self.assertIs(page.skull_setup, self.panel)
        self.assertTrue(self.panel.winfo_ismapped())
        self.assertLess(self.panel.winfo_rooty(), page.analyse_section.winfo_rooty())
        self.assertLess(self.panel.winfo_rooty(), page.resolve_section.winfo_rooty())
        self.assertFalse(self.panel.section.expanded)
        self.assertEqual(self.panel.section.status_label.cget("text"), "needs setting up")
        self.assertEqual(self.panel.tabs.get(), IMAGES_TAB)
        self.assertEqual(set(self.panel.tabs._buttons_dict), {IMAGES_TAB, AREA_TAB, VIDEOS_TAB})

    def test_the_second_tab_shows_the_screenshot_step_and_the_first_shows_the_images(self):
        self.panel.expand()
        self.panel._select_tab(AREA_TAB)
        self.pump(0.1)
        self.assertTrue(self.panel.area_tab.winfo_ismapped())
        self.assertFalse(self.panel.images_tab.winfo_ismapped())
        self.panel._select_tab(IMAGES_TAB)
        self.pump(0.1)
        self.assertTrue(self.panel.images_tab.winfo_ismapped())
        self.assertFalse(self.panel.area_tab.winfo_ismapped())

    def test_a_setup_that_is_complete_stays_shut(self):
        self.app.session.reference_images = []
        skull_setup.add_skull_images(self.app.session, [self.make_image("Gold.png")])
        skull_setup.learn_from_screenshot(self.app.session, cv2.imread(self.make_screenshot()), (900, 100, 220, 200))
        ready = SkullSetupPanel(self.root, self.app, COLORS)
        self.addCleanup(ready.destroy)
        self.assertFalse(ready.section.expanded)
        self.assertEqual(ready.section.status_label.cget("text"), "✓ 1 skull image · search box set")

    def test_the_header_can_be_clicked_open_and_shut(self):
        self.panel.section._on_click()
        self.assertTrue(self.panel.section.expanded)
        self.panel.section._on_click()
        self.assertFalse(self.panel.section.expanded)

    def test_expand_opens_it_on_the_requested_step(self):
        self.panel.section.set_expanded(False)
        self.panel.expand(AREA_TAB)
        self.assertTrue(self.panel.section.expanded)
        self.assertEqual(self.panel.tabs.get(), AREA_TAB)


class StepThreeSkullVideos(SetupPanelCase):
    def add_videos(self, *paths):
        with mock.patch.object(skull_setup_panel.filedialog, "askopenfilenames", return_value=tuple(paths)):
            self.panel._on_add_videos()
        self.wait_for(lambda: not self.panel._watching, 60, "the videos to be watched")
        self.pump(0.2)

    def clip(self, name="kill.avi"):
        frames = []
        for i in range(90):
            frame = helpers.noise_background((SHOT_H, SHOT_W, 3), i)
            if 15 <= i < 75:
                helpers.draw_skull(frame, 1000, 200, 44, helpers.GOLD_BGR, background=(5, 5, 5))
            frames.append(frame)
        return helpers.write_clip(os.path.join(self.files, name), frames, fps=30.0)

    def set_up_steps_one_and_two(self):
        self.add_images(self.make_image("Gold.png"))
        self.upload_screenshot(self.make_screenshot())
        self.drag_box(900, 100, 220, 200)

    def test_without_the_first_two_steps_it_says_what_to_do(self):
        with mock.patch.object(skull_setup_panel.filedialog, "askopenfilenames") as ask:
            self.panel._on_add_videos()
        ask.assert_not_called()
        self.assertIn("steps 1 and 2", self.result_text(self.panel.videos_result))

    def test_a_video_is_timed_listed_and_shown_in_the_header_and_can_be_removed(self):
        self.set_up_steps_one_and_two()
        self.add_videos(self.clip())
        texts = self.texts(self.panel.video_list)
        self.assertIn("✓ kill.avi", texts)
        self.assertTrue(any("on screen for 2.0 s" in t for t in texts), texts)
        self.assertIn("Learned from 1 video", self.result_text(self.panel.videos_result))
        self.assertIn("skull stays 2.0 s", self.panel.section.status_label.cget("text"))
        self.panel._on_remove_video("kill.avi")
        self.pump(0.2)
        self.assertIn("No skull videos yet.", self.texts(self.panel.video_list))
        self.assertNotIn("skull stays", self.panel.section.status_label.cget("text"))


class StepOneSkullImages(SetupPanelCase):
    def test_adding_pictures_lists_them_with_their_colour_and_updates_the_header(self):
        self.add_images(self.make_image("Gold zoomed.png"), self.make_image("White.png", helpers.WHITE_BGR))
        texts = self.texts(self.panel.image_list)
        self.assertIn("✓ Gold zoomed.png", texts)
        self.assertIn("✓ White.png", texts)
        self.assertTrue(any("Gold" in t and "colour information" in t for t in texts))
        self.assertIn("Added 2 skull images", self.result_text(self.panel.images_result))
        self.assertEqual(self.panel.section.status_label.cget("text"), "2 skull images · needs a search box")
        self.assertEqual([r.label for r in self.app.session.reference_images], ["Gold zoomed", "White"])
        self.assertEqual(cs.list_reference_images(), ["Gold zoomed.png", "White.png"])
        self.dialogs.show_error.assert_not_called()

    def test_a_file_that_is_not_a_picture_is_named_in_the_panel_and_nothing_pops_up(self):
        junk = os.path.join(self.files, "notes.png")
        helpers.write_text(junk, "not an image")
        self.add_images(junk)
        self.assertIn("notes.png", self.result_text(self.panel.images_result))
        self.assertEqual(cs.list_reference_images(), [])
        self.dialogs.show_error.assert_not_called()

    def test_cancelling_the_file_picker_changes_nothing(self):
        self.add_images()
        self.assertEqual(cs.list_reference_images(), [])
        self.assertEqual(self.result_text(self.panel.images_result), "")

    def test_remove_takes_a_picture_out_everywhere(self):
        self.add_images(self.make_image("Gold.png"), self.make_image("White.png", helpers.WHITE_BGR))
        remove = [w for w in self.widgets(self.panel.image_list) if isinstance(w, ctk.CTkButton) and w.cget("text") == "REMOVE"]
        self.assertEqual(len(remove), 2)
        remove[0].invoke()
        self.pump(0.2)
        self.assertEqual(cs.list_reference_images(), ["White.png"])
        self.assertEqual([r.label for r in self.app.session.reference_images], ["White"])
        self.assertNotIn("✓ Gold.png", self.texts(self.panel.image_list))

    def test_the_analyse_area_hears_about_every_change(self):
        with mock.patch.object(self.app.pages["BOOKMARKING"].analyse_section, "refresh") as refreshed:
            self.add_images(self.make_image("Gold.png"))
        refreshed.assert_called()

    def test_pictures_added_on_the_calibration_page_are_put_to_use_when_bookmarking_is_shown(self):
        cs.add_reference_image(self.make_image("Gold.png"))          # library only: the session has not been told
        self.assertEqual(self.app.session.reference_images, [])
        self.app.show_page("BOOKMARKING")
        self.pump(0.2)
        self.assertEqual([r.label for r in self.app.session.reference_images], ["Gold"])
        self.assertIn("✓ Gold.png", self.texts(self.panel.image_list))
        self.assertEqual(self.panel.section.status_label.cget("text"), "1 skull image · needs a search box")

    def test_nothing_is_adopted_while_bookmarking_is_running(self):
        cs.add_reference_image(self.make_image("Gold.png"))
        self.app.analysis_running = True
        self.addCleanup(setattr, self.app, "analysis_running", False)
        self.panel.refresh()
        self.assertEqual(self.app.session.reference_images, [])

    def test_changes_made_on_the_calibration_page_show_up_when_bookmarking_is_shown_again(self):
        self.app.show_page("CALIBRATION")
        skull_setup.add_skull_images(self.app.session, [self.make_image("Gold.png")])
        self.app.show_page("BOOKMARKING")
        self.pump(0.2)
        self.assertIn("✓ Gold.png", self.texts(self.panel.image_list))
        self.assertEqual(self.panel.section.status_label.cget("text"), "1 skull image · needs a search box")


class StepTwoScreenshotAndBox(SetupPanelCase):
    def test_a_box_dragged_on_the_screenshot_becomes_the_search_area_and_sizes_the_skull_images(self):
        self.add_images(self.make_image("Gold zoomed.png"))
        self.panel._select_tab(AREA_TAB)
        self.upload_screenshot(self.make_screenshot())
        self.assertIn("Drag a box", self.result_text(self.panel.area_result))
        self.drag_box(900, 100, 220, 200)
        region = self.app.session.detection_region
        self.assert_box(region, (900, 100, 220, 200))
        self.assertEqual((self.app.session.calibration_video_width, self.app.session.calibration_video_height), (SHOT_W, SHOT_H))
        self.assertIn("A skull was found inside it", self.result_text(self.panel.area_result))
        reference = self.app.session.reference_images[0]
        self.assertLess(reference.scale, 0.3)
        self.assertEqual(cs._read_manifest()["detection_region"], list(region))
        self.assertIn(f"Saved search box: {region[2]} x {region[3]} px at ({region[0]}, {region[1]})", self.result_text(self.panel.saved_note))
        self.assertEqual(self.panel.section.status_label.cget("text"), "✓ 1 skull image · search box set")
        self.dialogs.show_error.assert_not_called()

    def test_the_box_is_drawn_on_the_screenshot(self):
        self.panel._select_tab(AREA_TAB)
        self.upload_screenshot(self.make_screenshot())
        self.drag_box(900, 100, 220, 200)
        kinds = [self.panel.canvas.type(item) for item in self.panel.canvas.find_all()]
        self.assertIn("image", kinds)
        self.assertIn("rectangle", kinds)

    def test_no_skull_inside_the_box_is_said_plainly_and_the_box_is_still_saved(self):
        self.add_images(self.make_image("Gold zoomed.png"))
        self.panel._select_tab(AREA_TAB)
        self.upload_screenshot(self.make_screenshot(with_skull=False))
        self.drag_box(900, 100, 220, 200)
        text = self.result_text(self.panel.area_result)
        self.assertIn("no skull image was recognised", text)
        self.assert_box(self.app.session.detection_region, (900, 100, 220, 200))

    def test_a_box_before_any_skull_images_is_saved_with_a_pointer_to_step_one(self):
        self.panel._select_tab(AREA_TAB)
        self.upload_screenshot(self.make_screenshot())
        self.drag_box(900, 100, 220, 200)
        self.assertIn("Add skull images in step 1", self.result_text(self.panel.area_result))
        self.assertEqual(self.panel.section.status_label.cget("text"), "search box set · needs skull images")

    def test_a_tiny_drag_is_refused(self):
        self.panel._select_tab(AREA_TAB)
        self.upload_screenshot(self.make_screenshot())
        self.panel._on_press(types.SimpleNamespace(x=100, y=100))
        self.panel._on_release(types.SimpleNamespace(x=102, y=103))
        self.assertIn("too small", self.result_text(self.panel.area_result))
        self.assertIsNone(self.app.session.detection_region)

    def test_a_drag_with_no_screenshot_does_nothing(self):
        self.panel._on_press(types.SimpleNamespace(x=10, y=10))
        self.panel._on_release(types.SimpleNamespace(x=200, y=200))
        self.assertIsNone(self.app.session.detection_region)

    def test_a_file_that_is_not_a_picture_cannot_be_a_screenshot(self):
        junk = os.path.join(self.files, "shot.png")
        helpers.write_text(junk, "nope")
        self.upload_screenshot(junk)
        self.assertIn("could not be read", self.result_text(self.panel.area_result))
        self.assertIsNone(self.panel._shot)

    def test_a_screenshot_whose_size_differs_from_the_video_is_flagged(self):
        self.app.session.is_loaded, self.app.session.width, self.app.session.height = True, 2560, 1440
        self.upload_screenshot(self.make_screenshot())
        self.assertIn(f"{SHOT_W} x {SHOT_H} but your video is 2560 x 1440", self.result_text(self.panel.area_result))

    def test_the_saved_box_is_shown_again_on_a_screenshot_of_the_same_size(self):
        skull_setup.learn_from_screenshot(self.app.session, cv2.imread(self.make_screenshot()), (900, 100, 220, 200))
        self.upload_screenshot(self.make_screenshot(name="again.png"))
        self.assertEqual(self.panel._box, (900, 100, 220, 200))

    def test_adding_a_picture_after_the_box_fits_it_to_the_skull_at_once(self):
        self.add_images(self.make_image("Gold zoomed.png"))
        self.panel._select_tab(AREA_TAB)
        self.upload_screenshot(self.make_screenshot())
        self.drag_box(900, 100, 220, 200)
        self.add_images(self.make_image("White zoomed.png", helpers.WHITE_BGR))
        white = next(r for r in self.app.session.reference_images if r.label == "White zoomed")
        self.assertLess(white.scale, 0.3, "sized like the gold one, not left at its zoomed-in size")
        self.assertIn("Sized to match", self.result_text(self.panel.images_result))

    def test_an_answer_for_a_screenshot_that_has_since_been_replaced_is_thrown_away(self):
        self.add_images(self.make_image("Gold zoomed.png"))
        self.panel._select_tab(AREA_TAB)
        self.upload_screenshot(self.make_screenshot())
        plan = skull_setup.plan_from_screenshot(self.app.session, self.panel._shot, (900, 100, 220, 200))
        self.panel._generation += 1                              # a newer screenshot / box has been chosen meanwhile
        stale = self.panel._generation - 1
        self.panel._working = True
        self.panel._learning_done(stale, (plan, None))
        self.assertFalse(self.panel._working)
        self.assertIsNone(self.app.session.detection_region)


class NothingChangesMidAnalysis(SetupPanelCase):
    def test_adding_removing_and_boxing_are_refused_while_bookmarking_runs(self):
        self.add_images(self.make_image("Gold.png"))
        self.panel._select_tab(AREA_TAB)
        self.upload_screenshot(self.make_screenshot())
        self.app.analysis_running = True
        self.addCleanup(setattr, self.app, "analysis_running", False)
        self.add_images(self.make_image("White.png", helpers.WHITE_BGR))
        self.assertEqual(cs.list_reference_images(), ["Gold.png"])
        self.assertIn("Wait for bookmarking to finish", self.result_text(self.panel.images_result))
        self.panel._on_remove_image("Gold.png")
        self.assertEqual(cs.list_reference_images(), ["Gold.png"])
        self.panel._on_press(types.SimpleNamespace(x=100, y=100))
        self.panel._on_release(types.SimpleNamespace(x=300, y=250))
        self.assertIsNone(self.app.session.detection_region)
        self.assertIn("Wait for bookmarking to finish", self.result_text(self.panel.area_result))


class WhenBookmarkingCannotStart(SetupPanelCase):
    def test_the_message_offers_skull_setup_first_and_calibration_second(self):
        clip = helpers.write_clip(os.path.join(self.files, "tiny.avi"), [helpers.noise_background((120, 160, 3), i) for i in range(8)])
        self.app.session.load_video(clip)
        self.app.session.reference_images = []
        self.app.session.detection_region = None
        analyse = self.app.analyse_section
        analyse.refresh()
        self.pump(0.2)
        buttons = {w.cget("text"): w for w in self.widgets(analyse) if isinstance(w, ctk.CTkButton)}
        self.assertIn("OPEN SKULL SETUP", buttons)
        self.assertIn("OPEN CALIBRATION", buttons)
        self.panel.section.set_expanded(False)
        buttons["OPEN SKULL SETUP"].invoke()
        self.assertTrue(self.panel.section.expanded)
        self.assertEqual(self.panel.tabs.get(), IMAGES_TAB)
        buttons["OPEN CALIBRATION"].invoke()
        self.pump(0.3)
        self.assertTrue(self.app.pages["CALIBRATION"].winfo_ismapped())

    def test_opening_skull_setup_from_the_message_goes_to_the_step_that_is_missing(self):
        self.panel.section.set_expanded(False)
        skull_setup.add_skull_images(self.app.session, [self.make_image("Gold.png")])
        self.app.analyse_section._on_open_skull_setup()
        self.assertTrue(self.panel.section.expanded)
        self.assertEqual(self.panel.tabs.get(), AREA_TAB, "images are in, so the box is what is missing")
        self.panel.section.set_expanded(False)
        self.app.session.reference_images = []
        self.app.analyse_section._on_open_skull_setup()
        self.assertEqual(self.panel.tabs.get(), IMAGES_TAB)

    def test_the_too_big_message_points_at_skull_setup(self):
        clip = helpers.write_clip(os.path.join(self.files, "tiny.avi"), [helpers.noise_background((720, 1280, 3), i) for i in range(8)])
        self.app.session.load_video(clip)
        skull_setup.add_skull_images(self.app.session, [self.make_image("Gold zoomed.png")])      # still its zoomed-in size
        self.app.session.set_detection_region((0, 0, 100, 100), 1280, 720)
        readiness = self.app.check_analysis_readiness()
        self.assertEqual(readiness.state, "CALIBRATION_ERROR")
        self.assertIn("SKULL SETUP", readiness.detail)
