#!/usr/bin/env bash
# Install edgehop as an app: an "edgehop" launcher in the app grid starts it
# in the background with a top-bar icon; "Quit edgehop" in that icon's menu
# stops it. Nothing starts at login unless you pass --autostart.
set -euo pipefail

autostart=no
[[ "${1:-}" == "--autostart" ]] && autostart=yes

here="$(cd "$(dirname "$0")" && pwd)"
unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
apps_dir="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

python3 -c 'import gi; gi.require_version("AyatanaAppIndicator3", "0.1")' 2>/dev/null || {
    echo "Missing the tray icon library. Install it with:"
    echo "  sudo apt install gir1.2-ayatanaappindicator3-0.1"
    exit 1
}

mkdir -p "$unit_dir" "$apps_dir"
sed "s|@REPO@|$here|g" "$here/packaging/edgehop.service" > "$unit_dir/edgehop.service"
# The launcher's file name is edgehop's app ID: the desktop portal uses it to
# recognise edgehop, so GNOME can remember the input-capture permission.
rm -f "$apps_dir/edgehop.desktop"  # older installs used this name
cp "$here/packaging/io.github.bhavik4444.edgehop.desktop" "$apps_dir/"

systemctl --user daemon-reload
if [[ $autostart == yes ]]; then
    systemctl --user enable edgehop.service
else
    systemctl --user disable edgehop.service 2>/dev/null || true
fi
systemctl --user restart edgehop.service

echo "edgehop is running - look for the mouse icon in the top bar."
echo "Start it again any time from the app grid ('edgehop'); stop it with 'Quit edgehop'."
if [[ $autostart == yes ]]; then
    echo "It also starts by itself when you log in."
fi
echo "Logs: journalctl --user -u edgehop -f"
