"""Global Win+H keyboard hook (suppresses the OS shortcut while running)."""

from __future__ import annotations

import ctypes
import logging
import queue
import threading
from ctypes import wintypes as w

from .win32util import LRESULT, kernel32, user32

log = logging.getLogger(__name__)

WH_KEYBOARD_LL = 13
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012
VK_LWIN = 0x5B
VK_RWIN = 0x5C
VK_H = 0x48
VK_ESCAPE = 0x1B
WIN_VKS = (VK_LWIN, VK_RWIN)


class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", w.DWORD),
        ("scanCode", w.DWORD),
        ("flags", w.DWORD),
        ("time", w.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(LRESULT, ctypes.c_int, w.WPARAM, w.LPARAM)

kernel32.GetCurrentThreadId.restype = w.DWORD
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, w.HINSTANCE, w.DWORD]
user32.SetWindowsHookExW.restype = w.HHOOK
user32.CallNextHookEx.argtypes = [w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM]
user32.CallNextHookEx.restype = LRESULT
user32.UnhookWindowsHookEx.argtypes = [w.HHOOK]
user32.UnhookWindowsHookEx.restype = w.BOOL
user32.GetMessageW.argtypes = [ctypes.POINTER(w.MSG), w.HWND, w.UINT, w.UINT]
user32.GetMessageW.restype = w.BOOL
user32.TranslateMessage.argtypes = [ctypes.POINTER(w.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(w.MSG)]
user32.DispatchMessageW.restype = LRESULT
user32.PostThreadMessageW.argtypes = [w.DWORD, w.UINT, w.WPARAM, w.LPARAM]
user32.PostThreadMessageW.restype = w.BOOL


class HotkeyListener(threading.Thread):
    """Intercepts Win+H on a dedicated message-loop thread.

    Only H down/up are swallowed; the Win key-up is passed through.  In testing
    this prevented the Start menu and Windows Voice Typing from opening.
    """

    def __init__(self, event_queue: "queue.Queue[tuple]") -> None:
        super().__init__(name="WinHVoice-hotkey", daemon=True)
        self._events = event_queue
        self._recording = threading.Event()
        self._ready = threading.Event()
        self._thread_id = 0
        self._hook: int | None = None
        self._proc: HOOKPROC | None = None
        self._win_down: set[int] = set()
        self._hotkey_active = False
        self._swallow_h_up = False
        self._esc_down = False

    def set_recording(self, active: bool) -> None:
        if active:
            self._recording.set()
        else:
            self._recording.clear()

    def wait_ready(self, timeout: float = 3.0) -> bool:
        self._ready.wait(timeout)
        return self._hook is not None

    def run(self) -> None:
        self._thread_id = int(kernel32.GetCurrentThreadId())
        self._proc = HOOKPROC(self._hook_proc)
        hmod = kernel32.GetModuleHandleW(None)
        self._hook = user32.SetWindowsHookExW(WH_KEYBOARD_LL, self._proc, hmod, 0)
        if not self._hook:
            err = ctypes.get_last_error()
            log.error("SetWindowsHookExW failed: %s", err)
            self._ready.set()
            return
        log.info("Win+H hook installed")
        self._ready.set()
        msg = w.MSG()
        try:
            while True:
                ret = user32.GetMessageW(ctypes.byref(msg), None, 0, 0)
                if ret <= 0:
                    break
                user32.TranslateMessage(ctypes.byref(msg))
                user32.DispatchMessageW(ctypes.byref(msg))
        finally:
            if self._hook:
                user32.UnhookWindowsHookEx(self._hook)
                self._hook = None
            log.info("Win+H hook removed")

    def stop(self) -> None:
        self._ready.wait(1.0)
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_QUIT, 0, 0)
        self.join(timeout=2.0)

    def _emit(self, event: str) -> None:
        try:
            self._events.put_nowait((event,))
        except queue.Full:
            log.warning("event queue full; dropped %s", event)

    def _hook_proc(self, n_code: int, w_param: int, l_param: int) -> int:
        if n_code != 0:
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        kb = ctypes.cast(l_param, ctypes.POINTER(KBDLLHOOKSTRUCT)).contents
        vk = int(kb.vkCode)
        down = w_param in (WM_KEYDOWN, WM_SYSKEYDOWN)

        if vk == VK_ESCAPE:
            if down:
                if self._recording.is_set():
                    if not self._esc_down:
                        self._esc_down = True
                        self._emit("cancel")
                    return 1
                self._esc_down = False
            elif self._esc_down:
                # Swallow the matching key-up even if recording already ended.
                self._esc_down = False
                return 1
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        if vk in WIN_VKS:
            if down:
                self._win_down.add(vk)
            else:
                self._win_down.discard(vk)
                if self._hotkey_active and not self._win_down:
                    # Win-up is intentionally passed through; Start does not open.
                    self._hotkey_active = False
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        if vk == VK_H:
            if down:
                if self._win_down and not self._hotkey_active:
                    self._hotkey_active = True
                    self._swallow_h_up = True
                    self._emit("hotkey")
                    return 1
                if self._hotkey_active or self._swallow_h_up:
                    return 1
            else:
                if self._swallow_h_up or self._hotkey_active:
                    self._swallow_h_up = False
                    return 1
            return user32.CallNextHookEx(None, n_code, w_param, l_param)

        return user32.CallNextHookEx(None, n_code, w_param, l_param)
