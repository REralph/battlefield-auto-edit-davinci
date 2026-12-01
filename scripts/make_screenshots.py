"""
scripts/make_screenshots.py
---------------------------
Re-renders the README screenshots (docs/screenshots/*.png) from the real window, driven the way the tests drive it:
a synthetic clip (a drawn skull on noise) and a fake Resolve -- never real footage, never your real settings or
calibration (every path is redirected to a temporary folder). Windows only, like the app.

    .venv\\Scripts\\python.exe scripts\\make_screenshots.py

Writes bookmarking.png (after an analysis: the three rows, then BOOKMARK SETTINGS with one "!" open), preview.png
(reviewing the markers) and skull-setup.png (the SKULL SETUP drop-down with a screenshot and its search box).
"""

from __future__ import annotations

import ctypes
import os
import sys
import types
import unittest
from ctypes import wintypes
from unittest import mock

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from tests import helpers  # noqa: E402
from tests.test_ui_app import AnalysisReadyCase  # noqa: E402

OUT_DIR = os.path.join(ROOT, "docs", "screenshots")


class _BitmapInfoHeader(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", wintypes.LONG), ("biHeight", wintypes.LONG),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", wintypes.LONG), ("biYPelsPerMeter", wintypes.LONG),
                ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


def grab(root) -> np.ndarray:
    """The whole window (title bar included) as a BGR picture, taken with PrintWindow so it works even while the
    window is fully transparent on screen."""
    user32, gdi32 = ctypes.windll.user32, ctypes.windll.gdi32
    root.update()
    hwnd = user32.GetParent(root.winfo_id()) or root.winfo_id()
    rect = wintypes.RECT()
    user32.GetWindowRect(hwnd, ctypes.byref(rect))
    width, height = rect.right - rect.left, rect.bottom - rect.top
    window_dc = user32.GetWindowDC(hwnd)
    memory_dc = gdi32.CreateCompatibleDC(window_dc)
    bitmap = gdi32.CreateCompatibleBitmap(window_dc, width, height)
    gdi32.SelectObject(memory_dc, bitmap)
    user32.PrintWindow(hwnd, memory_dc, 2)
    header = _BitmapInfoHeader(ctypes.sizeof(_BitmapInfoHeader), width, -height, 1, 32, 0, 0, 0, 0, 0, 0)
    buffer = ctypes.create_string_buffer(width * height * 4)
    gdi32.GetDIBits(memory_dc, bitmap, 0, height, buffer, ctypes.byref(header), 0)
    gdi32.DeleteObject(bitmap)
    gdi32.DeleteDC(memory_dc)
    user32.ReleaseDC(hwnd, window_dc)
    pixels = np.frombuffer(buffer, dtype=np.uint8).reshape(height, width, 4)
    return np.ascontiguousarray(pixels[:, :, :3])


def game_like_screenshot() -> np.ndarray:
    """A 1920x1080 stand-in for a game screenshot: dark noisy scene, a kill-feed skull in the top right."""
    shot = helpers.noise_background((1080, 1920, 3), 11, level=40)
    shot[:, :, 1] = np.clip(shot[:, :, 1].astype(int) + np.linspace(0, 18, 1080)[:, None], 0, 255).astype(np.uint8)
    helpers.draw_skull(shot, 1560, 250, 64, helpers.GOLD_BGR, background=(5, 5, 5))
    return shot


class Screenshots(AnalysisReadyCase):
    def save(self, name: str) -> None:
        self.pump(0.6)
        os.makedirs(OUT_DIR, exist_ok=True)
        cv2.imwrite(os.path.join(OUT_DIR, name), grab(self.root))
        print("wrote", name)

    def scroll_body_to(self, widget) -> None:
        """Scrolls the BOOKMARKING page so `widget` is at the top of the visible area."""
        body = self.app.pages["BOOKMARKING"].body
        self.pump(0.3)
        total = max(1, body.winfo_height())
        body._parent_canvas.yview_moveto(max(0.0, (widget.winfo_y() - 4) / total))
        self.pump(0.3)

    def test_render(self):
        import core.calibration_store as calibration_store
        self.root.geometry("1300x1000")
        for label, colour in (("Gold Skull", helpers.GOLD_BGR), ("White Skull", helpers.WHITE_BGR)):
            source = os.path.join(self.state_dir, f"{label}.png")           # the library holds what the fixture calibrated
            cv2.imwrite(source, helpers.make_reference_image(colour))
            calibration_store.add_reference_image(source)
        self.run_analysis()

        self.app.show_page("BOOKMARKING")
        self.app.skull_setup.section.set_expanded(False)                     # a set-up app keeps the drop-down shut
        settings = self.app.pages["BOOKMARKING"].settings_panel
        settings.set_lead_in(2.5)                                            # the bookmark time, and one "!" opened to show it
        settings.help_marks[0].set_open(True)
        self.save("bookmarking.png")

        self.app.show_page("PREVIEW")
        self.save("preview.png")

        # SKULL SETUP last: it replaces the calibration this clip was analysed with.
        self.app.show_page("BOOKMARKING")
        panel = self.app.skull_setup
        folder = os.path.join(self.state_dir, "uploads")
        os.makedirs(folder)
        zoomed = os.path.join(folder, "Gold skull (zoomed).png")
        cv2.imwrite(zoomed, helpers.make_reference_image(helpers.GOLD_BGR, size=240, canvas=400))
        shot_path = os.path.join(folder, "screenshot.png")
        cv2.imwrite(shot_path, game_like_screenshot())
        from ui import skull_setup_panel
        with mock.patch.object(skull_setup_panel.filedialog, "askopenfilenames", return_value=(zoomed,)):
            panel._on_add_images()
        panel.expand(skull_setup_panel.AREA_TAB)
        with mock.patch.object(skull_setup_panel.filedialog, "askopenfilename", return_value=shot_path):
            panel._on_upload_screenshot()
        self.pump(0.3)
        fit = panel._fit
        start, end = (round(1420 * fit), round(130 * fit)), (round(1700 * fit), round(380 * fit))
        panel._on_press(types.SimpleNamespace(x=start[0], y=start[1]))
        panel._on_drag(types.SimpleNamespace(x=end[0], y=end[1]))
        panel._on_release(types.SimpleNamespace(x=end[0], y=end[1]))
        self.wait_for(lambda: not panel._working, 60, "the skull to be measured")
        self.scroll_body_to(panel)
        self.save("skull-setup.png")
        self.assertEqual(self.errors, [])


if __name__ == "__main__":
    result = unittest.TextTestRunner(verbosity=0).run(unittest.TestSuite([Screenshots("test_render")]))
    sys.exit(0 if result.wasSuccessful() else 1)
