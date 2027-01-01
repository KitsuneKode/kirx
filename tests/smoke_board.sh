#!/usr/bin/env bash
# A private kitty and real PTYs. BOARD_CONTROL=1 deliberately breaks the expected paste and must fail.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
for tool in kitty Xvfb python3; do
    command -v "$tool" >/dev/null || { echo "SKIP: missing $tool"; exit 77; }
done
T=$(mktemp -d "${TMPDIR:-/tmp}/board.XXXXXX")
cleanup() {
    for pid in "$KPID" "$XPID"; do
        if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
    done
    rm -rf -- "$T"
}
KPID="" XPID=""
trap cleanup EXIT
mkdir -m700 "$T"/{home,run,state,config,project,other}
unset KITTY_LISTEN_ON KITTY_WINDOW_ID KITTY_PID KITTYMUX_TARGET KITTYMUX_TARGET_PID WAYLAND_DISPLAY HYPRLAND_INSTANCE_SIGNATURE
export HOME=$T/home XDG_RUNTIME_DIR=$T/run KITTYMUX_SOCKET_DIRS=$T/run KITTYMUX_STATE=$T/state
export XDG_STATE_HOME=$T/state XDG_CONFIG_HOME=$T/config KITTY_CONFIG_DIRECTORY=$T/config KITTY_CACHE_DIRECTORY=$T/cache
export REX_AUTOSTART=0 KITTYMUX_NO_PIXELS=0 LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa
touch "$KITTYMUX_STATE/pxbar-off"
"$ROOT/tests/xvfb.sh" -screen 0 1350x840x24 3>"$T/display" 2>"$T/xlog" & XPID=$!
for _ in {1..100}; do [ ! -s "$T/display" ] || break; sleep .05; done
[ -s "$T/display" ] || { echo "FAIL: Xvfb did not start"; exit 1; }
DISPLAY=:$(cat "$T/display")
export DISPLAY
cd "$T/project"
cp "$ROOT/tests/board_agent.py" "$T/claude"
chmod +x "$T/claude"
ln -s "$T/claude" "$T/codex"
printf 'busy' > "$T/first"
printf 'draft' > "$T/second"
printf 'idle' > "$T/foreign"
cat > "$T/config/kitty.conf" <<'CONF'
allow_remote_control socket-only
listen_on unix:${XDG_RUNTIME_DIR}/mykitty
enabled_layouts splits,stack
font_family Fira Code
initial_window_width 1200
initial_window_height 720
CONF
kitty -o linux_display_server=x11 /usr/bin/sleep 120 >"$T/log" 2>&1 & KPID=$!
export KITTY_LISTEN_ON=unix:$T/run/mykitty-$KPID KITTY_WINDOW_ID=1
rc() { kitty @ --to "$KITTY_LISTEN_ON" "$@"; }
for _ in {1..160}; do [ ! -S "$T/run/mykitty-$KPID" ] || break; sleep .05; done
[ -S "$T/run/mykitty-$KPID" ] || { echo "FAIL: private kitty unavailable"; exit 1; }
# Only enumerate sockets in the private runtime. Never query a live instance.
others() {
    for socket in "$KITTYMUX_SOCKET_DIRS"/mykitty-*; do
        if [ -S "$socket" ] && [ "unix:$socket" != "$KITTY_LISTEN_ON" ]; then
            kitty @ --to "unix:$socket" ls | python3 -c 'import json,sys;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'
        fi
    done
}
before=$(others)
board() { "$ROOT/bin/kirx" board ideas "$@"; }
board add One >/dev/null
board add Two >/dev/null
board tick 1 >/dev/null
board tick 2 >/dev/null
board
pane() { rc get-text --match title:^Ideas$ --extent screen; }
key() { rc send-key --match title:^Ideas$ "$1"; }
expect() {
    for _ in {1..50}; do
        if grep -Fq "$1" < <(pane 2>/dev/null | tr "\n" " "); then return; fi
        sleep .08
    done
    echo "FAIL: expected $1"; pane || true; rc get-text --match id:2 || true; tail -12 "$T/log"; exit 1
}
expect 'No agent is open in this project'
for item in "claude first project" "codex second project" "claude foreign other"; do
    read -r agent mode folder <<< "$item"
    rc launch --keep-focus --type=tab --tab-title "Review $mode" --cwd "$T/$folder" "$T/$agent" "$T/$mode" >/dev/null
done
# Model the first atomic tabs publish after the board opened. No refresh key.
python3 - "$KPID" "$KITTYMUX_STATE" <<'PYTABS'
import json, os, sys
from pathlib import Path
path = Path(sys.argv[2], "tabs.json")
tabs = [dict(active=True, members=[dict(window_id=2)])]
for wid, agent, title in [(3, "claude", "Review first"), (4, "codex", "Review second")]:
    tabs.append(dict(title=title, members=[dict(window_id=wid, agent=agent)]))
temp = path.with_suffix(".new")
temp.write_text(json.dumps(dict(windows=[dict(kitty_pid=int(sys.argv[1]), tabs=tabs)])))
os.replace(temp, path)
PYTABS
expect 'Codex  Review second'
expect 'Claude  Review first'
expect 'Send 2 ideas to'
board add Three >/dev/null
expect 'Three'
key down
key down
key e
expect 'Enter Save'
key ctrl+u
key z
key enter
expect '[ ] z'
key d
expect 'Deleted. u to undo'
key up
key u
expect '[ ] z'
key d
expect '2 selected'
if grep -Fq '2/2' < <(pane); then exit 1; fi

sleep 2.1
key c
expect 'busy'
key x
expect 'empty'
grep -Fq 'Ask Codex to do anything' < <(rc get-text --match id:4)
[ ! -e "$T/first.received" ] && [ ! -e "$T/second.received" ] || exit 1
set_mode() {
    printf '%s' "$2" > "$T/$1"
    for _ in {1..100}; do
        if grep -Fxq "$2" "$T/$1.ready" 2>/dev/null; then sleep .08; return; fi
        sleep .03
    done
    echo "FAIL: composer $1 did not draw $2"; exit 1
}
set_mode first multiline
key r
expect "Space Tick"
key c
expect 'empty'
[ ! -e "$T/first.received" ]
set_mode first slow:0.5
rc send-text --match id:3 'half typed'
key c
expect 'recent input'
sleep .65
[ "$(cat "$T/first.received")" = 'half typed' ]
: > "$T/first.received"
sleep 1.45
for delay in 0.05 0.5 1; do
    set_mode first "slow:$delay"
    rc send-key --match title:^Ideas$ c c
    expect 'Sent to Claude'
    key c
    sleep .18
    printf '\033[200~1) One 2) Two\033[201~\r' >> "$T/expected"
    if [ "${BOARD_CONTROL:-0}" = 1 ]; then printf 'extra' >> "$T/expected"; fi
    cmp "$T/expected" "$T/first.received" || { echo "FAIL: paste bytes"; exit 1; }
    sleep "$delay"
done
[ ! -e "$T/foreign.received" ] && [ ! -e "$T/second.received" ] || exit 1
set_mode second idle
key x
expect 'Sent to Codex'
sleep .15
printf '\033[200~1) One 2) Two\033[201~\r' > "$T/codex.expected"
cmp "$T/codex.expected" "$T/second.received"
board tick 1 >/dev/null
board tick 2 >/dev/null
expect 'Send this idea to'
set_mode first idle
key tab
expect 'Enter Send'
key enter
expect 'Sent to Claude'
sleep .15
printf '\033[200~Two\033[201~\r' >> "$T/expected"
cmp "$T/expected" "$T/first.received"
set_mode first ask
key r
expect "Space Tick"
key c
expect "Press Enter there to send."
printf '\033[200~Two\033[201~' >> "$T/expected"
cmp "$T/expected" "$T/first.received"
set_mode first slow:1
key c
expect 'Checking'
rc send-text --match id:3 z
expect "Press Enter there to send."
sleep 2.2
printf '\033[200~Two\033[201~z' >> "$T/expected"
cmp "$T/expected" "$T/first.received"
set_mode first silent
key r
expect "Space Tick"
key c
expect "Press Enter there to send."
key c
expect 'Waiting for Claude'
printf '\033[200~Two\033[201~' >> "$T/expected"
cmp "$T/expected" "$T/first.received"
rc send-text --match id:3 z
sleep 2.1
printf z >> "$T/expected"
set_mode first fold
key r
expect "Space Tick"
key c
expect "Added to Claude's prompt. Press Enter there to send."
printf '\033[200~Two\033[201~' >> "$T/expected"
cmp "$T/expected" "$T/first.received"
if [ -n "${BOARD_OUT:-}" ]; then
    mkdir -p "$BOARD_OUT"
    window=$(xdotool search --pid "$KPID" | head -1)
    cols() {
        rc ls | python3 -c 'import json,sys; print(next(w["columns"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if w["id"]==2))'
    }
    shoot() {
        local name=$1
        for size in 1240 700 text; do
            if [ "$size" = text ]; then
                touch "$KITTYMUX_STATE/pxbar-off"
                width=650
                for _ in {1..5}; do
                    xdotool windowsize "$window" "$width" 500
                    sleep .35
                    n=$(cols)
                    [ "$n" != 36 ] || break
                    width=$((width + (36-n)*width/n))
                done
                [ "$(cols)" = 36 ]
            else
                xdotool windowsize "$window" "$size" 500
                sleep .35
            fi
            for theme in dark light; do
                if [ "$theme" = dark ]; then
                    rc set-colors -a background='#191b20' foreground='#eeeeee'
                else
                    rc set-colors -a background='#fafafa' foreground='#242424'
                fi
                sleep .5
                import -window "$window" "$BOARD_OUT/$name-$size-$theme.png"
            done
        done
    }
    board add 'プランごとの年間割引をわかりやすく表示して確認する' >/dev/null
    board add 'https://example.org/checklist/spacing-and-contrast' >/dev/null
    mv "$KITTYMUX_STATE/pxbar-off" "$T/off"
    shoot prompt
    key d
    expect 'Deleted. u to undo'
    mv "$KITTYMUX_STATE/pxbar-off" "$T/off"
    shoot undo
    key u
    expect Restored
fi
rc ls | python3 -c 'import json,sys
tabs=json.load(sys.stdin)[0]["tabs"]
assert len(tabs[0]["windows"])==2
assert next(w["id"] for t in tabs for w in t["windows"] if w["is_active"] and t["is_active"])==1'
board
rc ls | python3 -c 'import json,sys
tabs=json.load(sys.stdin)[0]["tabs"]
assert len(tabs[0]["windows"])==2
assert next(w["id"] for t in tabs for w in t["windows"] if w["is_active"] and t["is_active"])==2'
rc close-window --match id:3
number=$(board add 'check; touch unexpected; echo' --json | python3 -c 'import json,sys; print(json.load(sys.stdin)["ideas"][-1]["number"])')
board tick "$number" >/dev/null
expect '1 selected'
# Keep an interactive plain shell behind each fake. The unread case would
# execute the marker with the old combined paste and Enter.
for shell in /bin/sh /bin/dash; do
    [ -x "$shell" ] || continue
    for step in unread read echo submitted; do
        wid=$(rc launch --keep-focus --type=tab --cwd "$T/project" "$shell" -i)
        rm -f "$T/$step.ready" "$T/$step.exit" "$T/$step.received"
        printf '%s' "$step" > "$T/$step"
        sleep .25
        rc send-text --match "id:$wid" "$T/claude $T/$step\\r"
        set_mode "$step" "$step"
        key r
        expect 'Claude'
        sleep 2.1
        key c
        if [ "$step" = unread ]; then
            expect 'Checking'
            touch "$T/$step.exit"
        fi
        if [ "$step" = submitted ]; then
            expect 'Sent to Claude'
        else
            expect 'Press Enter there to send.'
        fi
        sleep .3
        rc ls | python3 -c 'import json, sys
w = next(w for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if w["id"] == int(sys.argv[1]))
assert all(p["pid"] == w["pid"] for p in w["foreground_processes"]), "fake still in foreground"' "$wid"
        [ ! -e "$T/project/unexpected" ] || { echo "FAIL: shell executed idea"; exit 1; }
        if [ "$step" != unread ]; then
            printf '\033[200~check; touch unexpected; echo\033[201~' > "$T/exit.expected"
            if [ "$step" = submitted ]; then printf '\r' >> "$T/exit.expected"; fi
            cmp "$T/exit.expected" "$T/$step.received"
        fi
        rc close-window --match "id:$wid"
    done
done
[ "$before" = "$(others)" ]
echo 'PASS: split reuse, focus, drafts, slow echo, double send, folded paste, shell exits and isolation'
