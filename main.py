"""
main.py
-------
Entry point for BF5 Edit Tool. Builds the CustomTkinter root window and
hands control to MainWindow (ui/main_window.py). All detection logic lives
in detectors/, video handling in video/, Resolve communication in
resolve/, and shared data models/settings in data/.

Run with:
    python main.py
"""

import sys
import traceback

import customtkinter as ctk
from tkinterdnd2 import TkinterDnD

from core import app_log
from ui import app_icon
from ui.main_window import MainWindow


class DnDCTk(ctk.CTk, TkinterDnD.DnDWrapper):
    """CTk's own root doesn't know about tkdnd -- this mixin loads the tkdnd Tcl package
    into the interpreter so VIDEO's drop zone can register as a real OS drop target."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.TkdndVersion = TkinterDnD._require(self)

    def report_callback_exception(self, exc, val, tb):
        """
        Tkinter's own default here calls sys.stderr.write(...) -- but the app is normally
        launched with pythonw.exe (no console attached), where sys.stdout/sys.stderr are both
        None. That made ANY exception inside ANY widget callback anywhere in the app (a template
        library's tqdm progress bar trying to write its console output was the specific case
        that motivated this) fail a second time trying to report the first failure, instead of
        the visible error dialog it should have produced -- from the user's side, indistinguishable
        from the whole app silently doing nothing. Logging to a real file and showing a real
        dialog here never touches sys.stdout/sys.stderr, so it can't repeat that failure.
        """
        message = "".join(traceback.format_exception(exc, val, tb))
        app_log.log_exception_text(message)  # size-capped (core/app_log.py); never raises
        try:
            import ui.dialogs as dialogs
            from ui.main_window import COLORS
            dialogs.show_error(
                self, COLORS, "UNEXPECTED ERROR",
                "Something went wrong and the current action could not complete.",
                why=[str(val)], what_to_do=f"Details were written to {app_log.APP_LOG_PATH}.",
            )
        except Exception:
            pass


def main() -> None:
    app_log.install_hooks()                     # anything uncaught, anywhere, ends up in app_log.txt
    app_log.start_session(app="BF5 Edit Tool", python=sys.version.split()[0])
    ctk.set_appearance_mode("dark")
    ctk.set_default_color_theme("dark-blue")
    app_icon.set_taskbar_identity()             # before the first window: the taskbar then shows OUR icon, not python's

    root = DnDCTk()
    MainWindow(root)
    watchdog = app_log.FreezeWatchdog()         # records any time the window stops responding, and what it was doing
    watchdog.start(root)
    try:
        root.mainloop()
    finally:
        watchdog.stop()


if __name__ == "__main__":
    main()
