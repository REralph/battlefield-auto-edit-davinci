"""
core/log_report.py
---------------------
Turns app_log.txt (see core/app_log.py) into a short plain-text summary: how many sessions, which errors and
freezes happened (grouped, with counts), and how the app is actually being used. Run it with

    .venv\\Scripts\\python.exe -m core.log_report            # the current log (+ the previous one, if any)
    .venv\\Scripts\\python.exe -m core.log_report path.txt   # a specific file

It only reads; nothing is changed or sent anywhere.
"""

from __future__ import annotations

import os
import re
import sys
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from core import app_log

_RECORD = re.compile(r"^(\d{4}-\d\d-\d\d \d\d:\d\d:\d\d) \| (\w+)\s*\| ?(.*)$")
_FIELD = re.compile(r'(\w+)=("[^"]*"|\S+)')


@dataclass
class Record:
    stamp: str
    level: str
    head: str
    body: List[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n".join([self.head] + self.body)


def parse(text: str) -> List[Record]:
    records: List[Record] = []
    for line in text.splitlines():
        match = _RECORD.match(line)
        if match:
            records.append(Record(match.group(1), match.group(2), match.group(3)))
        elif records and line.startswith("    "):
            records[-1].body.append(line[4:])
    return records


def _fields(head: str) -> Dict[str, str]:
    return {key: value.strip('"') for key, value in _FIELD.findall(head)}


def _number(value: Optional[str]) -> Optional[float]:
    try:
        return float(value) if value is not None else None
    except ValueError:
        return None


def _normalise(text: str) -> str:
    """So the same problem groups together whatever the file name or number in it."""
    text = re.sub(r"[A-Za-z]:\\[^\s'\"]+", "<path>", text)
    text = re.sub(r"\d+(\.\d+)?", "N", text)
    return text.strip()[:140]


def _last_line(record: Record) -> str:
    for line in reversed(record.body):
        if line.strip():
            return line.strip()
    return record.head


def summarize(records: List[Record]) -> str:
    if not records:
        return "The log is empty: nothing has been recorded yet."
    out: List[str] = [f"LOG SUMMARY  ({records[0].stamp}  to  {records[-1].stamp}, {len(records)} records)", ""]

    # ---- sessions ----
    starts = [r for r in records if r.level == "SESSION" and r.head.startswith("start")]
    ends = [r for r in records if r.level == "SESSION" and r.head.startswith("end")]
    out.append(f"SESSIONS: {len(starts)} start(s), {len(ends)} clean exit(s)")
    if len(starts) > len(ends):
        out.append(f"  {len(starts) - len(ends)} session(s) did not end cleanly (crash, forced close, or still running)")

    # ---- errors ----
    errors = [r for r in records if r.level == "ERROR"]
    groups: Dict[str, List[Record]] = defaultdict(list)
    for record in errors:
        groups[_normalise(record.head if record.head not in ("Uncaught exception",) else _last_line(record))].append(record)
    out += ["", f"ERRORS: {len(errors)} in {len(groups)} kind(s)"]
    for key, items in sorted(groups.items(), key=lambda kv: -len(kv[1]))[:12]:
        out.append(f"  x{len(items):<3} {items[0].head[:110]}")
        out.append(f"       last line: {_last_line(items[-1])[:110]}   (first {items[0].stamp}, last {items[-1].stamp})")

    # ---- freezes ----
    freezes = [r for r in records if r.level == "WARNING" and r.head.startswith("FREEZE")]
    back = [_number(re.search(r"after ([\d.]+) s", r.head).group(1)) for r in records
            if r.level == "INFO" and r.head.startswith("UI responsive again") and re.search(r"after ([\d.]+) s", r.head)]
    out += ["", f"FREEZES: {len(freezes)} recorded"]
    if back:
        out.append(f"  frozen for {min(back):.1f}-{max(back):.1f} s (average {sum(back) / len(back):.1f} s)")
    stuck_in = Counter(_last_line(r) for r in freezes)
    for line, count in stuck_in.most_common(5):
        out.append(f"  x{count} stuck in: {line[:110]}")

    # ---- other warnings ----
    warnings = Counter(r.head[:110] for r in records if r.level == "WARNING" and not r.head.startswith("FREEZE"))
    if warnings:
        out += ["", "WARNINGS:"]
        out += [f"  x{count} {text}" for text, count in warnings.most_common(8)]

    # ---- usage ----
    events = [r for r in records if r.level == "EVENT"]
    names = Counter(r.head.split()[0] for r in events)
    out += ["", f"USAGE: {len(events)} event(s)"]
    out += [f"  {name:<26} x{count}" for name, count in sorted(names.items())]

    finishes = [_fields(r.head) for r in events if r.head.startswith("analysis.finish")]
    if finishes:
        secs = [_number(f.get("seconds")) for f in finishes if _number(f.get("seconds"))]
        kills = [_number(f.get("events")) for f in finishes if _number(f.get("events")) is not None]
        if secs:
            out.append(f"  analysis: {len(finishes)} run(s), average {sum(secs) / len(secs):.0f} s, longest {max(secs):.0f} s")
        if kills:
            out.append(f"  kills found per run: average {sum(kills) / len(kills):.1f}")
    pages = Counter(r.head.split(" ", 1)[1] for r in events if r.head.startswith("page ") and " " in r.head)
    if pages:
        out.append("  pages opened: " + ", ".join(f"{name} x{count}" for name, count in pages.most_common()))
    settings = Counter(_fields(r.head).get("key", "?") for r in events if r.head.startswith("setting.changed"))
    if settings:
        out.append("  settings changed: " + ", ".join(f"{name} x{count}" for name, count in settings.most_common()))

    # ---- things worth a second look (simple rules; the real reading is done by a person) ----
    notes: List[str] = []
    cancelled = names.get("analysis.cancel", 0)
    if cancelled:
        notes.append(f"{cancelled} analysis run(s) were cancelled -- were they too slow, or started by mistake?")
    if names.get("edit.plan") and not names.get("edit.accept"):
        notes.append("EDIT plans were found but never accepted -- is something in the plan putting you off?")
    if names.get("edit.accept") and not (names.get("edit.create") or names.get("edit.render")):
        notes.append("cuts were accepted but no timeline or video was ever made from them")
    if names.get("resolve.send.fail"):
        notes.append(f"{names['resolve.send.fail']} send(s) to Resolve failed")
    if pages.get("CALIBRATION") and not names.get("calibration.saved"):
        notes.append("the calibration page was opened but calibration was never saved")
    if len(starts) > len(ends) + 1:
        notes.append("several sessions ended without a clean exit")
    if notes:
        out += ["", "WORTH A LOOK:"] + [f"  - {note}" for note in notes]
    return "\n".join(out)


def read_logs(paths: Optional[List[str]] = None) -> List[Record]:
    if not paths:
        current = app_log.APP_LOG_PATH
        previous = os.path.splitext(current)[0] + ".previous" + os.path.splitext(current)[1]
        paths = [p for p in (previous, current) if os.path.isfile(p)]
    text = ""
    for path in paths:
        try:
            with open(path, encoding="utf-8", errors="replace") as handle:
                text += handle.read() + "\n"
        except OSError:
            continue
    return parse(text)


def main(argv: Optional[List[str]] = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    print(summarize(read_logs(args or None)))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
