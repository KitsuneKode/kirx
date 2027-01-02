#!/usr/bin/env bash
# A session that exists only on another Rex server, opened from the palette with real keys. Both servers are throwaway, each in
# its own new network namespace with no route to the host. The rig has its own process namespace too, so nothing it starts can
# outlive it, however it ends. KMX_TREE=an older checkout is the control: it must fail.
set -euo pipefail
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=${KMX_TREE:-$(dirname "$HERE")}
for dep in rex kitty Xvfb xdotool ip unshare python3; do
    command -v "$dep" >/dev/null || { echo "SKIP: $dep missing"; exit 0; }
done
others() {
    for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do
        if [ -S "$s" ]; then
            kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null || true
        fi
    done
}
if [ "${1:-}" != inside ]; then
    unshare -Urn true || { echo "SKIP: needs unprivileged network namespaces"; exit 0; }
    before=$(others)
    T=$(mktemp -d "${TMPDIR:-/tmp}/kirx-far.XXXXXX")
    trap 'rm -rf -- "$T"' EXIT
    rc=0
    env -i PATH="$PATH" HOME="$T/home" T="$T" LANG=C.UTF-8 SHELL=/bin/sh TERM=xterm-kitty REX_AUTOSTART=0 DO_NOT_TRACK=1 \
        TMPDIR="$T" KIRX_REX_ATTACH="${KIRX_REX_ATTACH:-}" KMX_TREE="$ROOT" unshare -Urn --pid --fork --mount-proc --kill-child bash "$0" inside || rc=$?
    after=$(others)
    [ "$before" = "$after" ] || { echo "FAIL: another kitty changed ($before to $after)"; exit 1; }
    exit "$rc"
fi
RUN=$T/run CFG=$T/config
mkdir -m700 "$RUN" "$CFG" "$T/state" "$HOME"
export XDG_RUNTIME_DIR=$RUN KITTYMUX_SOCKET_DIRS=$RUN KITTYMUX_LEGACY_SOCKET_DIR=$RUN KITTY_CACHE_DIRECTORY=$T/cache KITTY_CONFIG_DIRECTORY=$CFG
export KITTYMUX_STATE=$T/state KITTYMUX_NOTIFY=0 KITTYMUX_PXBAR=0 KITTYMUX_USAGE_LIVE=0 LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa
near=unix://$T/near.sock far=http://127.0.0.1:8010 there=http://192.0.2.2:8010
export KITTYMUX_REX_ENDPOINT=$near REX_HOME=$near
pids=()
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; wait "$p" 2>/dev/null || true; done; }
trap cleanup EXIT
trap 'exit 143' TERM INT                          # the first process of a namespace ignores them otherwise
fail() { echo "FAIL: $*" >&2; if [ -n "${SOCK:-}" ]; then K get-text | grep . | head -12 >&2 || true; fi; exit 1; }
wait_for() {
    for _ in {1..100}; do if "$@" 2>/dev/null; then return; fi; sleep .1; done
    fail "waiting for $*"
}
ip link set lo up
ip link add here type veth peer name there
ip address add 192.0.2.1/24 dev here
ip link set here up
unshare -n bash -ec '
    echo ready >"$T/ready"
    while ! ip link show there >/dev/null 2>&1; do sleep .02; done
    ip link set lo up
    ip address add 192.0.2.2/24 dev there
    ip link set there up
    exec rex --autostart=false server run --listen "$1" --allow-anonymous --state-dir "$T/far" --restore=false --no-fs
' _ "$there" >"$T/far.log" 2>&1 & farpid=$!; pids+=("$farpid")
wait_for test -s "$T/ready"
ip link set there netns "$farpid"
# The local end of somebody's tunnel: kirX connects to this computer only.
python3 - <<'RELAY' >"$T/relay.log" 2>&1 & pids+=("$!")
import asyncio
async def pump(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    finally:
        writer.close()
async def relay(reader, writer):
    try:
        peer, target = await asyncio.wait_for(asyncio.open_connection("192.0.2.2", 8010), 2)
    except (OSError, TimeoutError):
        return writer.close()
    await asyncio.gather(pump(reader, target), pump(peer, writer), return_exceptions=True)
async def main():
    async with await asyncio.start_server(relay, "127.0.0.1", 8010) as server:
        await server.serve_forever()
asyncio.run(main())
RELAY
rex --autostart=false server run --listen "$near" --state-dir "$T/near" --restore=false --no-fs >"$T/near.log" 2>&1 & pids+=("$!")
N() { rex --autostart=false -S "$near" "$@"; }
F() { rex --autostart=false --timeout=2s -S "$far" "$@"; }
wait_for N ls --json >/dev/null
wait_for F ls --json >/dev/null
N hosts add studio "$far" >/dev/null
N hosts add attic "$there" >/dev/null                # saved without encryption: kirX must not use it
N new --shell none calm-otter -- sh -c 'echo on-the-near-machine; exec sleep 600' >/dev/null
F new --shell none remote-build -- sh -c 'echo on-the-far-machine; exec sleep 600' >/dev/null
"$HERE/xvfb.sh" -noreset -screen 0 1040x650x24 3>"$T/display" >"$T/x.log" 2>&1 & pids+=("$!")
wait_for test -s "$T/display"
DISPLAY=:$(cat "$T/display")
export DISPLAY
for module in "$ROOT"/python/{kittymux_*,tab_bar}.py; do ln -s "$module" "$CFG/"; done
sed "s|@KITTYMUX_HOME@|$ROOT|g" "$ROOT/kittymux-keys.conf.tpl" >"$CFG/keys.conf"
cat >"$CFG/kitty.conf" <<CONF
allow_remote_control socket-only
listen_on unix:\${XDG_RUNTIME_DIR}/mykitty
include $ROOT/kittymux.conf
include keys.conf
shell_integration disabled
confirm_os_window_close 0
CONF
kitty -o linux_display_server=x11 --class kmx-far sh >"$T/kitty.log" 2>&1 & kp=$!; pids+=("$kp")
SOCK=unix:$RUN/mykitty-$kp
K() { kitty @ --to "$SOCK" "$@"; }
wait_for test -S "${SOCK#unix:}"
win=$(timeout 20 xdotool search --sync --onlyvisible --class kmx-far | head -1) && [ -n "$win" ] || fail "kitty opened no window"
xdotool windowfocus "$win"
CLI() { KITTY_LISTEN_ON=$SOCK KITTY_WINDOW_ID=$PANE "$ROOT/bin/kirx" "$@"; }
key() { xdotool key --clearmodifiers "$@"; }
card() { grep -q -- "$1" < <(K get-text --match cmdline:palette-kit 2>/dev/null); }
closed() { ! K get-text --match cmdline:palette-kit >/dev/null 2>&1; }
# Prints the pane that shows the far machine and proves which server its client was given.
remote_pane() {
    K ls | python3 -c 'import json, sys
for w in (w for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"]):
    if w["user_vars"].get("kittymux_rex_server") == sys.argv[1]: print(w["id"]); break
else: sys.exit(1)' "$far"
}
shows() { grep -q "$2" < <(K get-text --match "id:$1"); }
count() { K ls | python3 -c 'import json,sys;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'; }
PANE=$(K ls | python3 -c 'import json,sys;print(json.load(sys.stdin)[0]["tabs"][0]["windows"][0]["id"])')

key ctrl+alt+shift+space
wait_for card "remote-build"
xdotool type --delay 40 remote-build
key Return
wait_for card "1 block"
key Return
wait_for remote_pane >/dev/null
far_pane=$(remote_pane)
wait_for shows "$far_pane" on-the-far-machine
wait_for closed
K ls | python3 "$ROOT/tests/check_rexattach.py"
echo "  ok   a session picked in the palette opened on the machine its row named"

# A command from that pane stays on that machine.
PANE=$far_pane CLI rex rename --rename-session over-there >/dev/null
grep -q over-there < <(F ls --json) || fail "the far session was not renamed"
if grep -q over-there < <(N ls --json); then fail "the near machine was renamed too"; fi
if CLI rex rename oops >/dev/null 2>&1 || grep -q oops < <(N ls --json); then fail "a pane outside Rex renamed the first session of this computer"; fi
echo "  ok   rename from a remote pane reached only that machine, and no pane means no rename"

session=$(F ls --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["sessions"][0]["session_id"])')
saved() { N api call hosts.list | python3 -c 'import json,sys;print(next(h["id"] for h in json.load(sys.stdin)["hosts"] if h["label"] == sys.argv[1]))' "$1"; }
host=$(saved studio) attic=$(saved attic)
# Forward a port to the far machine with the real parser, and fetch through it.
F run -s over-there --shell none --json -- python3 -c '
import http.server
class Web(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200); self.end_headers(); self.wfile.write(b"far-web")
http.server.HTTPServer(("127.0.0.1", 5173), Web).serve_forever()' >/dev/null
(export KITTY_LISTEN_ON=$SOCK KITTY_WINDOW_ID=$PANE; exec "$ROOT/bin/kirx" rex forward new 8088:5173 -S "$far" --session over-there) \
    >"$T/forward.log" 2>&1 & fwd=$!; pids+=("$fwd")
fetched() { [ "$(python3 -c 'import urllib.request;print(urllib.request.urlopen("http://127.0.0.1:8088", timeout=1).read().decode())')" = far-web ]; }
wait_for fetched
if [[ -n "$(N forward ls -A -q)" ]]; then fail "the forward went through the near machine"; fi
[ "$(cat "/proc/$fwd/comm")" = rex ] || fail "the command waits for its forward instead of being it"
kill -TERM "$fwd"
wait "$fwd" || true
no_forward() { [ -z "$(F forward ls -A -q)" ]; }
wait_for no_forward
echo "  ok   kirx rex forward new carried a page from the far machine and closed cleanly"

# Closing the pane only takes the view away. The program there goes on, and undo brings that very pane back.
far_program() { F ls --json >/dev/null && pgrep -xf "sleep 600" -P "$farpid"; }
program=$(far_program) || fail "the rig does not see the far program"
gone() { ! remote_pane >/dev/null; }
K focus-window --match "id:$far_pane"
key ctrl+shift+w
wait_for gone
CLI undo list | grep -q "left" || fail "the closed view is not in the undo list"
[ "$(far_program)" = "$program" ] || fail "closing the view ended the far program"
key ctrl+alt+shift+BackSpace
wait_for remote_pane >/dev/null
[ "$(remote_pane)" = "$far_pane" ] || fail "undo opened another pane"
wait_for shows "$far_pane" on-the-far-machine
echo "  ok   close took only the view away, and undo brought it back"

K close-window --match "id:$far_pane"
refused() { # MACHINE-ROW SENTENCE: nothing opens, and the person reads why
    local before; before=$(count)
    CLI act "{\"op\": \"rex-workspace\", \"host\": \"$1\", \"id\": \"$session\"}" >/dev/null 2>&1 && fail "opened something for $1"
    told() { K ls | grep -q "$2" || for w in $(K ls | grep -o '"id": [0-9]*' | tr -dc '0-9\n'); do K get-text --match "id:$w" 2>/dev/null | tr '\n' ' ' | grep -q "$2" && return 0; done; }
    wait_for told "$1" "$2"
    if remote_pane >/dev/null; then fail "a pane opened anyway"; fi
    key Escape
    back() { [ "$(count)" -le "$before" ]; }
    wait_for back
}
refused "${host%?}$(printf %x $(( (16#${host: -1} + 1) % 16 )))" "not in your Rex hosts"
refused "$attic" "attic is saved with a plain address"
ip link set here down
refused "$host" "studio is not answering"
if grep -q over-there < <(N ls --json); then fail "the near machine got the session"; fi
echo "  ok   an unknown machine and a silent one are refused by name, and nothing opens elsewhere"
echo "PASS: the row you choose is the machine you get"
