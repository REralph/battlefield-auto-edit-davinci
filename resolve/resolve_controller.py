"""
resolve/resolve_controller.py
-------------------------------
All communication with DaVinci Resolve goes through this module, using
Blackmagic's official Python scripting API (DaVinciResolveScript). No
keyboard-simulation fallback is used -- if the API isn't reachable, we
raise a clear, specific error instead of faking input.

Resolve's scripting module isn't a pip package -- it ships inside the
Resolve installation itself. See the README's "DaVinci Resolve Scripting
Setup" section for the one-time setup on Windows.
"""

from __future__ import annotations

import glob
import json
import os
import subprocess
import sys
import time
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

from data.detection import Event

_DEFAULT_RESOLVE_SCRIPT_API = r"C:\ProgramData\Blackmagic Design\DaVinci Resolve\Support\Developer\Scripting"
_DEFAULT_RESOLVE_SCRIPT_LIB = r"C:\Program Files\Blackmagic Design\DaVinci Resolve\fusionscript.dll"


class ResolveConnectionError(Exception):
    """Raised whenever Resolve, a project, or a timeline can't be reached."""


@dataclass
class ResolveStatus:
    """
    Granular connection state used to drive the ● status dot and to decide
    whether SEND TO RESOLVE is safe to click. `connected` is the single
    boolean the header dot cares about; `detail` is the human-readable
    reason, surfaced verbatim in error dialogs.
    """
    connected: bool
    detail: str
    project_name: Optional[str] = None
    timeline_name: Optional[str] = None


def _ensure_scripting_module_on_path() -> None:
    api_path = os.environ.get("RESOLVE_SCRIPT_API", _DEFAULT_RESOLVE_SCRIPT_API)
    lib_path = os.environ.get("RESOLVE_SCRIPT_LIB", _DEFAULT_RESOLVE_SCRIPT_LIB)
    os.environ.setdefault("RESOLVE_SCRIPT_API", api_path)
    os.environ.setdefault("RESOLVE_SCRIPT_LIB", lib_path)

    modules_path = os.path.join(api_path, "Modules")
    if modules_path not in sys.path and os.path.isdir(modules_path):
        sys.path.append(modules_path)


def get_resolve():
    """Connect to a currently running DaVinci Resolve instance."""
    try:
        import DaVinciResolveScript as dvr_script  # type: ignore
    except ImportError:
        _ensure_scripting_module_on_path()
        try:
            import DaVinciResolveScript as dvr_script  # type: ignore
        except ImportError as exc:
            raise ResolveConnectionError(
                "Could not load DaVinci Resolve's scripting module. Make sure Resolve is "
                "installed and 'External scripting using' is set to Local "
                "(Preferences > System > General). See the README for details."
            ) from exc

    resolve = dvr_script.scriptapp("Resolve")
    if resolve is None:
        raise ResolveConnectionError(
            "DaVinci Resolve does not appear to be running. Please open DaVinci Resolve first."
        )
    return resolve


def get_current_project(resolve):
    project_manager = resolve.GetProjectManager()
    project = project_manager.GetCurrentProject() if project_manager else None
    if project is None:
        raise ResolveConnectionError(
            "No project is currently open in DaVinci Resolve. Please open a project first."
        )
    return project


def get_current_timeline(project):
    timeline = project.GetCurrentTimeline()
    if timeline is None:
        raise ResolveConnectionError(
            "No timeline is currently open. Please open (or create) a timeline "
            "containing your gameplay clip first."
        )
    return timeline


def check_connection_status() -> ResolveStatus:
    """
    Full connection check used by the header's ● indicator and by
    SEND TO RESOLVE's pre-flight validation: Resolve running -> project open
    -> timeline open, each step checked explicitly and never raising.
    """
    if _resolve_process_state() is False:
        # scriptapp() is native code that blocks for about 4 seconds WITH Python's GIL held when Resolve is not
        # running, which freezes the whole window (this check runs every 20 s on a worker thread). Looking for the
        # process first costs a fraction of a second and releases the GIL, so only ask Resolve when it is there.
        return ResolveStatus(
            connected=False, detail="DaVinci Resolve does not appear to be running. Please open DaVinci Resolve first."
        )
    try:
        resolve = get_resolve()
    except ResolveConnectionError as exc:
        return ResolveStatus(connected=False, detail=str(exc))

    try:
        project = get_current_project(resolve)
    except ResolveConnectionError as exc:
        return ResolveStatus(connected=False, detail=str(exc))

    try:
        timeline = get_current_timeline(project)
    except ResolveConnectionError as exc:
        return ResolveStatus(connected=False, detail=str(exc))

    return ResolveStatus(
        connected=True,
        detail=f"Connected — '{project.GetName()}' / '{timeline.GetName()}'",
        project_name=project.GetName(),
        timeline_name=timeline.GetName(),
    )


_PROBE_TIMEOUT_SECONDS = 45.0


def check_connection_status_apart() -> Optional[ResolveStatus]:
    """check_connection_status() in a process of its own, for the check the app repeats in the background. Resolve's
    scripting calls hold Python's lock while they wait, so asking a busy Resolve from inside the app froze the whole
    window (once for over two minutes). None = no answer in time, so Resolve is busy: what was shown still stands."""
    if _resolve_process_state() is False:
        return ResolveStatus(
            connected=False, detail="DaVinci Resolve does not appear to be running. Please open DaVinci Resolve first."
        )
    python = os.path.join(os.path.dirname(sys.executable), "python.exe")     # the app itself runs under pythonw
    try:
        result = subprocess.run(
            [python if os.path.isfile(python) else sys.executable, "-m", "resolve.status_probe"],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))), capture_output=True, text=True,
            timeout=_PROBE_TIMEOUT_SECONDS, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except subprocess.TimeoutExpired:
        return None
    try:
        return ResolveStatus(**json.loads(result.stdout.strip().splitlines()[-1]))
    except (ValueError, TypeError, IndexError):
        said = (result.stderr or "").strip().splitlines()
        return ResolveStatus(connected=False, detail=f"Could not check DaVinci Resolve. {said[-1] if said else ''}".strip())


def _resolve_process_state() -> Optional[bool]:
    """True / False = Resolve.exe is / is not running; None = it could not be checked (then callers carry on as if
    it might be). No console window flashes up, even when the app itself has none."""
    try:
        result = subprocess.run(
            ["tasklist", "/FI", "IMAGENAME eq Resolve.exe", "/NH"],
            capture_output=True, text=True, timeout=5, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except Exception:  # noqa: BLE001 - can't verify -> unknown, never crash a status check
        return None
    if result.returncode != 0:
        return None
    return "Resolve.exe" in result.stdout


def _is_resolve_process_running() -> bool:
    """
    Whether Resolve.exe is running at all, independent of whether its scripting API can be
    reached -- distinguishes "Resolve isn't open" from "Resolve is open but can't be scripted"
    (e.g. the free edition, which has no scripting API regardless of any code here).
    """
    return _resolve_process_state() is True


def _load_scripting_module():
    """The DaVinciResolveScript import, isolated from scriptapp() so a diagnostic can tell
    'the module couldn't even be imported' apart from 'it imported but returned nothing'."""
    try:
        import DaVinciResolveScript as dvr_script  # type: ignore
        return dvr_script
    except ImportError:
        _ensure_scripting_module_on_path()
        try:
            import DaVinciResolveScript as dvr_script  # type: ignore
            return dvr_script
        except ImportError as exc:
            raise ResolveConnectionError(
                "Could not load DaVinci Resolve's scripting module (DaVinciResolveScript). "
                "Make sure Resolve is installed and RESOLVE_SCRIPT_API/RESOLVE_SCRIPT_LIB "
                "point to a valid installation."
            ) from exc


@dataclass
class ConnectionStepResult:
    """One row of the TEST RESOLVE CONNECTION checklist -- unlike DiagnosticStep above, this
    breaks 'obtain Resolve' itself into distinct, individually-diagnosable sub-steps."""
    label: str
    passed: bool
    detail: str = ""


@dataclass
class FullDiagnostic:
    steps: List[ConnectionStepResult] = field(default_factory=list)
    connected: bool = False
    project_name: Optional[str] = None
    timeline_name: Optional[str] = None

    @property
    def first_failure(self) -> Optional[ConnectionStepResult]:
        return next((s for s in self.steps if not s.passed), None)


def run_full_diagnostic(on_step: Optional[Callable[[ConnectionStepResult], None]] = None) -> FullDiagnostic:
    """
    RECONNECT TO RESOLVE / TEST RESOLVE CONNECTION: walks the full chain --
        Resolve running -> scripting API loadable -> Resolve instance -> project -> timeline
        -> a harmless read-only bookmark-capability check
    -- stopping at (and clearly reporting) the exact first stage that fails, instead of one
    generic "Resolve connection failed" message. Never raises; every failure mode is reported
    as a normal (non-exceptional) result so the UI can display it directly.

    `on_step`, if given, is called once per stage the moment that stage's result is known
    (not just once at the very end), so a caller running this on a background thread can
    drive a live, progressive "CONNECTING..." display instead of a single dump after the
    whole chain finishes.
    """
    diag = FullDiagnostic()

    def record(step: ConnectionStepResult) -> None:
        diag.steps.append(step)
        if on_step is not None:
            on_step(step)

    process_running = _is_resolve_process_running()
    record(ConnectionStepResult(
        "DaVinci Resolve running", process_running,
        "" if process_running else "No running DaVinci Resolve process was found. Please open DaVinci Resolve.",
    ))
    if not process_running:
        return diag

    try:
        dvr_script = _load_scripting_module()
        record(ConnectionStepResult("Resolve API available", True))
    except ResolveConnectionError as exc:
        record(ConnectionStepResult("Resolve API available", False, str(exc)))
        return diag

    resolve = dvr_script.scriptapp("Resolve")
    if resolve is None:
        record(ConnectionStepResult(
            "Resolve instance", False,
            "DaVinci Resolve is running and its scripting module loaded, but scriptapp(\"Resolve\") "
            "returned nothing. This almost always means one of two things: (1) this is the FREE "
            "edition of DaVinci Resolve, which has no scripting API at all, regardless of any app "
            "configuration -- check Help > About DaVinci Resolve to see whether it says \"DaVinci "
            "Resolve\" or \"DaVinci Resolve Studio\"; or (2) Preferences > System > General > "
            "\"External scripting using\" is set to None instead of Local.",
        ))
        return diag
    record(ConnectionStepResult("Resolve instance", True))

    try:
        project = get_current_project(resolve)
        record(ConnectionStepResult("Project", True, project.GetName()))
        diag.project_name = project.GetName()
    except ResolveConnectionError as exc:
        record(ConnectionStepResult("Project", False, str(exc)))
        return diag

    try:
        timeline = get_current_timeline(project)
        record(ConnectionStepResult("Timeline", True, timeline.GetName()))
        diag.timeline_name = timeline.GetName()
    except ResolveConnectionError as exc:
        record(ConnectionStepResult("Timeline", False, str(exc)))
        return diag

    # Read-only: exercises the same API surface AddMarker() depends on without mutating anything.
    try:
        timeline.GetMarkers()
        record(ConnectionStepResult("Bookmark access", True))
    except Exception as exc:  # noqa: BLE001 - surface whatever Resolve's API actually raised
        record(ConnectionStepResult("Bookmark access", False, f"GetMarkers() failed: {exc}"))
        return diag

    diag.connected = True
    return diag


def create_test_bookmark() -> ConnectionStepResult:
    """
    TEST BOOKMARK: adds one real, clearly-labelled marker to the current timeline to prove
    marker creation genuinely works end-to-end -- the same AddMarker() call
    add_markers_from_detections() depends on -- without touching any of the user's own
    markers. Kept separate from run_full_diagnostic()'s read-only "Bookmark access" check
    (GetMarkers()) since a real write can fail in ways a read never would.
    """
    try:
        resolve = get_resolve()
        project = get_current_project(resolve)
        timeline = get_current_timeline(project)
    except ResolveConnectionError as exc:
        return ConnectionStepResult("Test bookmark", False, str(exc))

    fps = _get_timeline_frame_rate(project, timeline)
    label = "BF5 EDIT TOOL — CONNECTION TEST"
    note = "Created by BF5 Edit Tool's TEST BOOKMARK button to confirm marker creation works. Safe to delete."

    # AddMarker()'s frameId is an OFFSET from the timeline's own start (0 = first frame of the
    # timeline) -- confirmed against Resolve's own shipped scripting README, which describes
    # GetMarkers() results as "timeline offset" positions. GetStartFrame() must NOT be added
    # here: it returns the timeline's start frame in its own timecode numbering (often a large
    # non-zero number, e.g. from a 01:00:00:00 start timecode), and adding it on top placed
    # every marker that many frames past where it was meant to be -- often far outside the
    # timeline's actual edited content entirely, which is why a "successful" test marker was
    # never visible in Resolve.
    #
    # AddMarker() fails outright if a marker already exists at the exact frame -- try a
    # handful of nearby positions so one stray existing marker can't make a working
    # connection look broken.
    for offset_seconds in (1.0, 2.0, 3.0, 4.0, 5.0):
        frame_id = int(round(offset_seconds * fps))
        if timeline.AddMarker(frame_id, "Purple", label, note, 1):
            return ConnectionStepResult(
                "Test bookmark", True,
                f"Marker added at frame {frame_id} on '{project.GetName()}' / '{timeline.GetName()}'. "
                f"Look for a purple marker labelled \"{label}\" -- safe to delete.",
            )

    return ConnectionStepResult(
        "Test bookmark", False,
        "AddMarker() returned False at every position tried -- a marker may already exist there, "
        "or the timeline may be locked.",
    )


def _get_timeline_frame_rate(project, timeline) -> float:
    try:
        return float(project.GetSetting("timelineFrameRate"))
    except (TypeError, ValueError):
        return float(timeline.GetSetting("timelineFrameRate") or 30.0)


@dataclass
class MarkerSendResult:
    """
    Result of add_markers_from_detections() -- `created` reflects a genuine post-write
    re-read of the timeline via GetMarkers(), not just what each AddMarker() call claimed to
    have done. Never report success to the user from anything less than this: a call can
    return True while Resolve silently fails to persist the marker, or vice versa.
    `already_present` counts events whose identical marker was already on the timeline (an earlier
    send of the same events), which are left alone rather than duplicated. `nudged` counts markers
    moved forward by a few frames because their exact frame already held a different marker.
    `verification_error` is a distinct state from a real mismatch -- it means the send itself
    may have worked but the re-read to confirm it failed, which must not be shown as "N
    markers failed" (that would blame markers that were probably fine).
    """
    total: int
    created: int
    failed_events: List[Tuple[Event, int]] = field(default_factory=list)  # (event, frame_id)
    verification_error: Optional[str] = None
    already_present: int = 0
    nudged: int = 0

    @property
    def all_created(self) -> bool:
        return self.verification_error is None and not self.failed_events and self.created + self.already_present == self.total


# Resolve allows one marker per frame. When an event's frame is already taken by a different marker
# (or two events in one send land on the same frame, e.g. a negative bookmark adjustment clamping
# several early events to frame 0) the marker is moved forward to the next free frame, up to this far.
MAX_NUDGE_FRAMES = 30


def _frame_key(key) -> Optional[int]:
    """Resolve's own docs don't promise the key type of GetMarkers() across versions."""
    try:
        return int(key)
    except (TypeError, ValueError):
        return None


def _markers_by_frame(markers) -> dict:
    by_frame = {}
    for key, value in (markers or {}).items():
        frame = _frame_key(key)
        if frame is not None:
            by_frame[frame] = value if isinstance(value, dict) else {}
    return by_frame


def compute_marker_timestamp(event: Event, bookmark_adjustment_seconds: float = 0.0) -> float:
    """
    The actual position (in source-video seconds) a marker for this event will be created at --
    shared by the SEND TO RESOLVE preview dialog, CALIBRATE's TEST button, and
    add_markers_from_detections() itself, so no preview can ever drift from what's actually sent.

    `bookmark_adjustment_seconds` is the single, signed, calibrated adjustment (default 0.0 --
    use the detected bookmark exactly): positive moves the marker later, negative moves it
    earlier. Applied against the event's own bookmark time and never allowed to go negative
    (clamped to the source video's own start, per spec: "do not create a negative timestamp").
    """
    return max(0.0, event.bookmark_seconds + bookmark_adjustment_seconds)


def add_markers_from_detections(
    timeline,
    project,
    events: List[Event],
    marker_name: str,
    marker_color: str,
    bookmark_adjustment_seconds: float = 0.0,
) -> MarkerSendResult:
    """
    Add one marker per event onto the given timeline (a multi-kill event
    still gets exactly one marker, per spec item 9 -- the note records how
    many skulls and what colours were involved), then verify every one of
    them actually landed by re-reading the timeline's real marker list.

    Position: AddMarker()'s frameId is an OFFSET from the timeline's own start (0 = first
    frame of the timeline), per Resolve's shipped scripting README -- NOT GetStartFrame()'s
    absolute timecode-based frame number. See compute_marker_timestamp() for exactly how each
    event's source-video timestamp is turned into that position, including the calibrated
    `bookmark_adjustment_seconds` (never permanently altering the event's own stored bookmark --
    this is applied fresh on every send, so sending again after recalibrating it just works).
    GetStartFrame() is deliberately NOT added: doing so previously placed every marker that many
    frames past where it belonged (often far outside the timeline's actual edited content), which
    is why TEST BOOKMARK could report success while the marker was nowhere to be found in Resolve.

    Success is decided by re-reading the timeline, never by AddMarker()'s return value, and never
    by "a marker exists at that frame" alone: a frame that already held a marker before this send
    would otherwise make a failed AddMarker() look like a success. See MarkerSendResult.
    """
    fps = _get_timeline_frame_rate(project, timeline)

    try:
        before = _markers_by_frame(timeline.GetMarkers())
    except Exception:  # noqa: BLE001 - can't see existing markers; proceed and let the re-read decide
        before = {}
    taken = set(before)
    claimed = set()  # existing markers already accounted for by an event of this send

    planned: List[Tuple[Event, int, str, bool]] = []  # (event, frame_id, label, already_there)
    nudged = 0
    for event in events:
        adjusted_seconds = compute_marker_timestamp(event, bookmark_adjustment_seconds)
        wanted_frame = int(round(adjusted_seconds * fps))

        # e.g. "KILL — 3 SKULLS" -- the marker's own label shows the skull count directly on
        # the timeline, not just in its note (spec item 9).
        skull_noun = "SKULL" if event.skull_count == 1 else "SKULLS"
        marker_label = f"{marker_name.upper()} — {event.skull_count} {skull_noun}"

        existing = before.get(wanted_frame)
        if existing is not None and existing.get("name") == marker_label and wanted_frame not in claimed:
            claimed.add(wanted_frame)  # one existing marker can only stand in for one event
            planned.append((event, wanted_frame, marker_label, True))  # an earlier send of this same marker
            continue

        frame_id = wanted_frame
        while frame_id in taken and frame_id - wanted_frame <= MAX_NUDGE_FRAMES:
            frame_id += 1
        if frame_id != wanted_frame:
            nudged += 1
        taken.add(frame_id)
        planned.append((event, frame_id, marker_label, False))

    for event, frame_id, marker_label, already_there in planned:
        if already_there:
            continue
        note = (
            f"Event: {event.event_number}\n"
            f"Skulls: {event.skull_count}\n"
            f"Colours: {', '.join(event.colors)}\n"
            f"Confidence: {event.confidence_percent}%"
        )
        timeline.AddMarker(
            frame_id,       # frameId: position on the timeline, in frames
            marker_color,   # color, e.g. "Red"
            marker_label,   # name, e.g. "KILL — 3 SKULLS"
            note,           # note: event number, skull count, colours, confidence
            1,              # duration: 1 frame
        )

    try:
        after = _markers_by_frame(timeline.GetMarkers())
    except Exception as exc:  # noqa: BLE001 - "sent but unverified" is a real, distinct state
        return MarkerSendResult(total=len(events), created=0, verification_error=str(exc), nudged=nudged)

    created = already_present = 0
    failed_events: List[Tuple[Event, int]] = []
    for event, frame_id, marker_label, already_there in planned:
        if already_there:
            already_present += 1
        elif frame_id in after and frame_id not in before:
            created += 1
        else:
            failed_events.append((event, frame_id))

    return MarkerSendResult(
        total=len(events), created=created, failed_events=failed_events,
        already_present=already_present, nudged=nudged,
    )


class ResolveCutError(Exception):
    """A cut timeline could not be built; the message says why in plain words."""


@dataclass
class CutTimelineResult:
    """Outcome of create_cut_timeline(). `placed_frames` / `placed_clips` come from re-reading the NEW
    timeline after it was built (never from what the build calls claimed), exactly like marker sending."""
    timeline_name: str
    expected_clips: int
    expected_frames: int
    placed_clips: Optional[int] = None
    placed_frames: Optional[int] = None
    verification_error: Optional[str] = None
    timeline: object = field(default=None, repr=False, compare=False)   # the new Resolve timeline (to render next)
    quiet_pieces: int = 0                                                # pieces that should have been coloured ...
    coloured: int = 0                                                    # ... and how many Resolve really coloured
    added_to_media_pool: bool = False                                    # the recording was not in Resolve until now
    frame_rates: Optional[Tuple[float, float]] = None                    # (recording, new timeline) fps, if they differ

    @property
    def verified(self) -> bool:
        return (
            self.verification_error is None and self.placed_clips == self.expected_clips
            and self.placed_frames == self.expected_frames
        )

    @property
    def frame_difference(self) -> Optional[int]:
        """Placed minus planned frames (None if the timeline couldn't be re-read)."""
        if self.placed_frames is None:
            return None
        return self.placed_frames - self.expected_frames

    @property
    def off_by_about_one_frame_per_clip(self) -> bool:
        """All planned clips are there and the total is out by no more than one frame per clip -- the
        signature of Resolve treating a clip's end frame as inclusive vs exclusive, invisible in the edit."""
        difference = self.frame_difference
        return (
            difference is not None and self.placed_clips == self.expected_clips
            and 0 < abs(difference) <= self.expected_clips
        )


def _same_file(first: str, second: str) -> bool:
    try:
        return os.path.normcase(os.path.abspath(first)) == os.path.normcase(os.path.abspath(second))
    except (TypeError, ValueError):
        return False


def find_source_media_item(project, timeline, source_path: str):
    """The Media Pool item for the recording at `source_path`: first among the clips already on the
    current timeline (the usual case; `timeline` may be None), then anywhere in the Media Pool. None if it isn't
    in Resolve."""
    try:
        tracks = int(timeline.GetTrackCount("video")) if timeline is not None else 0
        for track in range(1, tracks + 1):
            for item in timeline.GetItemListInTrack("video", track) or []:
                pool_item = item.GetMediaPoolItem()
                if pool_item is not None and _same_file(pool_item.GetClipProperty("File Path") or "", source_path):
                    return pool_item
    except Exception:  # noqa: BLE001 - fall through to the Media Pool search
        pass
    media_pool = project.GetMediaPool()
    pending = [media_pool.GetRootFolder()]
    while pending:
        folder = pending.pop()
        for clip in folder.GetClipList() or []:
            if _same_file(clip.GetClipProperty("File Path") or "", source_path):
                return clip
        pending.extend(folder.GetSubFolderList() or [])
    return None


def import_source_media_item(project, source_path: str):
    """Adds the recording at `source_path` to the Media Pool (into the folder that is open there) and returns its
    item. Only for a recording find_source_media_item() did not find, so nothing is added twice. Raises
    ResolveCutError, in plain words, if the file is gone or Resolve will not take it."""
    path = os.path.normpath(os.path.abspath(source_path))
    name = os.path.basename(path)
    if not os.path.isfile(path):
        raise ResolveCutError(
            f"\"{name}\" is no longer at {path}, so it could not be added to the Media Pool. Upload the recording again."
        )
    try:
        added = [clip for clip in (project.GetMediaPool().ImportMedia([path]) or []) if clip is not None]
    except Exception as exc:  # noqa: BLE001 - whatever Resolve raised, said in the message
        raise ResolveCutError(f"Resolve could not add \"{name}\" to the Media Pool: {exc}") from exc
    item = next((clip for clip in added if _same_file(clip.GetClipProperty("File Path") or "", path)), None)
    if item is None and len(added) == 1:
        item = added[0]                              # what Resolve made from that one path, however it spells it
    if item is None:
        raise ResolveCutError(
            f"Resolve would not add \"{name}\" to the Media Pool. Check that Resolve can open the file -- an MKV may "
            "need turning into an MP4 first (in OBS: File > Remux Recordings)."
        )
    return item


def _frame_rate_mismatch(item, timeline) -> Optional[Tuple[float, float]]:
    """(recording fps, timeline fps) when the new timeline does not run at the recording's rate -- which happens in a
    project set up for another rate. None if they match or either can't be read."""
    try:
        recording = float(item.GetClipProperty("FPS"))
        built = float(timeline.GetSetting("timelineFrameRate"))
    except Exception:  # noqa: BLE001 - only used for a warning
        return None
    return (recording, built) if recording > 0 and built > 0 and abs(recording - built) > 0.05 else None


QUIET_CLIP_COLOUR = "Orange"       # one of Resolve's clip colours: the quiet pieces of a split-only timeline


def _track_count(timeline, kind: str) -> int:
    """How many tracks of `kind` the timeline has (at least 1: a timeline that will not say is read at track 1)."""
    try:
        return max(1, int(timeline.GetTrackCount(kind)))
    except Exception:  # noqa: BLE001
        return 1


def _colour_pieces(timeline, highlight: List[bool], colour: str) -> int:
    """Colours the flagged video pieces (and their sound, on every audio track) so they are easy to pick out and
    delete. Best effort: returns how many video pieces Resolve accepted."""
    coloured = 0
    for kind in ("video", "audio"):
        for track in range(1, _track_count(timeline, kind) + 1):
            try:
                items = timeline.GetItemListInTrack(kind, track) or []
            except Exception:  # noqa: BLE001 - colouring is a convenience; the cuts are already there
                continue
            for item, flagged in zip(items, highlight):
                if not flagged:
                    continue
                try:
                    accepted = bool(item.SetClipColor(colour))
                except Exception:  # noqa: BLE001
                    accepted = False
                if accepted and kind == "video":
                    coloured += 1
    return coloured


def _placed_clips(timeline) -> int:
    """How many pieces the timeline's first video track holds right now (0 if Resolve will not say)."""
    try:
        return len(timeline.GetItemListInTrack("video", 1) or [])
    except Exception:  # noqa: BLE001
        return 0


def create_cut_timeline(
    project, timeline, source_path: str, segments: List[Tuple[int, int]], name: str,
    highlight: Optional[List[bool]] = None,
) -> CutTimelineResult:
    """Builds a NEW timeline from stretches of the recording at `source_path`: only the kept ones, or -- split-only --
    every piece of the recording in order, with `highlight` marking the quiet ones to colour for deleting by hand.

    `segments` are inclusive (first_frame, last_frame) pairs of source-clip frames, in order. The user's
    existing timeline (`timeline`, None if there is none) is never touched -- the cut is a separate timeline beside
    it, so a bad cut costs nothing. A recording that is not in Resolve yet is added to the Media Pool first.
    Picture and sound come along together. Afterwards the new timeline is re-read and the result says how many
    clips/frames are really there.
    """
    if not segments:
        raise ResolveCutError("There is nothing to keep -- every cut was switched off or the plan is empty.")
    item = find_source_media_item(project, timeline, source_path)
    added = item is None
    if added:
        item = import_source_media_item(project, source_path)

    # Never ask for frames past the end of the clip Resolve actually holds.
    segments = list(segments)
    flags = list(highlight) if highlight is not None else None
    try:
        available = int(float(item.GetClipProperty("Frames")))
    except (TypeError, ValueError):
        available = None
    if available:
        inside = [index for index, (a, _b) in enumerate(segments) if a <= available - 1]
        segments = [(segments[i][0], min(segments[i][1], available - 1)) for i in inside]
        if flags is not None:
            flags = [flags[i] for i in inside]
        if not segments:
            raise ResolveCutError("The planned cuts are outside the clip Resolve holds -- is it the same recording?")

    # Resolve's `endFrame` is EXCLUSIVE (found by building a timeline in Resolve 21): asking for (0, 599) places 599
    # frames and leaves frame 599 out, so every piece is asked for up to last-frame + 1 to keep it exact and the
    # pieces of a split timeline meeting end to end.
    clip_infos = [{"mediaPoolItem": item, "startFrame": int(a), "endFrame": int(b) + 1} for a, b in segments]
    expected_frames = sum(b - a + 1 for a, b in segments)
    media_pool = project.GetMediaPool()

    # An empty timeline, then every piece appended. CreateTimelineFromClips(name, pieces) is NOT used: given several
    # pieces of the same recording, Resolve 21 builds the timeline from the first piece alone.
    new_timeline, used_name = None, name
    for attempt in range(1, 30):                       # a timeline with that name may exist already
        new_timeline = media_pool.CreateEmptyTimeline(used_name)
        if new_timeline is not None:
            break
        used_name = f"{name} ({attempt + 1})"
    if new_timeline is None:
        raise ResolveCutError("Resolve would not create a new timeline for the cut.")
    try:
        project.SetCurrentTimeline(new_timeline)       # so it is the one on screen (and the one a render would use)
    except Exception:  # noqa: BLE001 - render_timeline_to_file() switches to it again itself
        pass
    if not media_pool.AppendToTimeline(clip_infos):
        raise ResolveCutError("Resolve created the timeline but would not add the clips to it.")
    placed = _placed_clips(new_timeline)
    if 0 < placed < len(clip_infos):                   # Resolve took only some of them: add the rest one at a time
        for info in clip_infos[placed:]:
            media_pool.AppendToTimeline([info])

    result = CutTimelineResult(
        used_name, expected_clips=len(segments), expected_frames=expected_frames, timeline=new_timeline,
        added_to_media_pool=added, frame_rates=_frame_rate_mismatch(item, new_timeline),
    )
    if flags is not None:
        result.quiet_pieces = sum(1 for flag in flags if flag)
        result.coloured = _colour_pieces(new_timeline, flags, QUIET_CLIP_COLOUR)
    try:
        placed = new_timeline.GetItemListInTrack("video", 1) or []
        result.placed_clips = len(placed)
        result.placed_frames = sum(int(clip.GetDuration()) for clip in placed)
    except Exception as exc:  # noqa: BLE001 - "built but unverified" is a real, distinct state
        result.verification_error = str(exc)
    return result


def find_timeline_by_name(project, name: str):
    """The project's timeline called `name` (Resolve numbers timelines from 1), or None."""
    try:
        for index in range(1, int(project.GetTimelineCount()) + 1):
            timeline = project.GetTimelineByIndex(index)
            if timeline is not None and timeline.GetName() == name:
                return timeline
    except Exception:  # noqa: BLE001 - treated as "not found"
        pass
    return None


# ----------------------------------------------------------------------
# Rendering a timeline to a video file (through Resolve's Deliver queue)
# ----------------------------------------------------------------------
class ResolveRenderError(Exception):
    """A render could not be set up, was refused, failed, or produced no file; the message says which."""


@dataclass
class RenderOutcome:
    """The finished render. `path` is the file actually found on disk afterwards -- never assumed."""
    path: str
    size_bytes: int
    seconds_taken: float
    format_note: str = ""          # e.g. "MP4 / H.264", or "the project's own render settings"


RENDER_FINISHED = ("complete", "failed", "cancelled", "canceled")
RENDER_POLL_SECONDS = 1.0          # how often a running render is asked how far it has got
_STUCK_READY_SECONDS = 45.0        # a queued job that never starts rendering is reported, not waited on forever


def _job_status(project, job_id: str) -> Tuple[str, float]:
    """(status word lower-cased, percent 0-100) from Resolve's job status dict, tolerant of missing keys."""
    info = project.GetRenderJobStatus(job_id) or {}
    status = str(info.get("JobStatus", "") or "").strip().lower()
    try:
        percent = float(info.get("CompletionPercentage", 0) or 0)
    except (TypeError, ValueError):
        percent = 0.0
    return status, max(0.0, min(100.0, percent))


def _choose_mp4_h264(project) -> Optional[Tuple[str, str, str]]:
    """(format, codec, note) for MP4 / H.264 if this Resolve offers it, else None."""
    try:
        formats = project.GetRenderFormats() or {}
        extension = next((ext for ext in formats.values() if str(ext).lower() == "mp4"), None)
        if extension is None:
            return None
        codecs = project.GetRenderCodecs(extension) or {}
        codec = next(
            (name for description, name in codecs.items() if "264" in str(description) or "264" in str(name)), None,
        )
        return (extension, codec, "MP4 / H.264") if codec else None
    except Exception:  # noqa: BLE001 - fall back to the project's own render settings
        return None


def _free_file_stem(target_dir: str, stem: str) -> str:
    """`stem`, or `stem (2)`, `stem (3)`... -- the first that no file in target_dir already uses (any
    extension), so a render never overwrites something that is already there."""
    candidate, number = stem, 1
    while glob.glob(os.path.join(glob.escape(target_dir), glob.escape(candidate) + ".*")):
        number += 1
        candidate = f"{stem} ({number})"
    return candidate


def render_timeline_to_file(
    project, timeline, target_dir: str, base_name: str,
    on_progress: Optional[Callable[[float, str], None]] = None,
    should_cancel: Optional[Callable[[], bool]] = None,
    poll_seconds: Optional[float] = None, sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic, size: Optional[Tuple[int, int]] = None,
    marks: Optional[Tuple[int, int]] = None,
) -> RenderOutcome:
    """Renders `timeline` (picture and sound) to a video file in `target_dir` through Resolve's render queue.

    MP4 / H.264 is used when this Resolve offers it, otherwise the project's own current render format.
    The file name is `base_name`, made unique so nothing that already exists is overwritten. The job is polled
    until Resolve says it is finished, and the finished FILE is then looked for on disk and measured: success
    means the file is really there, not just that Resolve said so. The project's render format/codec are put
    back afterwards (its Deliver-page folder and name stay pointing at this render -- Resolve can't read them
    back). Raises ResolveRenderError, with a plain-words reason, if anything fails or the render is cancelled.
    """
    os.makedirs(target_dir, exist_ok=True)
    if not project.SetCurrentTimeline(timeline):
        raise ResolveRenderError("Resolve would not switch to the cut timeline, so it can't be rendered.")

    try:
        previous = project.GetCurrentRenderFormatAndCodec() or {}
    except Exception:  # noqa: BLE001
        previous = {}
    choice = _choose_mp4_h264(project)
    note = "the project's own render settings"
    changed_format = False
    if choice is not None and project.SetCurrentRenderFormatAndCodec(choice[0], choice[1]):
        note, changed_format = choice[2], True
    else:
        choice = None

    try:
        stem = _free_file_stem(target_dir, base_name)
        settings = {
            "SelectAllFrames": True, "TargetDir": target_dir, "CustomName": stem,
            "ExportVideo": True, "ExportAudio": True,
        }
        if size is not None:          # a vertical Short: whatever the Deliver page was last set to
            settings["FormatWidth"], settings["FormatHeight"] = size
        if marks is not None:         # only these timeline frames, both ends included
            settings.update(SelectAllFrames=False, MarkIn=int(marks[0]), MarkOut=int(marks[1]))
        accepted = False
        if choice is not None:
            accepted = bool(project.SetRenderSettings(dict(settings, VideoQuality="High")))
        if not accepted and not project.SetRenderSettings(settings):
            raise ResolveRenderError("Resolve refused the render settings (folder or file name).")

        job_id = project.AddRenderJob()
        if not job_id:
            raise ResolveRenderError("Resolve would not add a render job to its queue.")
        started = clock()
        if not project.StartRendering(job_id):
            raise ResolveRenderError("Resolve would not start the render.")

        best_percent, quiet_since = 0.0, clock()
        while True:
            if should_cancel is not None and should_cancel():
                project.StopRendering()
                raise ResolveRenderError("The render was cancelled.")
            status, percent = _job_status(project, job_id)
            best_percent = max(best_percent, percent)
            if on_progress is not None:
                on_progress(best_percent, status or "starting")
            if status in RENDER_FINISHED:
                break
            if status not in ("", "ready"):
                quiet_since = clock()
            elif clock() - quiet_since > _STUCK_READY_SECONDS and not project.IsRenderingInProgress():
                raise ResolveRenderError("The render job was queued but Resolve never started it.")
            sleep(RENDER_POLL_SECONDS if poll_seconds is None else poll_seconds)
        taken = clock() - started
    finally:
        if changed_format and previous.get("format") and previous.get("codec"):
            try:
                project.SetCurrentRenderFormatAndCodec(previous["format"], previous["codec"])
            except Exception:  # noqa: BLE001 - best effort only
                pass

    if status != "complete":
        raise ResolveRenderError(
            "The render was cancelled in Resolve." if status.startswith("cancel")
            else "Resolve reported that the render failed. Check its Deliver page for the reason."
        )
    found = sorted(
        glob.glob(os.path.join(glob.escape(target_dir), glob.escape(stem) + ".*")), key=os.path.getmtime, reverse=True,
    )
    video = next((path for path in found if os.path.getsize(path) > 0), None)
    if video is None:
        raise ResolveRenderError(
            f"Resolve said the render finished, but no video named \"{stem}\" was found in {target_dir}."
        )
    return RenderOutcome(path=video, size_bytes=os.path.getsize(video), seconds_taken=taken, format_note=note)


def apply_color_grade() -> None:
    """
    PLACEHOLDER -- not yet implemented.

    Intended purpose: automatically apply the user's existing saved
    PowerGrade (or a specific LUT) to the current timeline's gameplay clip
    via the Resolve API, automating step 3 of the manual workflow.

    Realistic implementation paths once the specific PowerGrade name / LUT
    path is known:
      1. Gallery-based PowerGrade:
         gallery = project.GetGallery()
         still = <find the still by name/album via gallery.GetGalleryStillAlbums()>
         gallery.ApplyGradeFromStill(still)   # applies to the currently selected timeline clip(s)
      2. LUT-based:
         timeline_item = timeline.GetItemListInTrack("video", 1)[0]
         timeline_item.SetLUT(nodeIndex, lutPath)

    Left unimplemented deliberately -- it depends on this user's specific
    Resolve Gallery contents / LUT file path, which aren't known yet. Wire
    this into the UI once that's decided; do not fake success in the
    meantime.
    """
    raise NotImplementedError(
        "apply_color_grade() is a placeholder. Implement it with your specific "
        "PowerGrade name or LUT path before calling it."
    )
