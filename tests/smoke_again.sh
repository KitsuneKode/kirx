#!/usr/bin/env bash
# The waiting card program (python/kittymux_warm.py) in a private kitty 0.51.1: ten cards in a row are copies of one program, text in a font that
# was never loaded is drawn, a second kitty shares it, a killed one is replaced, and it ends with the last kitty. The control turns it off: the
# same checks must fail. Same private Xvfb, socket-only and fixture as smoke_above, whose tripwire also watches every other kitty.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ $(kitty --version) == *"kitty 0.51.1"* ]] || { echo 'SKIP: requires kitty 0.51.1'; exit 0; }
for dep in Xvfb xdotool git import python3 gcc cargo slangc; do
    command -v "$dep" >/dev/null || { echo "SKIP: $dep not installed"; exit 0; }
done
cargo build --locked --release --manifest-path native/Cargo.toml -p kirx-paint
out=${1:-$(mktemp -d)}
frames=$(mktemp)
trap 'rm -f "$frames" "$out/record-frames"' EXIT
export KMX_ABOVE=$PWD/tests/open_again.py KMX_ABOVE_FRAMES=$frames BENCH_PARTS=check
bash tests/look.sh "${THEME:-dark}" "$out" cards-2
parent=$(< "$out/parent")
# look.sh waits for everything kitty started, and fails when it has to stop something itself.
[[ ! -d /proc/$parent ]] || { echo 'FAIL: it still waits, and every kitty is gone'; exit 1; }
echo 'ok  it ended with the last kitty'
mkdir -p "$out/control/tree"
cp -r python assets native tools kittymux.conf kittymux-keys.conf.tpl bin "$out/control/tree/"
sed -i 's/^def ready() -> bool:/&\n    return False/' "$out/control/tree/python/kittymux_warm.py"
if KMX_TREE=$out/control/tree bash tests/look.sh "${THEME:-dark}" "$out/control" cards-2 > "$out/control.log" 2>&1; then
    echo 'FAIL: the rig cannot tell a copy from a program started for the card'; exit 1
fi
grep -q 'opening 1 is not a copy' "$out/control.log" || { echo 'FAIL: the control failed for another reason'; tail -5 "$out/control.log"; exit 1; }
echo 'ok  control: cards that are started one by one are refused'
