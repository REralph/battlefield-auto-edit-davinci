"""
ui/app_icon.py
--------------
The app's icon (assets/app_icon.ico, drawn by assets/make_icon.py): the window's title bar, the taskbar button and
Alt-Tab all use it. Two small jobs, neither of which may ever stop the app from opening:

* set_taskbar_identity() -- tells Windows this is its own app ("BF5.EditTool"), so the taskbar shows OUR icon
  instead of grouping the window under python's. Call it before the first window exists.
* apply(root) -- puts the icon on the window. Through iconbitmap, which is also what stops CustomTkinter from
  swapping in its own blue default icon 200 ms after start-up.
"""

from __future__ import annotations

import os
import sys

ICON_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "app_icon.ico")
APP_ID = "BF5.EditTool"


def set_taskbar_identity() -> bool:
    if sys.platform != "win32":
        return False
    try:
        import ctypes
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
        return True
    except Exception:  # noqa: BLE001 - a taskbar nicety, never a reason not to start
        return False


def apply(root) -> bool:
    if not os.path.isfile(ICON_PATH):
        return False
    try:
        root.iconbitmap(ICON_PATH)
        return True
    except Exception:  # noqa: BLE001 - a missing/odd icon must not stop the window opening
        return False
