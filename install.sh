#!/usr/bin/env bash
# Per-user install. The udev rule step needs sudo once.
set -euo pipefail
cd "$(dirname "$0")"

APP_DIR="$HOME/.local/share/better-arctis-manager"
BIN="$HOME/.local/bin/better-arctis-manager"
DESKTOP="$HOME/.local/share/applications/better-arctis-manager.desktop"
AUTOSTART="$HOME/.config/autostart/better-arctis-manager.desktop"
RULE=/etc/udev/rules.d/70-arctis-nova5.rules

if [[ "${1:-}" == "--uninstall" ]]; then
    pkill -f "python3 -m arctis_nova5" || true
    rm -rf "$APP_DIR" "$BIN" "$DESKTOP" "$AUTOSTART"
    [[ -f "$RULE" ]] && sudo rm -f "$RULE" && sudo udevadm control --reload-rules
    echo "Uninstalled (settings kept in ~/.config/better-arctis-manager)."
    exit 0
fi

python3 -c "import PyQt6" 2>/dev/null || {
    echo "PyQt6 is missing: install python3-pyqt6 (Debian/Ubuntu), python-pyqt6 (Arch) or python3-pyqt6 (Fedora)."
    exit 1
}
command -v pactl >/dev/null || { echo "pactl is missing: install pulseaudio-utils (or libpulse)."; exit 1; }

mkdir -p "$APP_DIR" "$(dirname "$BIN")" "$(dirname "$DESKTOP")" "$(dirname "$AUTOSTART")"
rm -rf "$APP_DIR/arctis_nova5"
cp -r arctis_nova5 "$APP_DIR/"
cat > "$BIN" <<EOS
#!/bin/sh
cd "$APP_DIR" && exec python3 -m arctis_nova5 "\$@"
EOS
chmod +x "$BIN"
sed "s|^Exec=.*|Exec=$BIN|" data/better-arctis-manager.desktop > "$DESKTOP"
sed "s|^Exec=.*|Exec=$BIN --minimized|" data/better-arctis-manager.desktop > "$AUTOSTART"

if ! cmp -s data/70-arctis-nova5.rules "$RULE" 2>/dev/null; then
    echo "Installing udev rule (sudo)…"
    sudo install -m 644 data/70-arctis-nova5.rules "$RULE"
    sudo udevadm control --reload-rules
    sudo udevadm trigger --subsystem-match=hidraw
fi
echo "Installed. Launch 'Better Arctis Manager' from the menu; it also starts minimized at login."
