#!/usr/bin/env bash
set -euo pipefail

mkdir -p "$HOME/jukebox" "$HOME/.config/autostart"

cat > "$HOME/jukebox/connect-gemini.sh" <<'EOS'
#!/usr/bin/env bash
MAC="41:42:00:00:00:26"
SINK="bluez_output.41_42_00_00_00_26.1"

bluetoothctl trust "$MAC" >/dev/null 2>&1 || true
for i in $(seq 1 30); do
  bluetoothctl connect "$MAC" >/dev/null 2>&1 || true
  sleep 2
  if pactl list short sinks | grep -q "$SINK"; then
    pactl set-default-sink "$SINK" || true
    pactl list short sink-inputs | awk '{print $1}' | while read -r input; do
      pactl move-sink-input "$input" "$SINK" >/dev/null 2>&1 || true
    done
    exit 0
  fi
done
exit 1
EOS
chmod +x "$HOME/jukebox/connect-gemini.sh"

cat > "$HOME/.config/autostart/ruffhouse-jukebox-audio.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=RUFFHOUSE Jukebox Audio
Exec=$HOME/jukebox/connect-gemini.sh
X-GNOME-Autostart-enabled=true
EOF

"$HOME/jukebox/connect-gemini.sh"
pactl get-default-sink
echo "Gemini audio autostart installed."
