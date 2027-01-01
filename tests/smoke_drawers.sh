#!/usr/bin/env bash
# look.sh owns the private HOME, Xvfb, socket, state and other-kitty tripwire.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
out=${1:-}
if [[ -z $out ]]; then
    out=$(mktemp -d)
    trap 'rm -rf "$out"' EXIT
fi
KMX_DRAWERS=1 bash tests/look.sh "${THEME:-dark}" "$out" cards-2
