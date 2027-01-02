#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
cargo build --locked --release --manifest-path native/paint/Cargo.toml
. tests/others.sh; others_before
trap 'others_same || exit 1' EXIT
KMX_CARD_CLICKS=1 KMX_SIZE=1240x800 bash tests/look.sh "${THEME:-dark}" "${1:-$(mktemp -d)}" cards-1
