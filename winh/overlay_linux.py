"""Linux overlay: the floating dictation pill as a GTK3 window on Xwayland.

On Windows the pill is a layered Win32 window that never takes focus.  GNOME
Wayland has no layer-shell for regular clients, so we place a GTK window on the
X11 backend (Xwayland), where mutter lets an undecorated window be kept above
other windows without focus.  We reuse the exact same Pillow renderer.

The main-thread contract matches the Windows Overlay: ``prepare(target)`` is
called from the Tk loop, ``draw(...)`` is called repeatedly during recording,
then ``hide()``. The GTK loop is pumped from the Tk ``after`` callback via
``pump()``.
"""

from __future__ import annotations

import logging
import os
import time

# GNOME Wayland gives regular clients no way to position a window or keep it
# above others.  On the X11 backend (Xwayland) mutter lets an unmanaged /
# undecorated window be placed at the bottom-centre of the monitor and kept
# above other windows without stealing focus.  Must be set before GTK loads.
os.environ.setdefault("GDK_BACKEND", "x11")

import gi

gi.require_version("Gdk", "3.0")
gi.require_version("Gtk", "3.0")
from gi.repository import Gdk, GdkPixbuf, GLib, Gtk  # noqa: E402

from PIL import Image  # noqa: E402

from .pill import LOGICAL_H, LOGICAL_W, PillRenderer  # noqa: E402

log = logging.getLogger(__name__)

_logical_scale = 1.0


def _primary_monitor_geometry() -> tuple[int, int, int, int]:
    display = Gdk.Display.get_default()
    if display is None:
        return 1920, 1080, 0, 0
    monitor = display.get_primary_monitor() or display.get_monitor(0)
    geom = monitor.get_geometry()
    scale = monitor.get_scale_factor() or 1
    # logical (unscaled) coordinates compatible with Gtk.Window.move()
    return geom.width // scale, geom.height // scale, geom.x, geom.y


class Overlay:
    def __init__(self) -> None:
        self._renderer: PillRenderer | None = None
        self._scale = 0.0
        self._window: Gtk.Window | None = None
        self._image = None
        self._visible = False
        self._shown_pos: tuple[int, int, int, int] | None = None
        self._pos: tuple[int, int] | None = None
        self._size = (LOGICAL_W, LOGICAL_H)
        self._target = 0
        self._build_window()

    def _build_window(self) -> None:
        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_decorated(False)
        win.set_keep_above(True)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_accept_focus(False)
        win.set_focus_on_map(False)
        win.set_app_paintable(True)
        win.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        win.stick()
        screen = win.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            win.set_visual(visual)
        win.connect("destroy", self._on_destroy)
        win.connect("draw", self._on_draw)
        self._window = win

    def _on_destroy(self, *_args) -> None:
        self._window = None

    def _on_draw(self, widget, cr) -> bool:
        img = self._image
        if img is None:
            return False
        w, h = img.size
        rgba = img.convert("RGBA")
        data = rgba.tobytes()
        width, height = rgba.size
        stride = width * 4
        pixbuf = GdkPixbuf.Pixbuf.new_from_bytes(
            GLib.Bytes.new(data), GdkPixbuf.Colorspace.RGB, True, 8,
            width, height, stride,
        )
        Gdk.cairo_set_source_pixbuf(cr, pixbuf, 0, 0)
        cr.paint()
        return True

    def _ensure_renderer(self) -> None:
        # Gdk.Screen.get_resolution() is unreliable; use monitor scale.
        display = Gdk.Display.get_default()
        scale = 1.0
        if display is not None:
            monitor = display.get_primary_monitor()
            if monitor is not None:
                scale = float(monitor.get_scale_factor() or 1)
        if self._renderer is None or abs(scale - self._scale) > 0.001:
            self._renderer = PillRenderer(scale)
            self._scale = scale

    def prepare(self, target: int = 0) -> None:
        self._target = target
        self._ensure_renderer()
        mon_w, mon_h, mon_x, mon_y = _primary_monitor_geometry()
        scale = self._scale or 1.0
        phys_w = max(1, int(round(LOGICAL_W * scale)))
        phys_h = max(1, int(round(LOGICAL_H * scale)))
        x = mon_x + (mon_w - phys_w) // 2
        y = mon_y + mon_h - phys_h - int(round(30 * scale))
        self._pos = (max(mon_x, x), max(mon_y, y))
        self._size = (phys_w, phys_h)

    def draw(
        self,
        mode: str,
        *,
        t: float = 0.0,
        elapsed: float = 0.0,
        levels: list[float] | None = None,
        title: str | None = None,
        detail: str | None = None,
        hint: str | None = None,
    ) -> None:
        if self._renderer is None or self._pos is None or self._window is None:
            return
        img = self._renderer.render(
            mode, t=t, elapsed=elapsed, levels=levels, title=title, detail=detail, hint=hint
        )
        self._image = img
        x, y = self._pos
        w, h = img.size
        geom = (x, y, w, h)
        win = self._window
        win.resize(w, h)
        if not self._visible:
            win.move(x, y)
            win.show_all()
            win.present()
            # Keep it above other windows without taking focus.
            try:
                win.get_window().set_keep_above(True) if win.get_window() else None
            except Exception:
                pass
            self._visible = True
            self._shown_pos = geom
        elif self._shown_pos != geom:
            win.move(x, y)
            self._shown_pos = geom
        win.queue_draw()

    def hide(self) -> None:
        if self._visible and self._window is not None:
            self._window.hide()
            self._visible = False
            self._shown_pos = None

    def close(self) -> None:
        self.hide()
        if self._window is not None:
            try:
                self._window.destroy()
            except Exception:
                pass
            self._window = None

    def pump(self) -> None:
        """Process pending GTK events (called from the Tk loop)."""
        while Gtk.events_pending():
            Gtk.main_iteration_do(False)
