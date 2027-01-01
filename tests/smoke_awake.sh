#!/usr/bin/env bash
# Stay awake in a real kitty: the hold starts once agents work, the line at the foot of the sidebar says so and answers the pointer,
# one click lets go and it stays off, and a killed kitty leaves no hold behind. look.sh owns the display, the fake agents, the tripwire
# and the stand-in systemd-inhibit: this computer's own logind is never asked. SMOKE_AWAKE_CONTROL=1 leaves the switch off and must FAIL.
# Then a laptop whose lid would put it to sleep: the warning, the lid check behind it, and staying on. SMOKE_LID_CONTROL=1 docks it: must FAIL.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(kitty --version) != *"kitty 0.51.1"* ]]; then echo "SKIP: needs kitty 0.51.1"; exit 0; fi
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
out=${1:-$(mktemp -d)}
if [[ $# == 0 ]]; then trap 'rm -rf "$out"' EXIT; fi
awake=1; if [ -n "${SMOKE_AWAKE_CONTROL:-}" ]; then awake=; fi
for scene in eight rail-8; do
  KMX_AWAKE=$awake KMX_AWAKE_CHECK=1 bash tests/look.sh "${THEME:-dark}" "$out" $scene
done
lid=1; if [ -n "${SMOKE_LID_CONTROL:-}" ]; then lid=docked; fi
KMX_LID=$lid KMX_AWAKE_CHECK=1 bash tests/look.sh "${THEME:-dark}" "$out" eight
echo "PASS: awake while agents work, one click or a dead kitty lets go"
