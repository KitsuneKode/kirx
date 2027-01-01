#!/usr/bin/env bash
# look.sh owns the private HOME, socket-only kitty and other-window tripwire.
set -euo pipefail
cd "$(dirname "$0")/.."
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
out=${1:-$(mktemp -d)}
frames=$(mktemp)
cleanup() {
    rm -f "$frames" "$out/record-frames"
    if [[ -z $1 ]]; then rm -rf "$out"; fi
}
trap 'cleanup "${1:-}"' EXIT
export KMX_ABOVE=$PWD/tests/motion_frames.py KMX_ABOVE_FRAMES=$frames
export KMX_SIZE=${KMX_SIZE:-980x610} KMX_THREADS=${KMX_THREADS:-6}
bash tests/look.sh "${THEME:-dark}" "$out" cards-2
