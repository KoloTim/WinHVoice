# Win+H Voice — Agent Handoff / Setup Guide

> **v1.2.0 (2026-12-21):** adds CUDA/large-v3 support, an auto model/device picker
> (`model: "auto"` → `large-v3` on CUDA, `small`/`base` on CPU), a `Device` menu, a
> **Settings window** (tray → Settings… or `app.py --settings`), and the Linux/GNOME
> port (`winh/*_linux.py`, `deploy-linux/`). Details in README.md. The rest of this
> document describes the v1.0.x Windows setup and remains valid for install/verify.

**Audience:** another AI coding agent setting up Win+H Voice on a new Windows PC.
**Version handed off:** 1.2.0 (2026-12-21)
**Reference machine:** Windows 11 x64 (build 10.0.26200), German locale, Intel i7-1265U, 32 GB RAM, no NVIDIA GPU, Python 3.14.10.

This document contains everything needed to install, configure, verify, and troubleshoot the app on another PC. The bundled source is complete; no code needs to be written unless adapting to a different Windows build or a different microphone name.

---

## 0. Latest fix (2026-12-18, v1.0.1) — Start/Search menu opened on Win+H

**Symptom:** after dictating, releasing the Windows key sometimes opened the Windows 11 Start/Search panel.

**Root cause:** the hook swallowed H but passed the physical Win key-up through. Windows saw a lone Win tap and opened the menu.

**Fix in `winh/hotkey.py`:**

- After a Win+H hotkey, swallow the physical Win key-up instead of passing it through.
- Inject a benign **Shift down/up**, then a matching **Win key-up**, on a persistent worker thread (never inside the low-level hook callback). Mark those synthetic events with `dwExtraInfo = 0x57484E56`; the hook ignores its own marked events. Windows sees Win+Shift rather than a lone Win tap, so Start/Search stays closed and the Win modifier is released again.
- Added the previously missing fallback `return CallNextHookEx(...)` for all unhandled keys. The old hook returned `None` for ordinary typing, producing ignored ctypes callback `TypeError`s (visible only with `python.exe`; silent with `pythonw.exe`).

**Verified:** 8/8 synthetic Win+H trials with both fast and human-timed presses, plus live app start/stop: `SearchHost.exe` never became foreground, the target window kept focus, the overlay appeared, and typing `a` afterwards worked with no stuck Win modifier. When verifying on another PC, detect the Win11 panel via **`SearchHost.exe` owning the foreground window** (or its visible `Windows.UI.Core.CoreWindow` window titled `Suche`/`Search`), not `StartMenuExperienceHost`.

---

## 1. What this app is

A local, private, system-wide voice dictation tool that replaces Windows Voice Typing on **Win+H**:

- **Win+H** toggles recording from anywhere.
- **Win+H** again stops, transcribes locally with **faster-whisper** (CPU, int8), and pastes the transcript at the cursor.
- **Esc** cancels a recording without inserting text.
- Supports **English and German**; language can be auto-detected or fixed to English/Deutsch.
- Models: `base` (fast, default) and `small` (more accurate, slower).
- Floating click-through pill overlay (`Listening` / `Transcribing…` / `Inserted` / error notices) that **never takes focus**.
- Tray menu for microphone, language, model, auto-start, data folder, quit.
- Runs in the background, starts with Windows, single-instance.
- No cloud/network at runtime once models are downloaded. Audio is never written to disk.

**Default microphone requirement:** the target machine must use its **USB microphone** as the standard input (see step 5). Do not leave the system-default headset microphone selected when it is silent/muted.

---

## 2. Package contents

Bundle root (inside `WinHVoice-Setup.zip`):

```
WinHVoice/
  app.py                  entry point, Win32/Tk loops, Controller/state machine, CLI
  requirements.txt        pinned tested dependencies
  README.md               end-user usage
  HANDOFF.md              this file
  assets/winh.ico         app icon (tray/shortcut)
  winh/
    __init__.py
    config.py             paths, config.json, autostart registry helpers
    hotkey.py             WH_KEYBOARD_LL Win+H hook and Esc handling
    audio.py              WASAPI devices, Recorder, resampling, silence trim
    transcriber.py        faster-whisper worker, model cache, VAD, cleanup
    overlay.py            Pillow + UpdateLayeredWindow click-through pill
    paste.py              clipboard snapshot, Ctrl+V paste, restore, fallback
    tray.py               pystray icon and menu
    win32util.py          DPI, monitor, foreground, SendInput helpers
```

Installed layout used on the reference PC:

- **Program:** `%LOCALAPPDATA%\Programs\WinHVoice\`
- **Venv:** `%LOCALAPPDATA%\Programs\WinHVoice\.venv\`
- **Data:** `%LOCALAPPDATA%\WinHVoice\`
  - `config.json`
  - `models\`
  - `winh-voice.log` (rotating, 1 MB × 3)
- **Start Menu shortcut:** `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Win+H Voice.lnk`
- **Auto-start:** `HKCU\Software\Microsoft\Windows\CurrentVersion\Run` value `WinHVoice`

Do **not** copy `.venv` between PCs. Do **not** copy `config.json` between PCs unless you confirm the microphone name on the new PC (Windows localizes device names).

---

## 3. Prerequisites on the new PC

- Windows 10/11 x64 with an interactive desktop session.
- Python **3.14 x64** from python.org (includes Tcl/Tk; required for the Tk main loop).
  - Install for the current user, add to PATH optional.
  - If Python 3.14 is unavailable, 3.12/3.13 should work, but pinned versions below are tested on 3.14.10. If another Python version is used, loosen the exact pins in `requirements.txt` only if pip lacks a wheel.
  - Do **not** use the Microsoft Store Python alias stub (`WindowsApps\python.exe`); use a real python.org installation.
- Internet access for `pip install` and the one-time model download.
- A USB microphone connected and enabled. Windows Settings → Privacy & security → Microphone → let desktop apps access the microphone.
- No GPU required; inference is CPU int8 via CTranslate2.

---

## 4. Setup steps

All commands are PowerShell unless noted. Adjust `$App` if installing elsewhere.

### 4.1 Copy source and create the venv

```powershell
$App = "$env:LOCALAPPDATA\Programs\WinHVoice"
New-Item -ItemType Directory -Force -Path $App | Out-Null
# Extract the bundled WinHVoice\* contents into $App, then:
$Py = "$env:LOCALAPPDATA\Programs\Python\Python314\python.exe"   # or: (Get-Command python).Source
& $Py -m venv "$App\.venv"
& "$App\.venv\Scripts\python.exe" -m pip install --upgrade pip
& "$App\.venv\Scripts\python.exe" -m pip install -r "$App\requirements.txt"
```

Quick sanity check:

```powershell
& "$App\.venv\Scripts\python.exe" -c "import faster_whisper, sounddevice, numpy, PIL, pystray, win32clipboard, tkinter; print('imports ok')"
```

`tkinter` is only used for the hidden main event loop and test harnesses; the visible overlay is a native layered Win32 window.

### 4.2 Download both faster-whisper models into the app's data folder

Both models are required for the tray `Model` menu. `base` is default; `small` is optional but should be cached so switching in the tray does not need network.

```powershell
& "$App\.venv\Scripts\python.exe" -c @"
import os
from faster_whisper import WhisperModel
root = os.path.join(os.environ['LOCALAPPDATA'], 'WinHVoice', 'models')
os.makedirs(root, exist_ok=True)
for name in ('base', 'small'):
    print('downloading', name)
    WhisperModel(name, device='cpu', compute_type='int8', cpu_threads=8, download_root=root)
print('models cached in', root)
"@
```

Expected cache dirs:

- `%LOCALAPPDATA%\WinHVoice\models\models--Systran--faster-whisper-base` (~142 MB)
- `%LOCALAPPDATA%\WinHVoice\models\models--Systran--faster-whisper-small` (~464 MB)

The app loads with `local_files_only=True` first and only downloads on a cache miss. Network is not needed after this step. Do not set `HF_HUB_OFFLINE=1` before the models are cached.

### 4.3 Identify and configure the USB microphone (important)

Device names are localized and hardware-specific. On the reference German PC the USB microphone is:

```json
{"name": "Mikrofon (USB Microphone)", "hostapi": "Windows WASAPI"}
```

On an English PC it will likely be `Microphone (USB Microphone)`, `Microphone (USB Audio Device)`, etc. **Do not blindly copy the German name.**

List WASAPI input devices and measure a short recording from each. Ideally ask the user to speak during measurement; otherwise pick the WASAPI input whose name contains `USB` and `Micro`/`Mikro` and has visible signal:

```powershell
& "$App\.venv\Scripts\python.exe" -c @"
import sounddevice as sd, numpy as np, math, time
apis = sd.query_hostapis()
was = [i for i, a in enumerate(apis) if 'WASAPI' in a['name']][0]
print('WASAPI default input index:', apis[was]['default_input_device'])
for i, d in enumerate(sd.query_devices()):
    if d['max_input_channels'] > 0 and d['hostapi'] == was:
        try:
            rate = int(round(d['default_samplerate']))
            rec = sd.rec(int(rate * 1.2), samplerate=rate, channels=1,
                         dtype='int16', device=i)
            sd.wait()
            a = rec[:, 0].astype(np.float32) / 32768.0
            rms = float(np.sqrt(np.mean(a * a)))
            peak = float(np.max(np.abs(a)))
            print(i, repr(d['name']), f'rms={rms:.4f} peak={peak:.3f}')
        except Exception as e:
            print(i, repr(d['name']), 'ERR', e)
"@
```

Reference values (user not speaking): USB microphone ~0.002–0.01 RMS and active; muted Corsair headset mic ~0.0009 RMS / peak ~0.003. A working USB mic should show clearly larger peaks/levels when the user speaks.

Then write `%LOCALAPPDATA%\WinHVoice\config.json`:

```powershell
& "$App\.venv\Scripts\python.exe" -c @"
import os, json
from winh.config import load_config, save_config
cfg = load_config()
cfg['input_device'] = {'name': '<EXACT WASAPI DEVICE NAME>', 'hostapi': 'Windows WASAPI'}
save_config(cfg)
print(json.dumps(cfg, indent=2, ensure_ascii=False))
"@
```

Run that from `$App` (so `winh` imports) or set `PYTHONPATH=$App`.

**Recommended for other PCs:** also update `DEFAULT_INPUT_DEVICE` in `winh\config.py` to the detected name on that PC. That way deleting `config.json` still defaults to the USB microphone instead of falling back to the system default. The shipped default is the German reference name.

How device resolution works (`winh/audio.py`):

- Lists inputs for the preferred host API (`WASAPI`, fallback `MME`).
- If the saved `input_device` is not found, silently falls back to the WASAPI system-default input. On a headset-muted PC this leads to silent recordings and `No speech detected`.
- `input_device: null` means "use system default" (user can choose this in the tray).

### 4.4 Configure defaults (optional)

`%LOCALAPPDATA%\WinHVoice\config.json` schema:

```json
{
  "model": "base",
  "language": "auto",
  "input_device": {
    "name": "<EXACT USB MIC NAME>",
    "hostapi": "Windows WASAPI"
  },
  "beam_size": 5,
  "append_space": true
}
```

- `model`: `base` or `small`
- `language`: `auto`, `en`, or `de`
- `input_device`: `null` (system default) or `{"name": <exact>, "hostapi": <host API name>}`
- `append_space`: adds one trailing space after pasted text
- `beam_size`: 1–8

Recommended default: `model: "base"`, `language: "auto"` (works for both English/German; auto-detect adds encoder cost; the user can pin English/Deutsch in the tray for lower latency).

### 4.5 Register auto-start

From `$App`:

```powershell
& "$App\.venv\Scripts\python.exe" -c "from winh.config import set_autostart, is_autostart_enabled, autostart_command; set_autostart(True); print(is_autostart_enabled()); print(autostart_command())"
```

This writes:

```
HKCU\Software\Microsoft\Windows\CurrentVersion\Run
Name:  WinHVoice
Type:  REG_SZ
Value: "<venv>\Scripts\pythonw.exe" "<app>\app.py" --autostart
```

Verify with:

```powershell
(Get-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run').WinHVoice
```

`--autostart` is accepted and ignored by the app; it only exists so the registry command is self-documenting.

### 4.6 Create a Start Menu shortcut

```powershell
$ws = New-Object -ComObject WScript.Shell
$lnk = $ws.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Programs')) 'Win+H Voice.lnk'))
$lnk.TargetPath = "$App\.venv\Scripts\pythonw.exe"
$lnk.Arguments = '"' + "$App\app.py" + '"'
$lnk.WorkingDirectory = $App
$lnk.IconLocation = "$App\assets\winh.ico,0"
$lnk.Description = 'Local Win+H voice dictation (English/German)'
$lnk.Save()
```

### 4.7 Launch the app in the background

```powershell
Start-Process -FilePath "$App\.venv\Scripts\pythonw.exe" `
  -ArgumentList ('"' + "$App\app.py" + '"'), '--autostart' `
  -WorkingDirectory $App
```

`pythonw.exe` is used so no console appears. The venv's `pythonw.exe` is a launcher that spawns the base interpreter's `pythonw.exe`, so **two processes with `app.py --autostart` are normal** (launcher + child). Do not treat the second as a duplicate.

Wait 3–5 seconds and check the log:

```powershell
Get-Content "$env:LOCALAPPDATA\WinHVoice\winh-voice.log" -Tail 15
```

Expected clean startup:

```
INFO [MainThread] winhvoice: WinHVoice 1.0.1 starting (Python 3.14.10)
INFO [MainThread] winhvoice: Config: {... 'input_device': {'name': '<USB mic>', ...} ...}
INFO [WinHVoice-hotkey] winh.hotkey: Win+H hook installed
INFO [MainThread] winhvoice: Loading model base…
INFO [WinHVoice-transcriber] winh.transcriber: Loaded model base in 0.6s
INFO [MainThread] winhvoice: Model base ready (0.6s)
```

If the tray icon is not immediately visible, Windows 11 puts new tray icons in the **overflow area (`^`)**. Right-click it there (or drag it onto the taskbar) for the menu.

---

## 5. Architecture and behavior (do not break these invariants)

### Hotkey hook — `winh/hotkey.py`

- Win+H is reserved by Windows Voice Typing; `RegisterHotKey(MOD_WIN, VK_H)` returns **error 1409**. A low-level keyboard hook (`WH_KEYBOARD_LL`) is required.
- Hook runs on its own thread with a `GetMessageW` loop. `SetWindowsHookExW` must receive a valid 64-bit `HMODULE` from `GetModuleHandleW(None)` (set `argtypes`/`restype`; otherwise error 126).
- Logic (v1.0.1, tested):
  - Track `VK_LWIN` / `VK_RWIN` down/up state.
  - On H **down** while Win is held and hotkey not active: mark active, emit one `("hotkey",)` event, swallow H down.
  - Swallow H auto-repeat and H up.
  - On Win **up** while active: swallow the physical Win-up, clear active when no Win key is still held, and enqueue that VK for the release worker. **Never pass the physical Win-up through after Win+H** — that opens Start/Search (`SearchHost.exe` on Win11).
  - Persistent `WinHVoice-winrelease` worker sleeps 6 ms after the callback, then sends `VK_LSHIFT` down/up followed by the released Win key-up. All synthetic events carry `dwExtraInfo = _INJECT_MARKER (0x57484E56)`; the hook passes marked events through and updates `_win_down` for marked Win-ups. The OS Win key state is released again, while its source is synthetic input rather than a lone Win tap.
  - Injection stays off the hook callback thread; the callback only enqueues to a `queue.SimpleQueue`.
  - Esc: when `recording` event is set, swallow Esc down/up and emit `("cancel",)` once. When not recording, Esc passes through untouched.
  - **Every path in `_hook_proc` must return an int** via `CallNextHookEx` or `1`. A fall-through returns `None` and ctypes raises `TypeError` for the callback return (silent under `pythonw.exe`, stderr spam with `python.exe`). The function currently ends with a final `return CallNextHookEx(...)` for unhandled keys.
- Verified on reference Windows build with synthetic Win+H (fast batch and realistic human timing, 8 trials) plus the live app: exactly one hotkey event per press, **no Start/Search** (foreground process never `SearchHost.exe`), **no Windows Voice Typing**, foreground unchanged, overlay visible, typing works and Win is not stuck.
- An injected-key test harness can trigger the hook: the hook ignores only its own marked events (`dwExtraInfo`), not `LLKHF_INJECTED`; test events with extraInfo 0 behave like physical input. Useful for automation.

### Overlay — `winh/overlay.py`

- Native layered Win32 window (not Tk), class `WinHVoiceOverlayWindow`, created with:
  `WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST`.
- Rendered with Pillow at supersampled 2× and pushed via `UpdateLayeredWindow` with premultiplied BGRA. Do not replace it with a normal Tk window; the overlay **must never take foreground focus** or paste targets break.
- Logical size 460×68, placed bottom-center of the foreground window's monitor work area (30 px above bottom, DPI-scaled).
- States: `recording` (pulsing red dot, timer, 5 live level bars, "Win+H stop · Esc cancel"), `busy` (spinner, "Transcribing…"), `success`, `warning`, `error`, `muted`. Notices auto-hide; animation ticks at 25 ms.
- `prepare(target_hwnd)` chooses monitor + DPI; if the selected monitor/DPI changes, a new renderer/DIB is created.

### Audio — `winh/audio.py`

- Prefers WASAPI; device list deduplicated; public display name truncated at 58 chars.
- `Recorder.start(device_spec)` opens `sd.RawInputStream` at the device's default rate (48 kHz for USB mic), mono int16, 20 ms blocks. Callback accumulates bytes and computes smoothed levels in dB mapped to 0..1.
- On stop: concatenate, float32 `/32768`, resample to 16 kHz (48000 → 16000 by 3-sample averaging; otherwise linear interpolation). No audio is saved to disk.
- `trim_silence` uses 20 ms frame RMS: rejects peak frame RMS < 0.0035; active frames threshold `max(0.0015, peak*0.05)`; keeps 160 ms pre-roll, 240 ms tail; requires ≥150 ms.
- Selected device not found ⇒ falls back to WASAPI default input. Again: verify the USB mic name on every new PC.

### Transcription — `winh/transcriber.py`

- Worker thread owns the `WhisperModel`; UI thread only sends events.
- `WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=min(8, cpu_count), download_root=MODEL_DIR)`.
- Loads with `local_files_only=True` first; on failure retries with `local_files_only=False` (downloads). Both models are already cached on the reference PC.
- `model.transcribe(audio, language=None for auto else code, beam_size=beam, best_of=beam, temperature=0.0, condition_on_previous_text=False, without_timestamps=True, vad_filter=True, vad_parameters={"min_silence_duration_ms": 400, "speech_pad_ms": 200})`.
- Passing a **numpy float32 16 kHz array** is deliberate. With installed `av==19.1.0`, `faster-whisper`'s file-path decoder raises `TypeError: open() got an unexpected keyword argument 'metadata_errors'`. For file-based test scripts, load WAV yourself and resample to 16 kHz; do not call `transcribe(path)`. (Alternatively pin `av<19` in a test venv.)
- Language auto-detect costs an extra encoder pass (detection then transcription). Setting English or Deutsch in the tray roughly halves latency for small clips.
- `clean_transcript` collapses whitespace and drops plain marker hallucinations (`[BLANK_AUDIO]`, `[silence]`, `[Music]`, etc.).
- Model switching via tray sets desired model, unloads old model, loads new; job queue is serialized.
- Measured on reference PC (CPU busy varies; treat as approximate):
  - `base`: load ~0.6 s; 8.6 s English clip ~0.7 s with fixed language, ~1.5–3 s with auto; 11.7 s German clip ~0.8 s fixed.
  - `small`: load ~1.3 s; 8–12 s clips ~3–3.6 s fixed; quality better on German/accented speech.
  - VAD filters pure silence/noise in ~0.01 s without running the encoder.

### Text insertion — `winh/paste.py` and `winh/win32util.py`

- Controller captures `GetForegroundWindow()` when recording starts as `target_hwnd`.
- On transcript completion, `deliver_text(text, target_hwnd, append_space)`:
  - If the foreground window changed or target is 0: set clipboard to plain transcript, return `copied` (no paste into wrong window).
  - Otherwise snapshot clipboard, set clipboard to transcript (+ trailing space if configured), verify foreground still matches, synthesize Ctrl+V via `SendInput` (4 INPUT events, x64 `sizeof(INPUT)==40`).
  - Plain-text clipboard (formats among CF_TEXT/OEMTEXT/UNICODETEXT/LOCALE) is restored 750 ms later by `restore_clipboard` **only if** clipboard sequence number and current text still match what was placed.
  - Non-plain-text clipboard (image/files/rich text) is overwritten by the transcript and left there; this is documented in README.
  - If the clipboard cannot be opened/written, fallback types Unicode via `SendInput` `KEYEVENTF_UNICODE`.
- Notices: pasted `Inserted` + word count (0.95 s); copied `Copied to clipboard` + reason (2.2 s); failures 2.6–2.8 s. Warnings (too short / no speech) 1.4–1.8 s.
- Elevated/admin apps reject input from a non-elevated process; Ctrl+V fails or does nothing, so text remains on the clipboard (`Copied to clipboard`).

### Controller / startup — `app.py`

- Main thread: hidden `tk.Tk()` (withdraw) + `root.after(25, tick)` polling `queue.Queue`; Tk is only the event loop and exception handler. All Tk/overlay/config mutations stay on the main thread.
- Threads: hotkey hook, transcriber worker, pystray tray, PortAudio callback. They only push events to the queue.
- States: `idle`, `recording`, `transcribing`, `notice`. A hotkey while recording stops/submits; while transcribing is ignored; while a notice is visible starts a new recording. Esc only cancels during recording.
- `last_focus` tracks the last normal foreground window (ignores shell classes, overlay class, and pystray classes ending in `SystemTrayIcon`); tray "Dictate" uses it because the tray menu briefly owns foreground. Win+H uses the actual foreground (fallback `last_focus`).
- Single instance via named mutex `Local\WinHVoice_Singleton` (second instance logs and exits 0).
- Logging: rotating `winh-voice.log`; `--debug` also logs to stderr. Set `HF_HUB_DISABLE_SYMLINKS_WARNING`, `HF_HUB_DISABLE_TELEMETRY`, `TOKENIZERS_PARALLELISM=false` before importing faster-whisper.
- Graceful quit via tray: stops hotkey, cancels recorder, stops transcriber/tray, closes overlay, quits Tk.

### Tray — `winh/tray.py`

- pystray, icon generated with Pillow (blue idle, red recording, amber busy, red error).
- Menu: `Dictate (Win+H)`, Microphone (System default + unique WASAPI inputs), Language (Auto-detect/English/Deutsch), Model (Fast·base / Accurate·small), Start with Windows, Open data folder, Quit.
- Tray thread sends events `tray_dictate`, `set_mic`, `set_language`, `set_model`, `set_autostart`, `open_data`, `quit`.
- pystray sets its hidden window as foreground while a menu is open; the app filters classes ending `SystemTrayIcon` so this does not corrupt `last_focus`.

---

## 6. Verification checklist for the new PC

Run these after setup, before telling the user it is done.

### 6.1 Static / startup

```powershell
cd $App
& .\.venv\Scripts\python.exe -m compileall -q app.py winh
Get-Content "$env:LOCALAPPDATA\WinHVoice\winh-voice.log" -Tail 12
```

Expected: no compile errors; log shows hook installed, config with the **USB microphone**, model loaded, no tracebacks. Verify registry auto-start value and Start Menu shortcut exist.

### 6.2 Single instance

Launch a second copy from a console Python:

```powershell
& "$App\.venv\Scripts\python.exe" "$App\app.py"
```

Expected: exits immediately with code 0 and appends `Another WinHVoice instance is already running; exiting`. Do not kill the running instance.

### 6.3 Microphone check

Use the device test in §4.3. The saved USB mic must show non-trivial RMS/peak and moving levels. If all devices are near-zero, check Windows microphone privacy/mute before blaming the app. On the reference machine USB mic recording gave RMS ~0.0098, levels [0.58, 0.51, 0.44, 0.44, 0.33] for 0.8 s.

### 6.4 Overlay / no-focus-steal

Create a controlled Tk window with a `Text` widget, click inside it, then drive the real app with synthetic Win+H (via `winh.win32util._send([_key_event(VK_LWIN), _key_event(ord('H')), _key_event(ord('H'), flags=2), _key_event(VK_LWIN, flags=2)])`). While recording:

- Pill appears bottom-center of the monitor with "Listening", timer, bars, hints.
- `GetForegroundWindow()` remains the Tk window.
- Capture the pill region with `PIL.ImageGrab.grab(bbox=...)` if visual confirmation is needed.

For Start/Search-verification on Windows 11, check that the foreground process never becomes **`SearchHost.exe`** (the visible Start/Search panel is owned by `SearchHost.exe`, window class `Windows.UI.Core.CoreWindow`, title `Suche` on German Windows / `Search` on English; `StartMenuExperienceHost.exe` is not the visible panel). Test both a fast synthetic batch and realistic timed presses (e.g. Win down, 50 ms, H down, 40 ms, H up, 40 ms, Win up). After release, wait ~0.6 s, assert no focus change, then type `a` into the Tk widget and assert it receives `a` (proves the Win modifier was released and the hook fallback for unrelated keys works). A direct `HotkeyListener` + Tk harness is faster and avoids user activity; verify exactly one `hotkey` event per press on the queue.

### 6.5 Paste + clipboard restore

Use a dedicated Tk `Text` widget (click it to focus; do not test in the user's real Notepad/Edge — user clicks during long waits will legitimately change focus and trigger the clipboard fallback):

1. Set clipboard to `"ORIGINAL"` (plain text).
2. Put the Tk window in foreground, call `deliver_text("hello world", fg, append_space=True)`.
3. Pump Tk events ~0.8 s; assert widget text is `"hello world "`.
4. Call `restore_clipboard(d.snapshot, d.sequence, d.placed_text)`; assert clipboard is `"ORIGINAL"`.
5. Call `deliver_text("Copy only", 0, append_space=True)`; assert status `copied`, clipboard `"Copy only"`, widget unchanged.

If the user switches windows during a real transcription, `Copied to clipboard` is expected behavior, not a bug.

### 6.6 Transcription health

Generate short English/German test clips with Windows SAPI (voices vary by OS; `GetInstalledVoices()` lists available ones):

```powershell
Add-Type -AssemblyName System.Speech
$s = New-Object System.Speech.Synthesis.SpeechSynthesizer
$s.GetInstalledVoices() | ForEach-Object { $_.VoiceInfo.Name + ' | ' + $_.VoiceInfo.Culture }
$s.SelectVoice('Microsoft Zira Desktop')   # or any en voice present
$s.SetOutputToWaveFile("$env:TEMP\voice_test.wav")
$s.Speak('Hey, this is a quick test of the local voice transcription tool. It should type this sentence accurately wherever the cursor is.')
$s.Dispose()
```

Load the WAV with Python `wave`, convert to float32 mono, resample with `winh.audio.resample_audio(audio, sr, 16000)`, call `trim_silence`, then send through `Transcriber` worker (`submit(job_id, audio, 'en'/'de'/'auto', 5)`). Expected reference outputs:

- EN base: `"Hey, this is a quick test of the local voice transcription tool. It should type this sentence accurately wherever the cursor is."`
- DE base: `"Hallo, das ist ein kurzer Test der lokalen Spracherkennung. Der Text soll zuverlässig an der Körseposition eingefügt werden, auch bei längeren Sätzen."`
- DE small: `"… an der Körserposition … auch bei längeren Sätzen."`

Minor word errors on synthetic speech are acceptable; empty output or crash is not. With 2 s of zeros or low noise, VAD should yield `""` quickly.

### 6.7 Live end-to-end

Ask the user to click into a text field, press **Win+H**, speak a sentence in English or German, press **Win+H** again. Expect:

- Overlay `Listening` → `Transcribing…` → `Inserted N words` (or `Copied to clipboard` if they changed windows).
- Text appears at the cursor.
- Log contains `Recording from <USB mic>`, `Recording started`, `Recording stopped`, and `Transcribed job …`.

### 6.8 Optional tray check

Open the tray overflow (`^`), right-click the blue microphone icon. Confirm submenus and toggles: Microphone has the USB mic checked; Language Auto/English/Deutsch; Model base/small; Start with Windows checked. Changing language/model updates `config.json`; toggling auto-start updates the registry value.

---

## 7. Known limitations / gotchas

- **Tray overflow:** Windows 11 hides new tray icons in `^` by default. This is cosmetic; mention it to the user.
- **Win-up after Win+H:** passing the physical Win-up through opens Windows 11 Start/Search (`SearchHost.exe`). Keep the swallow + synthetic Shift/Win-up release logic in `winh/hotkey.py`.
- **Hook return value:** every `_hook_proc` path must return an integer. Do not remove the final `CallNextHookEx` fallback.
- **Elevated apps:** Windows UIPI blocks synthetic Ctrl+V from a non-elevated process. The transcript is left on the clipboard. Run the app elevated only if the user needs direct paste into admin apps.
- **Clipboard overwrite:** only plain-text clipboard content is restored. Copying an image/files/rich text and then dictating leaves the transcript on the clipboard.
- **Focus changes:** by design, the transcript is copied rather than pasted into a different window.
- **Auto language latency:** doubles encoder work; prefer English/Deutsch in the tray when only one language is used.
- **Microphone name localization:** `Mikrofon (USB Microphone)` is German Windows. Detect the correct name on the new PC and update `config.json` and `DEFAULT_INPUT_DEVICE` in `winh/config.py`.
- **Missing USB mic at boot:** if the saved device is absent, recording falls back to the WASAPI system default. Selecting "System default" in the tray saves `input_device: null` intentionally.
- **`av` 19 + `transcribe(path)`:** file-path decoding is broken in this combination; always pass 16 kHz numpy audio. This does not affect the running app.
- **User activity during automated tests:** long waits make it easy for the user to click another window; that triggers the clipboard fallback, and can also look like a Start/Search failure if the test only checks "foreground changed". Detect `SearchHost.exe` specifically. Keep test harnesses short and use a dedicated Tk target window.
- **Tray/overlay focus classes:** if changing the tray library or overlay class name, keep `_SHELL_CLASSES`, `WinHVoiceOverlayWindow`, and the `SystemTrayIcon` suffix filter in `app.py` consistent, or tray "Dictate" target tracking can save the wrong `last_focus`.
- **Only one instance:** mutex `Local\WinHVoice_Singleton`. Second launch exits silently.
- **`pystray` icon updates:** `icon.icon`, `icon.title`, `update_menu` are called from the main thread; do not call from worker threads.

---

## 8. Updating / changing defaults

- Change language/model/mic in the tray; changes persist immediately to `config.json`.
- To make different settings the factory defaults for future configs, edit `DEFAULT_CONFIG` (and `DEFAULT_INPUT_DEVICE`) in `winh/config.py`, then restart the app.
- To change model names, edit `AVAILABLE_MODELS` in `config.py` and the tray menu in `winh/tray.py`; ensure the Hugging Face model name is valid for faster-whisper (see `faster_whisper.utils._MODELS`).
- To reload after code changes: tray → Quit, then relaunch `pythonw.exe app.py --autostart`; or kill only the `pythonw.exe` pair running `WinHVoice\app.py` and start again.
- Logs: `%LOCALAPPDATA%\WinHVoice\winh-voice.log`; run `python.exe app.py --debug` in a console for stderr output.

---

## 9. Uninstall / rollback

1. Quit via tray (`Quit`).
2. Remove auto-start:
   ```powershell
   Remove-ItemProperty 'HKCU:\Software\Microsoft\Windows\CurrentVersion\Run' -Name WinHVoice -ErrorAction SilentlyContinue
   ```
3. Delete shortcut:
   `%APPDATA%\Microsoft\Windows\Start Menu\Programs\Win+H Voice.lnk`
4. Delete `%LOCALAPPDATA%\Programs\WinHVoice` and `%LOCALAPPDATA%\WinHVoice` (models ~600 MB, config, logs).
5. Windows Voice Typing returns to its normal Win+H behavior once the app is not running.

---

## 10. Quick checklist for the agent

1. Copy bundle to `%LOCALAPPDATA%\Programs\WinHVoice`; create `.venv` with Python 3.14 x64; install `requirements.txt`.
2. Download/cache faster-whisper `base` and `small` into `%LOCALAPPDATA%\WinHVoice\models`.
3. Discover the USB microphone's exact WASAPI name and verify it captures speech; write it to `config.json` and update `DEFAULT_INPUT_DEVICE` in `winh/config.py`.
4. Set auto-start via `winh.config.set_autostart(True)`; create Start Menu shortcut.
5. Launch detached with `pythonw.exe app.py --autostart`; check clean log (hook installed, model ready).
6. Verify single-instance exit, mic levels, overlay/non-focus-steal, paste + clipboard restore, EN/DE transcription, and one live Win+H dictation with the user.
7. Tell the user: Win+H starts/stops, Esc cancels, tray is under `^` if hidden, and default model is `base` (switch to `small` in tray for accuracy).
