#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(kitty --version) != *"kitty 0.51.1"* ]]; then echo "SKIP: cards needs kitty 0.51.1"; exit 0; fi
# look.sh skips with success when something is missing, and that must not end in PASS here.
for dep in Xvfb xdotool git import python3 gcc cargo; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
cargo build --locked --release --manifest-path native/paint/Cargo.toml
out=${1:-$(mktemp -d)}
. tests/others.sh; others_before
KMX_CARDS_CHECK=1 KMX_SIZE=1800x1152 bash tests/look.sh dark "$out" cards-1 cards-2 cards-4 cards-8
others_same
echo 'PASS: card pixels, live cells, resize, zoom, overlay and reload'
