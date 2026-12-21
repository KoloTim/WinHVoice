"""Settings window for Win+H Voice (Tk, cross-platform).

A small Tk dialog opened from the tray ("Settings…") or with
``app.py --settings``.  It edits the same ``config.json`` the tray menu edits
and applies changes immediately through the controller:

* Model   — Auto (best for this PC) / base / small / large-v3-turbo / large-v3
* Device  — Auto (GPU if available) / GPU (CUDA) / CPU only
* Language — Auto-detect / English / Deutsch
* Microphone — System default or a specific input device
* Start with Windows (autostart)
* Advanced — beam size, append trailing space
* Status — resolved model/device + data folder buttons + reload model
"""

from __future__ import annotations

import logging
import os
import sys
import tkinter as tk
from tkinter import ttk

from . import __version__
from .config import (
    AVAILABLE_MODELS,
    DATA_DIR,
    DEVICES,
    DEVICE_LABELS,
    LANGUAGES,
    LANGUAGE_LABELS,
    MODEL_LABELS,
    is_autostart_enabled,
)
from .platform import IS_LINUX

log = logging.getLogger(__name__)


def _device_list() -> list[dict]:
    try:
        from .audio import list_input_devices

        return list_input_devices() or []
    except Exception:
        log.exception("Could not list input devices")
        return []


class SettingsWindow:
    """Non-blocking Tk settings dialog owned by the controller."""

    def __init__(self, controller) -> None:
        self.controller = controller
        self.root = controller.root
        self.win: tk.Toplevel | None = None
        self._model_var = tk.StringVar()
        self._device_var = tk.StringVar()
        self._lang_var = tk.StringVar()
        self._mic_var = tk.StringVar()
        self._autostart_var = tk.BooleanVar()
        self._append_space_var = tk.BooleanVar()
        self._beam_var = tk.IntVar()
        self._status_var = tk.StringVar()
        self._devices: list[dict] = []

    # --- lifecycle -------------------------------------------------------
    def open(self) -> None:
        if self.win is not None and self.win.winfo_exists():
            self.win.deiconify()
            self.win.lift()
            self.win.focus_force()
            self._refresh_values()
            return
        self._build()
        self._refresh_values()

    def close(self) -> None:
        if self.win is not None:
            try:
                self.win.destroy()
            except Exception:
                pass
            self.win = None

    # --- ui --------------------------------------------------------------
    def _build(self) -> None:
        cfg = self.controller.config
        win = tk.Toplevel(self.root)
        win.title(f"Win+H Voice — Settings  (v{__version__})")
        win.resizable(False, False)
        win.protocol("WM_DELETE_WINDOW", self.close)
        try:
            win.attributes("-topmost", True)
        except Exception:
            pass
        self.win = win

        pad = {"padx": 10, "pady": 4}
        outer = ttk.Frame(win, padding=12)
        outer.grid(row=0, column=0, sticky="nsew")

        # --- Model ------------------------------------------------------
        box_model = ttk.LabelFrame(outer, text="Model", padding=8)
        box_model.grid(row=0, column=0, sticky="ew", **pad)
        for name in AVAILABLE_MODELS:
            ttk.Radiobutton(
                box_model,
                text=MODEL_LABELS.get(name, name),
                value=name,
                variable=self._model_var,
                command=self._on_change,
            ).grid(row=AVAILABLE_MODELS.index(name), column=0, sticky="w")

        # --- Device -----------------------------------------------------
        box_dev = ttk.LabelFrame(outer, text="Processing device", padding=8)
        box_dev.grid(row=1, column=0, sticky="ew", **pad)
        for name in DEVICES:
            ttk.Radiobutton(
                box_dev,
                text=DEVICE_LABELS.get(name, name),
                value=name,
                variable=self._device_var,
                command=self._on_change,
            ).grid(row=DEVICES.index(name), column=0, sticky="w")
        self._cuda_note = ttk.Label(box_dev, text="", foreground="#666666")
        self._cuda_note.grid(row=len(DEVICES), column=0, sticky="w", pady=(4, 0))

        # --- Language ---------------------------------------------------
        box_lang = ttk.LabelFrame(outer, text="Language", padding=8)
        box_lang.grid(row=2, column=0, sticky="ew", **pad)
        for code in LANGUAGES:
            ttk.Radiobutton(
                box_lang,
                text=LANGUAGE_LABELS.get(code, code),
                value=code,
                variable=self._lang_var,
                command=self._on_change,
            ).grid(row=LANGUAGES.index(code), column=0, sticky="w")

        # --- Microphone -------------------------------------------------
        box_mic = ttk.LabelFrame(outer, text="Microphone", padding=8)
        box_mic.grid(row=3, column=0, sticky="ew", **pad)
        self._mic_box = ttk.Combobox(
            box_mic, textvariable=self._mic_var, state="readonly", width=52
        )
        self._mic_box.grid(row=0, column=0, sticky="ew")
        self._mic_box.bind("<<ComboboxSelected>>", lambda _e: self._on_change())

        # --- Behaviour --------------------------------------------------
        box_beh = ttk.LabelFrame(outer, text="Behaviour", padding=8)
        box_beh.grid(row=4, column=0, sticky="ew", **pad)
        ttk.Checkbutton(
            box_beh,
            text="Start with Windows" if not IS_LINUX else "Start automatically (autostart)",
            variable=self._autostart_var,
            command=self._on_autostart,
        ).grid(row=0, column=0, sticky="w")
        ttk.Checkbutton(
            box_beh,
            text="Append a space after inserted text",
            variable=self._append_space_var,
            command=self._on_change,
        ).grid(row=1, column=0, sticky="w")
        row = ttk.Frame(box_beh)
        row.grid(row=2, column=0, sticky="w", pady=(4, 0))
        ttk.Label(row, text="Beam size:").grid(row=0, column=0, padx=(0, 6))
        ttk.Spinbox(
            row, from_=1, to=8, width=5, textvariable=self._beam_var,
            command=self._on_change,
        ).grid(row=0, column=1)
        ttk.Label(row, text="(1 = fastest, 8 = most careful)").grid(row=0, column=2, padx=(8, 0))

        # --- Status -----------------------------------------------------
        ttk.Label(outer, textvariable=self._status_var, foreground="#555555").grid(
            row=5, column=0, sticky="w", pady=(10, 2)
        )

        # --- Buttons ----------------------------------------------------
        btns = ttk.Frame(outer)
        btns.grid(row=6, column=0, sticky="ew", pady=(8, 0))
        ttk.Button(btns, text="Open data folder", command=self.controller.open_data_folder).grid(
            row=0, column=0, sticky="w"
        )
        ttk.Button(btns, text="Reload model now", command=self._reload_model).grid(
            row=0, column=1, padx=(6, 0)
        )
        ttk.Button(btns, text="Close", command=self.close).grid(row=0, column=2, sticky="e")
        btns.columnconfigure(2, weight=1)

        # window icon (if available)
        try:
            ico = os.path.join(os.path.dirname(os.path.dirname(__file__)), "assets", "winh.ico")
            if os.path.exists(ico):
                win.iconbitmap(ico)
        except Exception:
            pass

        win.bind("<Escape>", lambda _e: self.close())

    def _refresh_values(self) -> None:
        cfg = self.controller.config
        self._model_var.set(cfg.get("model", "auto"))
        self._device_var.set(cfg.get("device", "auto"))
        self._lang_var.set(cfg.get("language", "auto"))
        self._autostart_var.set(is_autostart_enabled())
        self._append_space_var.set(bool(cfg.get("append_space", True)))
        try:
            self._beam_var.set(int(cfg.get("beam_size", 5)))
        except Exception:
            self._beam_var.set(5)

        # microphone list
        self._devices = _device_list()
        names = ["System default"]
        self._mic_names = {"System default": None}
        for dev in self._devices:
            label = dev.get("display_name") or dev.get("name") or "?"
            uniq = label
            i = 2
            while uniq in self._mic_names:
                uniq = f"{label}  ({i})"
                i += 1
            self._mic_names[uniq] = {"name": dev.get("name"), "hostapi": dev.get("hostapi")}
            names.append(uniq)
        saved = cfg.get("input_device")
        cur_label = "System default"
        if isinstance(saved, dict) and saved.get("name"):
            for label, spec in self._mic_names.items():
                if spec and spec.get("name") == saved.get("name"):
                    cur_label = label
                    break
        self._mic_box["values"] = names
        self._mic_var.set(cur_label)

        # cuda note
        try:
            from .hardware import cuda_available, recommended_model, recommended_device

            cuda = cuda_available()
            dev = recommended_device(self._device_var.get() or "auto")
            rec = recommended_model("auto", device=dev)
            self._cuda_note.configure(
                text=("CUDA detected — auto picks large-v3 on the GPU; chosen model: " if cuda else
                      "No CUDA GPU detected — auto picks the best CPU model (chosen: ") + rec + ")"
            )
        except Exception:
            self._cuda_note.configure(text="")
        self._update_status()

    def _update_status(self) -> None:
        c = self.controller
        model = getattr(c, "resolved_model", "") or c.transcriber.resolve(c.config.get("model", "auto"))
        dev = getattr(c, "resolved_device", "") or "auto"
        state = "ready" if c.model_ready else ("failed" if c.model_failed else "loading…")
        self._status_var.set(
            f"Active: {model} on {dev or 'auto'} — {state}   ·   data: {DATA_DIR}"
        )

    # --- actions ---------------------------------------------------------
    def _on_change(self) -> None:
        cfg = self.controller.config
        cfg["model"] = self._model_var.get()
        cfg["device"] = self._device_var.get()
        cfg["language"] = self._lang_var.get()
        cfg["append_space"] = bool(self._append_space_var.get())
        try:
            cfg["beam_size"] = max(1, min(8, int(self._beam_var.get())))
        except Exception:
            cfg["beam_size"] = 5
        spec = self._mic_names.get(self._mic_var.get())
        cfg["input_device"] = dict(spec) if isinstance(spec, dict) else None
        self.controller.apply_settings()

    def _on_autostart(self) -> None:
        self.controller.set_autostart(bool(self._autostart_var.get()))

    def _reload_model(self) -> None:
        self.controller.reload_model()

    def tick(self) -> None:
        """Called from the controller tick so the status line stays fresh."""
        if self.win is not None and self.win.winfo_exists():
            try:
                self._update_status()
            except Exception:
                pass
