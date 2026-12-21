"""Configuration, paths, and platform auto-start helpers."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

from .platform import IS_LINUX, IS_WINDOWS

if IS_WINDOWS:
    import winreg

APP_NAME = "WinHVoice"
RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_VALUE = "WinHVoice"

PROGRAM_DIR = Path(__file__).resolve().parent.parent
APP_SCRIPT = PROGRAM_DIR / "app.py"
if IS_LINUX:
    _data_base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    DATA_DIR = Path(_data_base) / APP_NAME
else:
    DATA_DIR = Path(os.environ.get("LOCALAPPDATA", str(Path.home()))) / APP_NAME
CONFIG_PATH = DATA_DIR / "config.json"
MODEL_DIR = DATA_DIR / "models"
LOG_PATH = DATA_DIR / "winh-voice.log"

# None means "use the Windows system-default input". Pick a device in the tray
# menu to pin one; the choice is saved by its exact (localized) device name.
DEFAULT_INPUT_DEVICE = None

DEFAULT_CONFIG = {
    # "auto" = pick the best model for this machine (CUDA -> large-v3,
    # CPU-only -> small/base).  A concrete name pins that model.
    "model": "auto",
    "device": "auto",
    "language": "auto",
    "input_device": DEFAULT_INPUT_DEVICE,
    "beam_size": 5,
    "append_space": True,
}

AVAILABLE_MODELS = ("auto", "base", "small", "large-v3-turbo", "large-v3")
DEVICES = ("auto", "cuda", "cpu")
LANGUAGES = ("auto", "en", "de")

# Shown in the tray/settings menu next to the "auto" choice.
MODEL_LABELS = {
    "auto": "Auto (best for this PC)",
    "base": "Fast · base",
    "small": "Balanced · small",
    "large-v3-turbo": "Faster · large-v3-turbo",
    "large-v3": "Most accurate · large-v3",
}
DEVICE_LABELS = {
    "auto": "Auto (GPU if available)",
    "cuda": "GPU (CUDA)",
    "cpu": "CPU only",
}
LANGUAGE_LABELS = {
    "auto": "Auto-detect",
    "en": "English",
    "de": "Deutsch",
}


def load_config() -> dict:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    cfg = dict(DEFAULT_CONFIG)
    cfg["input_device"] = dict(DEFAULT_INPUT_DEVICE) if isinstance(DEFAULT_INPUT_DEVICE, dict) else None
    if CONFIG_PATH.exists():
        try:
            with CONFIG_PATH.open("r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                cfg.update({k: v for k, v in data.items() if k in DEFAULT_CONFIG})
        except (OSError, ValueError):
            pass
    if cfg.get("model") not in AVAILABLE_MODELS:
        cfg["model"] = DEFAULT_CONFIG["model"]
    if cfg.get("device") not in DEVICES:
        cfg["device"] = DEFAULT_CONFIG["device"]
    if cfg.get("language") not in LANGUAGES:
        cfg["language"] = DEFAULT_CONFIG["language"]
    if cfg.get("input_device") is not None and not isinstance(cfg["input_device"], dict):
        cfg["input_device"] = None
    try:
        cfg["beam_size"] = max(1, min(8, int(cfg.get("beam_size", 5))))
    except (TypeError, ValueError):
        cfg["beam_size"] = 5
    cfg["append_space"] = bool(cfg.get("append_space", True))
    return cfg


def save_config(cfg: dict) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    tmp = CONFIG_PATH.with_suffix(".json.tmp")
    with tmp.open("w", encoding="utf-8") as f:
        json.dump(cfg, f, indent=2, ensure_ascii=False)
        f.write("\n")
    os.replace(tmp, CONFIG_PATH)


def pythonw_executable() -> str:
    exe = Path(sys.executable)
    candidate = exe.with_name("pythonw.exe")
    if candidate.exists():
        return str(candidate)
    return str(exe)


def autostart_command() -> str:
    return f'"{pythonw_executable()}" "{APP_SCRIPT}" --autostart'


def is_autostart_enabled() -> bool:
    if IS_LINUX:
        from . import linuxutil
        return linuxutil.is_autostart_enabled()
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_READ) as key:
            value, _ = winreg.QueryValueEx(key, RUN_VALUE)
            return str(value) == autostart_command()
    except OSError:
        return False


def set_autostart(enabled: bool) -> None:
    if IS_LINUX:
        from . import linuxutil
        linuxutil.set_autostart(enabled)
        return
    with winreg.OpenKey(
        winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE
    ) as key:
        if enabled:
            winreg.SetValueEx(key, RUN_VALUE, 0, winreg.REG_SZ, autostart_command())
        else:
            try:
                winreg.DeleteValue(key, RUN_VALUE)
            except FileNotFoundError:
                pass
