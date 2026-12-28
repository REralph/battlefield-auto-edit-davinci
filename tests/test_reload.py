"""Spotting reloads from the ammo counter (video/reload_finder.py) and cutting only after them (video/dead_air.py).
The counter is drawn here with the same positions and sizes as the game's HUD on a 16:9 picture."""

import os
import shutil
import tempfile
import unittest
from unittest import mock

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from data.config import AppConfig
from data.detection import Event
from tests import helpers
from video import dead_air, reload_finder
from video.dead_air import Cut, CutSettings, cut_list_rows, plan_cuts
from video.reload_finder import AMMO_AREA, CELL, ReloadTracker, find_reload, read_ammo, read_vehicle_ammo

FPS = 10.0
SIZE = (1280, 720)


def _write(draw, text, height, left=None, right=None, top=0, shade=255):
    size = int(height * 1.4)
    font = ImageFont.truetype(reload_finder.FONT_PATH, size)
    font.set_variation_by_name("SemiLight")
    box = draw.textbbox((0, 0), "0", font=font)
    font = ImageFont.truetype(reload_finder.FONT_PATH, int(round(size * height / (box[3] - box[1]))))
    font.set_variation_by_name("SemiLight")
    x = left if left is not None else right - draw.textlength(text, font=font)
    for index, character in enumerate(text):                   # spaced a little, as the game spaces its digits
        zero = draw.textbbox((0, 0), "0", font=font)
        draw.text((x + 2 * index, top - zero[1]), character, font=font, fill=(shade, shade, shade))
        x += draw.textlength(character, font=font)


def hud_frame(gun, reserve, size=SIZE, background=(40, 30, 30), vehicle=None):
    """A picture with the ammo counter reading `gun` | `reserve` in its corner (None: not shown), or, with
    `vehicle`, the tank's single number further to the right."""
    cell = Image.new("RGB", CELL, background)
    draw = ImageDraw.Draw(cell)
    if gun is not None:
        _write(draw, str(gun), 37, right=70, top=24)
    if reserve is not None:
        _write(draw, str(reserve), 17, left=93, top=34, shade=160)
    if vehicle is not None:
        _write(draw, str(vehicle), 37, right=150, top=24)
    width, height = size
    x0, y0, x1, y1 = AMMO_AREA
    left, top, right, bottom = int(width * x0), int(height * y0), int(width * x1), int(height * y1)
    frame = np.full((height, width, 3), background[::-1], np.uint8)
    corner = cv2.cvtColor(np.array(cell), cv2.COLOR_RGB2BGR)
    frame[top:bottom, left:right] = cv2.resize(corner, (right - left, bottom - top), interpolation=cv2.INTER_AREA)
    return frame


def write_hud_clip(path, seconds, numbers_at):
    """A clip whose counter reads numbers_at(second) = (gun, reserve)."""
    writer = cv2.VideoWriter(path, cv2.VideoWriter_fourcc(*"MJPG"), FPS, SIZE)
    cache = {}
    for index in range(int(seconds * FPS)):
        numbers = numbers_at(index / FPS)
        if numbers not in cache:
            cache[numbers] = hud_frame(*numbers)
        writer.write(cache[numbers])
    writer.release()


def kill(number, start, end):
    return Event(event_number=number, timestamp_seconds=start, frame_number=int(start * FPS), timecode="", event_end_seconds=end)


@unittest.skipUnless(reload_finder.can_read(), "needs the Bahnschrift font that comes with Windows")
class ReadingTheCounter(unittest.TestCase):
    def test_both_numbers_are_read(self):
        for numbers in ((31, 104), (0, 3), (1, 2), (28, 155), (9, 67), (13, 155), (45, 90), (6, 38)):
            self.assertEqual(read_ammo(hud_frame(*numbers)), numbers)

    def test_it_reads_a_larger_picture_too(self):
        self.assertEqual(read_ammo(hud_frame(31, 137, size=(2560, 1440))), (31, 137))

    def test_without_a_reserve_figure_only_the_gun_is_known(self):
        self.assertEqual(read_ammo(hud_frame(27, None)), (27, None))

    def test_the_tank_counter_is_read_where_the_infantry_one_is_not(self):
        for number in (8, 31, 32, 433):
            self.assertEqual(read_vehicle_ammo(hud_frame(None, None, vehicle=number)), number)
        for numbers in ((31, 104), (28, None), (1, 2)):
            self.assertIsNone(read_vehicle_ammo(hud_frame(*numbers)), "the infantry counter is not a tank's")
        self.assertIsNone(read_vehicle_ammo(hud_frame(None, None)))
        self.assertIsNone(read_vehicle_ammo(hud_frame(None, 104)), "the small reserve figure is not a tank's number")

    def test_a_picture_with_no_counter_reads_as_nothing(self):
        self.assertIsNone(read_ammo(hud_frame(None, None)))
        noise = np.random.default_rng(1).integers(0, 255, (720, 1280, 3), np.uint8)
        self.assertIsNone(read_ammo(noise))
        self.assertIsNone(read_ammo(np.zeros((40, 40, 3), np.uint8)))

    def test_without_the_font_nothing_is_read_and_nothing_fails(self):
        with mock.patch.object(reload_finder, "_templates", lambda: ()):
            self.assertIsNone(read_ammo(hud_frame(31, 104)))
            self.assertIsNone(find_reload(None, 60.0, 0, 100))


class FollowingTheNumbers(unittest.TestCase):
    @staticmethod
    def follow(*stretches):
        """Feeds (reading, how many samples) stretches, one frame per sample; the frames reloads were reported at."""
        tracker, frame, found = ReloadTracker(), 0, []
        for reading, count in stretches:
            for _ in range(count):
                done = tracker.feed(frame, reading)
                if done is not None:
                    found.append(done)
                frame += 1
        return found

    def test_rounds_moving_from_the_reserve_into_the_gun_is_a_reload(self):
        self.assertEqual(self.follow(((13, 155), 4), ((31, 137), 4)), [4])

    def test_a_launcher_loading_its_one_rocket_counts(self):
        self.assertEqual(self.follow(((0, 3), 3), ((1, 2), 3)), [3])

    def test_switching_weapons_is_not_a_reload(self):
        self.assertEqual(self.follow(((31, 104), 4), ((1, 2), 4), ((31, 104), 4)), [])
        self.assertEqual(self.follow(((12, 155), 4), ((18, 90), 4)), [], "the sums do not match")

    def test_picking_up_ammo_is_not_a_reload(self):
        self.assertEqual(self.follow(((31, 91), 4), ((31, 115), 4)), [])

    def test_shots_flying_by_and_a_hidden_reserve_while_firing_do_not_lose_the_reload(self):
        found = self.follow(((31, 104), 3), ((27, None), 1), ((23, None), 1), ((18, None), 4), ((31, 91), 3))
        self.assertEqual(found, [9])

    def test_one_odd_reading_is_ignored_and_unreadable_samples_are_skipped(self):
        self.assertEqual(self.follow(((13, 155), 3), ((7, 137), 1), (None, 5), ((31, 137), 3)), [9])

    def test_a_vehicle_refilling_from_nothing_is_not_a_reload(self):
        self.assertEqual(self.follow(((8, 0), 4), ((32, 0), 4)), [])

    def test_a_reload_is_reported_once(self):
        self.assertEqual(self.follow(((13, 155), 3), ((31, 137), 20)), [3])


@unittest.skipUnless(reload_finder.can_read(), "needs the Bahnschrift font that comes with Windows")
class FindingAReloadInFootage(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="bf5_reload_")
        cls.addClassCleanup(shutil.rmtree, cls.dir, True)
        cls.path = os.path.join(cls.dir, "reload.avi")
        write_hud_clip(cls.path, 30, lambda t: (13, 155) if t < 10 else (31, 137))

    def open(self):
        capture = cv2.VideoCapture(self.path)
        self.addCleanup(capture.release)
        return capture

    def test_the_moment_the_counter_changes_is_found(self):
        found = find_reload(self.open(), FPS, 0, 250)
        self.assertAlmostEqual(found / FPS, 10.0, delta=0.35)

    def test_a_reload_before_the_asked_moment_is_not_reported(self):
        self.assertIsNone(find_reload(self.open(), FPS, 0, 250, not_before=150))

    def test_cancelling_and_a_missing_file_give_nothing(self):
        self.assertIsNone(find_reload(self.open(), FPS, 0, 250, should_cancel=lambda: True))
        self.assertIsNone(find_reload(cv2.VideoCapture(os.path.join(self.dir, "no.avi")), FPS, 0, 250))

    def plan(self, **settings):
        base = dict(min_gap_seconds=15, keep_after_seconds=1, keep_before_seconds=2, search_seconds=0,
                    trim_start=False, trim_end=False)
        base.update(settings)
        return plan_cuts([kill(1, 4, 5), kill(2, 28, 29)], self.path, FPS, 300, CutSettings(**base))

    def test_the_cut_waits_for_the_reload_after_the_kill(self):
        cut = self.plan().cuts[0]
        self.assertAlmostEqual(cut.reload_seconds, 10.0, delta=0.35)
        self.assertAlmostEqual(cut.start_seconds, cut.reload_seconds + dead_air.RELOAD_SETTLE_SECONDS, delta=0.1)
        self.assertAlmostEqual(cut.end_seconds, 26.0, delta=0.1)

    def test_switched_off_the_cut_starts_right_after_the_kept_seconds(self):
        cut = self.plan(after_reload=False).cuts[0]
        self.assertIsNone(cut.reload_seconds)
        self.assertAlmostEqual(cut.start_seconds, 6.0, delta=0.1)

    def test_the_cut_list_records_the_reload(self):
        self.assertIn("reload seen at 00:00:", cut_list_rows(self.plan())[0]["reload"])
        self.assertEqual(cut_list_rows(self.plan(after_reload=False))[0]["reload"], "")


class MovingTheCut(unittest.TestCase):
    """_after_reload with the finder replaced: how a reload moves the start of a cut."""

    def apply(self, found_at, first=180, last=779, **settings):
        asked = {}

        def fake(capture, fps, first_frame, last_frame, not_before=0, should_cancel=None):
            asked.update(first=first_frame, last=last_frame, not_before=not_before)
            return found_at

        cut = Cut(1, "gap", 1, 2, first, last, FPS)
        with mock.patch.object(dead_air, "find_reload", fake):
            dead_air._after_reload(cut, kill(1, 10, 12), None, FPS, CutSettings(**settings), None)
        return cut, asked

    def test_it_looks_from_before_the_kill_to_twenty_seconds_after_it(self):
        _cut, asked = self.apply(None)
        self.assertEqual(asked, {"first": 70, "last": 320, "not_before": 120})

    def test_it_looks_further_when_more_than_that_is_kept_anyway(self):
        self.assertEqual(self.apply(None, keep_after_seconds=30, search_seconds=6)[1]["last"], 480)

    def test_a_late_reload_pushes_the_cut_back(self):
        cut, _ = self.apply(250)
        self.assertEqual((cut.removed_first, cut.removed_last), (258, 779))
        self.assertEqual(cut.reload_seconds, 25.0)

    def test_a_reload_inside_the_kept_seconds_changes_nothing_but_is_noted(self):
        cut, _ = self.apply(130)
        self.assertEqual((cut.removed_first, cut.reload_seconds), (180, 13.0))

    def test_a_reload_that_would_leave_nothing_worth_cutting_leaves_the_cut_alone(self):
        cut, _ = self.apply(300, last=320)
        self.assertEqual((cut.removed_first, cut.removed_last), (180, 320))

    def test_no_reload_no_change(self):
        cut, _ = self.apply(None)
        self.assertEqual((cut.removed_first, cut.reload_seconds, cut.reload_text), (180, None, ""))

    def test_the_setting_is_on_to_begin_with_and_survives_the_config(self):
        self.assertTrue(AppConfig().edit_after_reload and CutSettings().after_reload)
        config = AppConfig()
        CutSettings(after_reload=False).store_in(config)
        self.assertFalse(CutSettings.from_config(AppConfig.from_dict(config.to_dict())).after_reload)
        self.assertTrue(AppConfig.from_dict({"edit_after_reload": "no thanks"}).edit_after_reload)


if __name__ == "__main__":
    unittest.main()
