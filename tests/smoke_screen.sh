#!/usr/bin/env bash
# One walk, two screens: open a tab, split to four panes, type, open and close the search card and a tab menu, slim and widen the sidebar.
# Real keys and a real pointer on Xvfb, and the same on the hidden Hyprland with the graphics chip where there is one; then the pictures side by side.
#   bash tests/smoke_screen.sh [OUT_DIR]      OUT_DIR keeps the pictures (x11/, hyprland/, apart/); KMX_DPI=96 for a scale of 1
# The pictures differ by a little everywhere text is (two renderers). It fails when a step fails, a pane or the sidebar sits on other pixels, or
# more than 0.2 % of a picture differs plainly.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(kitty --version) != *"kitty 0.51.1"* ]]; then echo "SKIP: needs kitty 0.51.1"; exit 0; fi
for dep in Xvfb xdotool git import python3 gcc cargo; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
python3 -c 'import PIL' 2>/dev/null || { echo "SKIP: Pillow not installed"; exit 0; }
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
keep=${1:-} out=${1:-$(mktemp -d)}
trap '[ -n "$keep" ] || rm -rf "$out"' EXIT
export KMX_SIZE=${KMX_SIZE:-2560x1440} KMX_DPI=${KMX_DPI:-128}
KMX_SCREEN=x11 bash tests/look.sh dark "$out/x11" desk-1
test -s "$out/x11/dark-geometry.json"
status=0
KMX_SCREEN=hyprland bash tests/look.sh dark "$out/hyprland" desk-1 >"$out/log" 2>&1 || status=$?
sed 's/^/  hyprland: /' "$out/log"
[ "$status" = 0 ] || exit "$status"
if grep -q '^SKIP' "$out/log"; then echo "PASS: the walk on Xvfb. Not checked here: the hidden Hyprland (the line above says why)"; exit 0; fi
test -s "$out/hyprland/dark-geometry.json"
python3 tests/hypr/apart.py "$out/x11" "$out/hyprland" "$out/apart"
echo "PASS: the same walk on Xvfb and on Hyprland"
