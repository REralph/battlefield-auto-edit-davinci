"""The app icon: the .ico file is well formed, the window really wears it, and a missing/odd icon never stops start-up."""

import os
import struct
import types
import unittest
from unittest import mock

from tests.ui_base import UiTestCase
from ui import app_icon

EXPECTED_SIZES = [16, 24, 32, 48, 64, 128, 256]


class IconFile(unittest.TestCase):
    def setUp(self):
        with open(app_icon.ICON_PATH, "rb") as handle:
            self.data = handle.read()

    def entries(self):
        reserved, kind, count = struct.unpack("<HHH", self.data[:6])
        self.assertEqual((reserved, kind), (0, 1), "an icon file, not a cursor")
        return [struct.unpack("<BBBBHHII", self.data[6 + 16 * i:22 + 16 * i]) for i in range(count)]

    def test_it_holds_every_size_windows_asks_for(self):
        sizes = [(w or 256) for w, h, *_ in self.entries()]
        self.assertEqual(sizes, EXPECTED_SIZES)

    def test_every_frame_is_a_complete_32_bit_bitmap_inside_the_file(self):
        for width, height, _colours, _reserved, planes, bits, size, offset in self.entries():
            side = width or 256
            with self.subTest(size=side):
                self.assertEqual((width, height, planes, bits), (width, width, 1, 32))
                self.assertLessEqual(offset + size, len(self.data))
                header_size, bmp_width, bmp_height, bmp_planes, bmp_bits = struct.unpack("<IiiHH", self.data[offset:offset + 16])
                self.assertEqual((header_size, bmp_width, bmp_height, bmp_planes, bmp_bits), (40, side, side * 2, 1, 32))
                pixels = side * side * 4
                mask = ((side + 31) // 32) * 4 * side
                self.assertEqual(size, 40 + pixels + mask)

    def test_the_picture_has_a_transparent_corner_and_a_solid_centre(self):
        from PIL import Image
        with Image.open(os.path.join(os.path.dirname(app_icon.ICON_PATH), "app_icon.png")) as opened:
            picture = opened.convert("RGBA")
        self.assertEqual(picture.size, (256, 256))
        self.assertEqual(picture.getpixel((0, 0))[3], 0, "rounded corner")
        self.assertEqual(picture.getpixel((128, 150))[3], 255, "the V")

    def test_pillow_reads_the_icon_back(self):
        from PIL import Image
        with Image.open(app_icon.ICON_PATH) as icon:
            self.assertEqual(sorted(icon.info["sizes"]), [(s, s) for s in EXPECTED_SIZES])


class IconOnTheWindow(UiTestCase):
    def test_the_window_was_given_the_icon_so_customtkinter_keeps_its_hands_off(self):
        self.pump(0.5)                                   # past CustomTkinter's own 200 ms "set the default icon" step
        self.assertTrue(self.root._iconbitmap_method_called)

    def test_applying_it_again_works(self):
        self.assertTrue(app_icon.apply(self.root))


class NeverStopsStartUp(unittest.TestCase):
    def test_a_missing_icon_file_is_just_skipped(self):
        root = mock.MagicMock()
        with mock.patch.object(app_icon, "ICON_PATH", os.path.join(os.path.dirname(app_icon.ICON_PATH), "nope.ico")):
            self.assertFalse(app_icon.apply(root))
        root.iconbitmap.assert_not_called()

    def test_a_window_that_refuses_the_icon_is_just_skipped(self):
        root = mock.MagicMock()
        root.iconbitmap.side_effect = RuntimeError("bad bitmap")
        self.assertFalse(app_icon.apply(root))

    def test_the_taskbar_identity_is_set_once_and_never_raises(self):
        shell32 = mock.MagicMock()
        fake_ctypes = types.SimpleNamespace(windll=types.SimpleNamespace(shell32=shell32))
        with mock.patch.dict("sys.modules", {"ctypes": fake_ctypes}):
            self.assertTrue(app_icon.set_taskbar_identity())
        shell32.SetCurrentProcessExplicitAppUserModelID.assert_called_once_with(app_icon.APP_ID)
        shell32.SetCurrentProcessExplicitAppUserModelID.side_effect = OSError("no shell")
        with mock.patch.dict("sys.modules", {"ctypes": fake_ctypes}):
            self.assertFalse(app_icon.set_taskbar_identity())


if __name__ == "__main__":
    unittest.main()
