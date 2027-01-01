#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
others() {
    for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty*; do
        if [[ -S $s ]]; then
            timeout 3 kitty @ --to "unix:$s" ls | python3 -c 'import sys,json; print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'
        fi
    done
}
before=$(others)
tripwire() {
    [[ $(others) == "$before" ]] || { echo 'FAIL: other kitty window counts changed'; exit 1; }
    echo 'ok  other kitty window counts unchanged'
}
trap tripwire EXIT
KMX_CARD_CLICKS=1 KMX_SIZE=1240x800 bash tests/look.sh "${THEME:-dark}" "${1:-$(mktemp -d)}" cards-1
KMX_LIFECYCLE=1 KMX_SIZE=1240x800 bash tests/look.sh "${THEME:-dark}" "${1:-$(mktemp -d)}" cards-1
