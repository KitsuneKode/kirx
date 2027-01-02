#!/usr/bin/env bash
# Same private Xvfb, socket-only and fixture as smoke_cards.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
for dep in Xvfb xdotool git import python3 gcc cargo slangc; do
    command -v "$dep" >/dev/null || { echo "SKIP: $dep not installed"; exit 0; }
done
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
others() {
    for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do
        if [[ -S $s ]]; then
            timeout 3 kitty @ --to "unix:$s" ls | python3 -c 'import sys,json; print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'
        fi
    done
}
before=$(others)
out=${1:-$(mktemp -d)}
frames=$(mktemp)
tripwire() {
    rm -f "$frames" "$out/record-frames"
    [[ $(others) == "$before" ]] || { echo 'FAIL: other kitty window counts changed'; exit 1; }
    echo 'ok  other kitty window counts unchanged'
}
trap tripwire EXIT
export KMX_ABOVE=$PWD/tests/above.py KMX_ABOVE_FRAMES=$frames
export KMX_OFF=motion       # a card opened with the mouse fades in: smoke_motion.sh has those pictures, here every one is the first or the last
bash tests/look.sh "${THEME:-dark}" "$out" "${ABOVE_SCENE:-cards-4}"
