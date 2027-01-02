#!/usr/bin/env bash
# How many frames kitty draws for a typed letter, counted in the private kitty of look.sh (counts only: a busy machine cannot change them).
#   1. a key that goes down draws ONE frame, and the letter is in it. kitty 0.51.1 draws one more, before the letter, as soon as a
#      custom shader is on; python/kittymux_letter.py makes the two into one. On a laptop's chip that frame was 20 ms of every letter.
#   2. the same with a shader of the user's own and no sidebar picture
#   3. control: without a shader it is one frame too, so the counter sees frames
# The key going up draws a frame of its own with any shader: only kitty can change that (docs/upstream-kitty-frame-per-key.md).
#   bash tests/smoke_frames.sh [OUT]      Needs kitty 0.51.1 and what look.sh needs, gcc, cargo; else SKIP. KMX_TREE=an older checkout must FAIL.
set -euo pipefail
cd "$(dirname "$0")/.."
if [[ $(kitty --version 2>/dev/null) != *"kitty 0.51.1"* ]]; then echo "SKIP: cards needs kitty 0.51.1"; exit 0; fi
for dep in Xvfb xdotool git import python3 gcc cargo; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
cargo build -q --locked --release --manifest-path native/Cargo.toml -p kirx-paint
out=${1:-$(mktemp -d)}
mkdir -p "$out"
KMX_KEYS=1 bash tests/look.sh dark "$out/shader" cards-1 | tee "$out/shader.log"
KMX_KEYS=own bash tests/look.sh dark "$out/own" cards-1 | tee "$out/own.log"
KMX_KEYS=plain bash tests/look.sh dark "$out/plain" cards-1 | tee "$out/plain.log"
python3 - "$out" <<'PY'
import json
import statistics
import sys

bad = []


def check(ok, text):
    print("  ok  " if ok else "  FAIL", text)
    bad.extend([] if ok else [text])


def read(name):
    return next(json.loads(x) for x in open(f"{sys.argv[1]}/{name}.log") if x.startswith("{"))


shader, own, plain = read("shader"), read("own"), read("plain")
check(shader["echoed"] and own["echoed"] and plain["echoed"], "the letters reached the pane every time")
# A machine that stops for 5 ms between the key and its letter draws the early frame after all: one such key in ten is allowed.
# So is one frame for the ages in the sidebar, which are due every 20 s, whichever way the key goes then.
for name, got in ("kirX", shader), ("a shader of your own", own):
    check(statistics.median(got["down"]) == 1 and sum(got["down"]) <= 12, f"{name}: frames for each key going down: {got['down']}")
    check(max(got["up"]) <= 2 and sum(got["up"]) <= 11, f"{name}: frames for each key going up: {got['up']}")
    check(statistics.median(got["up"]) == 1, f"{name}: the shader ran (only with one does a key going up draw)")
check(statistics.median(plain["down"]) == 1 and statistics.median(plain["up"]) == 0, f"control, no shader: {plain['down']} down, {plain['up']} up")
sys.exit(bool(bad))
PY
echo 'PASS: one frame for a typed letter'
