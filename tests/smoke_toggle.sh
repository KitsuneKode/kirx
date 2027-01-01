#!/usr/bin/env bash
# One private kitty, both directions. Only look.sh's own socket is used.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(kitty --version) != *"kitty 0.51.1"* ]]; then echo "SKIP: needs kitty 0.51.1"; exit 0; fi
# look.sh skips with success when something is missing. That must not end in PASS or a missing file here.
for dep in Xvfb xdotool git import python3 gcc cargo; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
out=$(mktemp -d)
trap 'rm -rf "$out"' EXIT
ulimit -f 32768
KMX_TOGGLE=1 bash tests/look.sh dark "$out" cards-3
test -s "$out/toggle.ok"
echo "PASS: one pane transition per click, stable text and reload geometry"
