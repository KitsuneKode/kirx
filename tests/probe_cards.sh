#!/usr/bin/env bash
# Stage A only. Requires kitty with pycairo, GI (Pango/Rsvg), Pillow, xvfb-run and ImageMagick.
set -euo pipefail
cd "$(dirname "$0")/.."
cargo build --locked --release --manifest-path native/cards-encode/Cargo.toml
out=${1:?supply an output directory}
mkdir -p "$out"
run=$(mktemp -d /tmp/cards.XXXXXXXX)
trap 'rm -rf "$run"' EXIT
others() {
    for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do
        if [[ -S "$s" ]]; then
            timeout 3 kitty @ --to "unix:$s" ls | python3 -c 'import sys,json; print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'
        fi
    done
}
before=$(others)
env -i CARDS_COUNT="${CARDS_COUNT:-4}" CARDS_CONTROL="${CARDS_CONTROL:-}" PATH="$PATH" HOME="$run" LANG=C.UTF-8 XDG_RUNTIME_DIR="$run" XDG_STATE_HOME="$run" \
    KITTYMUX_STATE="$run" KITTYMUX_SOCKET_DIRS="$run" KITTY_CONFIG_DIRECTORY="$run" KITTY_CACHE_DIRECTORY="$run/cache" \
    LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa REX_AUTOSTART=0 \
    xvfb-run -a -s '-screen 0 2560x1440x24' bash -eu -c '
    kitty --config NONE --listen-on "unix:$HOME/s" -o allow_remote_control=socket-only \
        -o remember_window_size=no -o initial_window_width=2560 -o initial_window_height=1440 \
        -o update_check_interval=0 -o shell_integration=disabled sleep 90 >"$HOME/log" 2>&1 &
    pid=$!
    trap "kill $pid 2>/dev/null || true" EXIT
    for i in {1..60}; do [[ -S "$HOME/s" ]] && break; sleep .1; done
    sleep .5
    rc() { timeout 60 kitty @ --to "unix:$HOME/s" "$@"; }
    rc kitten "$PWD/tests/probe_cards.py" "$HOME" "$PWD/python" "$PWD/native/cards-encode/target/release/libcards_encode.so"
    sleep .5
    for i in {1..400}; do [[ -s "$HOME/results.json" ]] && break; sleep .1; done
    test -s "$HOME/results.json"
    import -window root "$HOME/screen.png"
    rc close-window
    wait "$pid"
    trap - EXIT
' || { cat "$run/log"; exit 1; }
[[ "$(others)" == "$before" ]] || { echo "Other kitty window counts changed"; exit 1; }
cp "$run/results.json" "$run/screen.png" "$out/"
python3 - "$out" <<'PY'
import json, sys
from pathlib import Path
from PIL import Image
out = Path(sys.argv[1])
im = Image.open(out / "screen.png").convert("RGB")
assert im.size == (2560, 1440)
assert im.getpixel((324, 400)) != im.getpixel((500, 400)), "missing card"
for key, row in json.loads((out / "results.json").read_text()).items():
    print(key, *(f"{k}={v:.2f}" for k, v in row.items() if k != "samples_ms"))
PY
