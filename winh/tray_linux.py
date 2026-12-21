"""Linux tray: GNOME without the AppIndicator extension has no tray icons.

This keeps the Tray API that the controller expects (``start`` / ``stop`` /
``set_state`` / ``update_config``) and only records the state for the log and
for the ``winh-status`` helper.  Settings can be edited in ``config.json``.
"""

from __future__ import annotations

import json
import logging
import os
from pathlib import Path

from .config import DATA_DIR

log = logging.getLogger(__name__)


class Tray:
    def __init__(self, config: dict, events: "object" = None) -> None:
        self._config = dict(config)
        self._events = events
        self._state = "idle"
        self._tip = ""
        self._status_path = DATA_DIR / "status.json"

    def start(self, *_args, **_kwargs) -> None:
        log.info("Tray: no system tray on this desktop; running headless")
        self._write_status()

    def stop(self) -> None:
        pass

    def update_config(self, config: dict) -> None:
        self._config = dict(config)
        self._write_status()

    def set_state(self, state: str, tip: str = "") -> None:
        self._state = state
        self._tip = tip
        self._write_status()

    def _write_status(self) -> None:
        try:
            DATA_DIR.mkdir(parents=True, exist_ok=True)
            tmp = self._status_path.with_suffix(".json.tmp")
            tmp.write_text(
                json.dumps(
                    {
                        "state": self._state,
                        "tip": self._tip,
                        "model": self._config.get("model"),
                        "language": self._config.get("language"),
                        "input_device": self._config.get("input_device"),
                    },
                    ensure_ascii=False,
                ),
                encoding="utf-8",
            )
            os.replace(tmp, self._status_path)
        except OSError:
            pass
