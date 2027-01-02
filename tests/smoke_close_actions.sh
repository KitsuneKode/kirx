#!/usr/bin/env bash
# Reuse the isolated undo rig and its exit checks and tripwire.
#   SMOKE_UNDO_CONTROL=1 bash tests/smoke_close_actions.sh  # nothing is kept: the first undo must FAIL
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
cargo build --locked --release --manifest-path native/Cargo.toml -p kirx-paint
exec bash tests/smoke_undo.sh actions
