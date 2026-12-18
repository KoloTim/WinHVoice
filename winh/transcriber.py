"""Background faster-whisper worker (multilingual English/German models)."""

from __future__ import annotations

import gc
import logging
import os
import queue
import re
import threading
import time

from faster_whisper import WhisperModel

from .config import MODEL_DIR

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

    def __init__(self, event_queue: "queue.Queue[tuple]", initial_model: str) -> None:
        super().__init__(name="WinHVoice-transcriber", daemon=True)
        self._events = event_queue
        self._jobs: "queue.Queue[tuple | None]" = queue.Queue()
        self._lock = threading.Lock()
        self._desired_model = initial_model
        self._stop_event = threading.Event()
        self._loaded_name: str | None = None
        self._model: WhisperModel | None = None
        self._threads = max(1, min(8, os.cpu_count() or 4))

    # --- public API (called from the Tk/main thread) ---------------------
    def set_model(self, name: str) -> None:
        with self._lock:
            self._desired_model = name
        self._jobs.put(("load", name))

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

    def _load(self, name: str) -> WhisperModel:
        self._emit("model_loading", name)
        started = time.perf_counter()
        kwargs = dict(
            device="cpu",
            compute_type="int8",
            cpu_threads=self._threads,
            download_root=str(MODEL_DIR),
        )
        try:
            model = WhisperModel(name, local_files_only=True, **kwargs)
        except Exception as local_err:
            log.info("Model %s not available in cache (%s); downloading", name, local_err)
            model = WhisperModel(name, local_files_only=False, **kwargs)
        elapsed = time.perf_counter() - started
        log.info("Loaded model %s in %.2fs", name, elapsed)
        self._emit("model_loaded", name, elapsed)
        return model

    def _unload(self) -> None:
        if self._model is not None:
            self._model = None
            self._loaded_name = None
            gc.collect()

    def _transcribe(self, job_id: int, audio, language: str, beam_size: int) -> None:
        desired = self._desired()
        if self._model is None or self._loaded_name != desired:
            self._unload()
            try:
                self._model = self._load(desired)
                self._loaded_name = desired
            except Exception as exc:
                log.exception("Model %s failed to load", desired)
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
            self._model = self._load(self._desired())
            self._loaded_name = self._desired()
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
                if name == self._loaded_name:
                    continue
                self._unload()
                try:
                    self._model = self._load(name)
                    self._loaded_name = name
                except Exception as exc:
                    log.exception("Model %s failed to load", name)
                    self._emit("model_error", name, str(exc))
            elif kind == "job":
                _, job_id, audio, language, beam_size = item
                self._transcribe(job_id, audio, language, beam_size)
