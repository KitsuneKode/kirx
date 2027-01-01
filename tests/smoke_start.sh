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
# The compiler is killed with its kitty, but may still be writing into the cache: try again rather than fail on that.
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T" 2>/dev/null || { sleep 1; rm -rf "$T"; }; }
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
echo '{"edge":"left","mode":"full","width":26}' > "$T/state/layout-default.json"
printf '#!/bin/sh\necho "$*" >> "%s/slangc.log"\nexec "%s" "$@"\n' "$T" "$(command -v slangc)" > "$T/slangc"; chmod +x "$T/slangc"
# kitty itself says whether the shaders were in the options when its bar was first loaded
cat > "$T/cfg/window_title_probe.py" <<'EOF'
import sys
from kittens.tui.handler import result_handler
def main(args): pass
@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import get_options
    return f"{len(get_options().custom_shaders)}"
EOF
ENV=(env -u WAYLAND_DISPLAY -u KITTY_LISTEN_ON DISPLAY=":$(cat "$T/display")" HOME="$T/home" XDG_RUNTIME_DIR="$T/run" KITTYMUX_SOCKET_DIRS="$T/run"
     KITTYMUX_STATE="$T/state" XDG_CACHE_HOME="$T/cache" XDG_STATE_HOME="$T/xs" KITTY_CONFIG_DIRECTORY="$T/cfg" LIBGL_ALWAYS_SOFTWARE=1 SLANGC="$T/slangc")
fail=0
ok() { echo "  ok   $1"; }
bad() { echo "  FAIL $1"; fail=1; }
start() {     # calls = how often the compiler ran, on = shaders in kitty's options once it has settled
    : > "$T/slangc.log"
    "${ENV[@]}" kitty -o linux_display_server=x11 sh 2>>"$T/err" & KPID=$!
    for _ in $(seq 300); do
        s=$(ls "$T"/run/mykitty* 2>/dev/null | head -1)
        [ -n "$s" ] && [ "$("${ENV[@]}" kitty @ --to "unix:$s" kitten settled.py 2>/dev/null)" = yes ] && break
        sleep 0.1
    done
    on=$("${ENV[@]}" kitty @ --to "unix:$s" kitten window_title_probe.py 2>/dev/null)
    calls=$(wc -l < "$T/slangc.log")
    kill "$KPID"; wait "$KPID" 2>/dev/null; KPID=""; rm -f "$T"/run/mykitty*
}
start; [ "$calls" -gt 0 ] && [ "${on:-0}" -gt 0 ] && ok "a first start builds the shaders ($calls compiler runs) and switches them on" || bad "first start: $calls compiler runs, ${on:-no} shaders on"
start; [ "$calls" = 0 ] && [ "${on:-0}" -gt 0 ] && ok "the next start has them on and runs the compiler not once" || bad "warm start: $calls compiler runs, ${on:-no} shaders on"
touch "$T/slangc"
start; [ "$calls" -gt 0 ] && [ "${on:-0}" -gt 0 ] && ok "a changed compiler is asked again" || bad "changed compiler: $calls compiler runs, ${on:-no} shaders on"
start; [ "$calls" = 0 ] && ok "and then remembered" || bad "after the change: $calls compiler runs"
if grep -E "Traceback|Error" "$T/err"; then bad "kitty logged an error"; fi
[ "$fail" = 0 ] && echo "PASS: a new window waits for the shader compiler once, not every time" || { echo FAIL; exit 1; }
