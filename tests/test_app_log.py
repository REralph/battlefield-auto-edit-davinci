"""The app log: records, rotation, the catch-all hooks, the freeze watchdog, and the summary report."""

import os
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest import mock

from core import app_log, log_report
from tests import helpers


class LogFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = helpers.make_temp_dir(self)
        self.path = os.path.join(self.dir, "app_log.txt")
        patcher = mock.patch.object(app_log, "APP_LOG_PATH", self.path)
        patcher.start()
        self.addCleanup(patcher.stop)

    def read(self):
        return helpers.read_text(self.path)

    def test_a_record_has_a_timestamp_a_level_and_indented_continuation_lines(self):
        app_log.error("Something broke\nline two\nline three")
        text = self.read()
        self.assertRegex(text, r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d \| ERROR   \| Something broke\n    line two\n    line three\n$")

    def test_exceptions_are_logged_with_their_traceback(self):
        try:
            1 / 0
        except ZeroDivisionError as exc:
            app_log.exception("Handler failed", exc)
        text = self.read()
        self.assertIn("Handler failed", text)
        self.assertIn("ZeroDivisionError", text)
        self.assertIn("Traceback (most recent call last)", text)

    def test_events_read_as_name_and_fields(self):
        app_log.event("analysis.finish", frames=100, video="my clip.mkv", seconds=1.5)
        self.assertIn('EVENT   | analysis.finish frames=100 video="my clip.mkv" seconds=1.5', self.read())

    def test_sessions_are_marked(self):
        app_log.start_session(version="x")
        app_log.end_session()
        text = self.read()
        self.assertIn("| SESSION | start pid=", text)
        self.assertIn("| SESSION | end pid=", text)

    def test_the_log_is_capped_and_the_previous_one_kept(self):
        helpers.write_text(self.path, "x" * (app_log.MAX_BYTES + 10))
        app_log.info("fresh")
        previous = os.path.join(self.dir, "app_log.previous.txt")
        self.assertTrue(os.path.exists(previous))
        self.assertEqual(os.path.getsize(previous), app_log.MAX_BYTES + 10)
        self.assertIn("fresh", self.read())
        self.assertLess(os.path.getsize(self.path), 1000)

    def test_a_log_that_cannot_be_written_never_raises(self):
        with mock.patch("builtins.open", side_effect=OSError("disk full")):
            self.assertFalse(app_log.error("nobody will see this"))

    def test_writes_from_several_threads_do_not_interleave_within_a_record(self):
        def spam(tag):
            for i in range(40):
                app_log.write("INFO", f"{tag} {i}\ncontinuation {tag}")

        threads = [threading.Thread(target=spam, args=(t,)) for t in "ABC"]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        lines = self.read().splitlines()
        for index, line in enumerate(lines):
            if line.startswith("    continuation"):
                tag = line.split()[-1]
                self.assertIn(f" | INFO    | {tag} ", lines[index - 1], "a continuation stays with its own record")

    def test_uncaught_exceptions_in_threads_and_the_main_thread_are_logged(self):
        saved = (sys.excepthook, threading.excepthook, sys.unraisablehook)
        self.addCleanup(lambda: (setattr(sys, "excepthook", saved[0]), setattr(threading, "excepthook", saved[1]),
                                 setattr(sys, "unraisablehook", saved[2])))
        sys.excepthook = threading.excepthook = sys.unraisablehook = lambda *a, **k: None   # quiet "previous" handlers
        app_log.install_hooks()
        try:
            raise ValueError("main thread boom")
        except ValueError:
            sys.excepthook(*sys.exc_info())
        try:
            raise KeyError("worker boom")
        except KeyError:
            kind, value, tb = sys.exc_info()
        threading.excepthook(SimpleNamespace(exc_type=kind, exc_value=value, exc_traceback=tb, thread=threading.current_thread()))
        sys.unraisablehook(SimpleNamespace(err_msg="Exception ignored in finaliser", exc_value=RuntimeError("late"), exc_traceback=None, object=None))
        text = self.read()
        self.assertIn("Uncaught exception\n    Traceback", text)
        self.assertIn("main thread boom", text)
        self.assertIn("Uncaught exception in thread", text)
        self.assertIn("worker boom", text)
        self.assertIn("| WARNING | Unraisable exception", text)


class FreezeWatchdogTests(unittest.TestCase):
    def setUp(self):
        self.now = [100.0]
        self.records = []
        self.stack = ["  File ui/pages/analyse_page.py line 10 in _slow_thing\n    time.sleep(9)"]
        self.dog = app_log.FreezeWatchdog(
            threshold=3.0, clock=lambda: self.now[0], stack_of=lambda: self.stack[0],
            log=lambda level, text: self.records.append((level, text)) or True,
        )

    def advance(self, seconds):
        self.now[0] += seconds

    def test_a_responsive_window_logs_nothing(self):
        for _ in range(20):
            self.advance(0.25)
            self.dog.beat()
            self.dog.check()
        self.assertEqual(self.records, [])

    def test_a_freeze_is_recorded_once_with_what_the_ui_thread_was_doing(self):
        self.advance(2.9)
        self.dog.check()
        self.assertEqual(self.records, [], "under the threshold")
        self.advance(0.3)
        self.dog.check()
        self.dog.check()
        self.assertEqual(len(self.records), 1)
        level, text = self.records[0]
        self.assertEqual(level, "WARNING")
        self.assertIn("FREEZE", text)
        self.assertIn("_slow_thing", text)
        self.assertEqual(self.dog.freezes_logged, 1)

    def test_coming_back_is_recorded_with_how_long_it_was_gone(self):
        self.advance(5.0)
        self.dog.check()
        self.advance(4.0)
        self.dog.beat()
        self.assertEqual(self.records[-1][0], "INFO")
        self.assertIn("responsive again after 9.0 s", self.records[-1][1])

    def test_a_long_freeze_is_reported_again_at_milestones(self):
        self.advance(3.5)
        self.dog.check()
        self.advance(7.0)       # 10.5 s
        self.dog.check()
        self.advance(20.0)      # 30.5 s
        self.dog.check()
        self.assertEqual(len(self.records), 3)
        self.assertIn("continues", self.records[1][1])
        self.dog.check()
        self.assertEqual(len(self.records), 3, "no repeats between milestones")

    def test_waiting_on_a_system_dialog_is_not_a_freeze(self):
        self.stack[0] = '  File "C:\\Python\\Lib\\tkinter\\filedialog.py", line 405, in askopenfilename'
        self.advance(30.0)
        self.dog.check()
        self.advance(30.0)
        self.dog.check()
        self.dog.beat()
        self.assertEqual(self.records, [])

    def test_a_second_freeze_after_recovery_is_recorded_again(self):
        for _ in range(2):
            self.advance(4.0)
            self.dog.check()
            self.dog.beat()
        self.assertEqual(self.dog.freezes_logged, 2)

    def test_the_real_thread_notices_a_blocked_ui_thread(self):
        records = []
        dog = app_log.FreezeWatchdog(threshold=0.3, log=lambda level, text: records.append((level, text)) or True)

        class FakeRoot:
            def after(self, ms, callback):       # nobody runs the callbacks: the "UI thread" is blocked
                pass

        dog.start(FakeRoot(), poll_seconds=0.05)
        self.addCleanup(dog.stop)
        deadline = threading.Event()
        for _ in range(60):
            if records:
                break
            deadline.wait(0.05)
        self.assertTrue(records and "FREEZE" in records[0][1], records)


class ReportTests(unittest.TestCase):
    SAMPLE = """\
2026-11-16 10:00:00 | SESSION | start pid=1 version=x
2026-11-16 10:00:05 | EVENT   | page SETTINGS
2026-11-16 10:00:09 | EVENT   | page WORKFLOW
2026-11-16 10:01:00 | EVENT   | analysis.start video="a.mkv"
2026-11-16 10:05:00 | EVENT   | analysis.finish frames=1000 events=12 seconds=240
2026-11-16 10:06:00 | EVENT   | analysis.start video="b.mkv"
2026-11-16 10:06:30 | EVENT   | analysis.cancel
2026-11-16 10:07:00 | ERROR   | Could not save settings
    Traceback (most recent call last):
      File "x.py", line 3, in save
    OSError: [WinError 112] There is not enough space on the disk: 'C:\\\\Users\\\\Me\\\\config.json'
2026-11-16 10:09:00 | ERROR   | Could not save settings
    Traceback (most recent call last):
    OSError: [WinError 112] There is not enough space on the disk: 'C:\\\\Users\\\\Me\\\\config.json'
2026-11-16 10:10:00 | WARNING | FREEZE: the window has not responded for 3.4 s. The UI thread is in:
      File "ui/pages/calibrate_page.py", line 900, in _on_auto_detect
        frames = decode_everything()
2026-11-16 10:10:09 | INFO    | UI responsive again after 8.5 s
2026-11-16 10:11:00 | EVENT   | edit.plan cuts=4
2026-11-16 10:12:00 | EVENT   | setting.changed key=confidence_threshold value=0.8
2026-11-16 10:20:00 | SESSION | end pid=1
2026-11-16 11:00:00 | SESSION | start pid=2
"""

    def test_records_are_parsed_with_their_continuation_lines(self):
        records = log_report.parse(self.SAMPLE)
        self.assertEqual([r.level for r in records].count("ERROR"), 2)
        error = [r for r in records if r.level == "ERROR"][0]
        self.assertEqual(error.head, "Could not save settings")
        self.assertIn("not enough space", error.body[-1])

    def test_the_summary_groups_errors_and_describes_freezes_and_usage(self):
        text = log_report.summarize(log_report.parse(self.SAMPLE))
        self.assertIn("SESSIONS: 2 start(s), 1 clean exit(s)", text)
        self.assertIn("1 session(s) did not end cleanly", text)
        self.assertIn("ERRORS: 2 in 1 kind(s)", text)
        self.assertIn("x2", text)
        self.assertIn("FREEZES: 1 recorded", text)
        self.assertIn("frozen for 8.5-8.5 s", text)
        self.assertIn("decode_everything()", text)
        self.assertIn("analysis: 1 run(s), average 240 s", text)
        self.assertIn("pages opened: SETTINGS x1, WORKFLOW x1", text)
        self.assertIn("settings changed: confidence_threshold x1", text)

    def test_the_summary_points_out_patterns_worth_a_look(self):
        text = log_report.summarize(log_report.parse(self.SAMPLE))
        self.assertIn("WORTH A LOOK", text)
        self.assertIn("1 analysis run(s) were cancelled", text)
        self.assertIn("plans were found but never accepted", text)

    def test_an_empty_log_says_so(self):
        self.assertIn("empty", log_report.summarize([]))

    def test_the_report_reads_the_current_and_previous_files(self):
        folder = helpers.make_temp_dir(self)
        current = os.path.join(folder, "app_log.txt")
        previous = os.path.join(folder, "app_log.previous.txt")
        helpers.write_text(previous, "2026-11-15 09:00:00 | ERROR   | Old problem\n")
        helpers.write_text(current, "2026-11-16 09:00:00 | ERROR   | New problem\n")
        with mock.patch.object(app_log, "APP_LOG_PATH", current):
            records = log_report.read_logs()
        self.assertEqual([r.head for r in records], ["Old problem", "New problem"])

    def test_the_report_runs_as_a_program_on_a_file(self):
        folder = helpers.make_temp_dir(self)
        path = os.path.join(folder, "log.txt")
        helpers.write_text(path, self.SAMPLE)
        with mock.patch("builtins.print") as printed:
            self.assertEqual(log_report.main([path]), 0)
        self.assertIn("LOG SUMMARY", printed.call_args[0][0])


if __name__ == "__main__":
    unittest.main()
