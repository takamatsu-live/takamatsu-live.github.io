#!/usr/bin/env bash
set -euo pipefail

mkdir -p "$HOME/.config/systemd/user" "$HOME/.config/autostart" "$HOME/jukebox"

cat > "$HOME/.config/systemd/user/ruffhouse-jukebox.service" <<EOF
[Unit]
Description=RUFFHOUSE Jukebox
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
WorkingDirectory=$HOME/jukebox
ExecStart=/usr/bin/python3 $HOME/jukebox/server.py
Restart=always
RestartSec=3

[Install]
WantedBy=default.target
EOF

cat > "$HOME/.config/autostart/ruffhouse-jukebox.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=RUFFHOUSE Jukebox
Exec=bash -lc "sleep 5; google-chrome --kiosk --no-first-run --disable-session-crashed-bubble --user-data-dir=$HOME/.config/ruffhouse-jukebox-chrome --autoplay-policy=no-user-gesture-required http://127.0.0.1:8765/"
X-GNOME-Autostart-enabled=true
EOF

pkill -f '[s]erver.py' || true
sleep 1
systemctl --user daemon-reload
systemctl --user enable --now ruffhouse-jukebox.service
sleep 2
curl -fsS http://127.0.0.1:8765/api/status
echo
echo "RUFFHOUSE Jukebox autostart installed."
