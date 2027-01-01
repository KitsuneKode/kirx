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
Xvfb -displayfd 1 -screen 0 1350x840x24 >"$T/display" 2>"$T/xlog" & XPID=$!
for _ in {1..100}; do [ ! -s "$T/display" ] || break; sleep .05; done
[ -s "$T/display" ] || { echo "FAIL: Xvfb did not start"; exit 1; }
DISPLAY=:$(cat "$T/display")
export DISPLAY
cd "$T/project"
cat > "$T/claude" <<'PY'
#!/usr/bin/python3
import os, select, sys, tty
from pathlib import Path
tty.setraw(0)
agent = Path(sys.argv[0]).name
mode = Path(sys.argv[1])
previous = ""
while True:
    state = mode.read_text().strip()
    if state != previous:
        previous = state
        text = "esc to interrupt\r\n" if state == "busy" else ""
        if agent == "claude":
            text += "❯\u00a0\r\n────────────\r\n  ⏵⏵ auto mode on (shift+tab to cycle)"
            text += "\033[2;3H" if state == "busy" else "\033[1;3H"
        else:
            style = "\033[2m" if state == "idle" else ""
            text += "› " + style + "Ask Codex to do anything\033[0m\r\n\r\n  offline default · /work\033[1;3H"
        os.write(1, ("\033[?2004h\033[2J\033[H" + text).encode())
    if select.select([0], [], [], .03)[0]:
        with mode.with_suffix(".received").open("ab") as f:
            f.write(os.read(0, 65536))
PY
chmod +x "$T/claude"
ln -s "$T/claude" "$T/codex"
printf 'busy' > "$T/first"
printf 'draft' > "$T/second"
printf 'idle' > "$T/foreign"
cat > "$T/config/kitty.conf" <<'CONF'
allow_remote_control socket-only
listen_on unix:${XDG_RUNTIME_DIR}/mykitty
enabled_layouts splits,stack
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
        if grep -Fq "$1" < <(pane 2>/dev/null); then return; fi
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
expect '2 selected'
if grep -Fq '2/2' < <(pane); then exit 1; fi

key c
expect 'busy'
key x
expect 'empty'
grep -Fq 'Ask Codex to do anything' < <(rc get-text --match id:4)
[ ! -e "$T/first.received" ] && [ ! -e "$T/second.received" ] || exit 1
printf 'idle' > "$T/first"
sleep .2
key c
expect 'Sent to Claude'
sleep .15
printf '\033[200~- One\n- Two\033[201~\r' > "$T/expected"
if [ "${BOARD_CONTROL:-0}" = 1 ]; then printf 'extra' >> "$T/expected"; fi
cmp "$T/expected" "$T/first.received" || { echo "FAIL: paste bytes"; exit 1; }
[ ! -e "$T/foreign.received" ] && [ ! -e "$T/second.received" ] || exit 1
printf 'idle' > "$T/second"
sleep .2
key x
expect 'Sent to Codex'
sleep .15
cmp "$T/expected" "$T/second.received"
board tick 1 >/dev/null
board tick 2 >/dev/null
expect 'Send this idea to'
key tab
expect 'Enter Send'
key enter
expect 'Sent to Claude'
sleep .15
printf '\033[200~- Two\033[201~\r' >> "$T/expected"
cmp "$T/expected" "$T/first.received"
rc ls | python3 -c 'import json,sys
tabs=json.load(sys.stdin)[0]["tabs"]
assert len(tabs[0]["windows"])==2
assert next(w["id"] for t in tabs for w in t["windows"] if w["is_active"] and t["is_active"])==1'
if [ -n "${BOARD_SHOT:-}" ]; then
    mv "$KITTYMUX_STATE/pxbar-off" "$T/off"
    key r
    sleep 1
    import -window root "$BOARD_SHOT"
    pid=$(rc ls | python3 -c 'import sys,json
print(next(w["pid"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if w["title"]=="Ideas"))')
    read_ticks() { awk '{print $14+$15}' "/proc/$pid/stat"; }
    first=$(read_ticks)
    sleep 2
    echo "Board CPU ticks in two idle seconds: $(( $(read_ticks) - first ))"
    xdotool mousemove 900 72 click 1
    sleep .25
    board list --json | python3 -c 'import json,sys
print("Ticked after pixel click:", sum(row["ticked"] for row in json.load(sys.stdin)["ideas"]))'
fi
[ "$before" = "$(others)" ]
echo 'PASS: project split, focus, busy, preserved draft, ticked and highlighted sends, late discovery, isolation'
