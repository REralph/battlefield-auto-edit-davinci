"""
ui/pages/short_page.py
-------------------------
EDIT YOUTUBE SHORT: vertical Shorts from your kills.

     ALREADY EDITED?  work from the timeline you have open in Resolve instead of an uploaded video
  1  BOOKMARKS       a start and an end round every clip, in three colours (white: one kill, pink: kills together,
                     purple: a kill streak). CREATE finds them and shows a short summary; SEND TO RESOLVE puts them on
                     your timeline
  2  SAVE THE CLIPS   every clip as its own vertical video in a folder
  3  SHORT LAYOUT     camera corner and size, gameplay zoom; or turn whatever timeline is open in Resolve into a Short

Where each clip starts and ends is data/shorts.py (read from the footage by video/short_finder.py); Resolve's side is
resolve/short_export.py (an uploaded video), resolve/project_link.py (your project) and resolve/camera_overlay.py.
"""

from __future__ import annotations

import os
import threading

import customtkinter as ctk

import core.app_log as app_log
import ui.devtools as devtools
from core import project_kills
from data.config import SHORT_JOIN_RANGE, SHORT_LEAD_RANGE, SHORT_MIN_RANGE, SHORT_TAIL_RANGE
from data.shorts import MULTI, MULTI_SPAN, SINGLE, STREAK
from resolve.camera_overlay import SHORT, CameraOverlayError, build_short_from_recording
from resolve.project_link import go_to, place_timeline_markers, read_bookmarks, read_link, save_timeline_clips
from resolve.short_export import place_markers, remove_markers, save_clips, shorts_folder
from ui.pages.camera_page import LayoutPage
from video.short_finder import find_clips
from video.timeline_capture import TimelineCapture

LINK, FIND, SEND, ONE, SAVE = "link", "find", "send", "one", "save"      # where each button's outcome is written
_NO_KILLS = "No kills yet. Find them on BOOKMARKING, or load saved bookmarks on UPLOAD."
_NOT_LINKED = "Not connected: the tab works from the video on UPLOAD."
_WHITE = "#FFFFFF"
# the three rows: what it is, the colour the bookmarks have in Resolve, and that colour here
_KINDS = (
    (SINGLE, "NORMAL KILLS", "white", "#FFFFFF"),
    (MULTI, "MULTI KILLS", "pink", "#FF6FBF"),
    (STREAK, "KILL STREAKS", "purple", "#B76CFF"),
)


def _clock(seconds: float) -> str:
    minutes, secs = divmod(int(seconds), 60)
    return f"{minutes}:{secs:02d}"


def _some(count: int, word: str) -> str:
    return f"{count} {word}{'' if count == 1 else 's'}"


class ShortPage(LayoutPage):
    def __init__(self, master, app, colors: dict):
        super().__init__(
            master, app, colors, "SHORT", "EDIT YOUTUBE SHORT", "Makes vertical Shorts from your kills.",
        )
        self.link = None                             # the Resolve timeline worked from (None: the uploaded video)
        self.clips: list = []
        self.clip_buttons: list = []                 # every clip's button, in the order shown
        self._button_of: dict = {}                   # ... and by clip number
        self._pressed = None                         # the row button whose Short is being made
        self._made_from = None                       # what the clips on screen were found from
        self._from_timeline = False                  # the list was read off the bookmarks already on the timeline
        self._find_after_link = False
        self._finding = False
        self._unsent = False                         # clips found here that are not on the Resolve timeline yet
        self._list_open = False                      # every clip's own row, instead of the short summary
        self._saving = False
        self._stop = threading.Event()
        self._build_link_card(self.body)
        self._build_bookmarks_card(self.body)
        self._build_save_card(self.body)
        self._build_layout_card(self.body, SHORT, "3  SHORT LAYOUT", "MAKE SHORT WITH CAMERA")

    # ------------------------------------------------------------------
    # Building the page
    # ------------------------------------------------------------------
    def _status(self, parent, key: str) -> None:
        self.status_labels[key] = ctk.CTkLabel(
            parent, text="", font=("Segoe UI", 12), text_color=self.colors["text_secondary"], wraplength=440,
            justify="left", anchor="w",
        )
        self.status_labels[key].pack(anchor="w", pady=(8, 0))

    def _button(self, parent, identifier: str, section: str, text: str, command, main: bool = False, **more):
        colors = self.colors
        return devtools.dev_button(
            parent, self.app, colors, identifier, "SHORT", section, text=text, command=command,
            fg_color=colors["button"], hover_color=colors["button_hover"], height=40 if main else 30,
            font=("Segoe UI", 14, "bold") if main else ("Segoe UI", 12, "bold"), **more,
        )

    def _build_link_card(self, parent) -> None:
        colors = self.colors
        panel, controls = self._card(
            parent, "SHORT_PROJECT", "ALREADY EDITED? USE YOUR PROJECT",
            "Open the timeline you are editing in Resolve, then press the button. There is nothing to upload.\n\n"
            "The whole tab then works from your edit: your cuts stay, and clips are saved as your edit looks now.",
        )
        self.link_row = row = ctk.CTkFrame(controls, fg_color="transparent")
        row.pack(anchor="w")
        self.connect_button = self._button(
            row, "SHORT_CONNECT", "SHORT_PROJECT", "USE THE PROJECT I HAVE OPEN", self._connect, main=True, width=280,
            pack_opts={"side": "left"})
        self.disconnect_button = self._button(
            row, "SHORT_DISCONNECT", "SHORT_PROJECT", "USE THE UPLOADED VIDEO", self._disconnect, width=200)
        self.link_label = ctk.CTkLabel(
            controls, text=_NOT_LINKED, font=("Segoe UI", 12), text_color=colors["text_secondary"], wraplength=480,
            justify="left", anchor="w",
        )
        self.link_label.pack(anchor="w", pady=(8, 0))
        self._status(controls, LINK)

    def _build_bookmarks_card(self, parent) -> None:
        colors = self.colors
        panel, controls = self._card(parent, "SHORT_MOMENTS", "1  BOOKMARKS", "")
        self.moments_explanation = panel.explanation
        self.find_row = row = ctk.CTkFrame(controls, fg_color="transparent")
        row.pack(anchor="w")
        self.find_button = self._button(
            row, "SHORT_BOOKMARKS", "SHORT_MOMENTS", "CREATE BOOKMARKS", self._find, main=True, width=280,
            pack_opts={"side": "left"})
        self.stop_button = self._button(
            row, "SHORT_STOP", "SHORT_MOMENTS", "STOP", self._stop.set, width=70)
        self.find_progress = ctk.CTkProgressBar(controls, width=360, progress_color=colors["accent"])
        for key, title, setting, bounds in (
            ("short_lead", "Before your first shot", "short_lead_seconds", SHORT_LEAD_RANGE),
            ("short_tail", "After your reload", "short_tail_seconds", SHORT_TAIL_RANGE),
            ("short_join", "Join kills within", "short_join_seconds", SHORT_JOIN_RANGE),
            ("short_min", "Clips at least", "short_min_seconds", SHORT_MIN_RANGE),
        ):
            self._stepper(controls, key, title, setting, 1.0, bounds, lambda value: f"{value:g} s")
        self._status(controls, FIND)
        self._status(controls, SEND)
        self._status(controls, ONE)
        self.list_frame = ctk.CTkFrame(controls, fg_color="transparent", height=1)      # no gap while it is empty
        self.list_frame.pack(anchor="w", fill="x")
        self.after_list = ctk.CTkFrame(controls, fg_color="transparent", height=1)
        self.after_list.pack(anchor="w")
        self.send_button = self._button(                 # beside CREATE, once there is something to send
            self.find_row, "SHORT_SEND_BOOKMARKS", "SHORT_MOMENTS", "SEND TO RESOLVE", self._send, main=True,
            width=200, pack_opts={"side": "left"})
        self.remove_button = self._button(
            self.after_list, "SHORT_REMOVE_BOOKMARKS", "SHORT_MOMENTS", "REMOVE BOOKMARKS", self._remove,
            width=240)

    def _build_save_card(self, parent) -> None:
        colors = self.colors
        panel, controls = self._card(parent, "SHORT_SAVE", "2  SAVE THE CLIPS", "")
        self.save_explanation = panel.explanation
        self.save_row = row = ctk.CTkFrame(controls, fg_color="transparent")
        row.pack(anchor="w")
        self.save_button = self._button(
            row, "SHORT_SAVE_CLIPS", "SHORT_SAVE", "SAVE ALL CLIPS", self._save_all, main=True, width=280,
            pack_opts={"side": "left"})
        self.save_stop_button = self._button(row, "SHORT_SAVE_STOP", "SHORT_SAVE", "STOP", self._stop.set, width=70)
        self.open_button = self._button(
            row, "SHORT_OPEN_FOLDER", "SHORT_SAVE", "OPEN FOLDER", self._open_folder, width=130)
        self.save_progress = ctk.CTkProgressBar(controls, width=360, progress_color=colors["accent"])
        self._status(controls, SAVE)

    def _folder(self):
        if self.link:
            return self.link.folder
        return shorts_folder(self.app.video_path) if self.app.video_path else None

    def _explain(self) -> None:
        config = self.app.config
        ending = (
            "They go on your connected timeline. Move one in Resolve to change a clip; pressing CREATE again starts "
            "over." if self.link else "Resolve has no white marker, so white is Cream, its palest colour there."
        )
        join = config.short_join_seconds
        self.moments_explanation.configure(text=(
            "CREATE BOOKMARKS finds the clips; SEND TO RESOLVE puts two bookmarks round each.\n\n"
            "WHITE: one kill. Kills close together get one each as well.\n"
            f"PINK: kills within {join:g} s of each other, all inside {MULTI_SPAN:g} s.\n"
            "PURPLE: a kill streak that goes on longer than that, as one long clip.\n\n"
            "The loop comes first:\n"
            f"START: halfway through a turn, about {config.short_lead_seconds:g} s before you open fire.\n"
            f"END: halfway through a turn the same way, about {config.short_tail_seconds:g} s after your reload.\n"
            "So the end is the first half of a turn and the start the second half: round again, the turn carries on. "
            "A turn some seconds earlier or later is used to get that.\n\n"
            f"Clips are at least about {config.short_min_seconds:g} s, unless dying or coming back in leaves no room."
            f"\n\n{ending}"
        ))
        where = self._folder() or "a Shorts folder beside your recording"
        what = (
            "What is between each pair of bookmarks, from your edit. A vertical copy of your timeline is made "
            "with your zoom and camera. If yours is already vertical, it is saved as it looks."
            if self.link else "Every clip as its own vertical video, with your zoom and camera from below."
        )
        self.save_explanation.configure(
            text=f"{what} Resolve does the rendering, so keep it open.\n\nSaved in:\n{where}")

    # ------------------------------------------------------------------
    # What is on screen
    # ------------------------------------------------------------------
    def _numbers(self) -> tuple:
        config = self.app.config
        return (config.short_lead_seconds, config.short_tail_seconds, config.short_join_seconds,
                config.short_min_seconds)

    def _source(self):
        if self.link:
            return "project", self.link, self._numbers()
        return (
            "video", self.app.video_path, tuple((e.event_number, e.timestamp_seconds) for e in self.app.events),
            self._numbers(),
        )

    def _forget_if_changed(self) -> None:
        """Clips found from other kills, another recording or other numbers are not shown as if they were current."""
        if self._made_from is not None and self._made_from != self._source() and not self._finding:
            self._clear()

    def _clear(self) -> None:
        self.clips, self._made_from, self._from_timeline = [], None, False
        self._unsent = False
        self._list_clips()
        for key in (FIND, SEND, ONE, SAVE):
            self._set_status(key, "", self.colors["text_secondary"])

    def _set_status(self, kind: str, text: str, colour: str) -> None:
        super()._set_status(kind, text, colour)
        self._lay_statuses()

    def _lay_statuses(self) -> None:
        """An empty line takes no room."""
        for key in (LINK, FIND, SEND, ONE, SAVE):
            label = self.status_labels.get(key)
            if label is None:
                continue
            if not label.cget("text"):
                label.pack_forget()
            elif key in (LINK, SAVE):
                label.pack(anchor="w", pady=(8, 0))
            else:
                label.pack(anchor="w", pady=(8, 0), before=self.list_frame)

    def _list_clips(self) -> None:
        colors = self.colors
        for child in self.list_frame.winfo_children():
            child.destroy()
        self.clip_buttons, self._button_of = [], {}
        for kind, title, colour_word, colour in _KINDS if self.clips else ():
            mine = [clip for clip in self.clips if clip.kind == kind]
            ctk.CTkLabel(
                self.list_frame, text=f"▮  {title}  ·  {colour_word}  ·  {len(mine)}", text_color=colour, anchor="w",
                font=("Segoe UI", 13, "bold"),
            ).pack(anchor="w", pady=(12, 0))
            if not self._list_open:                  # short: just where each one starts
                ctk.CTkLabel(
                    self.list_frame, text="    ".join(
                        _clock(clip.start_seconds) + (" ⟲" if getattr(clip, "looped", False) else "")
                        for clip in mine) or "None",
                    text_color=colors["text_secondary"], anchor="w", justify="left", wraplength=460,
                    font=("Segoe UI", 12),
                ).pack(anchor="w", padx=(18, 0))
                continue
            if not mine:
                ctk.CTkLabel(
                    self.list_frame, text="None", text_color=colors["text_secondary"], anchor="w",
                    font=("Segoe UI", 11),
                ).pack(anchor="w", pady=(4, 0))
            for clip in mine:
                self._clip_row(clip, colour)
        if self.clips:
            self.list_button = self._button(
                self.list_frame, "SHORT_SHOW_LIST", "SHORT_MOMENTS",
                "SHOW LESS" if self._list_open else "SHOW EACH CLIP", self._toggle_list, width=160,
                pack_opts={"anchor": "w", "pady": (10, 0)})
        self._enable_buttons(not self._busy)

    def _toggle_list(self) -> None:
        self._list_open = not self._list_open
        self._list_clips()

    def _clip_row(self, clip, colour: str) -> None:
        colors = self.colors
        row = ctk.CTkFrame(self.list_frame, fg_color="transparent")
        row.pack(anchor="w", pady=(10, 0))
        ctk.CTkLabel(row, text="▮", text_color=colour, font=("Segoe UI", 22), width=20).pack(side="left", padx=(0, 6))
        words = ctk.CTkFrame(row, fg_color="transparent", width=300)
        words.pack(side="left")
        ctk.CTkLabel(
            words, anchor="w", justify="left", text_color=_WHITE, font=("Segoe UI", 13, "bold"), width=300,
            text=f"{clip.number}. {clip.title}\n{_clock(clip.start_seconds)} to {_clock(clip.end_seconds)}"
                 f"  ·  {clip.seconds:.0f} s",
        ).pack(anchor="w")
        ctk.CTkLabel(
            words, anchor="w", justify="left", text_color=colors["text_secondary"], font=("Segoe UI", 11),
            wraplength=300, width=300, text=clip.detail,
        ).pack(anchor="w")
        if self.link:
            identifier, text, command = f"SHOW_SHORT_{clip.number}", "SHOW IN RESOLVE", self._show_one
        else:
            identifier, text, command = f"MAKE_SHORT_{clip.number}", "MAKE IN RESOLVE", self._make_one
        button = self._button(
            row, identifier, "SHORT_MOMENTS", text, lambda c=clip, do=command: do(c), width=140,
            pack_opts={"side": "left", "padx": (8, 0)})
        self.clip_buttons.append(button)
        self._button_of[clip.number] = button

    def _idle_text(self) -> str:
        if self.link:
            return "Press CREATE BOOKMARKS to find the kills on your timeline."
        if not self.app.events:
            return _NO_KILLS
        if not self.app.video_path:
            return "Upload the recording these kills are from, so its footage can be read."
        return f"{_some(len(self.app.events), 'kill')} ready. It reads the footage round each one."

    # ------------------------------------------------------------------
    # Your Resolve project
    # ------------------------------------------------------------------
    def _connect(self) -> None:
        if self._busy:
            return
        is_camera = self.camera_choice()[1]

        def work(project):
            link = read_link(project, is_camera)
            return link, read_bookmarks(project.GetCurrentTimeline(), link.fps)

        self._run_keeping(LINK, work)

    def _disconnect(self) -> None:
        if self._busy:
            return
        self.link = None
        self._show_link()
        self._clear()
        self._set_status(LINK, "", self.colors["text_secondary"])
        self.refresh()

    def _show_link(self) -> None:
        link = self.link
        if link is None:
            self.link_label.configure(text=_NOT_LINKED, text_color=self.colors["text_secondary"])
        else:
            recordings = ", ".join(os.path.basename(path) for path in link.recordings)
            self.link_label.configure(
                text=f"✓ Connected to the project \"{link.project}\"\nTimeline: {link.timeline}\n"
                     f"{recordings}  ·  {_some(len(link.pieces), 'piece')}  ·  {_clock(link.frames / link.fps)} long",
                text_color=self.colors["success"])
        self._explain()

    def _linked_up(self, result) -> None:
        link, (marked, wrong) = result
        if self.link != link:
            self._clear()
        self.link = link
        self._set_status(LINK, "", self.colors["text_secondary"])
        self._show_link()
        app_log.event("short.connected", pieces=len(link.pieces), bookmarked=len(marked))
        if self._find_after_link:
            self._find_after_link = False
            self._find_in_project()
            return
        self.clips, self._made_from, self._from_timeline = marked, None, True
        self._unsent = False
        self._list_clips()
        if marked:
            text = f"✓ {_some(len(marked), 'clip')} already bookmarked on it. CREATE BOOKMARKS starts over."
            self._set_status(FIND, "\n".join([text, *wrong]), self.colors["success"])
        else:
            self._set_status(FIND, "\n".join([self._idle_text(), *wrong]), self.colors["text_primary"])

    # ------------------------------------------------------------------
    # 1: finding the clips
    # ------------------------------------------------------------------
    def _find(self) -> None:
        if self._busy:
            return
        if self.link:
            self._find_after_link = True          # read the timeline again first: you may have edited it since
            self._connect()
            return
        recording, metadata, events = self.app.video_path, self.app.metadata, list(self.app.events)
        if not events or not recording or not metadata:
            self._set_status(FIND, self._idle_text(), self.colors["danger"])
            return
        if not os.path.isfile(recording):
            self._set_status(FIND, "The recording is no longer where it was. Upload it again.", self.colors["danger"])
            return
        numbers, source = self._numbers(), self._source()
        self._begin_finding()

        def worker() -> None:
            clips, problem = [], None
            try:
                clips = find_clips(
                    recording, events, metadata.fps, metadata.frame_count, *numbers,
                    on_progress=self._reading, should_cancel=self._stop.is_set)
            except Exception as exc:  # noqa: BLE001 - surfaced to the user, never lost on the thread
                problem = f"The footage could not be read: {exc}"
            self.app.post_to_main(lambda: self._found(source, clips, problem, len(events)))

        app_log.event("short.find", kills=len(events))
        self._spawn(worker)

    def _find_in_project(self) -> None:
        link, config, numbers, source = self.link, self.app.config, self._numbers(), self._source()
        loaded_video, loaded_events = self.app.video_path, list(self.app.events)
        self._begin_finding()

        def searching(name: str, share: float) -> None:
            self.app.post_to_main(lambda: self._show_searching(name, share))

        def worker() -> None:
            clips, events, came_from, problem = [], [], [], None
            try:
                events, came_from = project_kills.find(
                    link, loaded_video, loaded_events, self.app.session, config, searching, self._stop.is_set)
                if events and not self._stop.is_set():
                    clips = find_clips(
                        link.timeline, events, link.fps, link.frames, *numbers, on_progress=self._reading,
                        should_cancel=self._stop.is_set, open_capture=lambda: TimelineCapture(link.pieces))
            except CameraOverlayError as exc:
                problem = str(exc)
            except Exception as exc:  # noqa: BLE001 - surfaced to the user, never lost on the thread
                problem = f"The footage could not be read: {exc}"
            note = f"Kills from {' and '.join(came_from)}." if came_from else ""
            if not problem and not events and not self._stop.is_set():
                problem = "There are no kills in the footage on this timeline."
            self.app.post_to_main(lambda: self._found(source, clips, problem, len(events), note))

        app_log.event("short.find_project", pieces=len(link.pieces))
        self._spawn(worker)

    def _begin_finding(self) -> None:
        self.clips, self._made_from, self._from_timeline = [], None, False
        self._unsent = False
        self._busy = self._finding = True
        self._stop.clear()
        self._list_clips()
        for key in (SEND, ONE, SAVE):
            self._set_status(key, "", self.colors["text_secondary"])
        self._set_status(FIND, "Reading the footage round your kills...", self.colors["accent"])
        self.find_progress.set(0)

    def _reading(self, done: int, total: int) -> None:
        """Called on the finder's thread."""
        self.app.post_to_main(lambda: self._show_progress(done, total))

    def _show_searching(self, name: str, share: float) -> None:
        if self._finding:
            self.find_progress.set(min(1.0, share))
            self._set_status(FIND, f"Looking for kills in {name}... {min(100, share * 100):.0f}%", self.colors["accent"])

    def _show_progress(self, done: int, total: int) -> None:
        if self._finding:
            self.find_progress.set(done / total)
            self._set_status(
                FIND, f"Reading the footage round your kills... {100 * done / total:.0f}%", self.colors["accent"])

    def _found(self, source, clips, problem, kills: int, note: str = "") -> None:
        self._busy = self._finding = False
        if problem:
            app_log.error(f"SHORT: {problem}")
            self._set_status(FIND, problem, self.colors["danger"])
        elif not clips:
            self._set_status(
                FIND, "Stopped." if self._stop.is_set() else "No clips could be made from these kills.",
                self.colors["text_primary"])
        else:
            self.clips, self._made_from, self._unsent = clips, source, True
            loops = sum(1 for clip in clips if clip.looped)
            said = (f"✓ {_some(len(clips), 'clip')} from {_some(kills, 'kill')}. "
                    f"{loops} of them {'loops' if loops == 1 else 'loop'} (⟲). {note}").strip()
            self._set_status(FIND, f"{said}\nPress SEND TO RESOLVE to put the bookmarks on your timeline.",
                             self.colors["success"])
        app_log.event("short.found", clips=len(clips), looped=sum(1 for clip in clips if clip.looped))
        self._list_clips()

    # ------------------------------------------------------------------
    # Resolve
    # ------------------------------------------------------------------
    def _send(self) -> None:
        if not self.clips or self._busy:
            return
        clips, link = list(self.clips), self.link
        if link:
            self._run_keeping(SEND, lambda project: place_timeline_markers(project, link, clips))
            return
        recording, fps = self.app.video_path, self.app.metadata.fps
        self._run_keeping(SEND, lambda project: place_markers(project, recording, clips, fps))

    def _remove(self) -> None:
        if not self._busy:
            self._run_keeping(SEND, remove_markers)

    def _show_one(self, clip) -> None:
        link = self.link
        if not self._busy and link:
            self._run_keeping(ONE, lambda project: go_to(project, link, clip.first_frame))

    def _make_one(self, clip) -> None:
        config, recording = self.app.config, self.app.video_path
        if self._busy:
            return
        if not recording or not os.path.isfile(recording):
            self._set_status(ONE, "The recording is no longer where it was. Upload it again.", self.colors["danger"])
            return
        camera_for, is_camera = self.camera_choice()
        name = f"{os.path.splitext(os.path.basename(recording))[0]} - SHORT {clip.number:02d}"
        self._pressed = self._button_of[clip.number]
        self._pressed.configure(text="MAKING...")
        self._run_keeping(ONE, lambda project: build_short_from_recording(
            project, recording, clip.first_frame, clip.last_frame, name, config.camera_short_corner,
            config.camera_short_size, camera_for, is_camera, config.camera_lag_seconds, config.camera_short_zoom))

    def _save_all(self) -> None:
        config, recording, link = self.app.config, self.app.video_path, self.link
        if self._busy:
            return
        if link and self._unsent:
            self._set_status(
                SAVE, "Press SEND TO RESOLVE first: the clips are saved from the bookmarks on your timeline.",
                self.colors["danger"])
            return
        if not link:                              # from a project, what is saved is read off the timeline itself
            if not self.clips:
                self._set_status(SAVE, "Press CREATE BOOKMARKS first, so there are clips to save.",
                                 self.colors["danger"])
                return
            if not recording or not os.path.isfile(recording):
                self._set_status(
                    SAVE, "The recording is no longer where it was. Upload it again.", self.colors["danger"])
                return
        camera_for, is_camera = self.camera_choice()
        corner, size = config.camera_short_corner, config.camera_short_size
        lag, zoom = config.camera_lag_seconds, config.camera_short_zoom
        self._stop.clear()
        self._saving = True
        self.save_progress.set(0)

        def progress(index: int, total: int, percent: float) -> None:
            self.app.post_to_main(lambda: self._show_saving(index, total, percent))

        if link:
            self._run_keeping(SAVE, lambda project: save_timeline_clips(
                project, link, corner, size, camera_for, is_camera, lag, zoom, on_progress=progress,
                should_cancel=self._stop.is_set))
            return
        clips, folder = list(self.clips), shorts_folder(recording)
        self._run_keeping(SAVE, lambda project: save_clips(
            project, recording, clips, folder, corner, size, camera_for, is_camera, lag, zoom,
            on_progress=progress, should_cancel=self._stop.is_set))

    def _show_saving(self, index: int, total: int, percent: float) -> None:
        if self._busy:
            self.save_progress.set((index + percent / 100.0) / total)
            self._set_status(SAVE, f"Saving clip {index + 1} of {total}... {percent:.0f}%", self.colors["accent"])

    def _run_keeping(self, key: str, work) -> None:
        """_run_build empties every status line; the others on this page stay as they were."""
        kept = {k: (v.cget("text"), v.cget("text_color")) for k, v in self.status_labels.items() if k != key}
        self._run_build(key, work)
        for other, (text, colour) in kept.items():
            self._set_status(other, text, colour)

    def _on_built(self, key: str, result, problem) -> None:
        if key == SHORT:
            super()._on_built(key, result, problem)
            return
        self._busy = self._saving = False
        self._enable_buttons(True)
        if self._pressed is not None and self._pressed.winfo_exists():
            self._pressed.configure(text="MAKE IN RESOLVE" if problem else "✓ MADE IN RESOLVE")
        self._pressed = None
        if problem is not None:
            self._find_after_link = False
            app_log.error(f"SHORT ({key}): {problem}")
            self._set_status(key, problem, self.colors["danger"])
            return
        if key == LINK:
            self._linked_up(result)
        elif key == SEND:
            self._removed(result) if isinstance(result, tuple) else self._sent(result)
        elif key == ONE:
            said = (f"✓ Resolve's playhead is at the start of that clip ({result})." if isinstance(result, str)
                    else f"✓ Made \"{result.timeline_name}\" in Resolve.")
            self._set_status(key, said, self.colors["success"])
        else:
            self._saved(result)

    def _removed(self, result) -> None:
        count, timeline = result
        app_log.event("short.removed", count=count)
        self._clear()
        said = (f"✓ Took {_some(count, "bookmark")} off \"{timeline}\"." if count
                else f"There are no bookmarks on \"{timeline}\".")
        self._set_status(SEND, said, self.colors["success"] if count else self.colors["text_primary"])

    def _sent(self, result) -> None:
        app_log.event("short.markers", added=result.added, wanted=result.wanted, off=result.off_timeline)
        self._unsent = not result.added
        text = f"✓ {result.added} bookmarks are on \"{result.timeline_name}\" in Resolve."
        fine = result.added == result.wanted
        if not fine:
            text = f"{result.added} of {result.wanted} bookmarks are on \"{result.timeline_name}\"."
            if result.off_timeline:
                text += f" {result.off_timeline} fall on footage that is not on that timeline."
        self._set_status(SEND, text, self.colors["success"] if fine else self.colors["text_primary"])

    def _saved(self, result) -> None:
        app_log.event("short.saved", files=len(result.files), wanted=result.wanted)
        self.save_progress.set(len(result.files) / result.wanted if result.wanted else 0)
        lines = [f"✓ Saved {_some(len(result.files), 'clip')} to {result.folder}"]
        if result.problem:
            lines = [f"Saved {len(result.files)} of {result.wanted}. {result.problem}"]
            app_log.error(f"SHORT (save): {result.problem}")
        if result.without_camera:
            lines.append("No camera footage for this recording, so these are gameplay only.")
        if result.copy_name:
            lines.append(f"They were rendered from a vertical copy, \"{result.copy_name}\". Your edit is unchanged.")
        lines += result.notes
        self._set_status(SAVE, "\n".join(lines), self.colors["danger"] if result.problem else self.colors["success"])

    def _open_folder(self) -> None:
        folder = self._folder()
        if folder and os.path.isdir(folder):
            os.startfile(folder)  # noqa: S606 - the user's own folder, on their click
        else:
            self._set_status(SAVE, "Nothing has been saved for this one yet.", self.colors["text_primary"])

    # ------------------------------------------------------------------
    def _enable_buttons(self, enabled: bool) -> None:
        super()._enable_buttons(enabled)
        state = "normal" if enabled else "disabled"
        for button in [self.connect_button, self.disconnect_button, self.find_button, self.send_button,
                       self.remove_button, self.save_button, *self.clip_buttons]:
            button.configure(state=state)
        # STOP, the progress bars and the other extra buttons are only there while they mean something. (A dev_button
        # sits in a box of its own, so it is the box that is shown or hidden.)
        for box, show in ((self.stop_button.master, self._finding), (self.save_stop_button.master, self._saving)):
            box.pack(side="left", padx=(8, 0), after=box.master.winfo_children()[0]) if show else box.pack_forget()
        box = self.disconnect_button.master
        box.pack(side="left", padx=(8, 0)) if self.link else box.pack_forget()
        for bar, row, show in ((self.find_progress, self.find_row, self._finding),
                               (self.save_progress, self.save_row, self._saving)):
            bar.pack(anchor="w", pady=(8, 0), after=row) if show else bar.pack_forget()
        send, remove = self.send_button.master, self.remove_button.master
        send.pack_forget()
        remove.pack_forget()
        if self.clips and not self._from_timeline:
            send.pack(side="left", padx=(8, 0))
        if self.clips or self.link:
            remove.pack(side="left", pady=(10, 0))

    def _setting_changed(self) -> None:
        super()._setting_changed()
        self._explain()
        self._forget_if_changed()

    def refresh(self) -> None:
        self._explain()
        self._forget_if_changed()
        if not self.clips and not self._busy:
            self._set_status(FIND, self._idle_text(), self.colors["text_primary"])
        self._enable_buttons(not self._busy)
        self._lay_statuses()
        super().refresh()

    def shutdown(self, wait: float = 0.5) -> None:
        self._stop.set()
        super().shutdown(wait)
