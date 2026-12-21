"""Linux/Wayland implementations of the Win+H Voice platform layer.

The Windows build talks to Win32 directly (keyboard hook, SendInput, clipboard,
layered window).  On Linux we use the pieces that actually work under a GNOME
Wayland session:

* **hotkey**   — GNOME custom keybinding runs ``winh-trigger`` which writes to a
                 Unix socket owned by the running app (no global X11 grab works
                 for Wayland-native apps).
* **clipboard**— ``wl-clipboard`` (wl-copy / wl-paste).
* **paste**    — ``ydotool`` (uinput) sends Ctrl+V, plus ``ydotool type`` as a
                 fallback when Ctrl+V is blocked.
* **overlay**  — a GTK3 window forced onto the X11 backend (Xwayland), where we
                 can keep it above other windows without taking focus.
* **tray**     — GNOME here has no AppIndicator extension, so the tray is a
                 headless state tracker; settings are edited in ``config.json``
                 (plus the tray menu when a StatusNotifierWatcher exists).

Nothing in this module imports Win32.
"""

from __future__ import annotations

import logging
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

log = logging.getLogger(__name__)

SOCKET_NAME = "winhvoice.sock"


def runtime_dir() -> Path:
    base = os.environ.get("XDG_RUNTIME_DIR")
    if base:
        return Path(base)
    return Path("/tmp")


def socket_path() -> Path:
    return runtime_dir() / f"winhvoice-{os.getuid()}.sock"


# --- clipboard (wl-clipboard) -------------------------------------------

def _have(binary: str) -> bool:
    return shutil.which(binary) is not None


def _run(cmd: list[str], *, input_bytes: bytes | None = None, timeout: float = 3.0) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, input=input_bytes, capture_output=True, timeout=timeout)


def clipboard_available() -> bool:
    return _have("wl-copy") and _have("wl-paste")


def clipboard_snapshot() -> tuple[bool, str | None]:
    """Return (restorable_text, text) — only plain text is treated as restorable."""
    if not clipboard_available():
        return False, None
    try:
        types = _run(["wl-paste", "--list-types"], timeout=2.0).stdout.decode("utf-8", "replace").split()
        if not types:
            return True, None
        text_types = {"text/plain", "text/plain;charset=utf-8", "UTF8_STRING", "STRING", "TEXT"}
        if not any(t in text_types for t in types):
            return False, None
        out = _run(["wl-paste", "--no-newline"], timeout=2.0)
        if out.returncode != 0:
            return True, None
        return True, out.stdout.decode("utf-8", "replace")
    except Exception:
        log.exception("Could not snapshot Wayland clipboard")
        return False, None


def clipboard_set_text(text: str) -> bool:
    if not clipboard_available():
        return False
    try:
        # wl-copy forks a long-lived owner of the selection.  Piping its
        # stdout/stderr would block until that child exits, so send the data
        # on stdin and redirect its output to /dev/null: wl-copy then returns
        # immediately after handing the selection to the background process.
        out = subprocess.run(
            ["wl-copy"],
            input=text.encode("utf-8"),
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=3.0,
        )
        if out.returncode != 0:
            log.warning("wl-copy failed with exit code %s", out.returncode)
            return False
        return True
    except Exception:
        log.exception("Could not write Wayland clipboard")
        return False


def clipboard_get_text() -> str | None:
    if not clipboard_available():
        return None
    try:
        out = _run(["wl-paste", "--no-newline"], timeout=2.0)
        if out.returncode != 0:
            return None
        return out.stdout.decode("utf-8", "replace")
    except Exception:
        return None


# --- uinput text injection (ydotool) -------------------------------------

def _ydotool() -> str | None:
    return shutil.which("ydotool")


def send_ctrl_v() -> bool:
    """Synthesize Ctrl+V through /dev/uinput on whatever has the Wayland focus."""
    exe = _ydotool()
    if not exe:
        log.warning("ydotool is not installed; cannot paste")
        return False
    try:
        # ydotool 0.1.x uses key names joined by '+'.  The default 12 ms
        # key-delay is too fast for mutter to register the modifier on
        # Wayland, so slow it down (verified: 50 ms works reliably).
        out = _run(
            [exe, "key", "--delay", "100", "--key-delay", "50", "ctrl+v"],
            timeout=3.0,
        )
        if out.returncode != 0:
            log.warning("ydotool key failed: %s", out.stderr.decode("utf-8", "replace").strip())
            return False
        return True
    except Exception:
        log.exception("ydotool key failed")
        return False


def send_unicode_text(text: str) -> bool:
    exe = _ydotool()
    if not exe:
        return False
    try:
        out = _run([exe, "type", "--", text], timeout=10.0)
        return out.returncode == 0
    except Exception:
        log.exception("ydotool type failed")
        return False


# --- hotkey channel ------------------------------------------------------

def send_trigger(event: str) -> bool:
    """Client side used by the GNOME keybinding (see winh-trigger script)."""
    path = socket_path()
    deadline = time.monotonic() + 1.0
    while time.monotonic() < deadline:
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                s.settimeout(0.5)
                s.connect(str(path))
                s.sendall((event + "\n").encode("utf-8"))
            return True
        except OSError:
            time.sleep(0.05)
    return False
