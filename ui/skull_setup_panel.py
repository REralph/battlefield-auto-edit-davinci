"""
ui/skull_setup_panel.py
-----------------------
SKULL SETUP: a drop-down at the top of the BOOKMARKING page, in three steps (the tabs inside it):

  1  SKULL IMAGES      add a picture of the skull for every colour and look it can have
  2  WHERE IT APPEARS  upload a screenshot and drag a box around where the skulls show up; bookmarking then only
                       looks inside that box, and the app measures the skull's true size on screen from it
  3  HOW LONG IT STAYS upload clips in which a skull shows; the app times how long it stays on screen

Everything goes into the same permanent calibration as the CALIBRATION page (see core/skull_setup.py and
core/skull_videos.py for the logic);
this file is only the widgets. It starts shut; its header says what is still missing.
Messages stay inside the panel -- no pop-ups.
"""

from __future__ import annotations

import os
import threading
import tkinter as tk
from tkinter import filedialog
from typing import Callable, List, Optional, Tuple

import cv2
import customtkinter as ctk
from PIL import Image, ImageTk

import core.calibration_store as calibration_store
import core.skull_setup as skull_setup
import core.skull_videos as skull_videos
import ui.devtools as devtools
import ui.dialogs as dialogs
from core import app_log
from ui.pages.calibrate_page import (
    REFERENCE_IMAGE_FILETYPES, VIDEO_FILETYPES, CollapsibleSection, _reference_colour_text,
)

IMAGES_TAB = "1  SKULL IMAGES"
AREA_TAB = "2  WHERE IT APPEARS"
VIDEOS_TAB = "3  HOW LONG IT STAYS"
THUMB_SIZE = 56
CANVAS_MAX_W, CANVAS_MAX_H = 860, 400
BOX_COLOUR = "#2A82C7"


class SkullSetupPanel(ctk.CTkFrame):
    def __init__(self, parent, app, colors: dict, on_change: Optional[Callable[[], None]] = None):
        super().__init__(parent, fg_color="transparent", height=0)
        self.app = app
        self.colors = colors
        self._on_change = on_change
        self._shot = None                            # the screenshot (BGR) -- kept for this run of the app only
        self._box: Optional[skull_setup.Box] = None  # the box drawn on it, in the screenshot's own pixels
        self._tk_image = None
        self._thumbs: List[object] = []
        self._fit = 1.0                              # screenshot pixels -> canvas pixels
        self._generation = 0                         # a newer box makes an older measurement's answer stale
        self._working = False
        self._drag_start: Optional[Tuple[int, int]] = None
        self._watching = False                       # skull videos are being timed on a worker thread
        self._stop_watching = threading.Event()
        self._video_pictures: List[object] = []

        self.section = CollapsibleSection(self, colors, "SKULL SETUP", self._on_toggle)
        self.section.pack(fill="x")
        body = self.section.body
        devtools.section_label(body, app, colors, "SKULL_SETUP", "BOOKMARKING", pack_opts={"anchor": "w"})

        self.tabs = ctk.CTkSegmentedButton(
            body, values=[IMAGES_TAB, AREA_TAB, VIDEOS_TAB], command=self._select_tab, height=34, font=("Segoe UI", 12, "bold"),
            selected_color=colors["button_lit"], selected_hover_color=colors["button_hover"],
            unselected_color=colors["panel_alt"], unselected_hover_color=colors["border"], text_color=colors["text_primary"],
        )
        self.tabs.pack(anchor="w", pady=(0, 10))
        self.images_tab = self._build_images_tab(body)
        self.area_tab = self._build_area_tab(body)
        self.videos_tab = self._build_videos_tab(body)

        self.refresh()
        _text, ready = skull_setup.describe_state(app.session)
        self.section.set_expanded(False)                     # always shut until clicked; the header says what is missing
        self._select_tab(IMAGES_TAB if (not app.session.reference_images or ready) else AREA_TAB)

    # ------------------------------------------------------------------
    # Building
    # ------------------------------------------------------------------
    def _blurb(self, parent, text: str) -> None:
        ctk.CTkLabel(
            parent, text=text, text_color=self.colors["text_secondary"], font=("Segoe UI", 11), wraplength=700, justify="left",
        ).pack(anchor="w", pady=(0, 8))

    def _build_images_tab(self, body) -> ctk.CTkFrame:
        tab = ctk.CTkFrame(body, fg_color="transparent", height=0)
        self._blurb(
            tab,
            "Add a picture of the skull for every colour and look it can have -- white, gold, zoomed in, damaged... "
            "The more ways the skull can look that you show it, the fewer kills get missed. A tight, zoomed picture of "
            "just the skull works best; the app removes the background and shrinks it to the right size itself.",
        )
        self.image_list = ctk.CTkFrame(tab, fg_color="transparent", height=0)
        self.image_list.pack(fill="x")
        row = ctk.CTkFrame(tab, fg_color="transparent", height=0)
        row.pack(fill="x", pady=(8, 0))
        self.add_images_btn = devtools.dev_button(
            row, self.app, self.colors, "ADD_SKULL_IMAGES", "BOOKMARKING", "SKULL_SETUP",
            text="ADD SKULL IMAGES", fg_color=self.colors["button"], hover_color=self.colors["button_hover"],
            command=self._on_add_images, pack_opts={"side": "left"},
        )
        self.images_result = ctk.CTkLabel(
            tab, text="", text_color=self.colors["text_secondary"], font=("Segoe UI", 11), wraplength=700, justify="left", anchor="w",
        )
        self.images_result.pack(anchor="w", pady=(8, 0))
        return tab

    def _build_area_tab(self, body) -> ctk.CTkFrame:
        tab = ctk.CTkFrame(body, fg_color="transparent", height=0)
        self._blurb(
            tab,
            "Take a screenshot of the game while a skull is on screen and upload it here. Then drag a box around where "
            "the skulls appear -- bookmarking only looks inside that box, so a snug box means fewer misses and fewer false "
            "hits. The skull on the screenshot is also how the app learns how big your skull images should be.",
        )
        row = ctk.CTkFrame(tab, fg_color="transparent", height=0)
        row.pack(fill="x")
        self.upload_shot_btn = devtools.dev_button(
            row, self.app, self.colors, "UPLOAD_SCREENSHOT", "BOOKMARKING", "SKULL_SETUP",
            text="UPLOAD SCREENSHOT", fg_color=self.colors["button"], hover_color=self.colors["button_hover"],
            command=self._on_upload_screenshot, pack_opts={"side": "left"},
        )
        self.saved_note = ctk.CTkLabel(
            tab, text="", text_color=self.colors["text_secondary"], font=("Segoe UI", 11), wraplength=700, justify="left", anchor="w",
        )
        self.saved_note.pack(anchor="w", pady=(8, 6))
        self.canvas = tk.Canvas(
            tab, width=CANVAS_MAX_W, height=190, bg=self.colors["panel_alt"], highlightthickness=0, cursor="crosshair",
        )
        self.canvas.pack(anchor="w")
        self.canvas.bind("<ButtonPress-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self.canvas.bind("<ButtonRelease-1>", self._on_release)
        self.area_result = ctk.CTkLabel(
            tab, text="", text_color=self.colors["text_secondary"], font=("Segoe UI", 11), wraplength=700, justify="left", anchor="w",
        )
        self.area_result.pack(anchor="w", pady=(8, 0))
        return tab

    def _build_videos_tab(self, body) -> ctk.CTkFrame:
        tab = ctk.CTkFrame(body, fg_color="transparent", height=0)
        self._blurb(
            tab,
            "Upload short clips in which a kill skull shows. I watch each one and time how long the skull stays on "
            "screen. Knowing that, a weak flash that is gone far sooner than a real skull is not counted as a kill. "
            "Only the times and a small picture are kept, not the clip.",
        )
        row = ctk.CTkFrame(tab, fg_color="transparent", height=0)
        row.pack(fill="x")
        self.add_videos_btn = devtools.dev_button(
            row, self.app, self.colors, "ADD_SKULL_VIDEOS", "BOOKMARKING", "SKULL_SETUP",
            text="ADD SKULL VIDEOS", fg_color=self.colors["button"], hover_color=self.colors["button_hover"],
            command=self._on_add_videos, pack_opts={"side": "left"},
        )
        self.stop_videos_btn = ctk.CTkButton(
            row, text="STOP", width=76, fg_color=self.colors["panel_alt"], hover_color=self.colors["danger"],
            text_color=self.colors["text_primary"], command=self._stop_watching.set,
        )
        self.videos_result = ctk.CTkLabel(
            tab, text="", text_color=self.colors["text_secondary"], font=("Segoe UI", 11), wraplength=700, justify="left", anchor="w",
        )
        self.videos_result.pack(anchor="w", pady=(8, 4))
        self.video_list = ctk.CTkFrame(tab, fg_color="transparent", height=0)
        self.video_list.pack(fill="x")
        return tab

    # ------------------------------------------------------------------
    # Opening, tabs, status
    # ------------------------------------------------------------------
    def _on_toggle(self, section) -> None:
        section.set_expanded(not section.expanded)

    def expand(self, tab: Optional[str] = None) -> None:
        self.section.set_expanded(True)
        if tab:
            self._select_tab(tab)

    def _select_tab(self, name: str) -> None:
        self.tabs.set(name)
        self.images_tab.pack_forget()
        self.area_tab.pack_forget()
        self.videos_tab.pack_forget()
        {IMAGES_TAB: self.images_tab, AREA_TAB: self.area_tab, VIDEOS_TAB: self.videos_tab}[name].pack(fill="x")

    def refresh(self, adopt: bool = True) -> None:
        """Re-reads the session: the skull images, the saved box and the one-line status. Called whenever the page is
        shown, because the CALIBRATION page can change the same things. `adopt=False` skips putting library pictures to
        use (right after a reset that could not delete every file, they must not come straight back)."""
        if adopt and not getattr(self.app, "analysis_running", False):
            try:
                adopted = skull_setup.adopt_library_images(self.app.session)
            except OSError:
                adopted = []                      # the picture is still used this time; saving it can wait
            if adopted:
                app_log.event("skullsetup.images.adopted", count=len(adopted))
        self._refresh_images(session_only=not adopt)
        self._refresh_saved_note()
        self._draw_canvas()
        usual = self._refresh_videos()
        text, ready = skull_setup.describe_state(self.app.session)
        if usual is not None:
            text += f" · skull stays {usual:.1f} s"
        self.section.set_status(f"✓ {text}" if ready else text, self.colors["success"] if ready else self.colors["danger"])

    def _changed(self) -> None:
        self.refresh()
        if self._on_change is not None:
            self._on_change()

    def _busy(self, label: ctk.CTkLabel) -> bool:
        """Nothing here may change while bookmarking is running (it is reading the very same skull images and box)."""
        if getattr(self.app, "analysis_running", False):
            label.configure(text="Wait for bookmarking to finish, then change the setup.", text_color=self.colors["danger"])
            return True
        if self._working:
            label.configure(text="Still measuring the skull from the last box -- one moment.", text_color=self.colors["text_secondary"])
            return True
        if self._watching:
            label.configure(text="Still watching the skull videos -- wait, or press STOP in step 3.", text_color=self.colors["text_secondary"])
            return True
        return False

    # ------------------------------------------------------------------
    # Step 1: skull images
    # ------------------------------------------------------------------
    def _refresh_images(self, session_only: bool = False) -> None:
        for child in self.image_list.winfo_children():
            child.destroy()
        self._thumbs = []
        filenames = calibration_store.list_reference_images()
        if session_only:                                   # list only what detection is using right now
            in_use = {ref.label for ref in self.app.session.reference_images}
            filenames = [name for name in filenames if os.path.splitext(name)[0] in in_use]
        if not filenames:
            ctk.CTkLabel(self.image_list, text="No skull images yet.", text_color=self.colors["text_secondary"]).pack(anchor="w")
            return
        for filename in filenames:
            row = ctk.CTkFrame(self.image_list, fg_color="transparent", height=0)
            row.pack(fill="x", pady=2)
            profile = calibration_store.load_reference_profile(filename)
            if profile is not None:
                rgb = cv2.cvtColor(profile.bgr, cv2.COLOR_BGR2RGB)         # the skull's real colour, background removed
                scale = THUMB_SIZE / max(rgb.shape[0], rgb.shape[1])
                size = (max(1, round(rgb.shape[1] * scale)), max(1, round(rgb.shape[0] * scale)))
                picture = Image.fromarray(rgb).resize(size, Image.NEAREST if scale > 1.0 else Image.LANCZOS)
                thumb = ctk.CTkImage(light_image=picture, dark_image=picture, size=size)
                self._thumbs.append(thumb)
                ctk.CTkLabel(row, text="", image=thumb, width=THUMB_SIZE, height=THUMB_SIZE).pack(side="left")
            text = ctk.CTkFrame(row, fg_color="transparent", height=0)
            text.pack(side="left", padx=(8, 0), fill="x", expand=True)
            ctk.CTkLabel(text, text=f"✓ {filename}", text_color=self.colors["success"], anchor="w").pack(anchor="w")
            if profile is not None:
                ctk.CTkLabel(
                    text, text=_reference_colour_text(profile), text_color=self.colors["text_secondary"], font=("Segoe UI", 11), anchor="w",
                ).pack(anchor="w")
            ctk.CTkButton(
                row, text="REMOVE", width=76, fg_color=self.colors["panel_alt"], hover_color=self.colors["danger"],
                text_color=self.colors["text_primary"], command=lambda f=filename: self._on_remove_image(f),
            ).pack(side="right", padx=(4, 0))

    def _on_add_images(self) -> None:
        if self._busy(self.images_result):
            return
        paths = filedialog.askopenfilenames(title="Select pictures of the skull.", filetypes=REFERENCE_IMAGE_FILETYPES)
        if not paths:
            return
        try:
            result = skull_setup.add_skull_images(self.app.session, paths)
        except OSError as exc:
            dialogs.show_error(
                self.app.root, self.colors, "FILE OPERATION FAILED", "Could not add the skull image.",
                why=[str(exc), "The drive may be full, or the file may be open in another program."],
                what_to_do="Free some disk space or close the other program, then try again.",
            )
            return
        parts: List[str] = []
        colour = self.colors["success"]
        if result.added:
            count = len(result.added)
            parts.append(f"Added {count} skull image{'s' if count != 1 else ''}.")
            if result.sized_from:
                parts.append(f"Sized to match the skull on screen (from {result.sized_from}).")
            elif self.app.session.detection_region is None:
                parts.append("Next, step 2: a screenshot, so the app can see how big the skull really is.")
            else:
                parts.append("Their size is learned from a screenshot (step 2).")
            app_log.event("skullsetup.images.add", count=count)
        if result.unreadable:
            colour = self.colors["danger"] if not result.added else colour
            parts.append("Could not read as a picture: " + ", ".join(result.unreadable) + ".")
        self.images_result.configure(text=" ".join(parts), text_color=colour)
        self._changed()
        if result.added and not result.sized_from:
            self._start_learning()                       # a screenshot and box are already here: fit the new pictures now

    def _on_remove_image(self, filename: str) -> None:
        if self._busy(self.images_result):
            return
        try:
            skull_setup.remove_skull_image(self.app.session, filename)
        except OSError as exc:
            dialogs.show_error(
                self.app.root, self.colors, "FILE OPERATION FAILED", "Could not remove the skull image.",
                why=[str(exc), "The file may be open in another program."], what_to_do="Close the other program and try again.",
            )
            return
        self.images_result.configure(text=f"Removed {filename}.", text_color=self.colors["text_secondary"])
        app_log.event("skullsetup.images.remove")
        self._changed()

    # ------------------------------------------------------------------
    # Step 3: how long the skull stays (skull videos)
    # ------------------------------------------------------------------
    def _refresh_videos(self) -> Optional[float]:
        """Lists the clips learned from; returns the usual time a skull stays on screen (None with no clips)."""
        for child in self.video_list.winfo_children():
            child.destroy()
        self._video_pictures = []
        clips = skull_videos.load()
        if not clips:
            ctk.CTkLabel(self.video_list, text="No skull videos yet.", text_color=self.colors["text_secondary"]).pack(anchor="w")
            return None
        for clip in clips:
            row = ctk.CTkFrame(self.video_list, fg_color="transparent", height=0)
            row.pack(fill="x", pady=2)
            picture = skull_setup.read_image(clip.picture_path) if clip.picture else None
            if picture is not None:
                image = Image.fromarray(cv2.cvtColor(picture, cv2.COLOR_BGR2RGB))
                scale = THUMB_SIZE / max(image.size)
                size = (max(1, round(image.width * scale)), max(1, round(image.height * scale)))
                thumb = ctk.CTkImage(light_image=image, dark_image=image, size=size)
                self._video_pictures.append(thumb)
                ctk.CTkLabel(row, text="", image=thumb, width=THUMB_SIZE, height=THUMB_SIZE).pack(side="left")
            times = ", ".join(f"{value:.1f} s" for value in clip.seconds[:8]) + (" ..." if len(clip.seconds) > 8 else "")
            shown = len(clip.seconds)
            text = ctk.CTkFrame(row, fg_color="transparent", height=0)
            text.pack(side="left", padx=(8, 0), fill="x", expand=True)
            ctk.CTkLabel(text, text=f"✓ {clip.name}", text_color=self.colors["success"], anchor="w").pack(anchor="w")
            ctk.CTkLabel(
                text, text=f"Skull seen {shown} time{'s' if shown != 1 else ''}, on screen for {times}",
                text_color=self.colors["text_secondary"], font=("Segoe UI", 11), anchor="w",
            ).pack(anchor="w")
            ctk.CTkButton(
                row, text="REMOVE", width=76, fg_color=self.colors["panel_alt"], hover_color=self.colors["danger"],
                text_color=self.colors["text_primary"], command=lambda n=clip.name: self._on_remove_video(n),
            ).pack(side="right", padx=(4, 0))
        return skull_videos.on_screen_seconds(clips)

    def _on_add_videos(self) -> None:
        if self._busy(self.videos_result):
            return
        session = self.app.session
        if not session.is_calibrated():
            self.videos_result.configure(
                text="Do steps 1 and 2 first: I need a skull image and the search box to find the skull in a video.",
                text_color=self.colors["danger"],
            )
            return
        paths = list(filedialog.askopenfilenames(title="Select videos that show a kill skull.", filetypes=VIDEO_FILETYPES))
        if not paths:
            return
        self._watching = True
        self._stop_watching.clear()
        self.add_videos_btn.configure(state="disabled")
        self.stop_videos_btn.pack(side="left", padx=(8, 0))
        config = self.app.config

        def worker() -> None:
            learned, problems = 0, []
            for number, path in enumerate(paths, start=1):
                title = f"Watching video {number} of {len(paths)}"

                def progress(percent, title=title) -> None:
                    if percent is not None:
                        self.app.post_to_main(lambda: self._watching_note(f"{title}... {percent:.0f}%"))

                try:
                    clip = skull_videos.measure(session, path, config, progress, self._stop_watching.is_set)
                    if clip is None:
                        break
                    skull_videos.add(clip)
                    learned += 1
                except skull_videos.SkullVideoError as exc:
                    problems.append(str(exc))
                except Exception as exc:  # noqa: BLE001 - reported inside the panel, never a crash
                    app_log.log_exception_text(f"SKULL SETUP: watching a skull video failed: {exc!r}")
                    problems.append(f"Could not watch '{os.path.basename(path)}': {exc}")
            self.app.post_to_main(lambda: self._watching_done(learned, problems))

        self.videos_result.configure(text="Watching...", text_color=self.colors["text_secondary"])
        threading.Thread(target=worker, daemon=True).start()

    def _watching_note(self, text: str) -> None:
        if self._watching and self.winfo_exists():
            self.videos_result.configure(text=text, text_color=self.colors["text_secondary"])

    def _watching_done(self, learned: int, problems: List[str]) -> None:
        if not self.winfo_exists():
            return
        self._watching = False
        self.add_videos_btn.configure(state="normal")
        self.stop_videos_btn.pack_forget()
        parts = []
        if self._stop_watching.is_set():
            parts.append("Stopped.")
        if learned:
            parts.append(f"✓ Learned from {learned} video{'s' if learned != 1 else ''}.")
        parts.extend(problems)
        colour = self.colors["danger"] if problems and not learned else self.colors["success" if learned else "text_secondary"]
        self.videos_result.configure(text=" ".join(parts), text_color=colour)
        app_log.event("skullsetup.videos.add", count=learned, failed=len(problems))
        self._changed()

    def _on_remove_video(self, name: str) -> None:
        if self._busy(self.videos_result):
            return
        try:
            skull_videos.remove(name)
        except OSError as exc:
            self.videos_result.configure(text=f"Could not remove it: {exc}", text_color=self.colors["danger"])
            return
        self.videos_result.configure(text=f"Removed {name}.", text_color=self.colors["text_secondary"])
        app_log.event("skullsetup.videos.remove")
        self._changed()

    # ------------------------------------------------------------------
    # Step 2: the screenshot and the box
    # ------------------------------------------------------------------
    def _refresh_saved_note(self) -> None:
        session = self.app.session
        if session.detection_region is None:
            self.saved_note.configure(text="No search box saved yet.")
            return
        x, y, w, h = session.detection_region
        screen = f" on a {session.calibration_video_width} x {session.calibration_video_height} screen" if session.calibration_video_width else ""
        self.saved_note.configure(text=f"Saved search box: {w} x {h} px at ({x}, {y}){screen}.")

    def _on_upload_screenshot(self) -> None:
        if self._busy(self.area_result):
            return
        path = filedialog.askopenfilename(title="Select a screenshot of the game.", filetypes=REFERENCE_IMAGE_FILETYPES)
        if not path:
            return
        shot = skull_setup.read_image(path)
        if shot is None:
            self.area_result.configure(
                text=f"'{os.path.basename(path)}' could not be read as a picture. Try a PNG or JPG screenshot.", text_color=self.colors["danger"],
            )
            return
        self._generation += 1                            # any measurement still running belongs to the old screenshot
        self._shot = shot
        height, width = shot.shape[:2]
        session = self.app.session
        # Show the box that is already saved, when it was drawn on a screenshot of this same size.
        if session.detection_region is not None and (session.calibration_video_width, session.calibration_video_height) == (width, height):
            self._box = session.detection_region
        else:
            self._box = None
        notes = ["Drag a box around where the skulls appear."]
        if session.is_loaded and (session.width, session.height) != (width, height):
            notes.append(
                f"Your screenshot is {width} x {height} but your video is {session.width} x {session.height} -- "
                "a screenshot at the same size as your recordings gives the best result."
            )
        self.area_result.configure(text=" ".join(notes), text_color=self.colors["text_secondary"])
        self._draw_canvas()

    def _draw_canvas(self) -> None:
        canvas = self.canvas
        canvas.delete("all")
        if self._shot is None:
            canvas.configure(height=190)
            canvas.create_text(
                CANVAS_MAX_W // 2, 95, text="Upload a screenshot, then drag a box on it", fill=self.colors["text_secondary"],
                font=("Segoe UI", 12),
            )
            return
        height, width = self._shot.shape[:2]
        self._fit = min(CANVAS_MAX_W / width, CANVAS_MAX_H / height, 1.0)
        shown_w, shown_h = max(1, int(width * self._fit)), max(1, int(height * self._fit))
        picture = Image.fromarray(cv2.cvtColor(self._shot, cv2.COLOR_BGR2RGB)).resize((shown_w, shown_h))
        self._tk_image = ImageTk.PhotoImage(picture)
        canvas.configure(width=shown_w, height=shown_h)
        canvas.create_image(0, 0, anchor="nw", image=self._tk_image)
        if self._box is not None:
            x, y, w, h = (value * self._fit for value in self._box)
            canvas.create_rectangle(x, y, x + w, y + h, outline=BOX_COLOUR, width=2)
            canvas.create_text(x + 4, max(9, y - 9), text="SEARCH BOX", anchor="w", fill=BOX_COLOUR, font=("Segoe UI", 10, "bold"))

    def _on_press(self, event) -> None:
        if self._shot is None or self._working:
            return
        self._drag_start = (event.x, event.y)
        self.canvas.delete("drag")

    def _on_drag(self, event) -> None:
        if self._drag_start is None:
            return
        x0, y0 = self._drag_start
        self.canvas.delete("drag")
        self.canvas.create_rectangle(x0, y0, event.x, event.y, outline=BOX_COLOUR, width=2, dash=(4, 3), tags="drag")

    def _on_release(self, event) -> None:
        if self._drag_start is None or self._shot is None:
            return
        x0, y0 = self._drag_start
        self._drag_start = None
        self.canvas.delete("drag")
        left, right = sorted((x0, event.x))
        top, bottom = sorted((y0, event.y))
        box = (round(left / self._fit), round(top / self._fit), round((right - left) / self._fit), round((bottom - top) / self._fit))
        if self._busy(self.area_result):
            return
        height, width = self._shot.shape[:2]
        box = skull_setup.clamp_box(box, width, height)
        if box[2] < skull_setup.MIN_BOX_SIZE or box[3] < skull_setup.MIN_BOX_SIZE:
            self.area_result.configure(text="That box is too small -- drag a bigger one around where the skulls appear.", text_color=self.colors["danger"])
            return
        self._box = box
        self._draw_canvas()
        self._start_learning()

    def _start_learning(self) -> None:
        """Measures the skull inside the box on a worker thread (matching every skull image over the box can take a
        few seconds on a big one), then saves the result back on the main thread."""
        if self._shot is None or self._box is None or self._working:
            return
        self._generation += 1
        generation, shot, box = self._generation, self._shot, self._box
        self._working = True
        self.area_result.configure(text="Measuring the skull inside the box...", text_color=self.colors["text_secondary"])
        session = self.app.session

        def worker() -> None:
            try:
                outcome = (skull_setup.plan_from_screenshot(session, shot, box), None)
            except Exception as exc:  # noqa: BLE001 - reported inside the panel, never a crash
                outcome = (None, exc)
            self.app.post_to_main(lambda: self._learning_done(generation, outcome))

        threading.Thread(target=worker, daemon=True).start()

    def _learning_done(self, generation: int, outcome: tuple) -> None:
        if not self.winfo_exists():
            return
        self._working = False
        if generation != self._generation:
            return
        plan, error = outcome
        if error is not None:
            if isinstance(error, skull_setup.SkullSetupError):
                self.area_result.configure(text=str(error), text_color=self.colors["danger"])
            else:
                app_log.log_exception_text(f"SKULL SETUP: measuring the skull failed: {error!r}")
                self.area_result.configure(text=f"Could not measure the skull: {error}", text_color=self.colors["danger"])
            return
        try:
            result = skull_setup.apply_plan(self.app.session, plan)
        except OSError as exc:
            dialogs.show_error(
                self.app.root, self.colors, "FILE OPERATION FAILED", "Could not save the search box.",
                why=[str(exc), "The drive may be full."], what_to_do="Free some disk space and try again.",
            )
            return
        app_log.event("skullsetup.box.saved", width=result.region[2], height=result.region[3], found=result.found)
        self._show_result(result)
        self._changed()

    def _show_result(self, result: skull_setup.ScreenshotResult) -> None:
        colors = self.colors
        _x, _y, w, h = result.region
        saved = f"Search box saved ({w} x {h} px)."
        if result.found:
            count = len(self.app.session.reference_images)
            text = (
                f"✓ {saved} A skull was found inside it ({result.best_confidence:.0%} match) and it is "
                f"{result.onscreen_width:.0f} px wide on screen -- your {count} skull image{'s are' if count != 1 else ' is'} "
                "now matched at that size."
            )
            colour = colors["success"]
        elif not self.app.session.reference_images:
            text = f"✓ {saved} Add skull images in step 1 so the app can measure the skull from this screenshot."
            colour = colors["success"]
        else:
            pct = f"{result.best_confidence:.0%}" if result.best_confidence else "0%"
            text = (
                f"{saved} But no skull image was recognised inside the box (best match {pct}), so the skull images keep their "
                "old sizes. Make sure a skull is visible inside the box, or add a skull image that looks more like it."
            )
            colour = colors["danger"]
        if result.oversized:
            text += (
                f"  ⚠ {', '.join(result.oversized)} {'is' if len(result.oversized) == 1 else 'are'} still bigger than the box "
                "and could never match -- measure again with a skull inside the box."
            )
            colour = colors["danger"]
        self.area_result.configure(text=text, text_color=colour)
