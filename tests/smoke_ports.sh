#!/usr/bin/env bash
# A real click and HTTP fetch. Both network namespaces are new and have no route to the host.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
for dep in rex kitty Xvfb xdotool xprop ip unshare ss pgrep python3 dbus-run-session; do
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
    if [ -n "${PORTS_OUT:-}" ]; then mkdir -p "$PORTS_OUT"; PORTS_OUT=$(cd "$PORTS_OUT" && pwd); fi
    T=$(mktemp -d "${TMPDIR:-/tmp}/kirx-web.XXXXXX")
    trap 'rm -rf -- "$T"' EXIT
    rc=0
    env -i PATH="$PATH" HOME="$T/home" T="$T" LANG=C.UTF-8 SHELL=/bin/sh TERM=xterm-kitty REX_AUTOSTART=0 \
        TMPDIR="$T" KIRX_REX_ATTACH="${KIRX_REX_ATTACH:-}" LATE="${SMOKE_PORTS_LATE:-0}" KITTYMUX_NO_PIXELS="${KITTYMUX_NO_PIXELS:-}" THEME="${THEME:-dark}" DPI="${KMX_DPI:-96}" OUT="${PORTS_OUT:-}" CONTROL="${SMOKE_PORTS_CONTROL:-}" \
        unshare -Urn dbus-run-session -- bash "$0" inside || rc=$?
    after=$(others)
    [ "$before" = "$after" ] || { echo "FAIL: another kitty changed ($before to $after)"; exit 1; }
    exit "$rc"
fi
RUN=$T/run CFG=$T/config STATE=$T/state
mkdir -m700 "$RUN" "$CFG" "$STATE" "$HOME" "$HOME/web"
export XDG_RUNTIME_DIR=$RUN KITTYMUX_SOCKET_DIRS=$RUN KITTYMUX_LEGACY_SOCKET_DIR=$RUN KITTY_CACHE_DIRECTORY=$T/cache KITTY_CONFIG_DIRECTORY=$CFG
export KITTYMUX_STATE=$STATE KITTYMUX_NOTIFY=0 KITTYMUX_REX_ENDPOINT=unix://$RUN/no-server KITTYMUX_PANETITLE_DUMP=1
export LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa LP_NUM_THREADS=2
server=http://192.0.2.2:8010
xp="" kp="" rp="" busy="" dp="" decoy="" relay=""
cleanup() {
    for p in "$relay" "$dp" "$decoy" "$kp" "$rp" "$xp" "$busy"; do
        if [ -n "$p" ]; then kill "$p" 2>/dev/null || true; wait "$p" 2>/dev/null || true; fi
    done
}
trap cleanup EXIT
fail() {
    echo "FAIL: $*" >&2
    if [ -f "$T/kitty.log" ]; then grep -E 'Error|Exception' "$T/kitty.log" | cut -d: -f1 | tail -5 || true; fi
    exit 1
}
wait_for() {
    for _ in {1..100}; do if "$@" 2>/dev/null; then return; fi; sleep .05; done
    fail "waiting for $1"
}
# The namespace says when it exists, then waits for its peer interface.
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
    exec rex --autostart=false -S "$1" server run --listen "$1" --extra-listen "unix://$T/local" --allow-anonymous --state-dir "$T/rex" --restore=false --no-fs
' _ "$server" >"$T/rex.log" 2>&1 & rp=$!
wait_for test -s "$T/ready"
ip link set there netns "$rp"
R() { rex --autostart=false -S "$server" "$@"; }
ready() { R ls --json >/dev/null; }
wait_for ready
# Model the local end of an existing tunnel. Both sides live in isolated
# namespaces. Only the transport test fixture can reach the far end.
python3 - <<'PYRELAY' >"$T/relay.log" 2>&1 & relay=$!
import asyncio
async def pump(reader, writer):
    try:
        while data := await reader.read(65536):
            writer.write(data)
            await writer.drain()
    finally:
        writer.close()
async def relay(reader, writer):
    peer, target = await asyncio.open_connection("192.0.2.2", 8010)
    await asyncio.gather(pump(reader, target), pump(peer, writer))
async def main():
    server = await asyncio.start_server(relay, "127.0.0.1", 8010)
    await server.serve_forever()
asyncio.run(main())
PYRELAY
cat >"$T/web" <<'PY'
import http.server, sys
class Web(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.end_headers()
        self.wfile.write(b"remote" if self.path in ("/", "/demo?sample=42") else b"lost path")
    def log_message(self, *args): pass
print("http://localhost:5173/demo?sample=42", flush=True)
if sys.argv[1] == "1":
    input()
http.server.HTTPServer(("127.0.0.1", 5173), Web).serve_forever()
PY
cat >"$T/browser" <<'PY'
#!/usr/bin/env python3
import time
at = time.time_ns()
import os, sys, urllib.request, urllib.parse
u = urllib.parse.urlsplit(sys.argv[1])
try:
    with urllib.request.urlopen(sys.argv[1], timeout=1) as response:
        ok = response.read() == b"remote" and (u.path in ("", "/") or u.query == "sample=42")
except OSError:
    ok = False
with open(os.environ["T"]+"/opened","w") as f:
    print(at, u.hostname, u.port, int(ok), int(u.path == "/demo" and u.query == "sample=42"), file=f)
PY
chmod 700 "$T/browser"
R new --json work >/dev/null
R run -s work --label web --shell=none --json -- python3 "$T/web" "$LATE" >/dev/null
bash "$ROOT/tests/xvfb.sh" -noreset -screen 0 1040x650x24 3>"$T/display" >"$T/x.log" 2>&1 & xp=$!
wait_for test -s "$T/display"
DISPLAY=:$(cat "$T/display")
export DISPLAY
xprop -root -f RESOURCE_MANAGER 8s -set RESOURCE_MANAGER "Xft.dpi: $DPI"
grep -q "Xft.dpi:.*$DPI" < <(xprop -root RESOURCE_MANAGER)
for module in "$ROOT"/python/{kittymux_*,tab_bar,window_title_bar}.py; do ln -s "$module" "$CFG/"; done
sed "s|@KITTYMUX_HOME@|$ROOT|g" "$ROOT/kittymux-keys.conf.tpl" >"$CFG/keys.conf"
cat >"$CFG/kitty.conf" <<CONF
allow_remote_control socket-only
listen_on unix:\${XDG_RUNTIME_DIR}/mykitty
include $ROOT/kittymux.conf
include keys.conf
shell_integration disabled
confirm_os_window_close 0
font_size 11
cursor_blink_interval 0
window_title_bar_min_windows 1
window_title_bar_align left
window_title_template {custom}
tab_bar_min_tabs 10
open_url_with $T/browser
CONF
if [ "$THEME" = light ]; then
    printf 'background #ffffff\nforeground #1f2328\nactive_tab_background #f6f8fa\nactive_tab_foreground #1f2328\n' >>"$CFG/kitty.conf"
else
    printf 'background #0d1116\nforeground #dce0e5\nactive_tab_background #0a0d13\nactive_tab_foreground #dce0e5\n' >>"$CFG/kitty.conf"
fi
# Only synthetic failures are intercepted. Real requests and browser launches stay in the namespaces.
mkdir "$T/bin"
export REAL_REX REAL_NOTIFY
REAL_REX=$(command -v rex)
REAL_NOTIFY=$(command -v notify-send || true)
cat >"$T/bin/rex" <<'SHIM'
#!/bin/sh
case " $* " in
    *" forward open "*)
        if [ -f "$T/fail" ]; then exit 1; fi
        if [ -f "$T/slow" ]; then exec sleep 15; fi ;;
esac
exec "$REAL_REX" "$@"
SHIM
cat >"$T/bin/notify-send" <<'SHIM'
#!/bin/sh
printf '%s\n' "$*" >>"$T/notices"
if [ -n "$OUT" ]; then exec "$REAL_NOTIFY" "$@"; fi
SHIM
chmod 700 "$T/bin/"*
export PATH=$T/bin:$PATH
if [ -n "$OUT" ]; then
    [ -n "$REAL_NOTIFY" ] || fail "pictures need notify-send"
    fg=$(awk '/^foreground /{print $2}' "$CFG/kitty.conf")
    bg=$(awk '/^active_tab_background /{print $2}' "$CFG/kitty.conf")
    cat >"$T/dunstrc" <<CONF
[global]
width = 380
origin = top-left
offset = (22, 94)
font = Sans 11
frame_width = 1
corner_radius = 8
[urgency_low]
background = "$bg"
foreground = "$fg"
frame_color = "$fg"
CONF
    dunst -config "$T/dunstrc" >"$T/dunst.log" 2>&1 & dp=$!
fi
cd "$HOME/web"
kitty -o linux_display_server=x11 --class kmx-ports sh -c 'echo http://localhost:5173/demo?sample=42; exec sleep 300' >"$T/kitty.log" 2>&1 & kp=$!
sock=unix:$RUN/mykitty-$kp
K() { kitty @ --to "$sock" "$@"; }
wait_for test -S "${sock#unix:}"
wid=$(timeout 20 xdotool search --sync --onlyvisible --class kmx-ports | head -1) && [ -n "$wid" ] || fail "kitty opened no window"
xdotool windowsize "$wid" 1040 650 windowfocus "$wid"
shot() {
    [ -n "$OUT" ] || return 0
    mkdir -p "$OUT"
    sleep .35
    import -window "$wid" "$OUT/$THEME-$DPI-$1.png"
}
has_link() { grep -q 'localhost:5173' < <(K get-text); }
click() {
    wait_for has_link
    : >"$T/opened"
    xdotool mousemove 95 "$((DPI * 29 / 96))" keydown ctrl keydown shift
    sleep .1
    start=$(date +%s%N)
    xdotool click 1 keyup shift keyup ctrl
    wait_for test -s "$T/opened"
    read -r at host port ok exact <"$T/opened"
    ms=$(((at - start) / 1000000))
    echo "$1: ${ms}ms, $host:$port, fetched=$ok"
    [ "$exact" = 1 ] || fail "lost the path or query"
    if [ "$1" = local ] || [ "$1" = local-rex ] || [ "$1" = off ]; then
        [ "$ok" = 0 ] && [ "$host" = localhost ] || fail "negative control"
    else
        [ "$ok" = 1 ] || fail "could not fetch through a forward"
        [ "$host" = "${2:-localhost}" ] || fail "wrong browser host"
    fi
}
attach() {
    KITTY_LISTEN_ON="$sock" KITTY_WINDOW_ID=1 "$ROOT/bin/kirx" rex open web -S "${1:-tunnel://127.0.0.1:8010}" --tab >/dev/null
    wait_for has_link
    sleep .35
    K ls | python3 "$ROOT/tests/check_rexattach.py"
}
if [ "$CONTROL" = local ]; then click first; exit 0; fi
click local
attach "unix://$T/local"
click local-rex
K close-window --match title:Rex
sleep .25
attach
if [ "$LATE" = 1 ]; then
    ! grep -q ':5173' "$STATE/panetitle-dump.json" || fail "port shown before listen"
    xdotool key Return
    for _ in {1..120}; do grep -q ':5173' "$STATE/panetitle-dump.json" && break; sleep .25; done
    grep -q ':5173' "$STATE/panetitle-dump.json" || fail "no ports_changed event"
    echo "header appeared after listen"
fi
touch "$STATE/rex-links-off"
if [ "$CONTROL" = off ]; then click first; exit 0; fi
click off
rm "$STATE/rex-links-off"
click first
[ "$port" = 5173 ] && [ "$ms" -lt 300 ] || fail "same port / first latency"
click reused
[ "$port" = 5173 ] && [ "$ms" -lt 100 ] || fail "reuse / repeat latency"
wait_for grep -q ':5173' "$STATE/panetitle-dump.json"
shot pane
# An IPv6-only Vite must never receive a probe connection or a browser request.
python3 - "$T" <<'DECOY' &
from pathlib import Path
import socket, sys
root = Path(sys.argv[1])
with socket.socket(socket.AF_INET6) as listener:
    listener.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
    listener.bind(("::1", 5173))
    listener.listen()
    (root / "decoy-ready").touch()
    listener.accept()
    (root / "wrong-host").touch()
DECOY
decoy=$!
wait_for test -e "$T/decoy-ready"
click decoy 127.0.0.1
[ ! -e "$T/wrong-host" ] || fail "decoy got a connection"
kill "$decoy"
wait "$decoy" || true
decoy=""
click restored
watch_forward() {
    supervisor=$(pgrep -P "$kp" -f 'kittymux_ports.py' | head -1)
    tunnel=$(pgrep -P "$supervisor" -x rex)
    [ "$(ss -Htln "sport = :$port" | awk '{print $4}')" = "127.0.0.1:$port" ] || fail "listener is not loopback only"
    [ "$(R forward ls -A -q | wc -l)" = 1 ] || fail "expected one tunnel"
    ! grep -arq 'sample=42' "$STATE" "$T/kitty.log" "/proc/$supervisor/cmdline" "/proc/$tunnel/cmdline" || fail "private link in argv"
}
gone() {
    [ ! -e "/proc/$supervisor" ] && [ ! -e "/proc/$tunnel" ] && [ -z "$(ss -Htln "sport = :$port")" ]
}
clean() {
    wait_for gone
    [ -z "$(R forward ls -A -q)" ] || fail "orphaned tunnel"
    echo "closed after $1"
}
modal() { K ls | grep -q kittymux_modal; }
no_modal() { ! modal; }
picture() { import -window "$wid" rgb:- | sha256sum; }
page() {   # open a page, then wait until it is up and three pictures in a row agree: its rows are in
    wait_for no_modal
    local rest now last="" same=0
    rest=$(picture)
    K kitten "$ROOT/python/modal-kit.py" "$1"
    wait_for modal
    for _ in {1..60}; do
        now=$(picture)
        if [ "$now" != "$rest" ] && [ "$now" = "$last" ]; then same=$((same + 1)); else same=0; fi
        [ "$same" -lt 2 ] || return 0
        last=$now
        sleep .12
    done
    fail "the $1 page never settled"
}
key() { xdotool key --clearmodifiers "$@"; }
watch_forward
K load-config
sleep .25
click reloaded
page palette
xdotool type --delay 20 localhost
shot palette
: >"$T/opened"
key Return
wait_for test -s "$T/opened"
grep -q 'localhost 5173 1' "$T/opened" || fail "palette port"
sleep .25
page forwards
shot forwards
xdotool windowsize "$wid" "$((310 * DPI / 96))" 500
shot narrow
xdotool windowsize "$wid" 1040 650
sleep .2
key Delete
clean Delete

# Real clicks must produce exactly one failure notice each, even across the second bind attempt.
for cause in fail slow; do
    : >"$T/notices"
    : >"$T/opened"
    touch "$T/$cause"
    xdotool mousemove 95 "$((DPI * 29 / 96))" keydown ctrl keydown shift
    sleep .1
    xdotool click 1 keyup shift keyup ctrl
    if [ "$cause" = slow ]; then
        wait_for grep -q 'Opening the forward' "$T/notices"
        if [ -n "$OUT" ]; then sleep .25; import -window root "$OUT/$THEME-$DPI-opening.png"; fi
        for _ in {1..80}; do grep -q 'timed out' "$T/notices" && break; sleep .1; done
        [ "$(grep -c 'Opening the forward' "$T/notices")" = 1 ] || fail "missing progress"
    else
        wait_for grep -q 'Check the Rex server' "$T/notices"
    fi
    sleep .3
    [ "$(grep -Ec 'timed out|Check the Rex server' "$T/notices")" = 1 ] || fail "failure notice count"
    ! grep -q 'demo\|sample' "$T/notices" || fail "private link in notice"
    [ ! -s "$T/opened" ] || fail "failed forward opened browser"
    [ "$(xdotool getwindowfocus)" = "$wid" ] || fail "notice moved focus"
    if [ -n "$OUT" ]; then import -window root "$OUT/$THEME-$DPI-notice-$cause.png"; fi
    if [ -n "$OUT" ]; then dunstctl close-all; fi
    rm "$T/$cause"
    echo "notice: $cause"
done
page forwards
shot empty
xdotool type --delay 30 5173
shot typed
: >"$T/opened"
key Return
wait_for test -s "$T/opened"
grep -q 'localhost 5173 1' "$T/opened" || fail "type a port"
watch_forward
pane_pid() { K ls | python3 -c 'import json,sys;print(next(w["pid"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if w["title"]=="Rex"))'; }
kill -9 "$(pane_pid)"
clean SIGKILL

python3 -m http.server 5173 --bind 127.0.0.1 >"$T/busy.log" 2>&1 & busy=$!
attach
click fallback
[ "$port" != 5173 ] || fail "busy port"
watch_forward
K close-window --match title:Rex
clean close
kill "$busy"
wait "$busy" || true
busy=""
attach
click again
watch_forward
# Drop only the viewer's control and data connections, leaving Rex and the tunnel client alive.
viewer=$(pane_pid)
readarray -t source_ports < <(ss -Htnp 'dport = :8010' | awk -v v="pid=$viewer," 'index($0,v){split($4,a,":"); print a[2]}')
[ "${#source_ports[@]}" = 2 ] || fail "missing viewer sockets"
for src in "${source_ports[@]}"; do ss -K "sport = :$src and dport = :8010" >/dev/null; done
clean disconnect
wait_for has_link
sleep .5
click reconnect
watch_forward
kill -9 "$kp"
wait "$kp" 2>/dev/null || true
kp=""
clean "kitty exit"
echo "PASS: remote localhost"
