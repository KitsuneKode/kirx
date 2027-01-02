#!/usr/bin/env bash
# look.sh owns the private Xvfb, socket directory and other-kitty tripwire.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
cargo build --locked --release --manifest-path native/Cargo.toml -p kirx-paint
KMX_MENUS=1 bash tests/look.sh "${THEME:-dark}" "${1:-$(mktemp -d)}" cards-2
