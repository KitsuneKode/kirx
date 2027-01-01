#!/usr/bin/env bash
# Set KMX_TREE to the pre-change tree for the negative control.
set -eu
ROOT=${KMX_TREE:-$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)}
for dep in rex kitty Xvfb xdotool python3; do
    command -v "$dep" >/dev/null || { echo "SKIP: $dep missing"; exit 0; }
done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-sessions.XXXXXX")
RUN=$T/run
CFG=$T/config
mkdir -m700 "$RUN" "$CFG" "$T/home" "$T/cache" "$T/state" "$T/data" "$T/project"
for rc in .bashrc .zshrc; do printf '%s\n' 'PS1="shell-ready> "' >"$T/home/$rc"; done
XPID="" KPID="" RPID="" OTHER=""
cleanup() {
    for pid in "$KPID" "$OTHER" "$RPID" "$XPID"; do
        if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
    done
    rm -rf -- "$T"
}
trap cleanup EXIT
fail() {
    echo "FAIL: $* (${split:-counter})" >&2
    if [ -f "$T/rex.log" ]; then
        grep -oE 'netapi_method=[a-z._]+ rpc_status=[0-9]+' "$T/rex.log" | sort | uniq -c >&2 || true
    fi
    exit 1
}
wait_for() {
    for _ in {1..65}; do if "$@" 2>/dev/null; then return; fi; sleep .12; done
    fail "timed out waiting for $1"
}
bash "$(dirname "${BASH_SOURCE[0]}")/xvfb.sh" -screen 0 1050x720x24 3>"$T/display" >"$T/x.log" 2>&1 & XPID=$!
wait_for test -s "$T/display"
DISPLAY=:$(cat "$T/display")
export DISPLAY
private=(env -i KIRX_REX_ATTACH="${KIRX_REX_ATTACH:-}" PATH="$PATH" HOME="$T/home" SHELL=/bin/bash LANG=C.UTF-8 TERM=xterm-kitty \
        XDG_RUNTIME_DIR="$RUN" XDG_STATE_HOME="$T/state" XDG_CONFIG_HOME="$CFG" XDG_DATA_HOME="$T/data" XDG_CACHE_HOME="$T/cache" \
        KITTYMUX_SOCKET_DIRS="$RUN" KITTYMUX_STATE="$T/state/kittymux" KITTY_CONFIG_DIRECTORY="$CFG" KITTYMUX_PXBAR=0 \
        KITTYMUX_NOTIFY=0 REX_AUTOSTART=0 REX_SERVER="unix://$T/sock" KITTYMUX_REX_ENDPOINT="unix://$T/sock" \
        DISPLAY="$DISPLAY" LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa)
for module in "$ROOT"/python/kittymux_*.py; do ln -s "$module" "$CFG/"; done
sed -e "s|@KITTYMUX_HOME@|$ROOT|g" -e 's/@KITTYMUX_LEADER@/ctrl+space/g' \
    "$ROOT/kittymux-keys.conf.tpl" "$ROOT/kittymux-leader.conf.tpl" >"$CFG/keys.conf"
cat >"$CFG/kitty.conf" <<'CONF'
allow_remote_control socket-only
listen_on unix:${XDG_RUNTIME_DIR}/mykitty
enabled_layouts splits
confirm_os_window_close 0
include keys.conf
CONF
# Use direct exec for each owned child so cleanup can only signal our own PID.
"${private[@]}" rex server run --listen "unix://$T/sock" --state-dir "$T/state/server" --restore=false --no-fs >"$T/rex.log" 2>&1 & RPID=$!
wait_for test -S "$T/sock"
cat >"$T/count.py" <<'PY'
import os, sys, time
os.chdir(sys.argv[1])
for n in range(3000):
    if os.path.exists("ask"):
        os.unlink("ask")
        print("\033]7501;id=demo:state=blocked\007", end="", flush=True)
    line = f"counter {os.getpid()} {n}"
    print(line, flush=True)
    with open("ticks", "a") as f:
        print(line, file=f)
    time.sleep(.08)
PY
R() { "${private[@]}" rex --autostart=false -S "unix://$T/sock" "$@"; }
R new calm-otter --shell=none -- python3 "$T/count.py" "$T/project" >/dev/null
"${private[@]}" kitty -o linux_display_server=x11 --class kmx-control sh >"$T/control.log" 2>&1 & OTHER=$!
wait_for test -S "$RUN/mykitty-$OTHER"
"${private[@]}" kitty -o linux_display_server=x11 --class kmx-counter sh >"$T/kitty.log" 2>&1 & KPID=$!
SOCK=unix:$RUN/mykitty-$KPID
wait_for test -S "${SOCK#unix:}"
K() { "${private[@]}" kitty @ --to "$SOCK" "$@"; }
CLI() { "${private[@]}" KITTY_LISTEN_ON="$SOCK" KITTY_WINDOW_ID="$LOCAL" "$ROOT/bin/kirx" rex "$@"; }
count() { python3 -c 'import json,sys; print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'; }
others() { "${private[@]}" kitty @ --to "unix:$RUN/mykitty-$OTHER" ls | count; }
before=$(others)
LOCAL=$(K ls | python3 -c 'import json,sys;print(json.load(sys.stdin)[0]["tabs"][0]["windows"][0]["id"])')
xdotool windowfocus "$(xdotool search --onlyvisible --class kmx-counter | head -1)"
key() { xdotool key --clearmodifiers "$@"; }
has() { K get-text | grep -Fq "$1"; }
number() { [ "$(K ls | count)" = "$1" ]; }
CLI open calm-otter >/dev/null
wait_for has "counter "
if [ -z "${KMX_TREE:-}" ]; then K ls | python3 "$ROOT/tests/check_rexattach.py"; fi      # an older tree has no such check
BLOCK=$(K ls | python3 -c 'import json,sys
print(next(w["user_vars"]["kittymux_rex_block"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if "kittymux_rex_block" in w["user_vars"]))')
read -r _ pid start < <(tail -1 "$T/project/ticks")
key ctrl+shift+w
wait_for number 1
progressed() {
    read -r _ later tick < <(tail -1 "$T/project/ticks") || return 1
    [ "$pid" = "$later" ] && (( tick > start + 3 ))
}
wait_for progressed
if grep -q "netapi_method=block.close" "$T/rex.log"; then fail "close sent block.close for a running counter"; fi
counter_visible() { R capture -s calm-otter -b "$BLOCK" --trim 2>/dev/null | grep -Fq "counter $pid "; }
wait_for counter_visible
CLI running --json >"$T/rows" || fail "could not list the running counter"
python3 -c 'import json,sys
rows=json.load(sys.stdin)
assert len(rows)==1 and rows[0]["name"]=="calm-otter" and rows[0]["program"].startswith("python")
assert rows[0]["elapsed_seconds"] is not None and rows[0]["folder"].endswith("/project")' <"$T/rows"
key ctrl+alt+shift+space
wait_for has "Search"
xdotool type --delay 45 "still running"
wait_for has "Still running"
key Return
wait_for has "calm-otter"
key Return
resumed() { K get-text | awk -v p="$pid" -v t="$tick" '$1=="counter" && $2==p && $3>t {ok=1} END {exit !ok}'; }
wait_for resumed
CLI running --json | python3 -c 'import json,sys; assert json.load(sys.stdin)==[]'
echo "  ok   close kept the counter running, Still running reopened the same process"
# Put away closes only the local view. An event on the detached block must
# bring the project to Needs you without opening or focusing anything.
projects() {
    key ctrl+alt+shift+space
    wait_for has "Search"
    xdotool type --delay 35 "projects"
    key Return
    wait_for has "Open a folder"
}
R new quiet-harbor --cwd "$T/project" --shell=none -- sh -c 'echo second-view; exec sleep 300' >/dev/null
CLI open quiet-harbor >/dev/null
wait_for has "second-view"
projects
xdotool type --delay 35 "project"
key Return
wait_for has "Put away"
xdotool type --delay 35 "put away"
key Return
wait_for number 1
wait_for counter_visible
projects
wait_for has "Put away, still running"
touch "$T/project/ask"
wait_for has "Needs you"
number 2 || fail "a waiting project opened itself"
xdotool type --delay 35 "project"
key Return
wait_for has "Rex tab 2"
key Return
wait_for number 3
wait_for has "second-view"
key ctrl+shift+w
wait_for resumed
if grep -q "netapi_method=block.close" "$T/rex.log"; then fail "Put away sent block.close"; fi
echo "  ok   Put away kept Rex alive and Needs you returned without taking focus"
same_session() { K ls | python3 -c 'import sys,json
uv=[w["user_vars"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if w["user_vars"].get("kittymux_rex_block")]
assert len(uv)==2 and len({u["kittymux_rex_session"] for u in uv})==1 and len({u["kittymux_rex_window"] for u in uv})==1'; }
one_block() { R block ls -s calm-otter --json | python3 -c 'import sys,json
data=json.load(sys.stdin)
assert len(data if isinstance(data,list) else data["blocks"])==1'; }
prompt() { K ls | python3 -c 'import sys,json
assert any(w["is_focused"] and w["at_prompt"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"])'; }
returned_to_shell() { K get-text | awk '/^shell-ready>/ {n++} END {exit n < 3}'; }
for split in ctrl+shift+Return ctrl+alt+Return ctrl+shift+d backslash minus; do
    case "$split" in
        backslash|minus) key ctrl+space "$split" ;;
        *) key "$split" ;;
    esac
    wait_for same_session
    wait_for has "shell-ready>"
    # shellcheck disable=SC2016  # expand PWD in the new shell
    K send-text -- 'printf "here=%s\n" "$PWD"'$'\r'
    wait_for has "here=$T/project"
    # A real shell prompt (OSC 133) with no jobs qualifies for undo.
    printf "%s\r" "printf '\\033]133;A\\007'" | K send-text --stdin
    wait_for prompt
    wait_for returned_to_shell
    case "$split" in
        backslash|minus) key ctrl+space x ;;
        *) key ctrl+alt+q ;;
    esac
    wait_for number 2
    wait_for one_block
done
CLI undo-close >/dev/null
wait_for same_session
echo "  ok   idle shell closed on the server and undo restored it"
# Close a whole Rex tab with the leader. The running counter must remain available.
key ctrl+space shift+x
wait_for number 1
wait_for counter_visible
CLI open "$BLOCK" >/dev/null
wait_for resumed
key ctrl+alt+shift+space
wait_for has "Search"
xdotool type --delay 40 "end shell"
wait_for has "End shell"
key Return
wait_for has "End shell everywhere?"
key n
wait_for resumed
key ctrl+alt+shift+space
wait_for has "Search"
xdotool type --delay 40 "end shell"
wait_for has "End shell"
key Return
wait_for has "End shell everywhere?"
key y
wait_for number 1
wait_for one_block
echo "  ok   leader tab close spared the counter and End shell asked before stopping it"
[ "$before" = 1 ] && [ "$(others)" = "$before" ] || fail "another kitty changed"
echo "PASS: real close, running list, palette return, Rex split in the same folder and other kitty unchanged"
