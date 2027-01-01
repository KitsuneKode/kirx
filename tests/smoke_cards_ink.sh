#!/usr/bin/env bash
# An unfocused pane is dimmer but stays readable. Measured from two live panes, light and dark.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(kitty --version) != *"kitty 0.51.1"* ]]; then echo "SKIP: needs kitty 0.51.1"; exit 0; fi
# look.sh skips with success when something is missing. That must not end in PASS or a missing file here.
for dep in Xvfb xdotool git import python3 gcc cargo; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
for theme in light dark; do
    KMX_INK_CHECK=1 bash tests/look.sh "$theme" "$out" cards-2
done
python3 tests/cards_ink.py "$out"
echo "PASS: unfocused panes are dimmed and readable"
