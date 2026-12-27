#!/usr/bin/env bash
# Run after cargo install --path . --locked (or after installing the release binary).
set -euo pipefail
root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
data_home=${XDG_DATA_HOME:-$HOME/.local/share}
# Desktops often do not search ~/.cargo/bin or ~/.local/bin, so the launcher gets the full path.
program=
for candidate in "${CARGO_HOME:-$HOME/.cargo}/bin/gentooeasy" "$HOME/.local/bin/gentooeasy" "$(command -v gentooeasy || true)"; do
    if [[ -x $candidate ]]; then program=$candidate; break; fi
done
if [[ -z $program ]]; then
    printf 'Install the gentooeasy program first, then run this again.\n' >&2
    exit 1
fi
if [[ $program == *[!A-Za-z0-9/._@+-]* ]]; then
    printf 'The path %s has characters a launcher cannot use safely.\n' "$program" >&2
    exit 1
fi
install -Dm644 "$root/assets/gentooeasy.desktop" "$data_home/applications/gentooeasy.desktop"
sed -i "s|^Exec=.*|Exec=$program|" "$data_home/applications/gentooeasy.desktop"
icon=$data_home/icons/hicolor/scalable/apps/gentooeasy.svg
install -Dm644 "$root/assets/gentooeasy.svg" "$icon"
# A full path also works while the desktop's icon list is out of date.
if [[ $icon != *[!A-Za-z0-9/._@+-]* ]]; then
    sed -i "s|^Icon=.*|Icon=$icon|" "$data_home/applications/gentooeasy.desktop"
fi
if command -v update-desktop-database >/dev/null; then
    update-desktop-database "$data_home/applications"
fi
# Ask a running KDE desktop to drop icons it still holds in memory.
if command -v dbus-send >/dev/null; then
    dbus-send --session --type=signal /KIconLoader org.kde.KIconLoader.iconChanged int32:0 2>/dev/null || true
fi
printf 'Gentoo Easy is in your app menu. It starts %s\n' "$program"
