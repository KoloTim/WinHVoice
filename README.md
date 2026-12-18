# Win+H Voice

Local, private voice dictation for Windows, triggered with **Win+H** and powered by
faster-whisper. Supports **English and German**. Audio and text never leave this PC.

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

- **Microphone** — the Windows default input is used until you pick one here;
  any WASAPI input can be selected (pin a USB mic for the most reliable results)
- **Language** — Auto-detect, English, or Deutsch. Choosing a language explicitly makes
  transcription noticeably faster than auto-detect.
- **Model**
  - **Fast · base** (default) — ~145 MB, roughly 1–2 s per sentence on this laptop
  - **Accurate · small** — ~460 MB, better with accents/technical terms, ~2–4 s
- **Start with Windows** — toggles the HKCU Run entry
- **Open data folder** — `%LOCALAPPDATA%\WinHVoice`
- **Quit**

Clicking **Dictate (Win+H)** in the tray menu works too.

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
