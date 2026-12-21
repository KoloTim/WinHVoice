"""Hardware probes and the "best default" model/device recommendation.

The same build runs on a CUDA workstation, a CPU-only laptop and a Linux
Wayland laptop.  Rather than making the user pick, we probe what is available
and choose:

* device  — ``cuda`` when CTranslate2 sees a CUDA device, otherwise ``cpu``
* model   — with CUDA: ``large-v3``; on a CPU-only machine: ``small`` when the
            machine has enough RAM/cores for it, else ``base``.

A user-selected model in ``config.json`` still wins; this only fills the
defaults ("model": "auto" / "device": "auto").
"""

from __future__ import annotations

import logging
import os

log = logging.getLogger(__name__)

MODEL_AUTO = "auto"

# Approximate resident RAM needed to comfortably run each model on CPU int8.
_MODEL_RAM_MB = {
    "base": 600,
    "small": 1400,
    "large-v3-turbo": 2400,
    "large-v3": 3200,
}


def cuda_available() -> bool:
    """True when CTranslate2 reports at least one CUDA device."""
    try:
        import ctranslate2  # noqa: F401
    except Exception:
        return False
    try:
        return ctranslate2.get_cuda_device_count() > 0
    except Exception:
        log.exception("CUDA device detection failed")
        return False


def _total_ram_mb() -> int:
    try:
        if os.name == "nt":
            import ctypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return int(stat.ullTotalPhys // (1024 * 1024))
            return 0
        with open("/proc/meminfo", "r", encoding="ascii") as f:
            for line in f:
                if line.startswith("MemTotal:"):
                    return int(line.split()[1]) // 1024
    except Exception:
        log.exception("Could not read total RAM")
    return 0


def cpu_count() -> int:
    try:
        return os.cpu_count() or 4
    except Exception:
        return 4


def recommended_device(requested: str = "auto") -> str:
    """Resolve 'auto' to 'cuda' or 'cpu' based on what the machine offers."""
    if requested in ("cuda", "cpu"):
        return requested
    return "cuda" if cuda_available() else "cpu"


def recommended_model(requested: str = MODEL_AUTO, *, device: str | None = None) -> str:
    """Resolve 'auto' to the best model for this machine."""
    if requested and requested != MODEL_AUTO:
        return requested
    dev = device or recommended_device("auto")
    if dev == "cuda":
        return "large-v3"
    ram = _total_ram_mb()
    cores = cpu_count()
    if cores >= 4 and (ram == 0 or ram >= 4000):
        return "small"
    return "base"


def pick_model(requested: str = MODEL_AUTO, requested_device: str = "auto") -> str:
    """Pick a model for the resolved device; on CUDA only large-class makes sense."""
    dev = recommended_device(requested_device)
    chosen = recommended_model(requested, device=dev)
    if dev == "cpu" and chosen in ("large-v3", "large-v3-turbo"):
        # A user explicitly chose a large model but has no GPU: keep their
        # choice for CUDA machines, but don't force a 3 GB model onto a CPU-only
        # box as the *auto* default (only applies when model was 'auto').
        if requested == MODEL_AUTO:
            return recommended_model(MODEL_AUTO, device="cpu")
    return chosen
