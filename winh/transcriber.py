"""Background faster-whisper worker (multilingual English/German models)."""

from __future__ import annotations

import gc
import glob
import logging
import os
import queue
import re
import sys
import threading
import time

from . import hardware
from .config import MODEL_DIR


def _configure_cuda_dll_search_path() -> None:
    """Make pip-installed NVIDIA CUDA DLLs discoverable on Windows."""
    if os.name != "nt":
        return
    candidates = []
    for prefix in {sys.prefix, sys.base_prefix}:
        pattern = os.path.join(prefix, "Lib", "site-packages", "nvidia", "*", "bin")
        for path in glob.glob(pattern):
            if os.path.isdir(path) and path not in candidates:
                candidates.append(path)
    if not candidates:
        return
    os.environ["PATH"] = os.pathsep.join(candidates) + os.pathsep + os.environ.get("PATH", "")
    for path in candidates:
        try:
            os.add_dll_directory(path)
        except (OSError, AttributeError):
            pass


_configure_cuda_dll_search_path()

from faster_whisper import WhisperModel

try:
    import ctranslate2
except Exception:  # pragma: no cover - optional GPU support
    ctranslate2 = None

log = logging.getLogger(__name__)

_HALLUCINATION_RE = re.compile(
    r"^\s*(?:[\[(](?:blank_audio|blank audio|silence|music|noise|inaudible|applause|laughter)[\])]|\.+)\s*\.?$",
    re.IGNORECASE,
)

VAD_PARAMETERS = {
    "min_silence_duration_ms": 400,
    "speech_pad_ms": 200,
}


def clean_transcript(text: str) -> str:
    text = " ".join((text or "").split()).strip()
    if not text or _HALLUCINATION_RE.match(text):
        return ""
    return text


class Transcriber(threading.Thread):
    """Owns the WhisperModel and serializes load/transcribe work off the UI thread."""

    def __init__(
        self,
        event_queue: "queue.Queue[tuple]",
        initial_model: str,
        device: str = "auto",
    ) -> None:
        super().__init__(name="WinHVoice-transcriber", daemon=True)
        self._events = event_queue
        self._jobs: "queue.Queue[tuple | None]" = queue.Queue()
        self._lock = threading.Lock()
        self._desired_model = initial_model
        self._requested_device = device if device in ("auto", "cuda", "cpu") else "auto"
        self._resolved: dict[str, str] = {}
        self._stop_event = threading.Event()
        self._loaded_name: str | None = None
        self._loaded_device: str | None = None
        self._model: WhisperModel | None = None
        self._threads = max(1, min(8, os.cpu_count() or 4))

    # --- public API (called from the Tk/main thread) ---------------------
    def set_model(self, name: str) -> None:
        with self._lock:
            self._desired_model = name
        self._jobs.put(("load", name))

    def set_device(self, device: str) -> None:
        device = device if device in ("auto", "cuda", "cpu") else "auto"
        with self._lock:
            if device == self._requested_device:
                return
            self._requested_device = device
            self._resolved.clear()

    def submit(self, job_id: int, audio, language: str, beam_size: int) -> None:
        self._jobs.put(("job", job_id, audio, language, beam_size))

    def stop(self) -> None:
        self._stop_event.set()
        self._jobs.put(None)
        self.join(timeout=2.0)

    # --- worker ----------------------------------------------------------
    def _emit(self, *event) -> None:
        try:
            self._events.put_nowait(event)
        except queue.Full:
            log.warning("event queue full; dropped %s", event[0])

    def _desired(self) -> str:
        with self._lock:
            return self._desired_model

    def resolve(self, name: str) -> str:
        """Map 'auto' to a concrete model name for this machine (cached)."""
        if name and name != hardware.MODEL_AUTO:
            return name
        key = f"{self._requested_device}"
        if key not in self._resolved:
            dev = hardware.recommended_device(self._requested_device)
            self._resolved[key] = hardware.recommended_model(hardware.MODEL_AUTO, device=dev)
        return self._resolved[key]

    def _primary_device_kwargs(self) -> dict:
        if self._requested_device in ("auto", "cuda"):
            try:
                if ctranslate2 is not None and ctranslate2.get_cuda_device_count() > 0:
                    return dict(device="cuda", compute_type="int8_float16")
            except Exception:
                log.exception("CUDA device detection failed")
            if self._requested_device == "cuda":
                log.warning("CUDA requested but not available; falling back to CPU")
        return dict(device="cpu", compute_type="int8")

    def _load(self, name: str) -> WhisperModel:
        real_name = self.resolve(name)
        self._emit("model_loading", name, real_name)
        started = time.perf_counter()
        primary = self._primary_device_kwargs()
        attempts = [primary]
        if primary["device"] == "cuda":
            attempts.append(dict(device="cpu", compute_type="int8"))
        last_exc: Exception | None = None
        for selection in attempts:
            kwargs = dict(
                selection,
                cpu_threads=self._threads,
                download_root=str(MODEL_DIR),
            )
            try:
                try:
                    model = WhisperModel(real_name, local_files_only=True, **kwargs)
                except Exception as local_err:
                    log.info("Model %s not available in cache (%s); downloading", real_name, local_err)
                    model = WhisperModel(real_name, local_files_only=False, **kwargs)
            except Exception as exc:
                last_exc = exc
                if selection["device"] == "cuda":
                    log.warning("Loading model %s on CUDA failed (%s); falling back to CPU", real_name, exc)
                    continue
                raise
            elapsed = time.perf_counter() - started
            self._loaded_device = selection["device"]
            log.info(
                "Loaded model %s on %s (%s) in %.2fs",
                real_name,
                selection["device"],
                selection["compute_type"],
                elapsed,
            )
            self._emit("model_loaded", name, elapsed, real_name, selection["device"])
            return model
        assert last_exc is not None
        raise last_exc

    def _unload(self) -> None:
        if self._model is not None:
            self._model = None
            self._loaded_name = None
            self._loaded_device = None
            gc.collect()

    def _transcribe(self, job_id: int, audio, language: str, beam_size: int) -> None:
        desired = self._desired()
        real = self.resolve(desired)
        if self._model is None or self._loaded_name != real:
            self._unload()
            try:
                self._model = self._load(desired)
                self._loaded_name = real
            except Exception as exc:
                log.exception("Model %s failed to load", real)
                self._emit("transcription_error", job_id, f"Model failed to load: {exc}")
                return
        model = self._model
        if model is None:
            self._emit("transcription_error", job_id, "Model is not loaded")
            return
        lang = None if language == "auto" else language
        if not getattr(model, "model", None) or not model.model.is_multilingual:
            if language == "auto":
                lang = "en"
            elif language != "en":
                lang = "en"
        started = time.perf_counter()
        try:
            segments, info = model.transcribe(
                audio,
                language=lang,
                beam_size=beam_size,
                best_of=beam_size,
                temperature=0.0,
                condition_on_previous_text=False,
                without_timestamps=True,
                vad_filter=True,
                vad_parameters=VAD_PARAMETERS,
            )
            parts = [segment.text.strip() for segment in segments]
            text = clean_transcript(" ".join(parts))
        except Exception as exc:
            log.exception("Transcription failed")
            self._emit("transcription_error", job_id, str(exc))
            return
        elapsed = time.perf_counter() - started
        log.info(
            "Transcribed job %s in %.2fs (lang=%s, %.2fs audio): %r",
            job_id,
            elapsed,
            getattr(info, "language", lang),
            getattr(info, "duration", 0.0),
            text,
        )
        self._emit("transcription_done", job_id, text)

    def run(self) -> None:
        try:
            want = self._desired()
            self._model = self._load(want)
            self._loaded_name = self.resolve(want)
        except Exception as exc:
            log.exception("Initial model load failed")
            self._emit("model_error", self._desired(), str(exc))

        while not self._stop_event.is_set():
            try:
                item = self._jobs.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break
            kind = item[0]
            if kind == "load":
                name = item[1]
                real = self.resolve(name)
                if real == self._loaded_name:
                    self._emit("model_loaded", name, 0.0, real, self._loaded_device or "")
                    continue
                self._unload()
                try:
                    self._model = self._load(name)
                    self._loaded_name = real
                except Exception as exc:
                    log.exception("Model %s failed to load", real)
                    self._emit("model_error", name, str(exc))
            elif kind == "job":
                _, job_id, audio, language, beam_size = item
                self._transcribe(job_id, audio, language, beam_size)
