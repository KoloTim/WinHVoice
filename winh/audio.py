"""Microphone capture, device selection, resampling, and silence trimming."""

from __future__ import annotations

import logging
import math
import sys
import threading
from collections import deque

import numpy as np
import sounddevice as sd

log = logging.getLogger(__name__)

TARGET_SR = 16000


def _hostapi_index() -> int:
    apis = sd.query_hostapis()
    if sys.platform.startswith("linux"):
        preferred = ("PulseAudio", "PipeWire", "ALSA", "JACK")
    else:
        preferred = ("WASAPI", "MME")
    for wanted in preferred:
        for idx, api in enumerate(apis):
            if wanted in api["name"] and api.get("default_input_device", -1) >= 0:
                return idx
    for idx, api in enumerate(apis):
        if api.get("default_input_device", -1) >= 0:
            return idx
    return 0


def _short_name(name: str, limit: int = 58) -> str:
    name = " ".join(name.split())
    if len(name) <= limit:
        return name
    return name[: limit - 1].rstrip() + "…"


def list_input_devices() -> list[dict]:
    """Return unique input devices for the preferred host API (WASAPI)."""
    try:
        hostapi = _hostapi_index()
        api_name = sd.query_hostapis(hostapi)["name"]
        default_idx = sd.query_hostapis(hostapi).get("default_input_device", -1)
        devices = []
        seen: set[str] = set()
        for idx, dev in enumerate(sd.query_devices()):
            if dev["hostapi"] != hostapi or dev["max_input_channels"] <= 0:
                continue
            name = dev["name"]
            if name in seen:
                continue
            seen.add(name)
            devices.append(
                {
                    "index": idx,
                    "name": name,
                    "display_name": _short_name(name),
                    "hostapi": api_name,
                    "is_default": idx == default_idx,
                }
            )
        if devices:
            return devices
    except Exception:
        log.exception("WASAPI device enumeration failed")

    # Fallback: all host APIs, deduplicated by name.
    try:
        devices = []
        seen = set()
        default_idx = sd.default.device[0]
        apis = sd.query_hostapis()
        for idx, dev in enumerate(sd.query_devices()):
            if dev["max_input_channels"] <= 0:
                continue
            name = dev["name"]
            if name in seen:
                continue
            seen.add(name)
            devices.append(
                {
                    "index": idx,
                    "name": name,
                    "display_name": _short_name(name),
                    "hostapi": apis[dev["hostapi"]]["name"],
                    "is_default": idx == default_idx,
                }
            )
        return devices
    except Exception:
        log.exception("Audio device enumeration failed")
        return []


def resolve_input_device(spec: dict | None) -> tuple[int, int, str]:
    """Return (index, samplerate, label) for a saved device spec or default."""
    devices = sd.query_devices()
    if isinstance(spec, dict) and spec.get("name"):
        want_name = spec.get("name")
        want_api = spec.get("hostapi", "")
        for idx, dev in enumerate(devices):
            if dev["max_input_channels"] <= 0:
                continue
            if dev["name"] == want_name:
                api_name = sd.query_hostapis(dev["hostapi"])["name"]
                if not want_api or api_name == want_api:
                    return idx, int(round(dev["default_samplerate"])), dev["name"]

    # System default input for the preferred host API.
    try:
        hostapi = _hostapi_index()
        idx = sd.query_hostapis(hostapi).get("default_input_device", -1)
        if idx is not None and idx >= 0:
            dev = devices[idx]
            if dev["max_input_channels"] > 0:
                return idx, int(round(dev["default_samplerate"])), dev["name"]
    except Exception:
        log.exception("Could not resolve preferred default input")

    try:
        idx = sd.default.device[0]
        if idx is not None and idx >= 0:
            dev = devices[idx]
            if dev["max_input_channels"] > 0:
                return idx, int(round(dev["default_samplerate"])), dev["name"]
    except Exception:
        pass
    raise RuntimeError("No microphone input device is available")


def resample_audio(audio: np.ndarray, source_sr: int, target_sr: int = TARGET_SR) -> np.ndarray:
    if source_sr == target_sr or len(audio) == 0:
        return audio.astype(np.float32, copy=False)
    if source_sr % target_sr == 0:
        factor = source_sr // target_sr
        usable = (len(audio) // factor) * factor
        if usable:
            return audio[:usable].reshape(-1, factor).mean(axis=1).astype(np.float32)
    out_len = int(round(len(audio) * target_sr / source_sr))
    if out_len <= 0:
        return np.zeros(0, dtype=np.float32)
    x_old = np.arange(len(audio), dtype=np.float64)
    x_new = np.linspace(0, len(audio) - 1, out_len, dtype=np.float64)
    return np.interp(x_new, x_old, audio).astype(np.float32)


def trim_silence(audio: np.ndarray, sr: int = TARGET_SR) -> tuple[np.ndarray, bool]:
    """Trim leading/trailing quiet audio and reject obvious silence.

    A generous pre/post roll is kept so word endings are never clipped.
    """
    if len(audio) < int(0.20 * sr):
        return np.zeros(0, dtype=np.float32), False
    frame = max(1, int(0.02 * sr))
    n_frames = len(audio) // frame
    if n_frames == 0:
        return np.zeros(0, dtype=np.float32), False
    frames = audio[: n_frames * frame].reshape(n_frames, frame)
    rms = np.sqrt(np.mean(frames * frames, axis=1))
    peak = float(rms.max())
    if peak < 0.0035:
        return np.zeros(0, dtype=np.float32), False
    threshold = max(0.0015, peak * 0.05)
    active = np.flatnonzero(rms >= threshold)
    if len(active) == 0:
        return np.zeros(0, dtype=np.float32), False
    start = max(0, int(active[0]) - 8)  # 160 ms pre-roll
    end = min(n_frames, int(active[-1]) + 12)  # 240 ms tail
    trimmed = audio[start * frame : min(len(audio), end * frame)]
    if len(trimmed) < int(0.15 * sr):
        return np.zeros(0, dtype=np.float32), False
    return trimmed.astype(np.float32, copy=False), True


class Recorder:
    def __init__(self) -> None:
        self._stream = None
        self._lock = threading.Lock()
        self._chunks: list[bytes] = []
        self._active = False
        self._rate = TARGET_SR
        self._levels: deque[float] = deque([0.0] * 5, maxlen=5)
        self._level = 0.0
        self._xruns = 0
        self.label = ""

    def start(self, device_spec: dict | None) -> None:
        self.cancel()
        idx, rate, label = resolve_input_device(device_spec)
        stream = sd.RawInputStream(
            samplerate=rate,
            blocksize=max(256, int(rate * 0.02)),
            device=idx,
            channels=1,
            dtype="int16",
            callback=self._callback,
        )
        with self._lock:
            self._rate = rate
            self._active = True
            self._chunks = []
            self._levels = deque([0.0] * 5, maxlen=5)
            self._level = 0.0
            self._xruns = 0
            self.label = label
        try:
            stream.start()
        except Exception:
            with self._lock:
                self._active = False
            try:
                stream.close()
            except Exception:
                pass
            raise
        self._stream = stream
        log.info("Recording from %s (%s Hz)", label, rate)

    def _callback(self, indata, frames, time_info, status) -> None:
        if status:
            self._xruns += 1
        try:
            data = bytes(indata)
            if not data:
                return
            samples = np.frombuffer(data, dtype="<i2")
            if samples.size == 0:
                return
            x = samples.astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(x * x)))
            db = 20.0 * math.log10(rms + 1e-7)
            level = min(1.0, max(0.0, (db + 52.0) / 36.0))
            with self._lock:
                if not self._active:
                    return
                self._chunks.append(data)
                self._level = max(level, self._level * 0.72)
                self._levels.append(level)
        except Exception:
            # Never raise inside the PortAudio callback.
            self._xruns += 1

    def levels(self) -> list[float]:
        with self._lock:
            return list(self._levels)

    def level(self) -> float:
        with self._lock:
            return self._level

    def _finish(self) -> np.ndarray:
        stream, self._stream = self._stream, None
        if stream is not None:
            try:
                stream.stop()
            except Exception:
                log.exception("Error stopping microphone stream")
            try:
                stream.close()
            except Exception:
                log.exception("Error closing microphone stream")
        with self._lock:
            self._active = False
            chunks, self._chunks = self._chunks, []
            rate = self._rate
            self._level = 0.0
            self._levels = deque([0.0] * 5, maxlen=5)
        if not chunks:
            return np.zeros(0, dtype=np.float32)
        raw = b"".join(chunks)
        audio = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
        if rate != TARGET_SR:
            audio = resample_audio(audio, rate, TARGET_SR)
        return audio

    def stop(self) -> np.ndarray:
        return self._finish()

    def cancel(self) -> None:
        self._finish()
