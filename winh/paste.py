"""Insert dictated text into the focused app via clipboard paste."""

from __future__ import annotations

import logging
import time
from dataclasses import dataclass

import win32clipboard
import win32con

from .win32util import get_foreground_window, send_ctrl_v, send_unicode_text

log = logging.getLogger(__name__)

TEXT_FORMATS = {
    win32con.CF_TEXT,
    win32con.CF_OEMTEXT,
    win32con.CF_UNICODETEXT,
    win32con.CF_LOCALE,
}


@dataclass
class ClipboardSnapshot:
    restorable: bool
    had_text: bool
    text: str | None


@dataclass
class Delivery:
    status: str  # pasted | copied | typed | failed
    snapshot: ClipboardSnapshot | None = None
    sequence: int | None = None
    placed_text: str | None = None
    error: str | None = None


def _open_clipboard(retries: int = 12, delay: float = 0.02) -> bool:
    for _ in range(retries):
        try:
            win32clipboard.OpenClipboard()
            return True
        except Exception:
            time.sleep(delay)
    return False


def snapshot_clipboard() -> ClipboardSnapshot:
    if not _open_clipboard():
        return ClipboardSnapshot(False, False, None)
    try:
        formats: list[int] = []
        fmt = 0
        while True:
            fmt = win32clipboard.EnumClipboardFormats(fmt)
            if not fmt:
                break
            formats.append(fmt)
        text = None
        had_text = False
        if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
            try:
                text = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
                had_text = True
            except Exception:
                text = None
        elif win32clipboard.IsClipboardFormatAvailable(win32con.CF_TEXT):
            try:
                text = win32clipboard.GetClipboardData(win32con.CF_TEXT)
                if isinstance(text, bytes):
                    text = text.decode("mbcs", errors="replace")
                had_text = True
            except Exception:
                text = None
        restorable = (not formats) or all(f in TEXT_FORMATS for f in formats)
        return ClipboardSnapshot(restorable, had_text, text if had_text else None)
    except Exception:
        log.exception("Could not snapshot clipboard")
        return ClipboardSnapshot(False, False, None)
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass


def _set_clipboard_text(text: str) -> bool:
    if not _open_clipboard():
        return False
    try:
        win32clipboard.EmptyClipboard()
        win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, text)
        return True
    except Exception:
        log.exception("Could not write clipboard")
        return False
    finally:
        try:
            win32clipboard.CloseClipboard()
        except Exception:
            pass


def restore_clipboard(snapshot: ClipboardSnapshot | None, sequence: int | None, placed_text: str | None) -> None:
    """Put the previous plain-text clipboard back if nothing else changed it."""
    if snapshot is None or not snapshot.restorable or sequence is None:
        return
    try:
        if win32clipboard.GetClipboardSequenceNumber() != sequence:
            return
        if not _open_clipboard():
            return
        try:
            if win32clipboard.IsClipboardFormatAvailable(win32con.CF_UNICODETEXT):
                current = win32clipboard.GetClipboardData(win32con.CF_UNICODETEXT)
            else:
                current = None
            if current != placed_text:
                return
            win32clipboard.EmptyClipboard()
            if snapshot.had_text and snapshot.text is not None:
                win32clipboard.SetClipboardData(win32con.CF_UNICODETEXT, snapshot.text)
        finally:
            win32clipboard.CloseClipboard()
    except Exception:
        log.exception("Could not restore clipboard")


def _copy_for_manual_paste(text: str) -> Delivery:
    if _set_clipboard_text(text):
        return Delivery("copied")
    return Delivery("failed", error="Clipboard is busy")


def deliver_text(text: str, target_hwnd: int, append_space: bool = True) -> Delivery:
    """Paste into target_hwnd when it is still focused; otherwise copy to clipboard."""
    text = (text or "").strip()
    if not text:
        return Delivery("failed", error="Empty transcript")

    focused = get_foreground_window()
    if not target_hwnd or focused != target_hwnd:
        return _copy_for_manual_paste(text)

    pasted = text + (" " if append_space and not text.endswith((" ", "\n")) else "")
    snapshot = snapshot_clipboard()
    if not _set_clipboard_text(pasted):
        # Clipboard unavailable: type the text directly without touching it.
        if get_foreground_window() == target_hwnd and send_unicode_text(pasted):
            return Delivery("typed")
        return Delivery("failed", error="Could not paste or copy")

    sequence = int(win32clipboard.GetClipboardSequenceNumber())
    if get_foreground_window() != target_hwnd:
        return Delivery("copied", snapshot=None, sequence=sequence, placed_text=pasted)

    if send_ctrl_v():
        return Delivery("pasted", snapshot=snapshot, sequence=sequence, placed_text=pasted)

    # Ctrl+V was blocked (often an elevated window); leave text on clipboard.
    return Delivery("copied", snapshot=None, sequence=sequence, placed_text=pasted)
