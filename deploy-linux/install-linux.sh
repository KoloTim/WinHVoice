#!/usr/bin/env bash
# Install / update Win+H Voice on a GNOME (Wayland/Xwayland) Linux desktop.
# Usage: install-linux.sh [--no-keybinding]
set -euo pipefail

SRC="${WINHVOICE_SRC:-$HOME/.local/share/WinHVoice-src}"
DATA="$HOME/.local/share/WinHVoice"
VENV="$SRC/.venv"

LAUNCHER="$HOME/.local/bin/winh-trigger"
KEY_SCHEMA="org.gnome.settings-daemon.plugins.media-keys"
CUSTOM_PATH="/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom-winhvoice/"
CUSTOM_DIR="$KEY_SCHEMA.custom-keybinding:$CUSTOM_PATH"

echo "== source: $SRC"
test -f "$SRC/app.py" || { echo "missing app.py in $SRC"; exit 1; }
mkdir -p "$DATA/models"

if [ ! -x "$VENV/bin/python" ]; then
  python3 -m venv --system-site-packages "$VENV"
fi
"$VENV/bin/python" -m pip install -q --upgrade pip
"$VENV/bin/python" -m pip install -q -r "$SRC/requirements-linux.txt"
"$VENV/bin/python" -c "import faster_whisper, sounddevice, numpy, PIL, gi, tkinter; print('imports ok')"

# Keep the Python trigger script intact (it is part of the repo source);
# put a tiny launcher in ~/.local/bin that runs it with the venv's Python.
mkdir -p "$HOME/.local/bin"
cat > "$LAUNCHER" <<EOF
#!/bin/sh
exec "$VENV/bin/python" "$SRC/winh-trigger" "\$@"
EOF
chmod +x "$LAUNCHER"

# --- GNOME custom keybinding <Super>h -> winh-trigger hotkey -------------
if [ "${1:-}" != "--no-keybinding" ]; then
  # Remove Super+h from "minimize" so it doesn't also minimize the window.
  python3 - <<'PY'
import subprocess, ast
out = subprocess.run(["gsettings", "get", "org.gnome.desktop.wm.keybindings", "minimize"],
                     capture_output=True, text=True).stdout.strip()
try:
    vals = ast.literal_eval(out)
except Exception:
    vals = []
new = [v for v in vals if v != "<Super>h"]
if new != vals:
    arg = "[" + ", ".join("'%s'" % v for v in new) + "]"
    subprocess.run(["gsettings", "set", "org.gnome.desktop.wm.keybindings", "minimize", arg], check=True)
    print("minimize keybinding: removed <Super>h")
else:
    print("minimize keybinding: <Super>h not present")
PY

  gsettings set "$CUSTOM_DIR" name 'Win+H Voice'
  gsettings set "$CUSTOM_DIR" command "$LAUNCHER hotkey"
  gsettings set "$CUSTOM_DIR" binding '<Super>h'

  CUR=$(gsettings get "$KEY_SCHEMA" custom-keybindings 2>/dev/null || echo "[]")
  if ! printf '%s' "$CUR" | grep -q "custom-winhvoice"; then
    python3 - "$CUR" <<'PY' | xargs -0 -I{} gsettings set "$KEY_SCHEMA" custom-keybindings "{}"
import ast, sys
try:
    vals = ast.literal_eval(sys.argv[1])
except Exception:
    vals = []
vals = [v for v in vals if "custom-winhvoice" not in v]
vals.append("/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom-winhvoice/")
print("[" + ", ".join("'%s'" % v for v in vals) + "]")
PY
    echo "custom keybinding registered"
  else
    echo "custom keybinding already listed"
  fi
fi

# --- autostart entry ------------------------------------------------------
mkdir -p "$HOME/.config/autostart"
cat > "$HOME/.config/autostart/winhvoice.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Win+H Voice
Exec=$VENV/bin/python $SRC/app.py --autostart
X-GNOME-Autostart-enabled=true
Terminal=false
EOF
echo "autostart: $HOME/.config/autostart/winhvoice.desktop"

echo "== done. Start now with:"
echo "   (session env) $VENV/bin/python $SRC/app.py &"
