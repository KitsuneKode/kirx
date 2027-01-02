#!/usr/bin/env bash
# Same private Xvfb, socket-only and fixture as smoke_cards.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
for dep in Xvfb xdotool git import python3 gcc cargo slangc; do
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
export KMX_ABOVE=$PWD/tests/above.py KMX_ABOVE_FRAMES=$frames
export KMX_OFF=motion       # a card opened with the mouse fades in: smoke_motion.sh has those pictures, here every one is the first or the last
bash tests/look.sh "${THEME:-dark}" "$out" "${ABOVE_SCENE:-cards-4}"
