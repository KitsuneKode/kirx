#!/usr/bin/env bash
# look.sh owns the isolated socket, display, fake agents and tripwire.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(kitty --version) != *"kitty 0.51.1"* ]]; then echo "SKIP: needs kitty 0.51.1"; exit 0; fi
crate=${KMX_TREE:-.}/native/paint; [[ -d $crate ]] || crate=${KMX_TREE:-.}/native/cards-encode       # an older tree packs its pictures with that one
cargo build --locked --release --manifest-path "$crate/Cargo.toml"
out=${1:-$(mktemp -d)}
if [[ $# == 0 ]]; then trap 'rm -rf "$out"' EXIT; fi
rm -f "$out/compact.ok"           # an earlier run's: look.sh ends with 0 when it skips
KMX_RAIL_CHECK=1 bash tests/look.sh "${THEME:-light}" "$out" rail-8
test -f "$out/compact.ok"
