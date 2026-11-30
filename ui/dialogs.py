"""
ui/dialogs.py
---------------
Messages for the user -- with no pop-up windows.

Nothing in this app opens a window to tell you something. `show_error()` and `show_info()` keep their old names so
every caller still works, but they now (1) write the message to the app log (core/app_log.py) and (2) hand it to a
"notifier" -- the in-window banner under the top bar (MainWindow.notify) -- which shows it where you are already
looking, and goes away again by itself (info) or when you click it (errors).

Errors keep the structured What happened / Why it may have happened / What to do shape (spec item 19), flattened
into one readable message.
"""

from __future__ import annotations

from typing import Callable, Optional, Sequence, Tuple

import customtkinter as ctk

from core import app_log

# notifier(level, title, text); level is "error" or "info". None until MainWindow registers its banner.
_notifier: Optional[Callable[[str, str, str], None]] = None


def set_notifier(notifier: Optional[Callable[[str, str, str], None]]) -> None:
    global _notifier
    _notifier = notifier


def _deliver(level: str, title: str, text: str) -> None:
    if _notifier is None:
        return                       # nowhere to show it (very early start-up, or shutting down): the log has it
    try:
        _notifier(level, title, text)
    except Exception as exc:  # noqa: BLE001 - telling the user must never itself fail
        app_log.exception("Could not show a notice", exc)


def show_info(parent, colors: dict, title: str, message: str) -> None:
    """An informational notice (shown in the banner, not logged as a problem)."""
    _deliver("info", title, message)


def show_error(
    parent,
    colors: dict,
    title: str,
    what_happened: str,
    why: Optional[Sequence[str]] = None,
    what_to_do: Optional[str] = None,
    action: Optional[Tuple[str, Callable[[], None]]] = None,
) -> None:
    """A structured error -- what happened, why it may have happened, what to do -- logged and shown in the banner.
    (`parent`, `colors` and `action` are accepted for the old call signature and not used any more.)"""
    parts = [what_happened.strip()]
    if why:
        parts.append("Possible causes: " + "; ".join(str(reason).strip().rstrip(".") for reason in why) + ".")
    if what_to_do:
        parts.append(what_to_do.strip())
    text = " ".join(parts)
    app_log.error(f"{title}: {text}")
    _deliver("error", title, text)


class InfoIcon(ctk.CTkLabel):
    """
    A small clickable ⓘ, dropped beside any setting whose meaning isn't
    obvious (spec item 16). Click shows a short explanation in the banner.
    """

    def __init__(self, parent, colors: dict, title: str, text: str, **kwargs):
        super().__init__(
            parent, text="ⓘ", font=("Segoe UI", 13), text_color=colors["text_secondary"], cursor="hand2", **kwargs
        )
        self.bind("<Button-1>", lambda e: show_info(self.winfo_toplevel(), colors, title, text))
