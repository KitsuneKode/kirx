#!/usr/bin/env bash
# Two OS windows of one kitty, with the pane cards and the sidebar: the one without the focus looks the same after the configuration is
# loaded again, after it was opened without the focus, and when another window grows past it or closes (tests/two_windows.py).
#   bash tests/smoke_windows.sh [OUT [dark|light [PANES]]]   Needs kitty 0.51.1 and what look.sh needs, gcc, cargo; else SKIP.
#   KMX_TREE with a shader that only runs after an event must FAIL (`animation_start user:nothing` in kittymux-pxbar-cards.pipeline).
#   KMX_DPI, KMX_OPACITY: see look.sh.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(kitty --version 2>/dev/null) != *"kitty 0.51.1"* ]]; then echo "SKIP: cards needs kitty 0.51.1"; exit 0; fi
for dep in Xvfb xdotool git import python3 gcc cargo; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
cargo build -q --locked --release --manifest-path native/Cargo.toml -p kirx-paint
out=${1:-$(mktemp -d)}
mkdir -p "$out"
KMX_SIZE=${KMX_SIZE:-1800x760} KMX_WINDOWS=1 bash tests/look.sh "${2:-dark}" "$out" "cards-${3:-4}"
test -s "$out/windows.ok"
echo 'PASS: a window without the focus shows what it did, whatever the others do'
