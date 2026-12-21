# Win+H Voice

Local, private voice dictation for Windows (and a Linux/GNOME port), triggered with
**Win+H** (Linux: **Super+H**) and powered by faster-whisper. Supports **English and
German**. Audio and text never leave this PC.

- **Auto model & device** — picks the best model for the machine: `large-v3` on a CUDA
  GPU (RTX), `small` on a capable CPU-only machine, `base` on a very small one. Pin a
  specific model or device in the Settings window.
- **Tray icon + Settings window** — model, device (Auto / GPU / CPU), language,
  microphone, autostart, beam size.
- **Floating pill** overlay with live levels, timer and status; never steals focus.

## Requirements

- Windows 10/11 x64 with an interactive desktop session
- Python 3.14 x64 from python.org (includes Tcl/Tk); 3.12/3.13 also work if the
  pinned wheels are available for your version
- A working microphone (system default is used until you pick one in the tray)

## Install

PowerShell (adjust paths if you like):

```powershell
$App = "$env:LOCALAPPDATA\Programs\WinHVoice"
New-Item -ItemType Directory -Force -Path $App | Out-Null
# copy this repository's files into $App, then:
& "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe" -m venv "$App\.venv"
& "$App\.venv\Scripts\python.exe" -m pip install -r "$App\requirements.txt"
# pre-download the models (base + small) into %LOCALAPPDATA%\WinHVoice\models
$py = "$App\.venv\Scripts\python.exe"
& $py -c @"
import os
from faster_whisper import WhisperModel
root = os.path.join(os.environ['LOCALAPPDATA'], 'WinHVoice', 'models')
os.makedirs(root, exist_ok=True)
for name in ('base', 'small'):
    WhisperModel(name, device='cpu', compute_type='int8', cpu_threads=8, download_root=root)
print('ok')
"@
# first run
Start-Process -FilePath "$App\.venv\Scripts\pythonw.exe" -ArgumentList '"' + "$App\app.py" + '"'
```

Then right-click the blue microphone icon in the tray (Windows 11: under `^`) and
choose **Start with Windows**.

## Use

- **Win+H** — start listening (floating pill appears at the bottom of the active monitor)
- **Win+H** again — stop, transcribe, and insert the text at the cursor
- **Esc** — cancel recording without inserting anything

While listening you can press Win+H from whichever app has focus. The pill never takes
focus away from that app. On the second Win+H the transcript is pasted into the same
window with Ctrl+V, and the previous plain-text clipboard is restored afterwards.

If you switch to a different window before transcription finishes, the transcript is
copied to the clipboard instead of being pasted into the wrong window.

## Tray menu

The app lives in the notification area (blue microphone icon).

- **Dictate (Win+H)** — same as pressing Win+H
- **Microphone** — System default or a specific input device
- **Language** — Auto-detect, English, or Deutsch. Pinning a language is faster than auto-detect.
- **Model** — **Auto (best for this PC)**, base, small, large-v3-turbo, large-v3
  - `Auto` → `large-v3` when a CUDA GPU is present, `small` on a normal CPU, `base` on a
    low-RAM machine.
  - **large-v3** — most accurate (~3 GB download, needs a GPU to be fast; falls back to CPU).
  - **large-v3-turbo** — nearly as accurate, much faster.
  - **small / base** — ~460 / ~145 MB, fast on any CPU.
- **Device** — Auto (GPU if available), GPU (CUDA), CPU only
- **Settings…** — opens the full settings window (see below)
- **Start with Windows** — toggles the HKCU Run entry
- **Open data folder** — `%LOCALAPPDATA%\WinHVoice`
- **Quit**

## Settings window

Open it from the tray (**Settings…**) or with `app.py --settings`.

- **Model** — Auto / base / small / large-v3-turbo / large-v3
- **Processing device** — Auto / GPU (CUDA) / CPU only (shows whether CUDA was detected
  and which model Auto picks)
- **Language** — Auto-detect / English / Deutsch
- **Microphone** — System default or a specific input
- **Behaviour** — Start with Windows, append trailing space, beam size (1–8)
- **Status** — the active model and device, data folder, *Reload model now*

Changes apply immediately and are written to `config.json`.

## CUDA (GPU) support

On Windows, GPU inference uses CTranslate2 with CUDA 12. The wheel-installed NVIDIA
runtime DLLs come from `requirements.txt` (`nvidia-cublas-cu12`, `nvidia-cudnn-cu12`);
`transcriber.py` adds their `bin` folders to the DLL search path at import. Device
selection is automatic: `cuda` + `int8_float16` when `ctranslate2.get_cuda_device_count()`
> 0, falling back to CPU `int8` on any load error. Nothing has to be installed
separately besides a recent NVIDIA driver.

## Linux (GNOME Wayland / Xwayland)

The same code runs on Linux with a few platform modules:

- **Hotkey** — a GNOME custom keybinding (`<Super>h` → `winh-trigger hotkey`) talks to a
  Unix socket owned by the running app (no global keyboard hook on Wayland).
- **Paste** — `wl-clipboard` + `ydotool` (uinput) sends Ctrl+V.
- **Overlay** — the same Pillow pill in a GTK3 window on the X11 backend (Xwayland).
- **Tray** — GNOME without the AppIndicator extension has none; use
  `winh-trigger settings` (or `app.py --settings`) to open the settings window.
- **Install** — see `deploy-linux/install-linux.sh`; deps in `requirements-linux.txt`
  (no `pystray`/`pywin32`). Create the venv with `--system-site-packages` so GTK (`gi`)
  is visible.

## Files

- App: `%LOCALAPPDATA%\Programs\WinHVoice`
- Config: `%LOCALAPPDATA%\WinHVoice\config.json`
- Models: `%LOCALAPPDATA%\WinHVoice\models`
- Log: `%LOCALAPPDATA%\WinHVoice\winh-voice.log`

## Privacy

Everything runs locally on the CPU with faster-whisper (CTranslate2 int8). Only the
initial model download touches the network; after that the app loads the cached model
offline. Recordings are held in memory and discarded after each transcription.

## Troubleshooting

- **Win+H does nothing** — make sure Win+H Voice is running (tray icon) and
  *Start with Windows* is enabled. Check the log in `%LOCALAPPDATA%\WinHVoice`.
- **No speech detected** — check the selected microphone in the tray menu; the level
  bars in the pill should move while you speak.
- **Text was copied to the clipboard instead of pasted** — the focused window changed
  while transcribing, or the target app blocks Ctrl+V. Paste manually with Ctrl+V.
- **Pasting into an elevated app (Run as administrator)** — Windows blocks input from a
  non-elevated process. The app copies the transcript to the clipboard in that case; run
  the app as administrator if you need direct pasting there.
- **Clipboard** — plain-text clipboard contents are saved and restored. If the clipboard
  held an image/files/rich content, it is replaced by the transcript and left there.

## Manual start / debug

```
%LOCALAPPDATA%\Programs\WinHVoice\.venv\Scripts\pythonw.exe ^
  "%LOCALAPPDATA%\Programs\WinHVoice\app.py"
```

Add `--debug` with `python.exe` instead of `pythonw.exe` to log to stderr.
