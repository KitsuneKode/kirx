#!/usr/bin/env bash
# A new kitty window is whole in its first frame: once the shaders are built, a start neither runs the shader compiler nor holds them back.
#   1. control   a first start holds the shaders back and runs the compiler (so the rig can see both)
#   2. warm      the next start has them on from the config and runs the compiler not once
#   3. changed   a newer compiler is noticed: held back and asked again, then remembered
#   bash tests/smoke_start.sh [TREE]      Needs Xvfb, kitty >= 0.49.2 (kirX's shaders) and slangc; else SKIP.
set -u
R=$(cd "${1:-$(dirname "${BASH_SOURCE[0]}")/..}" && pwd)
for dep in Xvfb kitty slangc python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
kitty --version | python3 -c 'import re,sys;v=tuple(map(int,re.search(r"(\d+)\.(\d+)\.(\d+)",sys.stdin.read()).groups()));sys.exit(0 if v>=(0,49,2) else 1)' \
    || { echo "SKIP: needs kitty >= 0.49.2"; exit 0; }
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-start.XXXXXX"); XPID="" KPID=""
. "$(dirname "$0")/others.sh"; others_before
# The compiler is killed with its kitty, but may still be writing into the cache: its folder goes once nothing fills it again.
cleanup() {
    local rc=$?
    [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null
    for _ in $(seq 100); do rm -rf "$T" 2>/dev/null; sleep 0.1; [ -e "$T" ] || break; done
    [ ! -e "$T" ] || { echo "FAIL: something still writes into $T"; rc=1; }
    others_same || rc=1; exit "$rc"
}
trap cleanup EXIT
mkdir -p "$T"/{cfg,state,home,run} && chmod 700 "$T/state" "$T/run"
bash "$(dirname "$0")/xvfb.sh" -screen 0 1100x700x24 3>"$T/display" >/dev/null 2>&1 & XPID=$!
for _ in $(seq 60); do [ -s "$T/display" ] && break; sleep 0.1; done
[ -s "$T/display" ] || { echo "FAIL: no private display"; exit 1; }
for f in "$R"/python/{tab_bar,window_title_bar}.py "$R"/python/kittymux_*.py "$R/tests/settled.py"; do ln -s "$f" "$T/cfg/"; done
cat > "$T/cfg/kitty.conf" <<EOF
allow_remote_control socket-only
listen_on unix:$T/run/mykitty
confirm_os_window_close 0
include $R/kittymux.conf
tab_bar_edge left
geninclude $R/python/kittymux_layout.py
EOF
# Pane cards wait for a hook that a warm start can be too early for, so they are on where kitty can draw them (0.51.1).
CARDS=""
if [[ $(kitty --version) == *"kitty 0.51.1"* ]] && command -v cargo >/dev/null; then
    cargo build -q --locked --release --manifest-path "$R/native/Cargo.toml" -p cards-encode || { echo "FAIL: the card encoder does not build"; exit 1; }
    CARDS=1; touch "$T/state/cards-on"
fi
echo '{"edge":"left","mode":"full","width":26}' > "$T/state/layout-default.json"
printf '#!/bin/sh\necho "$*" >> "%s/slangc.log"\nexec "%s" "$@"\n' "$T" "$(command -v slangc)" > "$T/slangc"; chmod +x "$T/slangc"
# kitty itself says whether its shaders are on, and whether the pane cards are drawn
cat > "$T/cfg/window_title_probe.py" <<'EOF'
import sys
from kittens.tui.handler import result_handler
def main(args): pass
@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import get_options
    if len(args) < 2:
        return "on" if get_options().custom_shaders else "off"
    import kittymux_cards
    import kittymux_pxbar
    drawn = (kittymux_pxbar._S.windows.get(boss.active_tab_manager.os_window_id) or {}).get("cards")
    return "on" if get_options().custom_shaders and kittymux_cards.ready() and drawn else "off"
EOF
ENV=(env -u WAYLAND_DISPLAY -u KITTY_LISTEN_ON DISPLAY=":$(cat "$T/display")" HOME="$T/home" XDG_RUNTIME_DIR="$T/run" KITTYMUX_SOCKET_DIRS="$T/run"
     KITTYMUX_STATE="$T/state" XDG_CACHE_HOME="$T/cache" KITTY_CACHE_DIRECTORY="$T/cache/kitty" XDG_STATE_HOME="$T/xs" KITTY_CONFIG_DIRECTORY="$T/cfg" LIBGL_ALWAYS_SOFTWARE=1 SLANGC="$T/slangc")
fail=0
ok() { echo "  ok   $1"; }
bad() { echo "  FAIL $1"; fail=1; }
start() {     # calls = how often the compiler ran, on = the shaders and the pane cards, once it has settled
    : > "$T/slangc.log"
    "${ENV[@]}" kitty -o linux_display_server=x11 sh 2>>"$T/err" & KPID=$!
    on="never settled"
    for _ in $(seq 300); do
        s=$(ls "$T"/run/mykitty* 2>/dev/null | head -1)
        [ -n "$s" ] && [ "$("${ENV[@]}" kitty @ --to "unix:$s" kitten settled.py 2>/dev/null)" = yes ] &&
            { on=$("${ENV[@]}" kitty @ --to "unix:$s" kitten window_title_probe.py $CARDS 2>/dev/null); [ "$on" = on ] && break; }
        sleep 0.1
    done
    calls=$(wc -l < "$T/slangc.log")
    kill "$KPID"; wait "$KPID" 2>/dev/null; KPID=""; rm -f "$T"/run/mykitty*
}
start; [ "$calls" -gt 0 ] && [ "$on" = on ] && ok "a first start builds the shaders ($calls compiler runs) and switches them on" || bad "first start: $calls compiler runs, cards: $on"
start; [ "$calls" = 0 ] && [ "$on" = on ] && ok "the next start has them on and runs the compiler not once" || bad "warm start: $calls compiler runs, cards: $on"
touch "$T/slangc"
start; [ "$calls" -gt 0 ] && [ "$on" = on ] && ok "a changed compiler is asked again" || bad "changed compiler: $calls compiler runs, cards: $on"
start; [ "$calls" = 0 ] && [ "$on" = on ] && ok "and then remembered" || bad "after the change: $calls compiler runs, cards: $on"
if grep -E "Traceback|Error" "$T/err"; then bad "kitty logged an error"; fi
[ "$fail" = 0 ] && echo "PASS: a new window waits for the shader compiler once, not every time${CARDS:+, and has its pane cards every time}" || { echo FAIL; exit 1; }
