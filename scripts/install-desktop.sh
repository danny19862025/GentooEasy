#!/usr/bin/env bash
# Run after cargo install --path . --locked (or after installing the release binary).
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
data_home=${XDG_DATA_HOME:-$HOME/.local/share}
install -Dm644 "$root/assets/gentooeasy.desktop" "$data_home/applications/gentooeasy.desktop"
install -Dm644 "$root/assets/gentooeasy.svg" "$data_home/icons/hicolor/scalable/apps/gentooeasy.svg"
if command -v update-desktop-database >/dev/null; then
    update-desktop-database "$data_home/applications"
fi
printf 'Gentoo Easy launcher installed. Ensure the gentooeasy binary is on your desktop session PATH.\n'
