"""
core/app_log.py
------------------
The app's log (app_log.txt beside main.py). It records three kinds of thing, all in one file so a single read
tells the whole story of how the app has been going:

* **Errors** -- every uncaught exception (in a window callback, in a worker thread, anywhere), and every message
  the app would once have shown in an error pop-up. Tracebacks included.
* **Freezes** -- a watchdog notices when the window stops responding for a few seconds and records what the UI
  thread was doing at that moment (its stack), then records when it came back and how long it was away.
* **Usage events** -- one short line each time something meaningful happens (a video loaded, an analysis run, markers
  sent, an edit rendered, a setting changed...). They exist so the way the app is really used can be reviewed and
  improved; `python tools/log_report.py` turns the log into a summary.

Everything stays on this computer. The file is capped (MAX_BYTES; the previous one is kept as
app_log.previous.txt) so it can't grow without bound, and nothing in here ever raises: a failing log must never
cause a second failure.

Line format (one record starts with a timestamp; continuation lines are indented four spaces):

    2026-11-16 18:02:11 | ERROR   | Unexpected error in a window callback
        Traceback (most recent call last): ...
    2026-11-16 18:05:40 | EVENT   | analysis.finish frames=27029 events=12 seconds=251.3
"""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from typing import Callable, Dict, List, Optional

APP_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_LOG_PATH = os.path.join(APP_DIR, "app_log.txt")
MAX_BYTES = 1024 * 1024

_lock = threading.Lock()


def _stamp() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def write(level: str, text: str, path: Optional[str] = None) -> bool:
    """Appends one record. Never raises; returns whether it was written."""
    target = path or APP_LOG_PATH
    lines = str(text).rstrip().splitlines() or [""]
    record = f"{_stamp()} | {level:<7} | {lines[0]}\n" + "".join(f"    {line}\n" for line in lines[1:])
    try:
        with _lock:
            if os.path.isfile(target) and os.path.getsize(target) > MAX_BYTES:
                base, extension = os.path.splitext(target)
                os.replace(target, f"{base}.previous{extension}")
            with open(target, "a", encoding="utf-8") as handle:
                handle.write(record)
        return True
    except OSError:
        return False


def info(text: str) -> bool:
    return write("INFO", text)


def warning(text: str) -> bool:
    return write("WARNING", text)


def error(text: str) -> bool:
    return write("ERROR", text)


def exception(context: str, exc: Optional[BaseException] = None) -> bool:
    """An error record with its traceback (the exception being handled, or `exc`)."""
    if exc is not None:
        details = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
    else:
        details = traceback.format_exc()
    return write("ERROR", f"{context}\n{details}")


def log_exception_text(text: str, path: Optional[str] = None) -> bool:
    """An already-formatted report (e.g. from a Tk callback) as an ERROR record."""
    return write("ERROR", text, path)


def _format_value(value) -> str:
    text = str(value)
    return f'"{text}"' if (" " in text or not text) else text


def event(name: str, **fields) -> bool:
    """A usage event: `event("analysis.finish", frames=27029, events=12)` -> `analysis.finish frames=27029 events=12`."""
    parts = [name] + [f"{key}={_format_value(value)}" for key, value in fields.items()]
    return write("EVENT", " ".join(parts))


def start_session(**fields) -> bool:
    details = " ".join(f"{key}={_format_value(value)}" for key, value in fields.items())
    return write("SESSION", f"start pid={os.getpid()} {details}".rstrip())


def end_session(**fields) -> bool:
    details = " ".join(f"{key}={_format_value(value)}" for key, value in fields.items())
    return write("SESSION", f"end pid={os.getpid()} {details}".rstrip())


# ----------------------------------------------------------------------
# Catch-all hooks: anything that escapes everywhere else still ends up in the log
# ----------------------------------------------------------------------
def install_hooks() -> None:
    """Routes uncaught exceptions (main thread, worker threads, and 'unraisable' ones in finalisers) into the log,
    then on to whatever handler was there before."""
    previous_excepthook = sys.excepthook
    previous_thread_hook = threading.excepthook
    previous_unraisable = sys.unraisablehook

    def on_exception(exc_type, exc, tb) -> None:
        write("ERROR", "Uncaught exception\n" + "".join(traceback.format_exception(exc_type, exc, tb)))
        if previous_excepthook is not None:
            previous_excepthook(exc_type, exc, tb)

    def on_thread_exception(args) -> None:
        name = args.thread.name if args.thread is not None else "?"
        write("ERROR", f"Uncaught exception in thread {name}\n"
              + "".join(traceback.format_exception(args.exc_type, args.exc_value, args.exc_traceback)))
        if previous_thread_hook is not None:
            previous_thread_hook(args)

    def on_unraisable(args) -> None:
        write("WARNING", f"Unraisable exception ({args.err_msg or 'in a finaliser'}): {args.exc_value!r}")
        if previous_unraisable is not None:
            previous_unraisable(args)

    sys.excepthook = on_exception
    threading.excepthook = on_thread_exception
    sys.unraisablehook = on_unraisable


# ----------------------------------------------------------------------
# Freeze watchdog
# ----------------------------------------------------------------------
FREEZE_SECONDS = 3.0
_MILESTONES = (10.0, 30.0, 120.0, 600.0)           # a long freeze is reported again at these lengths
_SYSTEM_DIALOG_MARKERS = ("filedialog.py", "commondialog.py", "simpledialog.py", "messagebox.py")


class FreezeWatchdog:
    """Notices when the UI thread stops running. The UI thread calls `beat()` every few hundred milliseconds (see
    `start()`); a background thread calls `check()` and, when the beats stop for FREEZE_SECONDS, records the UI
    thread's current stack -- which shows exactly what it was stuck doing -- and later how long it was gone.
    Waiting on a system dialog (a file picker) is not a freeze and is not recorded."""

    def __init__(
        self, main_thread_id: Optional[int] = None, threshold: float = FREEZE_SECONDS,
        clock: Callable[[], float] = time.monotonic, stack_of: Optional[Callable[[], str]] = None,
        log: Callable[[str, str], bool] = write,
    ):
        self.main_thread_id = main_thread_id if main_thread_id is not None else threading.main_thread().ident
        self.threshold = threshold
        self._clock = clock
        self._stack_of = stack_of or self._current_stack
        self._log = log
        self._last_beat = clock()
        self._reported_at: Optional[float] = None       # when (by the clock) this freeze was first reported
        self._frozen_since: Optional[float] = None
        self._milestones_left: List[float] = list(_MILESTONES)
        self._silent = False                              # frozen, but only because a system dialog is open
        self._stop = threading.Event()
        self._thread: Optional[threading.Thread] = None
        self.freezes_logged = 0

    # -- called on the UI thread ---------------------------------------
    def beat(self) -> None:
        now = self._clock()
        if self._frozen_since is not None and not self._silent:
            self._log("INFO", f"UI responsive again after {now - self._frozen_since:.1f} s")
        self._frozen_since = None
        self._reported_at = None
        self._silent = False
        self._milestones_left = list(_MILESTONES)
        self._last_beat = now

    # -- called on the watchdog thread -----------------------------------
    def check(self) -> None:
        now = self._clock()
        stalled = now - self._last_beat
        if stalled < self.threshold:
            return
        if self._frozen_since is None:
            self._frozen_since = self._last_beat
            stack = self._stack_of()
            if any(marker in stack for marker in _SYSTEM_DIALOG_MARKERS):
                self._silent = True
                return
            self.freezes_logged += 1
            self._log("WARNING", f"FREEZE: the window has not responded for {stalled:.1f} s. The UI thread is in:\n{stack}")
            return
        if self._silent:
            return
        if self._milestones_left and stalled >= self._milestones_left[0]:
            self._milestones_left.pop(0)
            self._log("WARNING", f"FREEZE continues: still not responding after {stalled:.0f} s. The UI thread is in:\n{self._stack_of()}")

    def _current_stack(self) -> str:
        frame = sys._current_frames().get(self.main_thread_id)
        if frame is None:
            return "(stack unavailable)"
        return "".join(traceback.format_stack(frame)[-12:]).rstrip()

    # -- wiring ----------------------------------------------------------------
    def start(self, root, beat_ms: int = 250, poll_seconds: float = 0.5) -> None:
        """Starts the beat on `root`'s event loop and the checking thread."""
        def tick() -> None:
            if self._stop.is_set():
                return
            self.beat()
            try:
                root.after(beat_ms, tick)
            except Exception:  # noqa: BLE001 - the window is gone
                pass

        root.after(beat_ms, tick)
        self._thread = threading.Thread(target=self._run, args=(poll_seconds,), name="freeze-watchdog", daemon=True)
        self._thread.start()

    def _run(self, poll_seconds: float) -> None:
        while not self._stop.wait(poll_seconds):
            try:
                self.check()
            except Exception:  # noqa: BLE001 - a watchdog must never die or raise
                pass

    def stop(self) -> None:
        self._stop.set()
