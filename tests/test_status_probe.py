"""
tests/test_status_probe.py
-----------------------------
The background "is Resolve there?" check runs in a process of its own: a busy Resolve must never freeze the window.
No real Resolve is asked here.
"""

from __future__ import annotations

import json
import subprocess
import unittest
from unittest import mock

from resolve import resolve_controller


class AskingFromAnotherProcess(unittest.TestCase):
    def check(self, running=True, output="", error="", raises=None):
        done = subprocess.CompletedProcess([], 0, stdout=output, stderr=error)
        with mock.patch.object(resolve_controller, "_resolve_process_state", return_value=running), \
                mock.patch.object(resolve_controller.subprocess, "run",
                                  side_effect=raises, return_value=done) as run:
            return resolve_controller.check_connection_status_apart(), run

    def test_the_answer_comes_back_from_the_other_process(self):
        status, run = self.check(output=json.dumps(
            {"connected": True, "detail": "Connected", "project_name": "P", "timeline_name": "T"}) + "\n")
        self.assertEqual((status.connected, status.project_name, status.timeline_name), (True, "P", "T"))
        command = run.call_args.args[0]
        self.assertEqual(command[1:], ["-m", "resolve.status_probe"])
        self.assertFalse(command[0].lower().endswith("pythonw.exe"))
        self.assertGreater(run.call_args.kwargs["timeout"], 0)

    def test_a_resolve_too_busy_to_answer_gives_no_verdict(self):
        status, _run = self.check(raises=subprocess.TimeoutExpired("python", 45))
        self.assertIsNone(status)

    def test_no_resolve_running_starts_no_process(self):
        status, run = self.check(running=False)
        self.assertFalse(status.connected)
        run.assert_not_called()

    def test_a_probe_that_fails_says_why(self):
        status, _run = self.check(error="Traceback...\nImportError: nope")
        self.assertFalse(status.connected)
        self.assertIn("ImportError: nope", status.detail)


if __name__ == "__main__":
    unittest.main()
