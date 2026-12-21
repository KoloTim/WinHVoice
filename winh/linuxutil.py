"""Linux stand-ins for the small Win32 helpers used by ``app.py``."""

from __future__ import annotations

import logging
import os
import subprocess
import sys
from pathlib import Path

log = logging.getLogger(__name__)

# We cannot ask the GNOME compositor which window has focus from a regular
# client on Wayland.  Returning 0 keeps the controller's focus-change guard
# conservative: there is no "wrong window" to protect because we paste into
# whatever is focused at insertion time.
_FOREGROUND_UNKNOWN = 0


def enable_dpi_awareness() -> None:
    """No-op on Linux (GTK handles scaling itself)."""
    return None


def get_foreground_window() -> int:
    return _FOREGROUND_UNKNOWN


def get_class_name(_hwnd: int) -> str:
    return ""


def set_autostart(enabled: bool) -> None:
    """Manage ~/.config/autostart/winhvoice.desktop."""
    autostart_dir = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "autostart"
    desktop = autostart_dir / "winhvoice.desktop"
    if enabled:
        autostart_dir.mkdir(parents=True, exist_ok=True)
        app_script = Path(__file__).resolve().parent.parent / "app.py"
        desktop.write_text(
            "\n".join(
                [
                    "[Desktop Entry]",
                    "Type=Application",
                    "Name=Win+H Voice",
                    f"Exec={sys.executable} {app_script} --autostart",
                    "X-GNOME-Autostart-enabled=true",
                    "Terminal=false",
                    "",
                ]
            ),
            encoding="utf-8",
        )
    else:
        try:
            desktop.unlink()
        except FileNotFoundError:
            pass


def is_autostart_enabled() -> bool:
    autostart_dir = Path(os.environ.get("XDG_CONFIG_HOME", str(Path.home() / ".config"))) / "autostart"
    return (autostart_dir / "winhvoice.desktop").exists()


def open_data_folder(path: Path) -> None:
    for cmd in (["xdg-open", str(path)], ["gio", "open", str(path)]):
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return
        except OSError:
            continue
    log.warning("Could not open data folder %s", path)
