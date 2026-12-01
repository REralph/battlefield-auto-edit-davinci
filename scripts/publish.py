"""
scripts/publish.py
------------------
Publishes a finished, committed update to GitHub in one go -- and refuses to if anything is off:

    .venv\\Scripts\\python.exe scripts\\publish.py --version 2.1.0 --notes-file release_notes.md

  1. the branch is `main` and everything is committed
  2. the PRIVACY SCAN passes (no email addresses, personal Windows paths, recording file names, tokens or keys in any
     tracked file; nothing tracked that must stay local, such as config.json or calibration/; every unpushed commit is
     signed with the GitHub no-reply address)
  3. the whole test suite passes
  4. `git push`, a `vX.Y.Z` tag, and a GitHub release (notes from --notes-file, or the commit titles since the last tag)

Nothing is pushed until steps 1-3 have all passed. `--dry-run` stops after step 3; `--scrub-only` runs just step 2;
`--skip-tests` is for when the suite has just been run on this exact commit.
"""

from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
from typing import List, Optional, Sequence, Tuple

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# These two files contain the patterns themselves, so they are not scanned.
SELF_FILES = {"scripts/publish.py", "tests/test_publish.py"}

# The only addresses allowed to appear anywhere in the repo or its commits.
ALLOWED_EMAIL_DOMAINS = {"users.noreply.github.com", "noreply.github.com", "noreply.anthropic.com"}

# Things that live on this PC and must never be tracked (they are in .gitignore too -- this is the second lock).
NEVER_TRACKED = ("config.json", "app_log.txt", "crash_log.txt", "reference_codes.json")
NEVER_TRACKED_DIRS = ("calibration/", "output/", "calibration_backup_")
VIDEO_EXTENSIONS = (".mkv", ".mp4", ".mov", ".avi", ".webm", ".m4v")
MAX_TRACKED_BYTES = 5 * 1024 * 1024

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@([A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+)")
_WINDOWS_USER_PATH = re.compile(r"[A-Za-z]:[\\/]+Users[\\/]+([^\\/\"'\s<>|*?]+)", re.IGNORECASE)
# Folder names that are obviously stand-ins in examples and tests, not a real account.
PLACEHOLDER_USER_FOLDERS = {"me", "you", "yourname", "your-name", "username", "public", "example", "name"}
_UNIX_USER_PATH = re.compile(r"(?<![A-Za-z]:)(?<![\w.-])/(?:Users|home)/([A-Za-z0-9._-]+)/")   # not the C:/Users/... form
_RECORDING_NAME = re.compile(r"\b\d{4}-\d{2}-\d{2}[ _]\d{2}-\d{2}-\d{2}\.(?:mkv|mp4|mov|avi)\b", re.IGNORECASE)
_SECRETS = (
    (re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}"), "a GitHub token"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}"), "a GitHub token"),
    (re.compile(r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"), "a private key"),
    (re.compile(r"\bAKIA[0-9A-Z]{16}\b"), "an AWS key"),
    (re.compile(r"""(?i)\b(?:api[_-]?key|secret|password|passwd|token)\b\s*[:=]\s*['"][^'"\s]{12,}['"]"""), "a hard-coded secret"),
)
_VERSION = re.compile(r"^(\d+)\.(\d+)\.(\d+)$")


class PublishError(Exception):
    """Something stops the publish; the message says what, and nothing has been pushed."""


# ----------------------------------------------------------------------------------------------
# The privacy scan
# ----------------------------------------------------------------------------------------------
def scan_text(path: str, text: str) -> List[str]:
    """Problems found in one tracked text file (an empty list = clean)."""
    problems: List[str] = []
    for number, line in enumerate(text.splitlines(), start=1):
        for match in _EMAIL.finditer(line):
            if match.group(1).lower() not in ALLOWED_EMAIL_DOMAINS:
                problems.append(f"{path}:{number}: an email address ({match.group(0)})")
        for found in _WINDOWS_USER_PATH.finditer(line):
            if found.group(1).lower() not in PLACEHOLDER_USER_FOLDERS:
                problems.append(f"{path}:{number}: a personal Windows path ({found.group(0)})")
                break
        found = _UNIX_USER_PATH.search(line)
        if found and found.group(1).lower() not in PLACEHOLDER_USER_FOLDERS:
            problems.append(f"{path}:{number}: a personal folder path ({found.group(0)})")
        found = _RECORDING_NAME.search(line)
        if found:
            problems.append(f"{path}:{number}: a recording file name ({found.group(0)})")
        for pattern, what in _SECRETS:
            if pattern.search(line):
                problems.append(f"{path}:{number}: {what}")
                break                                   # one report per line, however many patterns it trips
    return problems


def scan_tracked_names(files: Sequence[Tuple[str, int]]) -> List[str]:
    """Problems with WHICH files are tracked: (repo-relative path, size in bytes) for each one."""
    problems: List[str] = []
    for path, size in files:
        name = path.replace("\\", "/")
        if os.path.basename(name) in NEVER_TRACKED or any(name.startswith(prefix) for prefix in NEVER_TRACKED_DIRS):
            problems.append(f"{path}: a local file that must never be committed")
        if name.lower().endswith(VIDEO_EXTENSIONS):
            problems.append(f"{path}: a video file")
        elif size > MAX_TRACKED_BYTES:
            problems.append(f"{path}: {size // (1024 * 1024)} MB is too big for the repo")
    return problems


def scan_commit_emails(emails: Sequence[str]) -> List[str]:
    return [
        f"an unpushed commit is signed with {email}, not the GitHub no-reply address"
        for email in sorted(set(emails))
        if email.split("@")[-1].lower() not in ALLOWED_EMAIL_DOMAINS
    ]


def _git(*args: str, cwd: str = ROOT) -> str:
    result = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if result.returncode != 0:
        raise PublishError(f"git {' '.join(args)} failed: {result.stderr.strip() or result.stdout.strip()}")
    return result.stdout


def scan_repo(root: str = ROOT, upstream: Optional[str] = "origin/main") -> List[str]:
    """The whole scan: every tracked file, the list of tracked names, and every commit not yet on `upstream`."""
    tracked = [line for line in _git("ls-files", cwd=root).splitlines() if line]
    problems: List[str] = []
    sizes: List[Tuple[str, int]] = []
    for path in tracked:
        full = os.path.join(root, path)
        if not os.path.isfile(full):
            continue
        sizes.append((path, os.path.getsize(full)))
        if path.replace("\\", "/") in SELF_FILES:
            continue
        try:
            with open(full, encoding="utf-8") as handle:
                text = handle.read()
        except (UnicodeDecodeError, OSError):
            continue                                   # a picture or other binary: nothing to read
        problems.extend(scan_text(path, text))
    problems.extend(scan_tracked_names(sizes))
    if upstream:
        try:
            unpushed = _git("log", f"{upstream}..HEAD", "--format=%ae%n%ce", cwd=root)
            problems.extend(scan_commit_emails([line for line in unpushed.splitlines() if line.strip()]))
        except PublishError:
            pass                                       # no such upstream yet (a brand-new repo): nothing to compare with
    return problems


# ----------------------------------------------------------------------------------------------
# Versions and notes
# ----------------------------------------------------------------------------------------------
def parse_version(text: str) -> Tuple[int, int, int]:
    match = _VERSION.match(text.strip().lstrip("v"))
    if not match:
        raise PublishError(f"'{text}' is not a version like 2.1.0")
    return int(match.group(1)), int(match.group(2)), int(match.group(3))


def latest_version(tags: Sequence[str]) -> Optional[Tuple[int, int, int]]:
    versions = []
    for tag in tags:
        try:
            versions.append(parse_version(tag))
        except PublishError:
            continue
    return max(versions) if versions else None


def notes_from_commits(subjects: Sequence[str]) -> str:
    lines = [f"- {subject.strip()}" for subject in subjects if subject.strip()]
    return "\n".join(lines) if lines else "Maintenance update."


# ----------------------------------------------------------------------------------------------
# Publishing
# ----------------------------------------------------------------------------------------------
def find_gh() -> str:
    found = shutil.which("gh") or r"C:\Program Files\GitHub CLI\gh.exe"
    if not os.path.isfile(found) and not shutil.which("gh"):
        raise PublishError("The GitHub command line (gh) was not found. Install it from https://cli.github.com and sign in.")
    return found


def repo_slug() -> str:
    url = _git("remote", "get-url", "origin").strip()
    match = re.search(r"github\.com[:/]+([^/]+)/([^/]+?)(?:\.git)?$", url)
    if not match:
        raise PublishError(f"origin ({url}) is not a GitHub repository")
    return f"{match.group(1)}/{match.group(2)}"


def _run(command: Sequence[str], what: str) -> None:
    print(f"... {what}", flush=True)
    result = subprocess.run(list(command), cwd=ROOT)
    if result.returncode != 0:
        raise PublishError(f"{what} failed (exit code {result.returncode})")


def publish(version: str, notes: Optional[str], skip_tests: bool, dry_run: bool) -> str:
    wanted = parse_version(version)
    tag = f"v{wanted[0]}.{wanted[1]}.{wanted[2]}"

    if _git("rev-parse", "--abbrev-ref", "HEAD").strip() != "main":
        raise PublishError("Publish from the main branch.")
    if _git("status", "--porcelain").strip():
        raise PublishError("There are uncommitted changes. Commit them first (git status shows which).")
    existing = [line for line in _git("tag", "--list", "v*").splitlines() if line]
    current = latest_version(existing)
    if current is not None and wanted <= current:
        raise PublishError(f"{tag} is not newer than the latest release (v{current[0]}.{current[1]}.{current[2]}).")

    print("... privacy scan", flush=True)
    problems = scan_repo()
    if problems:
        raise PublishError("The privacy scan found problems -- nothing was pushed:\n  " + "\n  ".join(problems))
    print("    clean")

    if not skip_tests:
        _run([sys.executable, "-m", "unittest", "discover", "-s", "tests", "-t", "."], "the whole test suite (about 12 minutes)")
    if dry_run:
        return f"Dry run finished: {tag} would be pushed and released."

    if notes is None:
        last = f"v{current[0]}.{current[1]}.{current[2]}" if current else None
        rng = f"{last}..HEAD" if last else "HEAD"
        notes = notes_from_commits(_git("log", rng, "--format=%s").splitlines())

    gh = find_gh()
    slug = repo_slug()
    _run(["git", "push", "origin", "main"], "pushing main")
    _run(["git", "tag", "-a", tag, "-m", f"BF5 Edit Tool {wanted[0]}.{wanted[1]}.{wanted[2]}"], f"tagging {tag}")
    _run(["git", "push", "origin", tag], f"pushing {tag}")
    with tempfile.NamedTemporaryFile("w", suffix=".md", delete=False, encoding="utf-8") as handle:
        handle.write(notes)
        notes_path = handle.name
    try:
        _run([gh, "release", "create", tag, "--repo", slug, "--title", f"BF5 Edit Tool {wanted[0]}.{wanted[1]}.{wanted[2]}",
              "--notes-file", notes_path, "--latest"], f"creating the GitHub release {tag}")
    finally:
        os.remove(notes_path)
    return f"Published {tag}: https://github.com/{slug}/releases/tag/{tag}"


def main(argv: Optional[Sequence[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Scan, test, push, tag and release.")
    parser.add_argument("--version", help="the new version, e.g. 2.1.0 (must be newer than the latest tag)")
    parser.add_argument("--notes-file", help="a Markdown file with the release notes (default: the commit titles since the last tag)")
    parser.add_argument("--skip-tests", action="store_true", help="the suite was just run on this exact commit")
    parser.add_argument("--dry-run", action="store_true", help="check everything, push nothing")
    parser.add_argument("--scrub-only", action="store_true", help="run only the privacy scan")
    args = parser.parse_args(argv)
    try:
        if args.scrub_only:
            problems = scan_repo()
            print("privacy scan: clean" if not problems else "privacy scan found problems:\n  " + "\n  ".join(problems))
            return 0 if not problems else 1
        if not args.version:
            parser.error("--version is required (or use --scrub-only)")
        notes = None
        if args.notes_file:
            with open(args.notes_file, encoding="utf-8") as handle:
                notes = handle.read()
        print(publish(args.version, notes, args.skip_tests, args.dry_run))
        return 0
    except PublishError as exc:
        print(f"STOPPED: {exc}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
