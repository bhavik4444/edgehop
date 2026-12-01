#!/usr/bin/env bash
# Stop edgehop and remove the login service and app launcher.
# (Your phone stays paired; settings in ~/.config/edgehop are kept.)
set -euo pipefail

unit_dir="${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user"
apps_dir="${XDG_DATA_HOME:-$HOME/.local/share}/applications"

systemctl --user disable --now edgehop.service 2>/dev/null || true
rm -f "$unit_dir/edgehop.service" "$apps_dir/edgehop.desktop" \
      "$apps_dir/io.github.bhavik4444.edgehop.desktop"
rm -f "${XDG_CONFIG_HOME:-$HOME/.config}/edgehop/portal-token"
systemctl --user daemon-reload
echo "edgehop removed."
