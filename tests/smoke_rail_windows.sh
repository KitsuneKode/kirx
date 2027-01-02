#!/usr/bin/env bash
# The slim rail in two OS windows whose fonts differ, in a REAL private kitty: kitty keeps one rail width, in cells, for all of them. After every
# change the bar ends where kitty says the panes begin, in each window, no rail is too narrow for its marks, and each program is resized once.
#   KMX_PICTURE=/path/name bash tests/smoke_rail_windows.sh   # also saves both windows
# Reuses the isolated undo rig, its exit checks and its tripwire.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
cargo build --locked --release --manifest-path native/Cargo.toml -p kirx-paint
exec bash tests/smoke_undo.sh windows "$@"
