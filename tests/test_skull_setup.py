"""SKULL SETUP logic (core/skull_setup.py): adding skull images, learning the skull's real size and the search box
from a screenshot, saving it all permanently -- and a real scan over a clip using nothing but that setup."""

import os
import unittest

import cv2
import numpy as np

import core.calibration_store as cs
import core.skull_setup as setup
from core.session import AppSession
from data.config import AppConfig
from tests import helpers
from video.video_probe import probe_video
from video.video_scanner import scan

SHOT_W, SHOT_H = 960, 540
SKULL_AT = (700, 120)                      # where the skull sits on screen
ON_SCREEN_SIZE = 40                        # ... and how big it is there (pixels)
BOX = (600, 60, 200, 120)                  # a box drawn around it


def screenshot(with_skull=True, seed=3):
    shot = helpers.noise_background((SHOT_H, SHOT_W, 3), seed)
    if with_skull:
        helpers.draw_skull(shot, *SKULL_AT, ON_SCREEN_SIZE, helpers.GOLD_BGR, background=(5, 5, 5))
    return shot


class SetupCase(unittest.TestCase):
    def setUp(self):
        self.root = helpers.isolate_app_state(self)
        self.session = AppSession()
        self.files = os.path.join(self.root, "uploads")
        os.makedirs(self.files)

    def image_file(self, name, colour, size=60, canvas=100):
        path = os.path.join(self.files, name)
        cv2.imwrite(path, helpers.make_reference_image(colour, size=size, canvas=canvas))
        return path

    def ring_file(self, name="Ring.png"):
        """A skull variant that looks nothing like the drawn skull (a plain ring), 300 px across."""
        path = os.path.join(self.files, name)
        image = np.zeros((300, 300, 3), np.uint8)
        cv2.circle(image, (150, 150), 120, (255, 255, 255), 24)
        cv2.imwrite(path, image)
        return path

    def zoomed_gold(self):
        return self.image_file("Gold zoomed.png", helpers.GOLD_BGR, size=240, canvas=400)

    def manifest(self):
        return cs._read_manifest()


class AddingSkullImages(SetupCase):
    def test_images_are_copied_into_the_library_and_used_at_once(self):
        result = setup.add_skull_images(self.session, [self.image_file("Gold.png", helpers.GOLD_BGR), self.image_file("White.png", helpers.WHITE_BGR)])
        self.assertEqual(result.added, ["Gold", "White"])
        self.assertEqual(cs.list_reference_images(), ["Gold.png", "White.png"])
        self.assertEqual([r.label for r in self.session.reference_images], ["Gold", "White"])
        self.assertTrue(self.session.reference_images[0].profile.signature.chromatic, "colour is kept")

    def test_a_file_that_is_not_a_picture_is_reported_and_nothing_is_added_for_it(self):
        junk = os.path.join(self.files, "notes.png")
        helpers.write_text(junk, "this is not an image")
        result = setup.add_skull_images(self.session, [junk, self.image_file("Gold.png", helpers.GOLD_BGR)])
        self.assertEqual(result.unreadable, ["notes.png"])
        self.assertEqual(result.added, ["Gold"])
        self.assertEqual(cs.list_reference_images(), ["Gold.png"])

    def test_the_same_file_name_twice_keeps_both_pictures(self):
        first = self.image_file("Skull.png", helpers.GOLD_BGR)
        os.makedirs(os.path.join(self.files, "other"))
        second = os.path.join(self.files, "other", "Skull.png")
        cv2.imwrite(second, helpers.make_reference_image(helpers.WHITE_BGR))
        result = setup.add_skull_images(self.session, [first, second])
        self.assertEqual(result.added, ["Skull", "Skull (2)"])
        self.assertEqual(len(self.session.reference_images), 2)

    def test_it_is_remembered_for_the_next_launch(self):
        setup.add_skull_images(self.session, [self.image_file("Gold.png", helpers.GOLD_BGR)])
        fresh = AppSession()
        self.assertTrue(cs.load_into(fresh))
        self.assertEqual([r.label for r in fresh.reference_images], ["Gold"])

    def test_adding_images_never_saves_a_bookmark_adjustment_still_being_tried_out(self):
        self.session.bookmark_adjustment_seconds = 1.5
        cs.save_region(self.session)                                   # the user saved 1.5 on the CALIBRATION page
        self.session.bookmark_adjustment_seconds = 9.0                 # ... and is now trying 9 without saving
        setup.add_skull_images(self.session, [self.image_file("Gold.png", helpers.GOLD_BGR)])
        self.assertEqual(self.manifest()["bookmark_adjustment_seconds"], 1.5)

    def test_removing_an_image_takes_it_out_of_the_library_the_session_and_the_manifest(self):
        setup.add_skull_images(self.session, [self.image_file("Gold.png", helpers.GOLD_BGR), self.image_file("White.png", helpers.WHITE_BGR)])
        setup.remove_skull_image(self.session, "Gold.png")
        self.assertEqual(cs.list_reference_images(), ["White.png"])
        self.assertEqual([r.label for r in self.session.reference_images], ["White"])
        self.assertEqual(list(self.manifest()["reference_scales"]), ["White"])


class PicturesAddedElsewhere(SetupCase):
    def test_pictures_in_the_library_but_not_in_use_are_put_to_use(self):
        cs.add_reference_image(self.image_file("Gold.png", helpers.GOLD_BGR))        # e.g. from the CALIBRATION page
        self.assertEqual(self.session.reference_images, [])
        self.assertEqual(setup.adopt_library_images(self.session), ["Gold"])
        self.assertEqual([r.label for r in self.session.reference_images], ["Gold"])
        self.assertEqual(list(self.manifest()["reference_scales"]), ["Gold"])
        self.assertEqual(setup.adopt_library_images(self.session), [], "nothing left to adopt the second time")

    def test_they_are_fitted_to_the_skull_size_already_learned(self):
        setup.add_skull_images(self.session, [self.image_file("Gold.png", helpers.GOLD_BGR)])
        learned = setup.learn_from_screenshot(self.session, screenshot(), BOX)
        cs.add_reference_image(self.image_file("White big.png", helpers.WHITE_BGR, size=240, canvas=400))
        setup.adopt_library_images(self.session)
        white = next(r for r in self.session.reference_images if r.label == "White big")
        self.assertAlmostEqual(white.image.shape[1] * white.scale, learned.onscreen_width, delta=1.0)

    def test_a_pictures_already_in_use_keeps_the_size_it_was_learned_at(self):
        setup.add_skull_images(self.session, [self.zoomed_gold()])
        setup.learn_from_screenshot(self.session, screenshot(), BOX)
        before = self.session.reference_images[0].scale
        setup.adopt_library_images(self.session)
        self.assertEqual(self.session.reference_images[0].scale, before)


class LearningFromAScreenshot(SetupCase):
    def test_the_box_becomes_the_search_area_and_is_saved(self):
        setup.add_skull_images(self.session, [self.image_file("Gold.png", helpers.GOLD_BGR)])
        result = setup.learn_from_screenshot(self.session, screenshot(), BOX)
        self.assertEqual(result.region, BOX)
        self.assertEqual(self.session.detection_region, BOX)
        self.assertEqual((self.session.calibration_video_width, self.session.calibration_video_height), (SHOT_W, SHOT_H))
        saved = self.manifest()
        self.assertEqual(saved["detection_region"], list(BOX))
        self.assertEqual((saved["calibration_video_width"], saved["calibration_video_height"]), (SHOT_W, SHOT_H))

    def test_a_zoomed_in_picture_is_fitted_to_the_skulls_real_size_on_screen(self):
        setup.add_skull_images(self.session, [self.zoomed_gold()])
        result = setup.learn_from_screenshot(self.session, screenshot(), BOX)
        self.assertTrue(result.found, result)
        self.assertGreaterEqual(result.best_confidence, 0.55)
        reference = self.session.reference_images[0]
        self.assertLess(reference.scale, 0.3, "a zoomed picture is shrunk a long way")
        self.assertAlmostEqual(reference.image.shape[1] * reference.scale, ON_SCREEN_SIZE, delta=ON_SCREEN_SIZE * 0.3)
        self.assertEqual(result.oversized, [])
        self.assertEqual(result.matched, ["Gold zoomed"])
        self.assertEqual(self.manifest()["reference_scales"]["Gold zoomed"], reference.scale)

    def test_a_variant_that_is_not_in_the_screenshot_is_sized_from_the_one_that_is(self):
        setup.add_skull_images(self.session, [self.image_file("Gold.png", helpers.GOLD_BGR), self.ring_file("Ring.png")])
        result = setup.learn_from_screenshot(self.session, screenshot(), BOX)
        self.assertTrue(result.found)
        self.assertEqual((result.matched, result.derived), (["Gold"], ["Ring"]))
        ring = next(r for r in self.session.reference_images if r.label == "Ring")
        self.assertAlmostEqual(ring.image.shape[1] * ring.scale, result.onscreen_width, delta=1.0)

    def test_an_image_added_after_the_screenshot_is_sized_the_same_way(self):
        setup.add_skull_images(self.session, [self.image_file("Gold.png", helpers.GOLD_BGR)])
        learned = setup.learn_from_screenshot(self.session, screenshot(), BOX)
        added = setup.add_skull_images(self.session, [self.image_file("White big.png", helpers.WHITE_BGR, size=240, canvas=400)])
        self.assertEqual(added.sized_from, "Gold")
        white = next(r for r in self.session.reference_images if r.label == "White big")
        self.assertAlmostEqual(white.image.shape[1] * white.scale, learned.onscreen_width, delta=1.0)
        self.assertIn("White big", self.manifest()["reference_scales"])

    def test_no_skull_inside_the_box_still_sets_the_box_but_changes_no_sizes(self):
        setup.add_skull_images(self.session, [self.zoomed_gold()])
        result = setup.learn_from_screenshot(self.session, screenshot(with_skull=False), BOX)
        self.assertFalse(result.found)
        self.assertEqual(self.session.detection_region, BOX)
        self.assertEqual(self.session.reference_images[0].scale, 1.0)
        self.assertEqual(result.oversized, ["Gold zoomed"], "still the full zoomed size, far too big for the box: said plainly")

    def test_a_box_with_no_skull_images_yet_is_just_saved(self):
        result = setup.learn_from_screenshot(self.session, screenshot(), BOX)
        self.assertFalse(result.found)
        self.assertEqual(self.session.detection_region, BOX)
        self.assertEqual(self.manifest()["detection_region"], list(BOX))

    def test_a_tiny_box_is_refused_and_nothing_changes(self):
        with self.assertRaises(setup.SkullSetupError):
            setup.learn_from_screenshot(self.session, screenshot(), (100, 100, 5, 5))
        self.assertIsNone(self.session.detection_region)

    def test_a_box_dragged_past_the_edge_is_trimmed_to_the_picture(self):
        result = setup.learn_from_screenshot(self.session, screenshot(), (-50, 400, 300, 400))
        self.assertEqual(result.region, (0, 400, 250, 140))
        self.assertEqual(setup.clamp_box((900, 500, 500, 500), SHOT_W, SHOT_H), (900, 500, 60, 40))

    def test_going_again_with_a_different_box_replaces_the_old_one(self):
        setup.add_skull_images(self.session, [self.zoomed_gold()])
        setup.learn_from_screenshot(self.session, screenshot(), BOX)
        wider = (560, 40, 300, 200)
        setup.learn_from_screenshot(self.session, screenshot(), wider)
        self.assertEqual(self.session.detection_region, wider)
        self.assertEqual(self.manifest()["detection_region"], list(wider))


class TheHeaderStatus(SetupCase):
    def test_what_is_still_missing_is_named(self):
        self.assertEqual(setup.describe_state(self.session), ("needs setting up", False))
        setup.learn_from_screenshot(self.session, screenshot(), BOX)
        self.assertEqual(setup.describe_state(self.session), ("search box set · needs skull images", False))
        setup.add_skull_images(self.session, [self.image_file("Gold.png", helpers.GOLD_BGR)])
        self.assertEqual(setup.describe_state(self.session), ("1 skull image · search box set", True))
        setup.remove_skull_image(self.session, "Gold.png")
        self.assertEqual(setup.describe_state(self.session)[1], False)


class EndToEnd(SetupCase):
    def test_a_scan_over_a_clip_finds_the_skull_using_only_this_setup(self):
        """A zoomed-in picture + a screenshot + a box: nothing else is calibrated, and the real scan finds the skull."""
        frames = []
        for i in range(90):
            frame = helpers.noise_background((SHOT_H, SHOT_W, 3), i)
            if 25 <= i < 65:
                helpers.draw_skull(frame, *SKULL_AT, ON_SCREEN_SIZE, helpers.GOLD_BGR, background=(5, 5, 5))
            frames.append(frame)
        clip = helpers.write_clip(os.path.join(self.files, "clip.avi"), frames, fps=30.0)

        setup.add_skull_images(self.session, [self.zoomed_gold()])
        result = setup.learn_from_screenshot(self.session, frames[40], BOX)
        self.assertTrue(result.found)

        metadata = probe_video(clip)
        region, _mismatch = self.session.scaled_detection_region(metadata.width, metadata.height)
        events = scan(clip, metadata, region, self.session.scaled_reference_templates(),
                      AppConfig(confidence_threshold=0.75, frame_sampling=2, enable_neighbor_validation=True),
                      colour_reference=self.session.colour_reference_set(metadata.height))
        self.assertEqual(len(events), 1, [(e.timestamp_seconds, e.symbols) for e in events])
        self.assertAlmostEqual(events[0].frame_number, 25, delta=4)
        self.assertEqual(events[0].symbols, ["Gold zoomed"])


if __name__ == "__main__":
    unittest.main()
