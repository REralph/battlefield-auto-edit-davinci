"""The publish tool's privacy scan and version rules -- and, because the scan runs over the real repository here, the
whole test suite also fails the moment something personal gets committed."""

import shutil
import unittest

from scripts import publish

# Built from pieces so this file does not trip the scan it tests (it is also excluded from it).
AT = "@"
PERSONAL_EMAIL = "someone" + AT + "example.com"
PERSONAL_PATH = "C:" + "\\" + "Users" + "\\" + "Somebody" + "\\" + "Desktop"
RECORDING = "2026-11-30 16-24-11" + ".mkv"


class ScanText(unittest.TestCase):
    def test_a_clean_file_has_no_problems(self):
        self.assertEqual(publish.scan_text("a.py", "x = 1\n@dataclass\nclass A: pass\nprint('hello')\n"), [])

    def test_an_email_address_is_caught_but_the_github_noreply_address_is_not(self):
        problems = publish.scan_text("README.md", f"mail me at {PERSONAL_EMAIL}\n44066733+REralph{AT}users.noreply.github.com\n")
        self.assertEqual(len(problems), 1)
        self.assertIn("README.md:1", problems[0])
        self.assertIn("email", problems[0])

    def test_a_personal_windows_path_is_caught(self):
        problems = publish.scan_text("docs/x.md", f"run it from {PERSONAL_PATH}\\app\n")
        self.assertEqual(len(problems), 1)
        self.assertIn("path", problems[0])

    def test_placeholder_user_folders_in_examples_are_fine_but_the_real_one_is_not(self):
        users = "C:/" + "Users/"
        self.assertEqual(publish.scan_text("t.py", f"path = '{users}Me/config.json'\n"), [])
        self.assertEqual(publish.scan_text("t.py", f"{users}you/app\n"), [])
        self.assertEqual(len(publish.scan_text("t.py", f"{users}User/Desktop\n")), 1)

    def test_a_personal_unix_path_is_caught(self):
        self.assertEqual(len(publish.scan_text("x.sh", "cd /home/somebody/project\n")), 1)

    def test_a_recording_file_name_is_caught(self):
        problems = publish.scan_text("tests/x.py", f'video = "{RECORDING}"\n')
        self.assertEqual(len(problems), 1)
        self.assertIn("recording", problems[0])

    def test_tokens_and_keys_are_caught(self):
        for line in ("token = 'gh" + "p_" + "a" * 30 + "'", "-----BEGIN RSA " + "PRIVATE KEY-----", "api_key = 'abcdefghijklmnop'"):
            with self.subTest(line=line[:12]):
                self.assertEqual(len(publish.scan_text("x.py", line + "\n")), 1)

    def test_every_problem_says_which_line(self):
        problems = publish.scan_text("a.md", f"fine\nfine\n{PERSONAL_EMAIL}\n")
        self.assertTrue(problems[0].startswith("a.md:3:"))


class ScanNames(unittest.TestCase):
    def test_local_files_may_never_be_tracked(self):
        for path in ("config.json", "app_log.txt", "calibration/calibration.json", "output/x.csv", "sub/crash_log.txt"):
            with self.subTest(path=path):
                self.assertEqual(len(publish.scan_tracked_names([(path, 10)])), 1)

    def test_videos_and_huge_files_are_refused_but_pictures_are_fine(self):
        self.assertEqual(len(publish.scan_tracked_names([("clip.mkv", 10)])), 1)
        self.assertEqual(len(publish.scan_tracked_names([("big.bin", 6 * 1024 * 1024)])), 1)
        self.assertEqual(publish.scan_tracked_names([("docs/screenshots/a.png", 200_000), ("assets/app_icon.ico", 372_000)]), [])

    def test_commits_must_be_signed_with_the_noreply_address(self):
        self.assertEqual(publish.scan_commit_emails(["44066733+REralph" + AT + "users.noreply.github.com"]), [])
        self.assertEqual(len(publish.scan_commit_emails([PERSONAL_EMAIL, PERSONAL_EMAIL])), 1)


class Versions(unittest.TestCase):
    def test_versions_parse_and_compare(self):
        self.assertEqual(publish.parse_version("v2.1.0"), (2, 1, 0))
        self.assertEqual(publish.parse_version("10.0.3"), (10, 0, 3))
        self.assertGreater(publish.parse_version("1.10.0"), publish.parse_version("1.9.9"))
        for bad in ("2.1", "two", "", "1.2.3.4"):
            with self.subTest(bad=bad), self.assertRaises(publish.PublishError):
                publish.parse_version(bad)

    def test_the_latest_version_ignores_tags_that_are_not_versions(self):
        self.assertEqual(publish.latest_version(["v1.0.0", "v1.2.0", "backup-2026", "v1.1.9"]), (1, 2, 0))
        self.assertIsNone(publish.latest_version([]))

    def test_notes_default_to_the_commit_titles(self):
        self.assertEqual(publish.notes_from_commits(["Add a thing", " Fix a bug ", ""]), "- Add a thing\n- Fix a bug")
        self.assertEqual(publish.notes_from_commits([]), "Maintenance update.")


@unittest.skipUnless(shutil.which("git"), "git is not installed")
class TheRealRepository(unittest.TestCase):
    def test_nothing_personal_is_tracked(self):
        self.assertEqual(publish.scan_repo(upstream=None), [], "the privacy scan found something in a tracked file")


if __name__ == "__main__":
    unittest.main()
