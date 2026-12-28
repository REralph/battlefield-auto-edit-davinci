"""SKULL SETUP step 3 (core/skull_videos.py): timing how long the skull stays on screen in uploaded clips, keeping only
the times and a small picture, and the larger area that catches a skull pushed up or sideways."""

import os
import unittest
from unittest import mock

import core.calibration_store as cs
import core.skull_setup as setup
import core.skull_videos as videos
from data.config import AppConfig
from tests import helpers
from tests.test_skull_setup import BOX, ON_SCREEN_SIZE, SHOT_H, SHOT_W, SKULL_AT, SetupCase, screenshot
from video import video_scanner
from video.video_probe import probe_video
from video.video_scanner import scan


class VideoCase(SetupCase):
    def ready_session(self):
        setup.add_skull_images(self.session, [self.zoomed_gold()])
        setup.learn_from_screenshot(self.session, screenshot(), BOX)

    def clip(self, name="kill.avi", visible=range(15, 75), frames=100, fps=30.0):
        pictures = []
        for i in range(frames):
            frame = helpers.noise_background((SHOT_H, SHOT_W, 3), i)
            if i in visible:
                helpers.draw_skull(frame, *SKULL_AT, ON_SCREEN_SIZE, helpers.GOLD_BGR, background=(5, 5, 5))
            pictures.append(frame)
        return helpers.write_clip(os.path.join(self.files, name), pictures, fps=fps)

    def measure(self, path, **kwargs):
        return videos.measure(self.session, path, AppConfig(confidence_threshold=0.75), **kwargs)


class Timing(VideoCase):
    def test_it_times_how_long_the_skull_stays_and_keeps_a_picture(self):
        self.ready_session()
        seen = []
        clip = self.measure(self.clip(), progress=seen.append)
        self.assertEqual(clip.name, "kill.avi")
        self.assertEqual(len(clip.seconds), 1)
        self.assertAlmostEqual(clip.seconds[0], 2.0, delta=0.15)
        self.assertTrue(os.path.isfile(clip.picture_path))
        self.assertTrue(seen)

    def test_stopping_gives_nothing(self):
        self.ready_session()
        self.assertIsNone(self.measure(self.clip(), should_cancel=lambda: True))

    def test_a_clip_with_no_skull_says_so(self):
        self.ready_session()
        with self.assertRaisesRegex(videos.SkullVideoError, "could not find a skull"):
            self.measure(self.clip(visible=range(0)))

    def test_it_needs_the_first_two_steps(self):
        with self.assertRaisesRegex(videos.SkullVideoError, "steps 1 and 2"):
            self.measure(self.clip())

    def test_something_that_is_not_a_video_says_so(self):
        self.ready_session()
        path = os.path.join(self.files, "notes.mp4")
        helpers.write_text(path, "not a video")
        with self.assertRaisesRegex(videos.SkullVideoError, "could not be opened"):
            self.measure(path)


class Keeping(VideoCase):
    def test_the_times_are_saved_and_read_back_and_the_usual_time_is_the_middle_one(self):
        videos.add(videos.SkullClip("a.mp4", [2.0, 2.4]))
        videos.add(videos.SkullClip("b.mp4", [9.0]))
        self.assertEqual([c.name for c in videos.load()], ["a.mp4", "b.mp4"])
        self.assertAlmostEqual(videos.on_screen_seconds(), 2.4)

    def test_the_same_clip_again_replaces_it(self):
        videos.add(videos.SkullClip("a.mp4", [2.0]))
        videos.add(videos.SkullClip("a.mp4", [3.0]))
        self.assertEqual([c.seconds for c in videos.load()], [[3.0]])

    def test_removing_deletes_its_picture(self):
        self.ready_session()
        clip = self.measure(self.clip())
        videos.add(clip)
        videos.remove(clip.name)
        self.assertEqual(videos.load(), [])
        self.assertFalse(os.path.exists(clip.picture_path))
        self.assertIsNone(videos.on_screen_seconds())

    def test_a_damaged_file_is_ignored(self):
        os.makedirs(cs.CALIBRATION_DIR, exist_ok=True)
        for text in ("nonsense", '{"clips": 4}', '{"clips": [3, {"name": 1}, {"name": "x", "seconds": "soon"}]}'):
            helpers.write_text(cs.skull_videos_path(), text)
            self.assertEqual(videos.load(), [], text)

    def test_reset_calibration_forgets_the_clips(self):
        self.ready_session()
        videos.add(self.measure(self.clip()))
        cs.reset()
        self.assertEqual(videos.load(), [])
        self.assertFalse(os.path.exists(cs.skull_pictures_dir()))


class SkullPushedOutOfTheBox(VideoCase):
    """The kill stack jumps up when a score line appears under it, and moves sideways for a second kill."""

    def snug(self):
        return (SKULL_AT[0] - 25, SKULL_AT[1] - 25, 50, 50)

    def test_the_searched_area_reaches_up_and_sideways_and_the_saved_box_stays(self):
        self.ready_session()
        box = (SKULL_AT[0] - 25, 320, 50, 50)          # low enough on screen for the whole reach upwards to fit
        area = self.session.search_area(box, SHOT_W)
        self.assertLessEqual(area[1], box[1] - 3 * ON_SCREEN_SIZE)
        self.assertEqual(area[1] + area[3], box[1] + box[3])          # never further down
        self.assertGreaterEqual(area[2], 5 * ON_SCREEN_SIZE)
        self.assertAlmostEqual(area[0] + area[2] / 2, SKULL_AT[0], delta=2)
        self.assertEqual(self.session.detection_region, BOX)

    def test_near_an_edge_the_area_stays_on_screen(self):
        self.ready_session()
        left = self.session.search_area((0, 10, 50, 50), SHOT_W)
        right = self.session.search_area((SHOT_W - 50, 10, 50, 50), SHOT_W)
        self.assertEqual((left[0], left[1]), (0, 0))
        self.assertEqual(right[0] + right[2], SHOT_W)

    def scan_clip(self, path, box, **kwargs):
        metadata = probe_video(path)
        area = self.session.search_area(box, metadata.width)
        return scan(path, metadata, area, self.session.scaled_reference_templates(),
                    AppConfig(confidence_threshold=0.75, frame_sampling=2), trusted_region=box, **kwargs)

    def pushed_up_clip(self, visible=range(15, 75)):
        """The skull is drawn well above the box, where a score line would push it."""
        pictures = []
        for i in range(100):
            frame = helpers.noise_background((SHOT_H, SHOT_W, 3), i)
            if i in visible:
                helpers.draw_skull(frame, SKULL_AT[0], SKULL_AT[1] - 75, ON_SCREEN_SIZE, helpers.GOLD_BGR, background=(5, 5, 5))
            pictures.append(frame)
        return helpers.write_clip(os.path.join(self.files, "pushed.avi"), pictures, fps=30.0)

    def test_a_skull_pushed_above_the_box_is_found(self):
        self.ready_session()
        path = self.pushed_up_clip()
        metadata = probe_video(path)
        only_box = scan(path, metadata, self.snug(), self.session.scaled_reference_templates(),
                        AppConfig(confidence_threshold=0.75, frame_sampling=2))
        self.assertEqual(only_box, [])
        events = self.scan_clip(path, self.snug())
        self.assertEqual(len(events), 1)
        self.assertLess(events[0].skulls[0].bbox[1], self.snug()[1])

    def test_outside_the_box_a_find_has_to_be_surer(self):
        self.ready_session()
        path = self.pushed_up_clip()
        with mock.patch.object(video_scanner, "OUTSIDE_BOX_CONFIDENCE", 1.01):
            self.assertEqual(self.scan_clip(path, self.snug()), [])

    def test_a_weak_flash_is_not_a_kill_but_a_sure_short_one_is(self):
        self.ready_session()
        short = self.pushed_up_clip(visible=range(20, 24))
        self.assertEqual(len(self.scan_clip(short, self.snug())), 1)                  # sure: kept
        with mock.patch.object(video_scanner, "BLIP_CONFIDENCE", 1.01):
            self.assertEqual(self.scan_clip(short, self.snug()), [])                  # weak (as if): dropped
            self.assertEqual(len(self.scan_clip(self.pushed_up_clip(), self.snug())), 1)     # long enough: kept

    def test_the_usual_time_sets_what_counts_as_a_flash(self):
        self.ready_session()
        path = self.pushed_up_clip(visible=range(20, 32))                             # 0.4 s
        with mock.patch.object(video_scanner, "BLIP_CONFIDENCE", 1.01):
            self.assertEqual(len(self.scan_clip(path, self.snug())), 1)
            self.assertEqual(self.scan_clip(path, self.snug(), usual_seconds=2.4), [])


class TheQuickFirstLook(VideoCase):
    """The full search only runs on a frame where one quick look finds something skull-like."""

    def look(self, draw=None):
        self.ready_session()
        frame = helpers.noise_background((SHOT_H, SHOT_W, 3), 7)
        if draw:
            draw(frame)
        detector = mock.Mock()
        detector.find_matches.return_value = ["a match"]
        colours = self.session.colour_reference_set(SHOT_H).matching
        templates = [image for _label, image in self.session.scaled_reference_templates()]
        found = video_scanner._GlanceFirst(detector, templates, colours).find_matches(frame, 0.75)
        return found, detector.find_matches.called

    def test_a_frame_with_nothing_skull_like_is_not_searched_in_full(self):
        self.assertEqual(self.look(), ([], False))

    def test_a_skull_shape_is_searched(self):
        draw = lambda f: helpers.draw_skull(f, *SKULL_AT, ON_SCREEN_SIZE, helpers.GOLD_BGR, background=(5, 5, 5))
        self.assertEqual(self.look(draw), (["a match"], True))

    def test_the_colour_of_a_gold_skull_is_enough_even_when_its_shape_is_not_matched(self):
        def draw(frame):
            frame[100:130, 700:730] = helpers.GOLD_BGR          # a gold patch: no skull shape at all
        with mock.patch.object(video_scanner, "GLANCE_CONFIDENCE", 1.01):
            self.assertEqual(self.look(draw), (["a match"], True))


if __name__ == "__main__":
    unittest.main()
