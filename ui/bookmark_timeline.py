"""
ui/bookmark_timeline.py
--------------------------
BookmarkTimeline: a timeline for ONE test clip, used on the CALIBRATION page to decide WHEN a bookmark should be
placed relative to the skull.

You step through the clip frame by frame, mark the moment the skull appears (A) and the moment it is gone (G), and
drag the bookmark pin (the blue pointer) to wherever you want the bookmark to land: before the skull shows up, on
it, or after it has gone. The distance from "appears" to the pin is the bookmark time adjustment that gets saved
with the calibration -- the same number the signed-seconds box holds.

Pure display + a little state: no video decoding here (the page's scrubber owns the clip).
"""

from __future__ import annotations

from typing import Callable, Optional

import customtkinter as ctk
import tkinter as tk

PAD = 22                 # left/right margin inside the canvas, in pixels
TRACK_Y = 44             # vertical centre of the timeline bar


class BookmarkTimeline(ctk.CTkFrame):
    def __init__(self, parent, colors: dict, on_change: Optional[Callable[[], None]] = None, height: int = 92):
        super().__init__(parent, fg_color=colors["panel_alt"], corner_radius=8)
        self.colors = colors
        self._on_change = on_change
        self.duration = 0.0
        self.playhead: Optional[float] = None
        self.appears: Optional[float] = None
        self.gone: Optional[float] = None
        self.pointer: Optional[float] = None
        self.canvas = tk.Canvas(self, height=height, bg=colors["panel_alt"], highlightthickness=0)
        self.canvas.pack(fill="x", padx=6, pady=6)
        self.canvas.bind("<Configure>", lambda event: self._redraw())
        self.canvas.bind("<Button-1>", self._on_press)
        self.canvas.bind("<B1-Motion>", self._on_drag)
        self._redraw()

    # ------------------------------------------------------------------
    # State
    # ------------------------------------------------------------------
    def set_clip(self, duration_seconds: float) -> None:
        """A new clip: forget every mark."""
        self.duration = max(0.0, float(duration_seconds))
        self.playhead = self.appears = self.gone = self.pointer = None
        self._redraw()

    def set_playhead(self, seconds: Optional[float]) -> None:
        self.playhead = None if seconds is None else self._clamp(seconds)
        self._redraw()

    def set_appears(self, seconds: float, default_offset: float = 0.0) -> None:
        """Marks when the skull appears. If the pin hasn't been placed yet it lands `default_offset` seconds from
        there (the bookmark adjustment already in force), so what you see is the current setting."""
        self.appears = self._clamp(seconds)
        if self.pointer is None:
            self.pointer = self._clamp(self.appears + default_offset)
        self._changed()

    def set_gone(self, seconds: float) -> None:
        self.gone = self._clamp(seconds)
        self._changed()

    def set_pointer(self, seconds: float) -> None:
        self.pointer = self._clamp(seconds)
        self._changed()

    def _clamp(self, seconds: float) -> float:
        return min(max(0.0, float(seconds)), self.duration) if self.duration > 0 else 0.0

    def _changed(self) -> None:
        self._redraw()
        if self._on_change is not None:
            self._on_change()

    # ------------------------------------------------------------------
    # What the marks mean
    # ------------------------------------------------------------------
    @property
    def offset_seconds(self) -> Optional[float]:
        """Pin minus 'appears': negative = the bookmark goes BEFORE the skull shows, positive = after. None until both
        are placed."""
        if self.appears is None or self.pointer is None:
            return None
        return round(self.pointer - self.appears, 3)

    def describe(self) -> str:
        if self.duration <= 0:
            return "Pick a test clip to place the bookmark on."
        if self.appears is None:
            return "Step to the frame where the skull first appears and press SKULL APPEARS HERE."
        offset = self.offset_seconds
        if offset is None:
            return "Drag the blue pin to where the bookmark should go."
        if abs(offset) < 0.0005:
            where = "exactly when the skull appears"
        elif offset < 0:
            where = f"{abs(offset):.2f} s before the skull appears"
        else:
            where = f"{offset:.2f} s after the skull appears"
        text = f"Bookmark: {where} ({offset:+.2f} s)."
        if self.gone is not None and self.appears is not None:
            text += f"  The skull is on screen for {max(0.0, self.gone - self.appears):.2f} s."
        return text

    # ------------------------------------------------------------------
    # Drawing and dragging
    # ------------------------------------------------------------------
    def _x_for(self, seconds: float) -> float:
        width = max(1, self.canvas.winfo_width() - 2 * PAD)
        return PAD + (seconds / self.duration) * width if self.duration > 0 else PAD

    def _seconds_for(self, x: float) -> float:
        width = max(1, self.canvas.winfo_width() - 2 * PAD)
        return self._clamp(((x - PAD) / width) * self.duration) if self.duration > 0 else 0.0

    def _redraw(self) -> None:
        canvas, colors = self.canvas, self.colors
        canvas.delete("all")
        width = max(canvas.winfo_width(), 200)
        canvas.create_rectangle(PAD, TRACK_Y - 5, width - PAD, TRACK_Y + 5, fill=colors["border"], outline="")
        if self.duration <= 0:
            canvas.create_text(width / 2, TRACK_Y, text="no clip", fill=colors["text_secondary"], font=("Segoe UI", 10))
            return
        # second ticks (about every 1/2/5 seconds so they never crowd)
        step = 1 if self.duration <= 12 else 2 if self.duration <= 30 else 5
        second = 0
        while second <= self.duration + 1e-6:
            x = self._x_for(second)
            canvas.create_line(x, TRACK_Y + 5, x, TRACK_Y + 11, fill=colors["text_secondary"])
            canvas.create_text(x, TRACK_Y + 21, text=f"{second:g}s", fill=colors["text_secondary"], font=("Segoe UI", 8))
            second += step
        # the stretch where the skull is on screen
        if self.appears is not None:
            end = self.gone if self.gone is not None else self.appears
            canvas.create_rectangle(
                self._x_for(self.appears), TRACK_Y - 5, max(self._x_for(end), self._x_for(self.appears) + 2), TRACK_Y + 5,
                fill=colors["accent_dim"], outline=colors["accent"],
            )
            self._flag("A", self.appears, colors["success"], up=True)
        if self.gone is not None:
            self._flag("G", self.gone, colors["danger"], up=True)
        # where the clip is playing right now
        if self.playhead is not None:
            x = self._x_for(self.playhead)
            canvas.create_line(x, TRACK_Y - 14, x, TRACK_Y + 14, fill=colors["text_primary"], dash=(2, 2))
        # the bookmark pin
        if self.pointer is not None:
            x = self._x_for(self.pointer)
            canvas.create_line(x, 12, x, TRACK_Y + 8, fill=colors["accent"], width=2)
            canvas.create_polygon(x - 7, 4, x + 7, 4, x, 16, fill=colors["accent"], outline="")

    def _flag(self, letter: str, seconds: float, colour: str, up: bool) -> None:
        x = self._x_for(seconds)
        self.canvas.create_line(x, TRACK_Y - 20, x, TRACK_Y + 5, fill=colour, width=2)
        self.canvas.create_text(x + 8, TRACK_Y - 20, text=letter, fill=colour, font=("Segoe UI", 9, "bold"))

    def _on_press(self, event) -> None:
        if self.duration <= 0:
            return
        self.set_pointer(self._seconds_for(event.x))     # the pin jumps to where you press, then follows the drag

    def _on_drag(self, event) -> None:
        if self.duration > 0:
            self.set_pointer(self._seconds_for(event.x))
