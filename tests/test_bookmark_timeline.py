"""The bookmark timeline: mark when the skull appears and goes, drag the pin, read off the bookmark offset."""

import types
import unittest

from tests.ui_base import UiTestCase
from ui.bookmark_timeline import BookmarkTimeline, PAD
from ui.main_window import COLORS


class BookmarkTimelineTests(UiTestCase):
    def make(self, duration=10.0, on_change=None):
        timeline = BookmarkTimeline(self.root, COLORS, on_change=on_change)
        timeline.pack(fill="x")
        self.addCleanup(timeline.destroy)
        self.pump(0.2)
        timeline.set_clip(duration)
        return timeline

    def press(self, timeline, seconds):
        timeline._on_press(types.SimpleNamespace(x=timeline._x_for(seconds)))

    def test_no_clip_means_no_offset_and_a_helpful_message(self):
        timeline = BookmarkTimeline(self.root, COLORS)
        timeline.pack(fill="x")
        self.addCleanup(timeline.destroy)
        self.assertIsNone(timeline.offset_seconds)
        self.assertIn("Pick a test clip", timeline.describe())

    def test_the_offset_is_the_pin_minus_when_the_skull_appears(self):
        timeline = self.make()
        self.assertIn("SKULL APPEARS HERE", timeline.describe())
        timeline.set_appears(4.0)
        timeline.set_pointer(3.2)
        self.assertEqual(timeline.offset_seconds, -0.8)
        self.assertIn("0.80 s before the skull appears (-0.80 s)", timeline.describe())
        timeline.set_pointer(5.5)
        self.assertEqual(timeline.offset_seconds, 1.5)
        self.assertIn("1.50 s after the skull appears (+1.50 s)", timeline.describe())
        timeline.set_pointer(4.0)
        self.assertEqual(timeline.offset_seconds, 0.0)
        self.assertIn("exactly when the skull appears", timeline.describe())

    def test_the_pin_starts_where_the_current_bookmark_setting_puts_it(self):
        timeline = self.make()
        timeline.set_appears(5.0, default_offset=-1.25)
        self.assertEqual(timeline.pointer, 3.75)
        timeline.set_appears(6.0, default_offset=-1.25)          # marking again does not move a pin you already placed
        self.assertEqual(timeline.pointer, 3.75)
        self.assertEqual(timeline.offset_seconds, -2.25)

    def test_nothing_can_be_placed_outside_the_clip(self):
        timeline = self.make(duration=8.0)
        timeline.set_pointer(-3)
        self.assertEqual(timeline.pointer, 0.0)
        timeline.set_pointer(99)
        self.assertEqual(timeline.pointer, 8.0)
        timeline.set_appears(50)
        self.assertEqual(timeline.appears, 8.0)

    def test_pressing_and_dragging_moves_the_pin(self):
        timeline = self.make(duration=10.0)
        timeline.set_appears(5.0)
        self.press(timeline, 2.0)
        self.assertAlmostEqual(timeline.pointer, 2.0, places=1)
        timeline._on_drag(types.SimpleNamespace(x=timeline._x_for(7.5)))
        self.assertAlmostEqual(timeline.pointer, 7.5, places=1)
        timeline._on_drag(types.SimpleNamespace(x=-500))                  # dragged off the left edge: clamps to 0
        self.assertEqual(timeline.pointer, 0.0)
        timeline._on_drag(types.SimpleNamespace(x=99999))
        self.assertEqual(timeline.pointer, 10.0)

    def test_without_a_clip_pressing_does_nothing(self):
        timeline = BookmarkTimeline(self.root, COLORS)
        timeline.pack(fill="x")
        self.addCleanup(timeline.destroy)
        timeline._on_press(types.SimpleNamespace(x=300))
        self.assertIsNone(timeline.pointer)

    def test_the_gone_mark_reports_how_long_the_skull_is_on_screen(self):
        timeline = self.make()
        timeline.set_appears(2.0)
        timeline.set_gone(4.5)
        timeline.set_pointer(1.0)
        self.assertIn("on screen for 2.50 s", timeline.describe())

    def test_a_listener_hears_about_every_change(self):
        seen = []
        timeline = self.make(on_change=lambda: seen.append(timeline.offset_seconds))
        timeline.set_appears(3.0)
        timeline.set_pointer(2.0)
        timeline.set_gone(5.0)
        self.assertEqual(len(seen), 3)
        self.assertEqual(seen[1], -1.0)

    def test_a_new_clip_forgets_the_marks(self):
        timeline = self.make()
        timeline.set_appears(3.0)
        timeline.set_pointer(2.0)
        timeline.set_clip(6.0)
        self.assertEqual((timeline.appears, timeline.gone, timeline.pointer), (None, None, None))
        self.assertEqual(timeline.duration, 6.0)

    def test_the_timeline_draws_without_error_for_any_state_and_width(self):
        timeline = self.make(duration=47.0)                              # long clip: ticks every 5 s
        timeline.set_appears(10.0)
        timeline.set_gone(20.0)
        timeline.set_pointer(8.0)
        timeline.set_playhead(15.0)
        self.root.geometry("1150x700")
        self.pump(0.3)
        items = timeline.canvas.find_all()
        self.assertGreater(len(items), 15)
        self.assertGreater(timeline._x_for(10.0), PAD)
        self.assertLess(timeline._x_for(47.0), timeline.canvas.winfo_width())


if __name__ == "__main__":
    unittest.main()
