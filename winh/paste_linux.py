"""Linux paste: put the transcript on the Wayland clipboard and send Ctrl+V.

Same shape as the Windows module (``Delivery`` / ``deliver_text`` /
``restore_clipboard``) so ``app.py`` does not care which platform is running.

Focus tracking: on Wayland there is no global "which window has focus" query
for ordinary clients, so we cannot prove the focus did not move between
recording and insertion the way ``get_foreground_window`` does on Windows.
We paste into whatever is focused now; if wrote the clipboard we restore the
previous plain-text clipboard a moment later when the clipboard still holds
our transcript.
"""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

from . import linux

log = logging.getLogger(__name__)


@dataclass
class ClipboardSnapshot:
    restorable: bool
    text: str | None


@dataclass
class Delivery:
    status: str  # pasted | copied | typed | failed
    snapshot: ClipboardSnapshot | None = None
    placed_text: str | None = None
    error: str | None = None


def snapshot_clipboard() -> ClipboardSnapshot:
    restorable, text = linux.clipboard_snapshot()
    return ClipboardSnapshot(restorable=restorable, text=text)


def restore_clipboard(snapshot: ClipboardSnapshot | None, placed_text: str | None) -> None:
    """Put the previous plain-text clipboard back if nothing else changed it."""
    if snapshot is None or not snapshot.restorable or placed_text is None:
        return
    try:
        current = linux.clipboard_get_text()
        if current != placed_text:
            return
        if snapshot.text is None:
            # Nothing text-like was there before. wl-copy has no "clear", so we
            # put an empty string back (clipboard is then empty text).
            linux.clipboard_set_text("")
        else:
            linux.clipboard_set_text(snapshot.text)
    except Exception:
        log.exception("Could not restore Wayland clipboard")


def _copy_for_manual_paste(text: str) -> Delivery:
    if linux.clipboard_set_text(text):
        return Delivery("copied")
    return Delivery("failed", error="Clipboard unavailable")


def deliver_text(text: str, target: int, append_space: bool = True) -> Delivery:
    """Paste at the current Wayland focus; fall back to copy-only."""
    text = (text or "").strip()
    if not text:
        return Delivery("failed", error="Empty transcript")

    pasted = text + (" " if append_space and not text.endswith((" ", "\n")) else "")
    snapshot = snapshot_clipboard()
    if not linux.clipboard_set_text(pasted):
        # Clipboard unavailable: type the text through uinput instead.
        if linux.send_unicode_text(pasted):
            return Delivery("typed")
        return Delivery("failed", error="Could not paste or copy")

    time.sleep(0.06)
    if linux.send_ctrl_v():
        return Delivery("pasted", snapshot=snapshot, placed_text=pasted)

    # Ctrl+V was blocked (some apps / remotes); leave text on the clipboard.
    return Delivery("copied", snapshot=None, placed_text=pasted)
