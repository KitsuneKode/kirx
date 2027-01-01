#!/usr/bin/env bash
# Real Rex, real keys and a private Kitty under Xvfb. No server is auto-started.
set -euo pipefail
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in rex kitty Xvfb xdotool python3; do
    command -v "$dep" >/dev/null || { echo "SKIP: $dep not installed"; exit 0; }
done

REAL_RUNTIME=${XDG_RUNTIME_DIR:-/nonexistent}
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-rex.XXXXXX")
RUN=$T/run
SERVER=unix://$T/sock
RPID= KPID= XPID= PHONE=
cleanup() {
    for pid in "$PHONE" "$KPID" "$RPID" "$XPID"; do
        if [ -n "$pid" ]; then
            kill "$pid" 2>/dev/null || true
            wait "$pid" 2>/dev/null || true
        fi
    done
    rm -rf -- "$T"
}
trap cleanup EXIT
fail() {
    echo "FAIL: $*" >&2
    for log in "$T/rex.log" "$T/kitty.log" "$T/xvfb.log"; do
        [ ! -s "$log" ] || tail -15 "$log" >&2
    done
    exit 1
}
others() {
    for s in /tmp/mykitty-* "$REAL_RUNTIME"/mykitty-*; do
        [ -S "$s" ] || continue
        kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c '
import json, sys
try:
    print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))
except (ValueError, KeyError):
    print("?")
' || true
    done
}
OTHERS_BEFORE=$(others)

mkdir -m 700 "$RUN" "$T/home" "$T/config" "$T/cache" "$T/state"
unset KITTY_WINDOW_ID KITTY_LISTEN_ON KITTY_PID KITTYMUX_TARGET KITTYMUX_TARGET_PID
unset WAYLAND_DISPLAY XAUTHORITY HYPRLAND_INSTANCE_SIGNATURE REX_SERVER REX_SESSION REX_BLOCK REX_CONFIG
export HOME=$T/home KITTY_CACHE_DIRECTORY=$T/cache XDG_RUNTIME_DIR=$RUN XDG_CONFIG_HOME=$T/config XDG_CACHE_HOME=$T/cache XDG_STATE_HOME=$T/state
export KITTYMUX_SOCKET_DIRS=$RUN KITTYMUX_STATE=$T/state/kittymux REX_AUTOSTART=0
export DO_NOT_TRACK=1

R() { rex -S "$SERVER" "$@"; }
wait_for() {
    for _ in $(seq 100); do
        if "$@"; then return 0; fi
        sleep 0.1
    done
    fail "timed out waiting for $1"
}
rex -S "$SERVER" server run --listen "$SERVER" --state-dir "$T/state/rex" --restore=false --no-fs     >"$T/rex.log" 2>&1 & RPID=$!
wait_for test -S "$T/sock"
R new --json rex-smoke >"$T/session.json" || fail "could not create the test session"
R run -s rex-smoke --label smoke-terminal --keep-open --shell=none --json --     /bin/sh -c 'stty -echo; printf "rex-ready\n"; PS1="" exec /bin/sh -i' >"$T/block.json" ||
    fail "could not create the test terminal"
R block ls -s rex-smoke --json >"$T/blocks.json"
BLOCK=$(python3 -c '
import json,sys
data = json.load(sys.stdin)
if isinstance(data, dict):
    data = data["blocks"]
print(next(b["block_id"] for b in data if b.get("label") == "smoke-terminal"))
' <"$T/blocks.json")
R_text() { R capture -s rex-smoke -b "$BLOCK" --trim; }
rex_ready() { R_text | grep -Fxq rex-ready; }
wait_for rex_ready

bash "$ROOT/tests/xvfb.sh" -screen 0 960x640x24 3>"$T/display" >"$T/xvfb.log" 2>&1 & XPID=$!
wait_for test -s "$T/display"
export DISPLAY=:$(cat "$T/display") LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa
export KITTY_CONFIG_DIRECTORY=$T/config/kitty
mkdir -m 700 "$KITTY_CONFIG_DIRECTORY"
cat >"$KITTY_CONFIG_DIRECTORY/kitty.conf" <<'CONF'
allow_remote_control socket-only
listen_on unix:${XDG_RUNTIME_DIR}/mykitty
enabled_layouts splits
remember_window_size no
initial_window_width 900
initial_window_height 600
shell_integration disabled
CONF
kitty -o linux_display_server=x11 --class kmx-rex-smoke --title Rex-rig bash --noprofile --norc     >"$T/kitty.log" 2>&1 & KPID=$!
SOCK=unix:$RUN/mykitty-$KPID
wait_for test -S "${SOCK#unix:}"
K() { kitty @ --to "$SOCK" "$@"; }
window_by_title() {
    K ls | python3 -c '
import json,sys
for w in (w for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"]):
    if not sys.argv[1] or w["title"] == sys.argv[1]:
        print(w["id"]); break
else:
    sys.exit(1)
' "$1"
}
text_has() { K get-text --match "id:$1" 2>/dev/null | tr -d '\r' | grep -Fxq "$2"; }
missing() { ! K get-text --match "id:$1" >/dev/null 2>&1; }
wait_for xdotool search --onlyvisible --class kmx-rex-smoke >/dev/null
OS_WINDOW=$(xdotool search --onlyvisible --class kmx-rex-smoke)
xdotool windowfocus "$OS_WINDOW"
wait_for window_by_title "" >/dev/null
ORIGIN=$(window_by_title "")
type_command() {
    local command
    printf -v command '%q ' "$@"
    xdotool type --clearmodifiers "$command"
    xdotool key --clearmodifiers Return
}
type_command python3 "$ROOT/bin/kittymux" rex open rex-smoke --tab -S "$SERVER"
wait_for window_by_title Rex >/dev/null
ATTACHED=$(window_by_title Rex)
[ "$ATTACHED" != "$ORIGIN" ] || fail "rex open did not open a new pane"
wait_for text_has "$ATTACHED" rex-ready
K ls | python3 "$ROOT/tests/check_rexattach.py"
echo "  ok   new tab drew existing Rex screen"

if text_has "$ATTACHED" kirx-ok; then fail "output control succeeded before input"; fi
type_command echo kirx-ok
wait_for text_has "$ATTACHED" kirx-ok
echo "  ok   real keystrokes reached Rex and Kitty displayed the command output"

status_is() {
    K ls | python3 -c '
import json,sys
pane = next(w for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if str(w["id"]) == sys.argv[1])
rec = json.loads(pane.get("user_vars", {}).get("kittymux_psp") or "{}")
sys.exit(0 if rec.get("state", "") == sys.argv[2] and (not sys.argv[2] or rec.get("app") == "codex") else 1)
' "$ATTACHED" "$1"
}
type_command printf '\033]7501;app=codex:state=blocked:kind=permission\007'
wait_for status_is blocked
type_command printf '\033]7501;state=clear\007'
wait_for status_is ""
echo "  ok   attached program status reached Kitty and cleared"

rex_size() {
    R block call -s rex-smoke -b "$BLOCK" size | python3 -c '
import json, sys
size = json.load(sys.stdin)
print(size["columns"], size["rows"])
'
}
BEFORE_SIZE=$(rex_size)
xdotool windowsize "$OS_WINDOW" 740 480
size_changed() { local size; size=$(rex_size) && [ "$size" != "$BEFORE_SIZE" ]; }
wait_for size_changed
echo "  ok   resizing Kitty resized the Rex terminal"

# A second client, as a phone would be, takes the terminal at its own size. Kitty must leave it alone until someone types here.
KITTY_SIZE=$(rex_size)
python3 - "$ROOT/python" "$SERVER" "$BLOCK" "$T/phone" <<'PHONE' >"$T/phone.log" 2>&1 & PHONE=$!
import sys, time
sys.path.insert(0, sys.argv[1])
import kittymux_rexattach as rex
control = rex.RexControl(rex.Endpoint.parse(sys.argv[2]))
sid, bid = rex.resolve_block(control, sys.argv[3])
target = {"session_id": sid, "block_id": bid}
control.call("com.superlogical.terminal.resize", {**target, "args": {"columns": 44, "rows": 30}})
control.call("session.own_block", {"session_id": sid, "block_ids": [bid], "mode": "take"})
open(sys.argv[4], "w").close()
end = time.monotonic() + 60   # by the clock: events would use up a count, and a phone that leaves gives the size back
while time.monotonic() < end:
    control.drain(readable=bool(rex.select.select([control.ws.sock], [], [], 0.05)[0]))
PHONE
wait_for test -e "$T/phone"
size_is() { [ "$(rex_size)" = "$1" ]; }
wait_for size_is "44 30"
sleep 1
size_is "44 30" || fail "an idle Kitty pane took the terminal away from the phone"
xdotool key --clearmodifiers Return
wait_for size_is "$KITTY_SIZE"
kill -0 "$PHONE" 2>/dev/null || fail "the phone left by itself, so this proves nothing"
kill "$PHONE" 2>/dev/null || true
wait "$PHONE" 2>/dev/null || true
PHONE=
echo "  ok   a phone kept its size while Kitty was idle, and typing in Kitty took it back"

K close-window --match "id:$ATTACHED"
wait_for missing "$ATTACHED"
R ls --json | python3 -c 'import json,sys; assert "rex-smoke" in str(json.load(sys.stdin))'
R block ls -s rex-smoke --short=false --quiet | grep -Fxq "$BLOCK" || fail "Rex block disappeared on pane close"
R send -s rex-smoke -b "$BLOCK" $'echo rex-alive\r'
rex_alive() { R_text | grep -Fxq rex-alive; }
wait_for rex_alive
echo "  ok   closing the pane left the Rex block running"

type_command python3 "$ROOT/bin/kittymux" rex open "$BLOCK" --split -S "$SERVER"
wait_for window_by_title Rex >/dev/null
ATTACHED=$(window_by_title Rex)
wait_for text_has "$ATTACHED" rex-alive
xdotool key --clearmodifiers ctrl+backslash ctrl+backslash
wait_for missing "$ATTACHED"
echo "  ok   split attached by block ID and two Ctrl+backslash presses detached"

type_command "$ROOT/bin/kirx" rex open smoke-terminal --tab -S "$SERVER"
wait_for window_by_title Rex >/dev/null
ATTACHED=$(window_by_title Rex)
wait_for text_has "$ATTACHED" rex-alive
type_command exit 7
wait_for text_has "$ATTACHED" "Rex terminal exited (exit 7). Press any key to close."
xdotool key --clearmodifiers space
wait_for missing "$ATTACHED"
echo "  ok   exit notice stayed until a key closed the pane"

[ "$(others)" = "$OTHERS_BEFORE" ] || fail "another Kitty's window count changed during the rig"
echo "PASS: Rex attach, live input and output, detached block, and exit notice in private Kitty"
