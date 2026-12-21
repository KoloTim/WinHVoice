"""Click-through, never-focused floating pill rendered with UpdateLayeredWindow."""

from __future__ import annotations

import ctypes
import logging
import os
import math
from ctypes import wintypes as w
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont

from .win32util import (
    LRESULT,
    get_dpi_scale,
    get_work_area,
    gdi32,
    kernel32,
    user32,
)

log = logging.getLogger(__name__)

# --- Win32 constants / structures ----------------------------------------
WS_POPUP = 0x80000000
WS_EX_TOPMOST = 0x00000008
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_LAYERED = 0x00080000
WS_EX_NOACTIVATE = 0x08000000
SW_HIDE = 0
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = w.HWND(-1)
ULW_ALPHA = 2
AC_SRC_OVER = 0
AC_SRC_ALPHA = 1
ERROR_CLASS_ALREADY_EXISTS = 1410

WNDPROC = ctypes.WINFUNCTYPE(LRESULT, w.HWND, w.UINT, w.WPARAM, w.LPARAM)


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", w.UINT),
        ("style", w.UINT),
        ("lpfnWndProc", WNDPROC),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", w.HINSTANCE),
        ("hIcon", w.HICON),
        ("hCursor", w.HANDLE),
        ("hbrBackground", w.HBRUSH),
        ("lpszMenuName", w.LPCWSTR),
        ("lpszClassName", w.LPCWSTR),
        ("hIconSm", w.HICON),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", w.DWORD),
        ("biWidth", w.LONG),
        ("biHeight", w.LONG),
        ("biPlanes", w.WORD),
        ("biBitCount", w.WORD),
        ("biCompression", w.DWORD),
        ("biSizeImage", w.DWORD),
        ("biXPelsPerMeter", w.LONG),
        ("biYPelsPerMeter", w.LONG),
        ("biClrUsed", w.DWORD),
        ("biClrImportant", w.DWORD),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("BlendFlags", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
    ]


kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]
kernel32.GetModuleHandleW.restype = w.HMODULE
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)]
user32.RegisterClassExW.restype = w.ATOM
user32.CreateWindowExW.argtypes = [
    w.DWORD,
    w.LPCWSTR,
    w.LPCWSTR,
    w.DWORD,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    w.HWND,
    w.HMENU,
    w.HINSTANCE,
    w.LPVOID,
]
user32.CreateWindowExW.restype = w.HWND
user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.DestroyWindow.argtypes = [w.HWND]
user32.DestroyWindow.restype = w.BOOL
user32.UnregisterClassW.argtypes = [w.LPCWSTR, w.HINSTANCE]
user32.UnregisterClassW.restype = w.BOOL
user32.GetDC.argtypes = [w.HWND]
user32.GetDC.restype = w.HDC
user32.ReleaseDC.argtypes = [w.HWND, w.HDC]
user32.ReleaseDC.restype = ctypes.c_int
user32.UpdateLayeredWindow.argtypes = [
    w.HWND,
    w.HDC,
    ctypes.POINTER(w.POINT),
    ctypes.POINTER(w.SIZE),
    w.HDC,
    ctypes.POINTER(w.POINT),
    w.DWORD,
    ctypes.POINTER(BLENDFUNCTION),
    w.DWORD,
]
user32.UpdateLayeredWindow.restype = w.BOOL
user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
user32.ShowWindow.restype = w.BOOL
user32.SetWindowPos.argtypes = [
    w.HWND,
    w.HWND,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    ctypes.c_int,
    w.UINT,
]
user32.SetWindowPos.restype = w.BOOL
gdi32.CreateCompatibleDC.argtypes = [w.HDC]
gdi32.CreateCompatibleDC.restype = w.HDC
gdi32.CreateDIBSection.argtypes = [
    w.HDC,
    ctypes.POINTER(BITMAPINFOHEADER),
    w.UINT,
    ctypes.POINTER(ctypes.c_void_p),
    w.HANDLE,
    w.DWORD,
]
gdi32.CreateDIBSection.restype = w.HBITMAP
gdi32.SelectObject.argtypes = [w.HDC, w.HGDIOBJ]
gdi32.SelectObject.restype = w.HGDIOBJ
gdi32.DeleteObject.argtypes = [w.HGDIOBJ]
gdi32.DeleteObject.restype = w.BOOL
gdi32.DeleteDC.argtypes = [w.HDC]
gdi32.DeleteDC.restype = w.BOOL

_CLASS_NAME = "WinHVoiceOverlayWindow"
_CLASS_ATOM = 0
_WNDPROC_REF = None


def _register_overlay_class() -> None:
    global _CLASS_ATOM, _WNDPROC_REF
    if _CLASS_ATOM:
        return

    def _proc(hwnd, msg, wparam, lparam):
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    _WNDPROC_REF = WNDPROC(_proc)
    hinst = kernel32.GetModuleHandleW(None)
    wc = WNDCLASSEXW()
    wc.cbSize = ctypes.sizeof(WNDCLASSEXW)
    wc.style = 0
    wc.lpfnWndProc = _WNDPROC_REF
    wc.hInstance = hinst
    wc.lpszClassName = _CLASS_NAME
    atom = user32.RegisterClassExW(ctypes.byref(wc))
    if not atom:
        err = ctypes.get_last_error()
        if err != ERROR_CLASS_ALREADY_EXISTS:
            raise OSError(f"RegisterClassExW failed: {err}")
    _CLASS_ATOM = atom or 1


from .pill import (  # noqa: E402
    CENTER_Y,
    LOGICAL_H,
    LOGICAL_W,
    PILL,
    PillRenderer,
)


class Overlay:
    def __init__(self) -> None:
        _register_overlay_class()
        hinst = kernel32.GetModuleHandleW(None)
        ex_style = (
            WS_EX_LAYERED
            | WS_EX_TRANSPARENT
            | WS_EX_NOACTIVATE
            | WS_EX_TOOLWINDOW
            | WS_EX_TOPMOST
        )
        self.hwnd = int(
            user32.CreateWindowExW(
                ex_style,
                _CLASS_NAME,
                "WinHVoice",
                WS_POPUP,
                0,
                0,
                10,
                10,
                None,
                None,
                hinst,
                None,
            )
            or 0
        )
        if not self.hwnd:
            raise OSError(f"Could not create overlay window: {ctypes.get_last_error()}")
        self._visible = False
        self._pos: tuple[int, int] | None = None
        self._shown_pos: tuple[int, int, int, int] | None = None
        self._renderer: PillRenderer | None = None
        self._scale = 0.0
        self._width = 0
        self._height = 0
        self._mem_dc = None
        self._dib = None
        self._old_obj = None
        self._bits = ctypes.c_void_p()

    def _ensure_dib(self, width: int, height: int) -> None:
        if self._mem_dc and self._width == width and self._height == height:
            return
        self._release_dib()
        screen_dc = user32.GetDC(None)
        try:
            mem_dc = gdi32.CreateCompatibleDC(screen_dc)
            bmi = BITMAPINFOHEADER()
            bmi.biSize = ctypes.sizeof(BITMAPINFOHEADER)
            bmi.biWidth = width
            bmi.biHeight = -height
            bmi.biPlanes = 1
            bmi.biBitCount = 32
            bmi.biCompression = 0
            bits = ctypes.c_void_p()
            dib = gdi32.CreateDIBSection(screen_dc, ctypes.byref(bmi), 0, ctypes.byref(bits), None, 0)
            if not dib or not mem_dc:
                raise OSError("Could not create overlay bitmap")
            old = gdi32.SelectObject(mem_dc, dib)
        finally:
            user32.ReleaseDC(None, screen_dc)
        self._mem_dc = mem_dc
        self._dib = dib
        self._old_obj = old
        self._bits = bits
        self._width = width
        self._height = height

    def _release_dib(self) -> None:
        if self._mem_dc and self._old_obj:
            gdi32.SelectObject(self._mem_dc, self._old_obj)
        if self._dib:
            gdi32.DeleteObject(self._dib)
        if self._mem_dc:
            gdi32.DeleteDC(self._mem_dc)
        self._mem_dc = None
        self._dib = None
        self._old_obj = None
        self._bits = ctypes.c_void_p()
        self._width = 0
        self._height = 0

    def prepare(self, target_hwnd: int) -> None:
        scale = get_dpi_scale(target_hwnd)
        if self._renderer is None or abs(scale - self._scale) > 0.001:
            self._renderer = PillRenderer(scale)
            self._scale = scale
        assert self._renderer is not None
        left, top, right, bottom = get_work_area(target_hwnd)
        width, height = self._renderer.phys_w, self._renderer.phys_h
        x = left + (right - left - width) // 2
        y = bottom - height - int(round(30 * scale))
        self._pos = (x, y)
        self._ensure_dib(width, height)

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
        if self._renderer is None or self._pos is None:
            return
        img = self._renderer.render(mode, t=t, elapsed=elapsed, levels=levels, title=title, detail=detail, hint=hint)
        self._upload(img)
        x, y = self._pos
        w, h = img.size
        geom = (x, y, w, h)
        if not self._visible:
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)
            self._visible = True
            self._shown_pos = geom
        elif self._shown_pos != geom:
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW)
            self._shown_pos = geom

    def _upload(self, img: Image.Image) -> None:
        width, height = img.size
        self._ensure_dib(width, height)
        arr = np.asarray(img.convert("RGBA"), dtype=np.uint16)
        alpha = arr[..., 3:4]
        bgra = np.empty((height, width, 4), dtype=np.uint8)
        bgra[..., 0] = ((arr[..., 2:3] * alpha + 127) // 255)[..., 0]
        bgra[..., 1] = ((arr[..., 1:2] * alpha + 127) // 255)[..., 0]
        bgra[..., 2] = ((arr[..., 0:1] * alpha + 127) // 255)[..., 0]
        bgra[..., 3] = alpha[..., 0]
        ctypes.memmove(self._bits, bgra.ctypes.data, bgra.nbytes)

        screen_dc = user32.GetDC(None)
        try:
            pt_dst = w.POINT(self._pos[0] if self._pos else 0, self._pos[1] if self._pos else 0)
            pt_src = w.POINT(0, 0)
            size = w.SIZE(width, height)
            blend = BLENDFUNCTION(AC_SRC_OVER, 0, 255, AC_SRC_ALPHA)
            ok = user32.UpdateLayeredWindow(
                self.hwnd,
                screen_dc,
                ctypes.byref(pt_dst),
                ctypes.byref(size),
                self._mem_dc,
                ctypes.byref(pt_src),
                0,
                ctypes.byref(blend),
                ULW_ALPHA,
            )
            if not ok:
                log.warning("UpdateLayeredWindow failed: %s", ctypes.get_last_error())
        finally:
            user32.ReleaseDC(None, screen_dc)

    def hide(self) -> None:
        if self._visible:
            user32.ShowWindow(self.hwnd, SW_HIDE)
            self._visible = False
            self._shown_pos = None

    def close(self) -> None:
        self.hide()
        self._release_dib()
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
            self.hwnd = 0
