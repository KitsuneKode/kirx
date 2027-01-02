#!/usr/bin/env bash
# Offscreen EGL device only. No compositor or X server. Optional device index.
set -euo pipefail
root=$(cd "$(dirname "$0")/.." && pwd)
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
unset DISPLAY WAYLAND_DISPLAY HYPRLAND_INSTANCE_SIGNATURE KITTY_LISTEN_ON KITTY_WINDOW_ID
skip() { echo "SKIP: $*"; exit 0; }
command -v gcc >/dev/null || skip 'gcc unavailable'
printf '#include <EGL/eglext.h>\n#include <GL/gl.h>\nint main(void){return 0;}\n' |
    gcc -include EGL/egl.h -x c - -lEGL -lGL -o "$tmp/test" 2>/dev/null || skip 'EGL or GL unavailable'
gcc -Wall -Wextra -O2 "$root/tests/cards-gpu/gpu.c" -o "$tmp/gpu" -lGL -lEGL
cd "$tmp"
devices=()
indices=({0..15})
if [[ $# -gt 0 ]]; then indices=("$1"); fi
for i in "${indices[@]}"; do
    if ./gpu "$i"; then devices+=("$i"); else [[ $? == 77 ]] || exit 1; fi
done
((${#devices[@]})) || skip 'no hardware EGL device'
cargo build --locked --release --manifest-path "$root/native/cards-encode/Cargo.toml"
mkdir cfg cache
export HOME="$tmp" KITTY_CONFIG_DIRECTORY="$tmp/cfg" KITTY_CACHE_DIRECTORY="$tmp/cache" XDG_RUNTIME_DIR="$tmp" REX_AUTOSTART=0
python3 "$root/tests/cards-gpu/prepare.py" "$root"
kitty +runpy 'import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);from prepare import shaders;shaders(Path(sys.argv[2]))' "$root/tests/cards-gpu" "$root"
for device in "${devices[@]}"; do
    echo "2560x1600: renderer panes shader pause_ms median_ms p95_ms"
    ./gpu "$device" 4 copy 0                 # the floor: a shader over the whole window that changes nothing
    for gap in 0 200; do                     # 200 ms between frames: the chip stays at the clock it has at rest
        ./gpu "$device" 4 kittymux-pxbar "$gap"
        ./gpu "$device" 4 kittymux-pxbar-cards "$gap"
    done | tee timing
    # A laptop's Intel chip compiles for 16 pixels at a time when the shader's values fit in its registers, and for 8 when they do
    # not: then every frame takes nearly twice as long, and nothing else tells. Values held across a loop are what fills them.
    if grep -q Intel timing && ! MESA_SHADER_CACHE_DISABLE=true INTEL_DEBUG=fs ./gpu "$device" 4 kittymux-pxbar-cards 0 2>&1 | grep '^SIMD16 shader:'; then
        echo 'FAIL: the cards shader does not fit in the registers for 16 pixels at a time'; exit 1
    fi
    # At rest, where a person types. 12.0 and 7.2 ms measured; 15.7 with the outline in a pass of its own.
    awk '/Intel/ && $(NF-2)==200 && $(NF-1) > ($(NF-3)=="kittymux-pxbar" ? 8 : 13) {bad=1}
         END {if (bad) {print "FAIL: Intel four-pane timing"; exit 1}}' timing
    # Every movement (kittymux_motion.py) 40 ms after its start, drawn without pauses, as kitty draws it. It is the same
    # pass: a movement may take a quarter more than the picture at rest, which is drawn in turns with it.
    echo "moving: renderer panes shader pause_ms median_ms rest_median_ms"
    python3 "$root/tests/cards-gpu/moving.py" | while read -r name move; do
        printf '%-6s' "$name"; CARDS_GPU_MOVE=$move ./gpu "$device" 4 kittymux-pxbar-cards 0
    done | tee moving
    awk '/Intel/ && $(NF-1) > 1.25 * $NF {print "FAIL: " $1 " takes too much longer than the picture at rest"; bad=1} END {exit bad}' moving
    for n in 1 8; do ./gpu "$device" "$n" kittymux-pxbar-cards 0; done
done
