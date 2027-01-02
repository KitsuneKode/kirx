#!/usr/bin/env bash
# What moves after a click, picture by picture, in the private kitty of look.sh (tests/motion_frames.py says what is checked).
#   bash tests/smoke_motion.sh [OUT]       films of every movement in OUT; THEME=light; MOTION_ONLY="focus menu" takes a part
#   MOTION_SOAK=1                          500 clicks, each in the middle of the movement before it, and the memory after them
#   SMOKE_MOTION_CONTROL=1                 with the switch "Motion" off: this run must FAIL, or the rig cannot see a movement
# Needs kitty 0.51.1 and what look.sh needs, gcc, cargo, slangc; else SKIP. look.sh watches every other kitty.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version 2>/dev/null) == *"kitty 0.51.1"* ]] || { echo 'SKIP: pane cards need kitty 0.51.1'; exit 0; }
for dep in Xvfb xdotool git import python3 gcc cargo slangc; do command -v "$dep" >/dev/null || { echo "SKIP: $dep not installed"; exit 0; }; done
cargo build -q --locked --release --manifest-path native/Cargo.toml -p kirx-paint
out=${1:-$(mktemp -d)}; mkdir -p "$out"
frames=$(mktemp)
cleanup() { rm -f "$frames" "$out/record-frames"; if [[ -z ${1:-} ]]; then rm -rf "$out"; fi; }
trap 'cleanup "${1:-}"' EXIT
export KMX_ABOVE=$PWD/tests/motion_frames.py KMX_ABOVE_FRAMES=$frames KMX_SIZE=${KMX_SIZE:-1100x700} KMX_THREADS=${KMX_THREADS:-4}
if [[ -n ${SMOKE_MOTION_CONTROL:-} ]]; then export KMX_OFF=motion MOTION_ONLY="focus hover question"; fi
bash tests/look.sh "${THEME:-dark}" "$out" cards-4
