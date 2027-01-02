#!/usr/bin/env bash
# Reuse the isolated undo rig and its exit checks and tripwire.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
exec bash tests/smoke_undo.sh actions
