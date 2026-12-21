"""Win+H local voice dictation — application entry point and controller."""

from __future__ import annotations

import os

# Keep Hugging Face/tokenizers quiet before importing faster-whisper.
os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("HF_HUB_DISABLE_TELEMETRY", "1")
os.environ.setdefault("TOKENIZERS_PARALLELISM", "false")

import argparse
import logging
import queue
import sys
import time
import tkinter as tk
from logging.handlers import RotatingFileHandler

from winh import __version__
from winh.audio import Recorder, TARGET_SR, trim_silence
from winh.config import (
    DATA_DIR,
    LOG_PATH,
    load_config,
    save_config,
    set_autostart,
)
from winh.platform import IS_LINUX
from winh.settings_window import SettingsWindow
from winh.transcriber import Transcriber

if IS_LINUX:
    from winh.hotkey_linux import HotkeyListener
    from winh.linuxutil import (
        enable_dpi_awareness,
        get_class_name,
        get_foreground_window,
        open_data_folder,
    )
    from winh.overlay_linux import Overlay
    from winh.paste_linux import deliver_text, restore_clipboard
    from winh.tray_linux import Tray
else:
    import ctypes
    from ctypes import wintypes as w

    from winh.hotkey import HotkeyListener
    from winh.overlay import Overlay
    from winh.paste import deliver_text, restore_clipboard
    from winh.tray import Tray
    from winh.win32util import (
        enable_dpi_awareness,
        get_class_name,
        get_foreground_window,
    )

log = logging.getLogger("winhvoice")

_MUTEX_NAME = "Local\\WinHVoice_Singleton"
_ERROR_ALREADY_EXISTS = 183
_SHELL_CLASSES = {
    "Shell_TrayWnd",
    "Shell_SecondaryTrayWnd",
    "WorkerW",
    "Progman",
    "Windows.UI.Core.CoreWindow",
    "MultitaskingViewFrame",
}


def setup_logging(debug: bool = False) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    fmt = logging.Formatter(
        "%(asctime)s %(levelname)s [%(threadName)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    root = logging.getLogger()
    root.setLevel(logging.DEBUG if debug else logging.INFO)
    file_handler = RotatingFileHandler(
        LOG_PATH, maxBytes=1_000_000, backupCount=2, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)
    root.addHandler(file_handler)
    if debug and sys.stderr is not None:
        stream = logging.StreamHandler(sys.stderr)
        stream.setFormatter(fmt)
        root.addHandler(stream)
    for noisy in ("faster_whisper", "huggingface_hub", "httpx", "urllib3", "PIL", "filelock"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _acquire_single_instance():
    if IS_LINUX:
        import fcntl

        lock_path = DATA_DIR / "winhvoice.lock"
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        handle = open(lock_path, "w")
        try:
            fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return None
        return handle
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [w.LPVOID, w.BOOL, w.LPCWSTR]
    kernel32.CreateMutexW.restype = w.HANDLE
    kernel32.CloseHandle.argtypes = [w.HANDLE]
    kernel32.CloseHandle.restype = w.BOOL
    handle = kernel32.CreateMutexW(None, False, _MUTEX_NAME)
    err = ctypes.get_last_error()
    if err == _ERROR_ALREADY_EXISTS:
        if handle:
            kernel32.CloseHandle(handle)
        return None
    return handle


def _is_normal_foreground(hwnd: int) -> bool:
    if not hwnd:
        return False
    cls = get_class_name(hwnd)
    if cls in _SHELL_CLASSES or cls == "WinHVoiceOverlayWindow":
        return False
    if cls.endswith("SystemTrayIcon"):
        return False
    return True


class Controller:
    def __init__(
        self,
        root: tk.Tk,
        config: dict,
        events: "queue.Queue[tuple]",
        overlay: Overlay,
        recorder: Recorder,
        transcriber: Transcriber,
        hotkey: HotkeyListener,
        tray: Tray,
    ) -> None:
        self.root = root
        self.config = config
        self.events = events
        self.overlay = overlay
        self.recorder = recorder
        self.transcriber = transcriber
        self.hotkey = hotkey
        self.tray = tray

        self.state = "idle"  # idle | recording | transcribing | notice
        self._running = True
        self.target_hwnd = 0
        self.last_focus = 0
        self.record_started = 0.0
        self.current_job = 0
        self.notice_deadline = 0.0
        self.model_ready = False
        self.model_failed = False
        self.resolved_model = ""
        self.resolved_device = ""
        self.settings = None
        self._last_fg_checked = 0

    def start(self) -> None:
        self._update_last_focus()
        self._set_tray_idle()
        self.root.after(25, self._tick)

    # --- helpers ---------------------------------------------------------
    def _update_last_focus(self) -> None:
        hwnd = get_foreground_window()
        if hwnd == self._last_fg_checked:
            return
        self._last_fg_checked = hwnd
        if _is_normal_foreground(hwnd):
            self.last_focus = hwnd

    def _display_model(self) -> str:
        return self.resolved_model or self.transcriber.resolve(self.config["model"])

    def _set_tray_idle(self) -> None:
        model = self._display_model()
        dev = self.resolved_device or self.config.get("device", "auto")
        if self.model_failed:
            self.tray.set_state("error", "model failed — see log")
        elif not self.model_ready:
            self.tray.set_state("busy", f"loading {model}…")
        else:
            self.tray.set_state("idle", f"ready · {model} ({dev}) · {self.config['language']}")

    def _persist(self) -> None:
        try:
            save_config(self.config)
        except OSError:
            log.exception("Could not save configuration")
        self.tray.update_config(self.config)

    # --- methods used by the settings window ------------------------------
    def _open_settings(self) -> None:
        if self.settings is None:
            self.settings = SettingsWindow(self)
        self.settings.open()

    def apply_settings(self) -> None:
        """Called by the settings window after changing config values."""
        self._persist()
        self.transcriber.set_device(self.config.get("device", "auto"))
        self.transcriber.set_model(self.config["model"])
        self.model_ready = False
        self.model_failed = False
        log.info("Settings applied: %s", self.config)
        self._set_tray_idle()

    def set_autostart(self, enabled: bool) -> None:
        try:
            set_autostart(bool(enabled))
            log.info("Auto-start set to %s", enabled)
            self.tray.update_config(self.config)
        except OSError as exc:
            log.exception("Could not change auto-start")

    def reload_model(self) -> None:
        log.info("Reloading model %s", self.config["model"])
        self.model_ready = False
        self.model_failed = False
        self.transcriber.set_model(self.config["model"])
        self._set_tray_idle()

    def open_data_folder(self) -> None:
        try:
            if IS_LINUX:
                open_data_folder(DATA_DIR)
            else:
                os.startfile(str(DATA_DIR))
        except OSError:
            log.exception("Could not open data folder")

    def _show_notice(
        self,
        mode: str,
        title: str,
        *,
        detail: str | None = None,
        hint: str | None = None,
        duration: float = 1.6,
        tray_state: str = "idle",
        tray_tip: str | None = None,
        target_hwnd: int | None = None,
    ) -> None:
        self.state = "notice"
        self.notice_deadline = time.monotonic() + duration
        self.hotkey.set_recording(False)
        placement = target_hwnd if target_hwnd is not None else (self.target_hwnd or self.last_focus)
        self.overlay.prepare(placement)
        self.overlay.draw(
            mode,
            t=time.monotonic(),
            title=title,
            detail=detail,
            hint=hint,
        )
        if tray_tip:
            self.tray.set_state(tray_state, tray_tip)
        elif tray_state == "error":
            self.tray.set_state("error", title.lower())
        else:
            self._set_tray_idle()

    def _hide_overlay(self) -> None:
        self.overlay.hide()

    # --- event loop ------------------------------------------------------
    def _tick(self) -> None:
        if not self._running:
            return
        try:
            self._update_last_focus()
            while True:
                try:
                    event = self.events.get_nowait()
                except queue.Empty:
                    break
                self._handle_event(event)

            if self.settings is not None:
                try:
                    self.settings.tick()
                except Exception:
                    pass
            if not IS_LINUX:
                req = DATA_DIR / "open_settings.request"
                if req.exists():
                    try:
                        req.unlink()
                    except OSError:
                        pass
                    self._open_settings()
            if IS_LINUX:
                try:
                    self.overlay.pump()
                except Exception:
                    log.exception("overlay pump failed")
            now = time.monotonic()
            if self.state == "recording":
                elapsed = now - self.record_started
                self.overlay.draw(
                    "recording",
                    t=now,
                    elapsed=elapsed,
                    levels=self.recorder.levels(),
                )
            elif self.state == "transcribing":
                self.overlay.draw("busy", t=now, title="Transcribing…")
            elif self.state == "notice" and now >= self.notice_deadline:
                self._hide_overlay()
                self.state = "idle"
                self._set_tray_idle()
        except Exception:
            log.exception("Controller tick failed")
        finally:
            if self._running:
                self.root.after(25, self._tick)

    def _handle_event(self, event: tuple) -> None:
        kind = event[0]
        if kind == "hotkey":
            self._on_hotkey(prefer_last=False)
        elif kind == "tray_dictate":
            self._on_hotkey(prefer_last=True)
        elif kind == "cancel":
            self._on_cancel()
        elif kind == "set_mic":
            self.config["input_device"] = event[1]
            self._persist()
            log.info("Input device set to %s", event[1])
        elif kind == "set_language":
            code = event[1]
            if code != self.config["language"]:
                self.config["language"] = code
                self._persist()
                log.info("Language set to %s", code)
                self._set_tray_idle()
        elif kind == "set_model":
            name = event[1]
            if name != self.config["model"]:
                self.config["model"] = name
                self.model_ready = False
                self.model_failed = False
                self._persist()
                log.info("Model set to %s", name)
                self.transcriber.set_model(name)
                self._set_tray_idle()
        elif kind == "set_device":
            dev = event[1]
            if dev != self.config.get("device"):
                self.config["device"] = dev
                self.model_ready = False
                self.model_failed = False
                self._persist()
                log.info("Device set to %s", dev)
                self.transcriber.set_device(dev)
                self.transcriber.set_model(self.config["model"])  # reload on new device
                self._set_tray_idle()
        elif kind == "reload_model":
            self.reload_model()
        elif kind == "set_autostart":
            enabled = bool(event[1])
            try:
                set_autostart(enabled)
                self.tray.update_config(self.config)
                log.info("Auto-start set to %s", enabled)
            except OSError as exc:
                log.exception("Could not change auto-start")
                self._show_notice(
                    "error",
                    "Could not change auto-start",
                    detail=str(exc)[:40],
                    duration=2.8,
                    tray_state="error",
                )
        elif kind == "open_data":
            try:
                if IS_LINUX:
                    open_data_folder(DATA_DIR)
                else:
                    os.startfile(str(DATA_DIR))
            except OSError:
                log.exception("Could not open data folder")
        elif kind == "model_loading":
            name = event[1]
            real = event[2] if len(event) > 2 else name
            log.info("Loading model %s (%s)…", name, real)
            if name == self.config["model"]:
                self.model_ready = False
                self.model_failed = False
                self.resolved_model = real
                self._set_tray_idle()
        elif kind == "model_loaded":
            name, elapsed = event[1], event[2]
            real = event[3] if len(event) > 3 else name
            dev = event[4] if len(event) > 4 else ""
            log.info("Model %s ready (%.2fs) on %s", real, elapsed, dev or "?")
            if name == self.config["model"]:
                self.model_ready = True
                self.model_failed = False
                self.resolved_model = real
                self.resolved_device = dev or self.resolved_device
                if self.state == "idle":
                    self._set_tray_idle()
        elif kind == "model_error":
            name, message = event[1], event[2]
            log.error("Model %s failed: %s", name, message)
            if name == self.config["model"]:
                self.model_ready = False
                self.model_failed = True
                if self.state in ("idle", "notice"):
                    self._show_notice(
                        "error",
                        "Model failed to load",
                        detail="see log",
                        duration=3.2,
                        tray_state="error",
                        tray_tip="model failed — see log",
                    )
        elif kind == "transcription_done":
            self._on_transcription_done(event[1], event[2])
        elif kind == "transcription_error":
            self._on_transcription_error(event[1], event[2])
        elif kind == "open_settings":
            self._open_settings()
        elif kind == "quit":
            self.shutdown()
        else:
            log.warning("Unknown event: %r", event)

    # --- hotkey / recording ---------------------------------------------
    def _on_hotkey(self, prefer_last: bool = False) -> None:
        if self.state == "recording":
            self._finish_recording()
        elif self.state in ("idle", "notice"):
            self._start_recording(prefer_last=prefer_last)
        elif self.state == "transcribing":
            log.info("Hotkey ignored while transcribing")

    def _start_recording(self, prefer_last: bool = False) -> None:
        fg = get_foreground_window()
        if prefer_last and not _is_normal_foreground(fg):
            target = self.last_focus
        else:
            target = fg if _is_normal_foreground(fg) else self.last_focus
        try:
            self.recorder.start(self.config["input_device"])
        except Exception as exc:
            log.exception("Could not start recording")
            self._show_notice(
                "error",
                "Microphone unavailable",
                detail="see tray",
                duration=2.8,
                tray_state="error",
                target_hwnd=target,
            )
            return
        self.target_hwnd = target
        self.record_started = time.monotonic()
        self.state = "recording"
        self.hotkey.set_recording(True)
        self.overlay.prepare(target)
        self.overlay.draw(
            "recording",
            t=self.record_started,
            elapsed=0.0,
            levels=self.recorder.levels(),
        )
        self.tray.set_state("recording", "listening…")
        log.info("Recording started (target hwnd=%s)", target)

    def _finish_recording(self) -> None:
        self.hotkey.set_recording(False)
        audio = self.recorder.stop()
        duration = len(audio) / float(TARGET_SR)
        log.info("Recording stopped: %.2fs", duration)
        if duration < 0.25:
            self._show_notice("warning", "Too short", detail="hold longer", duration=1.4)
            return
        trimmed, has_speech = trim_silence(audio, TARGET_SR)
        if not has_speech:
            self._show_notice("warning", "No speech detected", duration=1.7)
            return
        self.current_job += 1
        self.state = "transcribing"
        self.overlay.prepare(self.target_hwnd)
        self.overlay.draw("busy", t=time.monotonic(), title="Transcribing…")
        self.tray.set_state("busy", f"transcribing… ({self.config['model']})")
        self.transcriber.submit(
            self.current_job,
            trimmed,
            self.config["language"],
            self.config["beam_size"],
        )
        log.info(
            "Submitted job %s (%.2fs audio, lang=%s, model=%s)",
            self.current_job,
            len(trimmed) / float(TARGET_SR),
            self.config["language"],
            self.config["model"],
        )

    def _on_cancel(self) -> None:
        if self.state != "recording":
            return
        self.hotkey.set_recording(False)
        self.recorder.cancel()
        log.info("Recording cancelled")
        self._show_notice("muted", "Cancelled", duration=0.7)

    def _on_transcription_done(self, job_id: int, text: str) -> None:
        if job_id != self.current_job or self.state != "transcribing":
            log.info("Ignoring stale transcription job %s", job_id)
            return
        if not text:
            self._show_notice("warning", "No speech detected", duration=1.8)
            return
        focus_before = get_foreground_window()
        delivery = deliver_text(text, self.target_hwnd, self.config["append_space"])
        words = len(text.split())
        word_label = f"{words} word" + ("" if words == 1 else "s")
        if delivery.status == "pasted":
            if delivery.snapshot is not None:
                if IS_LINUX:
                    self.root.after(
                        750,
                        lambda d=delivery: restore_clipboard(d.snapshot, d.placed_text),
                    )
                else:
                    self.root.after(
                        750,
                        lambda d=delivery: restore_clipboard(d.snapshot, d.sequence, d.placed_text),
                    )
            self._show_notice("success", "Inserted", detail=word_label, duration=0.95)
        elif delivery.status == "typed":
            self._show_notice("success", "Inserted", detail=word_label, duration=0.95)
        elif delivery.status == "copied":
            reason = "focus changed" if focus_before != self.target_hwnd else "paste blocked"
            self._show_notice(
                "success",
                "Copied to clipboard",
                detail=reason,
                duration=2.2,
            )
        else:
            log.error("Delivery failed: %s", delivery.error)
            self._show_notice(
                "error",
                "Could not insert text",
                detail="see log",
                duration=2.6,
                tray_state="error",
            )

    def _on_transcription_error(self, job_id: int, message: str) -> None:
        if job_id != self.current_job or self.state != "transcribing":
            return
        log.error("Transcription job %s failed: %s", job_id, message)
        self._show_notice(
            "error",
            "Transcription failed",
            detail="see log",
            duration=2.8,
            tray_state="error",
        )

    # --- shutdown --------------------------------------------------------
    def shutdown(self) -> None:
        if not self._running:
            return
        log.info("Shutting down")
        self._running = False
        self.hotkey.set_recording(False)
        try:
            self.hotkey.stop()
        except Exception:
            log.exception("Error stopping hotkey listener")
        try:
            self.recorder.cancel()
        except Exception:
            log.exception("Error releasing microphone")
        try:
            self.transcriber.stop()
        except Exception:
            log.exception("Error stopping transcriber")
        try:
            self.tray.stop()
        except Exception:
            log.exception("Error stopping tray")
        try:
            self.overlay.close()
        except Exception:
            log.exception("Error closing overlay")
        self.root.quit()


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Local Win+H voice dictation")
    parser.add_argument("--debug", action="store_true", help="log to stderr as well as file")
    parser.add_argument("--autostart", action="store_true", help="accepted for the Run key")
    parser.add_argument("--settings", action="store_true", help="open the settings window at start")
    args = parser.parse_args(argv)

    setup_logging(debug=args.debug)
    enable_dpi_awareness()

    mutex = _acquire_single_instance()
    if mutex is None:
        log.info("Another WinHVoice instance is already running; exiting")
        if args.settings:
            # Ask the running instance to open its settings window.
            try:
                if IS_LINUX:
                    from winh.linux import send_trigger
                    send_trigger("settings")
                else:
                    (DATA_DIR / "open_settings.request").write_text("1", encoding="utf-8")
            except Exception:
                log.exception("Could not signal running instance")
        return 0

    log.info("WinHVoice %s starting (Python %s)", __version__, sys.version.split()[0])
    config = load_config()
    log.info("Config: %s", config)

    events: "queue.Queue[tuple]" = queue.Queue()
    root = tk.Tk()
    root.withdraw()

    def _tk_exception(exc, val, tb):
        log.error("Tk callback exception", exc_info=(exc, val, tb))

    root.report_callback_exception = _tk_exception

    overlay = None
    hotkey = None
    tray = None
    transcriber = None
    controller = None
    exit_code = 0
    try:
        overlay = Overlay()
        recorder = Recorder()
        transcriber = Transcriber(events, config["model"], config.get("device", "auto"))
        hotkey = HotkeyListener(events)
        tray = Tray(config, events)
        controller = Controller(
            root, config, events, overlay, recorder, transcriber, hotkey, tray
        )
        transcriber.start()
        hotkey.start()
        tray.start()
        if not hotkey.wait_ready(3.0):
            log.error("Win+H hotkey hook did not install")
            controller._show_notice(
                "error",
                "Win+H hook failed",
                detail="see log",
                duration=3.0,
                tray_state="error",
            )
        controller.start()
        if args.settings:
            controller._open_settings()
        root.mainloop()
    except Exception:
        log.exception("Fatal error")
        exit_code = 1
    finally:
        if controller is not None:
            try:
                controller.shutdown()
            except Exception:
                log.exception("Error during shutdown")
        else:
            if hotkey is not None:
                hotkey.stop()
            if transcriber is not None:
                transcriber.stop()
            if tray is not None:
                tray.stop()
            if overlay is not None:
                overlay.close()
        try:
            root.destroy()
        except Exception:
            pass
        if mutex:
            if IS_LINUX:
                try:
                    mutex.close()
                except Exception:
                    pass
            else:
                kernel32 = ctypes.WinDLL("kernel32")
                kernel32.CloseHandle(mutex)
    return exit_code


if __name__ == "__main__":
    sys.exit(main())
