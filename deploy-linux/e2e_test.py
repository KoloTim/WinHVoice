#!/usr/bin/env python3
"""End-to-end check of Win+H Voice on Linux: hotkey -> record -> transcribe -> paste.

Runs a GTK Entry (the paste target), triggers the hotkey via winh-trigger,
plays a synthetic speech clip into the PipeWire null sink while "recording",
triggers the hotkey again to stop+transcribe+paste, and prints the entry text.
"""
import os
import subprocess
import time

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gtk  # noqa: E402

SRC = os.path.expanduser("~/.local/share/WinHVoice-src")
TRIGGER = [
    os.path.join(SRC, ".venv", "bin", "python"),
    os.path.join(SRC, "winh-trigger"),
]


def pump(sec: float) -> None:
    end = time.time() + sec
    while time.time() < end:
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
        time.sleep(0.01)


def trigger(what: str) -> int:
    r = subprocess.run(TRIGGER + [what], capture_output=True, text=True)
    return r.returncode


def main() -> None:
    win = Gtk.Window(title="winh e2e target")
    win.set_default_size(600, 80)
    entry = Gtk.Entry()
    win.add(entry)
    win.show_all()
    win.present()
    pump(0.8)
    entry.grab_focus()
    pump(0.5)

    print("trigger hotkey (start)", trigger("hotkey"), flush=True)
    pump(0.9)
    # Play ~4 s of speech into the null sink whose monitor is the default source.
    p = subprocess.Popen(["paplay", "/tmp/winh-e2e.wav"])
    pump(4.4)
    p.wait()
    pump(0.4)
    print("trigger hotkey (stop)", trigger("hotkey"), flush=True)
    pump(8.0)
    print("ENTRY:", repr(entry.get_text()), flush=True)
    pump(1.5)
    os._exit(0)


if __name__ == "__main__":
    main()
