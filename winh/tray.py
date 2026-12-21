"""System tray icon and menu."""

from __future__ import annotations

import logging
import queue
import threading

import pystray
from PIL import Image, ImageDraw

from . import config as cfgmod
from .audio import list_input_devices

log = logging.getLogger(__name__)

_IDLE_COLOR = (61, 107, 255, 255)
_REC_COLOR = (255, 90, 95, 255)
_BUSY_COLOR = (240, 164, 58, 255)
_ERROR_COLOR = (217, 83, 79, 255)


def _make_icon(state: str) -> Image.Image:
    if state == "recording":
        bg = _REC_COLOR
    elif state in ("busy",):
        bg = _BUSY_COLOR
    elif state == "error":
        bg = _ERROR_COLOR
    else:
        bg = _IDLE_COLOR

    size = 256
    img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((0, 0, size - 1, size - 1), radius=58, fill=bg)
    white = (255, 255, 255, 255)
    # Microphone capsule
    d.rounded_rectangle((100, 44, 156, 142), radius=28, fill=white)
    # Cradle arc
    d.arc((68, 86, 188, 194), start=0, end=180, fill=white, width=15)
    # Stem and base
    d.line([(128, 184), (128, 210)], fill=white, width=15)
    d.line([(94, 212), (162, 212)], fill=white, width=15)
    return img.resize((64, 64), Image.Resampling.LANCZOS)


class Tray:
    def __init__(self, config: dict, events: "queue.Queue[tuple]") -> None:
        self._events = events
        self._config = dict(config)
        self._devices = list_input_devices()
        self._stopping = False
        self.icon = pystray.Icon(
            cfgmod.APP_NAME,
            _make_icon("idle"),
            "Win+H Voice — starting",
            menu=self._build_menu(),
        )
        self._thread = threading.Thread(target=self._run, name="WinHVoice-tray", daemon=True)

    def start(self) -> None:
        self._thread.start()

    def _run(self) -> None:
        try:
            self.icon.run()
        except Exception:
            log.exception("Tray icon failed")

    def stop(self) -> None:
        self._stopping = True
        try:
            self.icon.stop()
        except Exception:
            log.exception("Error stopping tray icon")
        self._thread.join(timeout=2.0)

    def _send(self, event: str, *args) -> None:
        if not self._stopping:
            self._events.put((event, *args))

    def update_config(self, config: dict) -> None:
        self._config = dict(config)
        if not self._stopping:
            try:
                self.icon.update_menu()
            except Exception:
                log.exception("Could not refresh tray menu")

    def set_state(self, state: str, tooltip: str) -> None:
        if self._stopping:
            return
        try:
            self.icon.icon = _make_icon(state if state in ("recording", "busy", "error") else "idle")
            self.icon.title = f"Win+H Voice — {tooltip}"
            self.icon.update_menu()
        except Exception:
            log.exception("Could not update tray icon")

    def _build_menu(self) -> pystray.Menu:
        def is_default_mic(item) -> bool:
            return self._config.get("input_device") is None

        def make_mic_check(spec: dict):
            return lambda item: self._config.get("input_device") == spec

        def make_mic_action(spec: dict | None):
            return lambda icon, item: self._send("set_mic", spec)

        mic_items: list[pystray.MenuItem] = [
            pystray.MenuItem(
                "System default",
                make_mic_action(None),
                checked=is_default_mic,
                radio=True,
            )
        ]
        if self._devices:
            for dev in self._devices:
                spec = {"name": dev["name"], "hostapi": dev["hostapi"]}
                mic_items.append(
                    pystray.MenuItem(
                        dev["display_name"],
                        make_mic_action(spec),
                        checked=make_mic_check(spec),
                        radio=True,
                    )
                )
        else:
            mic_items.append(
                pystray.MenuItem("No input devices found", lambda icon, item: None, enabled=False)
            )

        def lang_check(code: str):
            return lambda item: self._config.get("language") == code

        def lang_action(code: str):
            return lambda icon, item: self._send("set_language", code)

        language_items = [
            pystray.MenuItem("Auto-detect", lang_action("auto"), checked=lang_check("auto"), radio=True),
            pystray.MenuItem("English", lang_action("en"), checked=lang_check("en"), radio=True),
            pystray.MenuItem("Deutsch", lang_action("de"), checked=lang_check("de"), radio=True),
        ]

        def model_check(name: str):
            return lambda item: self._config.get("model") == name

        def model_action(name: str):
            return lambda icon, item: self._send("set_model", name)

        model_items = [
            pystray.MenuItem(
                cfgmod.MODEL_LABELS.get(name, name),
                model_action(name),
                checked=model_check(name),
                radio=True,
            )
            for name in cfgmod.AVAILABLE_MODELS
        ]

        def device_check(name: str):
            return lambda item: self._config.get("device", "auto") == name

        def device_action(name: str):
            return lambda icon, item: self._send("set_device", name)

        device_items = [
            pystray.MenuItem(
                cfgmod.DEVICE_LABELS.get(name, name),
                device_action(name),
                checked=device_check(name),
                radio=True,
            )
            for name in cfgmod.DEVICES
        ]

        def autostart_checked(item) -> bool:
            return cfgmod.is_autostart_enabled()

        def autostart_action(icon, item) -> None:
            self._send("set_autostart", not cfgmod.is_autostart_enabled())

        return pystray.Menu(
            pystray.MenuItem("Dictate  (Win+H)", lambda icon, item: self._send("tray_dictate"), default=True),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Microphone", pystray.Menu(*mic_items)),
            pystray.MenuItem("Language", pystray.Menu(*language_items)),
            pystray.MenuItem("Model", pystray.Menu(*model_items)),
            pystray.MenuItem("Device", pystray.Menu(*device_items)),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Settings…", lambda icon, item: self._send("open_settings")),
            pystray.MenuItem("Start with Windows", autostart_action, checked=autostart_checked),
            pystray.MenuItem("Open data folder", lambda icon, item: self._send("open_data")),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", lambda icon, item: self._send("quit")),
        )
