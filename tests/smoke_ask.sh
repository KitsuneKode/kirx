#!/usr/bin/env bash
# The close question in a private kitty: one small card over the live pane, from every door (kitty's own close_tab, the close key, the
# cross, a middle click, the menu), with keys and clicks; then the same checks against the text mode's question, which must fail.
# Same private Xvfb, socket-only and fixture as smoke_above.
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
export KMX_ABOVE=$PWD/tests/ask_card.py KMX_ABOVE_FRAMES=$frames
bash tests/look.sh "${THEME:-dark}" "$out" cards-2
mkdir -p "$out/control"
# the control: kitty's own question covers the pane, so the rig must not call it a small card
if SMOKE_ASK_CONTROL=1 bash tests/look.sh "${THEME:-dark}" "$out/control" cards-2 > "$out/control.log" 2>&1; then
    echo 'FAIL: the rig cannot tell the small card from a question over the whole pane'; exit 1
fi
grep -q 'not the small card' "$out/control.log" || { echo 'FAIL: the control failed for another reason'; tail -5 "$out/control.log"; exit 1; }
echo "ok  control: a question over the whole pane is refused"
