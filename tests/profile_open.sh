#!/usr/bin/env bash
# How long the close question, the menu, Settings and the palette take to open and to go, with real input and every swap recorded.
#   bash tests/profile_open.sh [OUT]      BENCH_ROUTES="chord menu" BENCH_REPS=10 KMX_TREE=/other/checkout (before/after)
# A measurement for a person, not a check: it passes whatever the numbers are. Same private Xvfb and fixture as smoke_above.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
for dep in Xvfb xdotool git import python3 gcc slangc; do command -v "$dep" >/dev/null || { echo "SKIP: $dep not installed"; exit 0; }; done
frames=$(mktemp)
trap 'rm -f "$frames"' EXIT
export KMX_ABOVE=$PWD/tests/${PROFILE:-open_times.py} KMX_ABOVE_FRAMES=$frames
bash tests/look.sh "${THEME:-dark}" "${1:-$(mktemp -d)}" "${ABOVE_SCENE:-cards-2}"
