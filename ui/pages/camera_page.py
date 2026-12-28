"""
ui/pages/camera_page.py
--------------------------
CAMERA: puts the video of you over your gameplay in DaVinci Resolve.

  LONG VIDEO   a copy of the timeline open in Resolve, with the camera in a corner
  CAMERA FILES where the camera recordings are, and how far the camera lags behind the game

LayoutPage holds what this tab shares with EDIT YOUTUBE SHORT (ui/pages/short_page.py), where the vertical layout
lives. Each layout has a small picture showing exactly where the camera will land (the same arithmetic Resolve is given), so
moving and resizing it never needs doing by hand in Resolve. The work itself is resolve/camera_overlay.py.
"""

from __future__ import annotations

import os
import threading
from tkinter import filedialog
from typing import Optional

import customtkinter as ctk
import cv2
from PIL import Image, ImageDraw, ImageFont

import ui.devtools as devtools
from core import app_log
from data import camera
from data.config import CAMERA_LAG_RANGE, CAMERA_SIZE_RANGE, CAMERA_ZOOM_RANGE, save_config
from resolve.camera_overlay import LONG, SHORT, CameraOverlayError, build_camera_timeline
from resolve.resolve_controller import ResolveConnectionError, get_current_project, get_resolve
from video.video_probe import extract_frame

CORNER_LABELS = {
    "top_left": "Top left", "top_right": "Top right", "bottom_left": "Bottom left", "bottom_right": "Bottom right",
}
PREVIEW_SIZES = {LONG: (320, 180), SHORT: (146, 260)}
_EXPLAIN_WIDTH = 370          # fits beside the picture at the window's smallest width
_SIZE_STEP = 0.05
_ZOOM_STEP = 0.01
_LAG_STEP = 0.05

_EXPLAIN = {
    LONG: (
        "Open your gameplay timeline in Resolve first (the full one, or the one DELETE DEAD AIR made). A copy is made with your "
        "camera in the corner, cut to match every piece. Your own timeline is not changed.\n\n"
        "The bottom right corner covers the ammo count and the bottom left covers the minimap."
    ),
    SHORT: (
        "Open the timeline of the clip you want as a Short, then press the button. The copy is vertical, the gameplay "
        "is zoomed to your number, and your camera sits in the corner.\n\n"
        "At 25% in a bottom corner the camera fits the black strip under the gameplay, so it hides nothing."
    ),
    "files": (
        "Record the camera in OBS into a folder called Camera inside the folder your recordings go to. Files that "
        "start at the same time as a recording are matched to it by name.\n\n"
        "Camera lag: if your reactions show up after what happens in the game, raise it."
    ),
}


def draw_preview(kind: str, frame_bgr, corner: str, size: float, zoom: float, accent: str) -> Image.Image:
    """What the finished video looks like: the gameplay and the box the camera will fill."""
    width, height = (1920, 1080) if kind == LONG else camera.SHORT_SIZE
    shown_width, shown_height = PREVIEW_SIZES[kind]
    scale = shown_width / width
    picture = Image.new("RGB", (shown_width, shown_height), (0, 0, 0))
    draw = ImageDraw.Draw(picture)

    if kind == LONG:
        game_width, game_height = width, height
    else:
        aspect = frame_bgr.shape[1] / frame_bgr.shape[0] if frame_bgr is not None else 16 / 9
        game_height = height * zoom
        game_width = game_height * aspect
    left, top = (width - game_width) / 2 * scale, (height - game_height) / 2 * scale
    size_on_screen = (max(1, round(game_width * scale)), max(1, round(game_height * scale)))
    if frame_bgr is not None:
        game = Image.fromarray(cv2.cvtColor(frame_bgr, cv2.COLOR_BGR2RGB)).resize(size_on_screen)
    else:
        game = Image.new("RGB", size_on_screen, (58, 66, 74))
    picture.paste(game, (round(left), round(top)))
    font = ImageFont.load_default(size=13)
    if frame_bgr is None:
        draw.text((shown_width / 2, shown_height / 2), "GAMEPLAY", fill=(200, 200, 205), font=font, anchor="mm")

    margin = 0 if kind == SHORT else camera.LONG_MARGIN
    box = camera.place(camera.Layout(width, height, corner, size, margin), 1920, 1080).box
    box = [round(value * scale) for value in box]
    box = [box[0], box[1], max(box[0] + 2, box[2] - 1), max(box[1] + 2, box[3] - 1)]
    draw.rectangle(box, fill=accent, outline=(255, 255, 255), width=1)
    draw.text(((box[0] + box[2]) / 2, (box[1] + box[3]) / 2), "YOU", fill=(255, 255, 255), font=font, anchor="mm")
    return picture


class LayoutPage(ctk.CTkFrame):
    """A tab with camera layouts: each has its controls, a picture, a button, and what came of pressing it."""

    def __init__(self, master, app, colors: dict, ref_page: str, title: str, subtitle: str):
        super().__init__(master, fg_color=colors["bg"])
        self.app = app
        self.colors = colors
        self.ref_page = ref_page
        self._busy = False
        self._threads: list = []
        self._still = None                           # (video path, frame) behind the preview pictures
        self._still_wanted = None
        self.previews: dict = {}
        self.build_buttons: dict = {}
        self.status_labels: dict = {}
        self.value_labels: dict = {}

        devtools.page_label(self, app, colors, ref_page)
        ctk.CTkLabel(
            self, text=title, font=("Segoe UI", 22, "bold"), text_color=colors["text_primary"]
        ).pack(anchor="w", padx=28, pady=(22, 0))
        ctk.CTkLabel(
            self, text=subtitle, font=("Segoe UI", 12), text_color=colors["text_secondary"],
        ).pack(anchor="w", padx=28, pady=(0, 6))
        self.body = ctk.CTkScrollableFrame(self, fg_color="transparent")
        self.body.pack(fill="both", expand=True, padx=20, pady=(0, 10))

    # ------------------------------------------------------------------
    # Layout
    # ------------------------------------------------------------------
    def _card(self, parent, identifier: str, title: str, explanation: str):
        """A panel with its controls on the left and its explanation on the right. Returns (panel, controls)."""
        colors = self.colors
        panel = ctk.CTkFrame(parent, fg_color=colors["panel"], corner_radius=10)
        panel.pack(fill="x", padx=8, pady=(0, 10))
        devtools.section_label(parent, self.app, colors, identifier, self.ref_page, anchor=panel, side="inside")
        panel.grid_columnconfigure(2, weight=1)
        controls = ctk.CTkFrame(panel, fg_color="transparent")
        controls.grid(row=0, column=0, sticky="nw", padx=(18, 16), pady=14)
        ctk.CTkLabel(
            controls, text=title, font=("Segoe UI", 15, "bold"), text_color=colors["text_primary"]
        ).pack(anchor="w", pady=(0, 8))
        panel.explanation = ctk.CTkLabel(
            panel, text=explanation, font=("Segoe UI", 12), text_color=colors["text_secondary"], justify="left",
            anchor="nw", wraplength=_EXPLAIN_WIDTH,
        )
        panel.explanation.grid(row=0, column=2, sticky="nw", padx=(0, 18), pady=18)
        return panel, controls

    def _build_layout_card(self, parent, kind: str, title: str, button_text: str) -> None:
        colors, config = self.colors, self.app.config
        panel, controls = self._card(parent, f"CAMERA_{kind.upper()}", title, _EXPLAIN[kind])
        self.build_buttons[kind] = devtools.dev_button(
            controls, self.app, colors, f"CAMERA_{kind.upper()}_BUILD", self.ref_page, f"CAMERA_{kind.upper()}",
            text=button_text, fg_color=colors["button"], hover_color=colors["button_hover"],
            font=("Segoe UI", 14, "bold"), height=40, width=280, command=lambda: self._build(kind),
            pack_opts={"anchor": "w"},
        )
        ctk.CTkLabel(controls, text="Camera corner", text_color=colors["text_secondary"]).pack(anchor="w", pady=(10, 2))
        corners = ctk.CTkSegmentedButton(
            controls, values=list(CORNER_LABELS.values()), font=("Segoe UI", 12),
            selected_color=colors["button_lit"], selected_hover_color=colors["button_hover"],
            command=lambda label, kind=kind: self._set_corner(kind, label),
        )
        corners.set(CORNER_LABELS[getattr(config, f"camera_{kind}_corner")])
        corners.pack(anchor="w")
        self.value_labels[f"{kind}_corner"] = corners
        self._stepper(controls, f"{kind}_size", "Camera size", f"camera_{kind}_size", _SIZE_STEP, CAMERA_SIZE_RANGE,
                      lambda value: f"{round(value * 100)}%")
        if kind == SHORT:
            self._stepper(controls, "short_zoom", "Gameplay zoom", "camera_short_zoom", _ZOOM_STEP / 10,
                          CAMERA_ZOOM_RANGE, lambda value: f"{value:.3f}")
        self.status_labels[kind] = ctk.CTkLabel(
            controls, text="", font=("Segoe UI", 12), text_color=colors["text_secondary"], wraplength=380,
            justify="left", anchor="w",
        )
        self.status_labels[kind].pack(anchor="w", pady=(8, 0))
        self.previews[kind] = ctk.CTkLabel(panel, text="")
        self.previews[kind].grid(row=0, column=1, sticky="n", padx=(0, 16), pady=18)

    def _stepper(self, parent, key: str, title: str, setting: str, step: float, bounds, show) -> None:
        colors = self.colors
        row = ctk.CTkFrame(parent, fg_color="transparent")
        row.pack(anchor="w", pady=(10, 0))
        ctk.CTkLabel(row, text=title, width=150, anchor="w", text_color=colors["text_secondary"]).pack(side="left")
        value = ctk.CTkLabel(row, text=show(getattr(self.app.config, setting)), width=70, text_color=colors["text_primary"])

        def change(direction: int) -> None:
            low, high = bounds
            new = min(high, max(low, round(getattr(self.app.config, setting) + direction * step, 3)))
            setattr(self.app.config, setting, new)
            self._save()
            value.configure(text=show(new))
            self._setting_changed()

        for sign, direction in (("-", -1), ("+", 1)):
            button = ctk.CTkButton(
                row, text=sign, width=32, height=28, fg_color=colors["panel_alt"], hover_color=colors["border"],
                text_color=colors["text_primary"], font=("Segoe UI", 15, "bold"),
                command=lambda d=direction: change(d),
            )
            self.value_labels[f"{key}{sign}"] = button
            button.pack(side="left")
            if direction < 0:
                value.pack(side="left")
        self.value_labels[key] = value

    # ------------------------------------------------------------------
    # Settings
    # ------------------------------------------------------------------
    def _save(self) -> None:
        try:
            save_config(self.app.config)
        except OSError:
            pass  # only a preference; it simply isn't remembered

    def _set_corner(self, kind: str, label: str) -> None:
        corner = next(key for key, text in CORNER_LABELS.items() if text == label)
        setattr(self.app.config, f"camera_{kind}_corner", corner)
        self._save()
        self._draw_previews()

    def _setting_changed(self) -> None:
        self._draw_previews()

    def camera_choice(self):
        """(camera_for, is_camera) from what is chosen on the CAMERA tab, fixed for the length of one build."""
        manual, folder = self.app.camera_manual_file, self.app.config.camera_folder

        def is_camera(path: str) -> bool:
            if manual and os.path.normcase(os.path.abspath(path)) == os.path.normcase(manual):
                return True
            return camera.is_camera_file(path, folder)

        def camera_for(recording: str) -> Optional[str]:
            return manual or camera.find_camera_file(recording, folder)

        return camera_for, is_camera

    # ------------------------------------------------------------------
    # The preview pictures
    # ------------------------------------------------------------------
    def _draw_previews(self) -> None:
        config = self.app.config
        frame = self._still[1] if self._still and self._still[0] == self.app.video_path else None
        for kind, label in self.previews.items():
            picture = draw_preview(
                kind, frame, getattr(config, f"camera_{kind}_corner"), getattr(config, f"camera_{kind}_size"),
                config.camera_short_zoom, self.colors["accent"],
            )
            image = ctk.CTkImage(light_image=picture, dark_image=picture, size=picture.size)
            label.configure(image=image, text="")
            label.image = image

    def _fetch_still(self) -> None:
        """A frame of gameplay for the pictures: the first kill if there is one (a recording's first seconds are
        usually a loading screen)."""
        path, metadata = self.app.video_path, self.app.metadata
        if not path or not metadata or self._still_wanted == path:
            return
        self._still_wanted = path
        index = self.app.events[0].preview_frame if self.app.events else int(metadata.frame_count * 0.4)

        def worker() -> None:
            frame = extract_frame(path, index)
            self.app.post_to_main(lambda: self._show_still(path, frame))

        self._spawn(worker)

    def _show_still(self, path: str, frame) -> None:
        if frame is not None and path == self.app.video_path:
            self._still = (path, frame)
            self._draw_previews()

    # ------------------------------------------------------------------
    # Building in Resolve
    # ------------------------------------------------------------------
    def _spawn(self, target, *args) -> None:
        self._threads = [t for t in self._threads if t.is_alive()]
        thread = threading.Thread(target=target, args=args, daemon=True)
        self._threads.append(thread)
        thread.start()

    def _set_status(self, kind: str, text: str, colour: str) -> None:
        self.status_labels[kind].configure(text=text, text_color=colour)

    def _build(self, kind: str) -> None:
        camera_for, is_camera = self.camera_choice()
        config = self.app.config
        corner, size = getattr(config, f"camera_{kind}_corner"), getattr(config, f"camera_{kind}_size")
        lag, zoom = config.camera_lag_seconds, config.camera_short_zoom
        self._run_build(
            kind, lambda project: build_camera_timeline(project, kind, corner, size, camera_for, is_camera, lag, zoom))

    def _enable_buttons(self, enabled: bool) -> None:
        for button in self.build_buttons.values():
            button.configure(state="normal" if enabled else "disabled")

    def _run_build(self, key: str, work) -> None:
        """Runs `work(project)` against Resolve off the window's thread; what came of it is written at `key`."""
        if self._busy:
            return
        self._busy = True
        self._enable_buttons(False)
        for label in self.status_labels.values():
            label.configure(text="")
        self._set_status(key, "Working in DaVinci Resolve...", self.colors["accent"])
        self._spawn(self._build_worker, key, work)

    def _build_worker(self, key: str, work) -> None:
        result, problem = None, None
        try:
            result = work(get_current_project(get_resolve()))
        except (ResolveConnectionError, CameraOverlayError) as exc:
            problem = str(exc)
        except Exception as exc:  # noqa: BLE001 - surfaced to the user, never lost on the thread
            problem = f"Unexpected error while talking to Resolve: {exc}"
        self.app.post_to_main(lambda: self._on_built(key, result, problem))

    def _on_built(self, key: str, result, problem: Optional[str]) -> None:
        self._busy = False
        self._enable_buttons(True)
        if problem is not None:
            app_log.error(f"CAMERA ({key}): {problem}")
            self._set_status(key, problem, self.colors["danger"])
            return
        app_log.event(
            f"camera.{result.kind}", pieces=result.camera_pieces, expected=result.expected_camera_pieces,
            missing=len(result.missing), outside=result.outside, retimed=result.retimed, refused=result.not_set,
        )
        lines, fine = describe(result)
        self._set_status(key, lines, self.colors["success"] if fine else self.colors["text_primary"])

    # ------------------------------------------------------------------
    # Page hooks
    # ------------------------------------------------------------------
    def on_show(self) -> None:
        self.refresh()

    def refresh(self) -> None:
        self._draw_previews()
        self._fetch_still()

    def shutdown(self, wait: float = 0.5) -> None:
        for thread in list(self._threads):
            if thread.is_alive() and thread is not threading.current_thread():
                thread.join(timeout=wait)
        self._threads = [t for t in self._threads if t.is_alive()]


class CameraPage(LayoutPage):
    def __init__(self, master, app, colors: dict):
        super().__init__(
            master, app, colors, "CAMERA", "CAMERA",
            "Puts the video of you over your gameplay in DaVinci Resolve. For Shorts, use EDIT YOUTUBE SHORT.",
        )
        self._build_layout_card(self.body, LONG, "LONG VIDEO", "ADD CAMERA TO LONG VIDEO")
        self._build_files_card(self.body)

    def refresh(self) -> None:
        self._refresh_files()
        super().refresh()

    def _build_files_card(self, parent) -> None:
        colors = self.colors
        panel, controls = self._card(parent, "CAMERA_FILES", "YOUR CAMERA RECORDINGS", _EXPLAIN["files"])
        self.found_label = ctk.CTkLabel(
            controls, text="", font=("Segoe UI", 13, "bold"), text_color=colors["text_primary"], wraplength=460,
            justify="left", anchor="w",
        )
        self.found_label.pack(anchor="w")
        self.folder_label = ctk.CTkLabel(
            controls, text="", font=("Segoe UI", 12), text_color=colors["text_secondary"], wraplength=460,
            justify="left", anchor="w",
        )
        self.folder_label.pack(anchor="w", pady=(4, 6))
        row = ctk.CTkFrame(controls, fg_color="transparent")
        row.pack(anchor="w")
        for identifier, text, command in (
            ("CAMERA_FOLDER", "CHOOSE FOLDER", self._choose_folder),
            ("CAMERA_FILE", "CHOOSE ONE FILE", self._choose_file),
            ("CAMERA_AUTOMATIC", "AUTOMATIC", self._automatic),
        ):
            self.value_labels[identifier] = devtools.dev_button(
                row, self.app, colors, identifier, "CAMERA", "CAMERA_FILES",
                text=text, fg_color=colors["panel_alt"], hover_color=colors["border"], text_color=colors["text_primary"],
                command=command, pack_opts={"side": "left", "padx": (0, 8)},
            )
        self._stepper(controls, "lag", "Camera lag", "camera_lag_seconds", _LAG_STEP, CAMERA_LAG_RANGE,
                      lambda value: f"{value:+.2f} s" if value else "0.00 s")

    def _choose_folder(self) -> None:
        folder = filedialog.askdirectory(title="Choose the folder your camera records into", mustexist=True)
        if not folder:
            return
        loaded = self.app.video_path
        if loaded and os.path.normcase(os.path.abspath(folder)) == os.path.normcase(os.path.dirname(os.path.abspath(loaded))):
            self.app.notify(
                "warning", "That is your gameplay folder",
                "Choose the folder your camera records into, not the one holding the gameplay recordings.",
            )
            return
        self.app.config.camera_folder = os.path.normpath(folder)
        self.app.camera_manual_file = None
        self._save()
        self._refresh_files()

    def _choose_file(self) -> None:
        path = filedialog.askopenfilename(
            title="Choose the camera recording",
            filetypes=[("Video files", " ".join(f"*{ext}" for ext in camera.VIDEO_EXTENSIONS))],
        )
        if path:
            self.app.camera_manual_file = os.path.normpath(path)
            self._refresh_files()

    def _automatic(self) -> None:
        self.app.camera_manual_file = None
        self.app.config.camera_folder = ""
        self._save()
        self._refresh_files()

    def _refresh_files(self) -> None:
        folder = self.app.config.camera_folder
        self.folder_label.configure(
            text=f"Folder: {folder}" if folder else "Folder: automatic (a folder called Camera beside your recordings)"
        )
        loaded = self.app.video_path
        manual = self.app.camera_manual_file
        if manual:
            text, colour = f"Using the file you chose: {os.path.basename(manual)}", self.colors["success"]
        elif not loaded:
            text, colour = "Camera files are matched when you press a button above.", self.colors["text_primary"]
        else:
            found = camera.find_camera_file(loaded, folder)
            if found:
                text, colour = f"✓ Found for {os.path.basename(loaded)}: {os.path.basename(found)}", self.colors["success"]
            else:
                text, colour = f"No camera recording found for {os.path.basename(loaded)} yet.", self.colors["text_primary"]
        self.found_label.configure(text=text, text_color=colour)


def describe(result):
    """(what to say about a finished build, whether it is all as it should be)."""
    lines = [f"✓ Made \"{result.timeline_name}\" in Resolve."]
    problems = []
    if result.camera_pieces:
        lines[0] += f" Your camera is on {result.camera_pieces} piece{'s' if result.camera_pieces != 1 else ''}."
    if result.skipped_seconds >= 1:
        lines.append(f"It starts when you are back in: {result.skipped_seconds:.0f} s of death screen left out.")
    if result.missing:
        problems.append(f"No camera footage found for {', '.join(result.missing)}, so there is none there.")
    if result.camera_pieces < result.expected_camera_pieces:
        problems.append(f"Only {result.camera_pieces} of {result.expected_camera_pieces} camera pieces were placed.")
    if result.outside:
        problems.append(f"{result.outside} piece(s) are past the end of the camera recording.")
    if result.retimed:
        problems.append(f"{result.retimed} slowed or sped-up piece(s): your camera runs at normal speed there.")
    if result.not_set:
        problems.append(f"Resolve refused {result.not_set} size or position change(s): check the picture in Resolve.")
    return "\n".join(lines + problems), not problems
