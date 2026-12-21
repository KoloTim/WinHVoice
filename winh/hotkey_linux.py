"""Linux hotkey transport: a Unix socket fed by the GNOME custom keybinding.

GNOME on Wayland gives no way to intercept a global key in-process (no
WH_KEYBOARD_LL; XGrabKey only sees Xwayland clients).  The supported route is a
custom keyboard shortcut that runs a command.  We register ``<Super>h`` to run
``winh-trigger hotkey`` which connects to this socket and sends a line.  The
listener turns those lines into the same ``("hotkey",)`` / ``("cancel",)``
events the Windows hook would emit.
"""

from __future__ import annotations

import logging
import os
import queue
import socket
import threading

from . import linux

log = logging.getLogger(__name__)


class HotkeyListener(threading.Thread):
    def __init__(self, event_queue: "queue.Queue[tuple]") -> None:
        super().__init__(name="WinHVoice-hotkey", daemon=True)
        self._events = event_queue
        self._recording = threading.Event()
        self._ready = threading.Event()
        self._stop_event = threading.Event()
        self._server: socket.socket | None = None
        self._path = linux.socket_path()
        self._ok = False

    def set_recording(self, active: bool) -> None:
        if active:
            self._recording.set()
        else:
            self._recording.clear()

    def wait_ready(self, timeout: float = 3.0) -> bool:
        self._ready.wait(timeout)
        return self._ok

    def _emit(self, event: str) -> None:
        try:
            self._events.put_nowait((event,))
        except queue.Full:
            log.warning("event queue full; dropped %s", event)

    def run(self) -> None:
        try:
            try:
                os.unlink(self._path)
            except FileNotFoundError:
                pass
            srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            srv.bind(str(self._path))
            os.chmod(self._path, 0o600)
            srv.listen(4)
            srv.settimeout(0.5)
            self._server = srv
            self._ok = True
            log.info("Win+H trigger socket ready at %s", self._path)
            self._ready.set()
        except OSError as exc:
            log.error("Could not open trigger socket %s: %s", self._path, exc)
            self._ready.set()
            return

        while not self._stop_event.is_set():
            try:
                conn, _ = self._server.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                conn.settimeout(0.3)
                try:
                    data = conn.recv(64).decode("utf-8", "replace").strip()
                except OSError:
                    continue
            for line in data.splitlines():
                line = line.strip()
                if line == "hotkey":
                    self._emit("hotkey")
                elif line == "cancel":
                    if self._recording.is_set():
                        self._emit("cancel")
                elif line == "dictate":
                    self._emit("tray_dictate")
                elif line == "settings":
                    self._emit("open_settings")
                elif line:
                    log.warning("Unknown trigger command: %r", line)

        try:
            self._server.close()
        except OSError:
            pass
        try:
            os.unlink(self._path)
        except OSError:
            pass

    def stop(self) -> None:
        self._stop_event.set()
        if self._server is not None:
            try:
                self._server.close()
            except OSError:
                pass
        self.join(timeout=2.0)
