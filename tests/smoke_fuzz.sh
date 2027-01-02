#!/usr/bin/env bash
# Random but repeatable use of the window (tests/fuzz_ui.py), on the same private Xvfb as smoke_above.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
for dep in Xvfb xdotool xprop git import compare python3 gcc cargo slangc; do
    command -v "$dep" >/dev/null || { echo "SKIP: $dep not installed"; exit 0; }
done
cargo build --locked --release --manifest-path native/paint/Cargo.toml
. tests/others.sh; others_before
out=${1:-$(mktemp -d)}
frames=$(mktemp)
tripwire() {
    rm -f "$frames" "$out/record-frames"
    others_same || exit 1
}
trap tripwire EXIT
export KMX_ABOVE=$PWD/tests/fuzz_ui.py KMX_ABOVE_FRAMES=$frames
export KMX_SIZE=${KMX_SIZE:-1500x840} KMX_DPI=${KMX_DPI:-128} KMX_OPACITY=${KMX_OPACITY:-0.85}
bash tests/look.sh "${THEME:-dark}" "$out" "cards-2"
