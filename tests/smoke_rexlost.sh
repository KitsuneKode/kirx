#!/usr/bin/env bash
# The line to a remote Rex server dies in silence under a real kitty pane, in a private network namespace. The pane must stay,
# say so, refuse what is typed, and come back by itself when the network does. KIRX_REX_ATTACH picks the client.
# KMX_TREE=an older checkout is the control: its pane closes, or says nothing. KMX_SHOTS=DIR keeps pictures, KMX_THEME=light.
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
    T=$(mktemp -d "${TMPDIR:-/tmp}/kirx-lost.XXXXXX")
    trap 'rm -rf -- "$T"' EXIT
    rc=0
    env -i PATH="$PATH" HOME="$T/home" T="$T" LANG=C.UTF-8 SHELL=/bin/sh TERM=xterm-kitty REX_AUTOSTART=0 DO_NOT_TRACK=1 TMPDIR="$T" \
        KIRX_REX_ATTACH="${KIRX_REX_ATTACH:-}" KMX_TREE="$ROOT" KMX_SHOTS="${KMX_SHOTS:-}" KMX_THEME="${KMX_THEME:-dark}" \
        unshare -Urn --pid --fork --mount-proc --kill-child bash "$HERE/smoke_rexlost.sh" inside || rc=$?
    after=$(others)
    [ "$before" = "$after" ] || { echo "FAIL: another kitty changed ($before to $after)"; exit 1; }
    exit "$rc"
fi
RUN=$T/run
mkdir -m700 "$RUN" "$T/config" "$HOME"
export XDG_RUNTIME_DIR=$RUN KITTYMUX_SOCKET_DIRS=$RUN KITTY_CACHE_DIRECTORY=$T/cache KITTY_CONFIG_DIRECTORY=$T/config KITTYMUX_STATE=$T/state
export LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa
far=tunnel://127.0.0.1:8010 there=http://192.0.2.2:8010
pids=()
cleanup() { for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; wait "$p" 2>/dev/null || true; done; }
trap cleanup EXIT
trap 'exit 143' TERM INT                          # the first process of a namespace ignores them otherwise
screen() { kitty @ --to "$SOCK" get-text 2>/dev/null; }
fail() { echo "FAIL: $*" >&2; screen | grep . | tail -5 >&2 || true; exit 1; }
now() { date +%s%N | cut -b1-13; }
until_ms() { # LIMIT_MS COMMAND...: prints how long it took
    local start limit=$1; start=$(now); shift
    until "$@" >/dev/null 2>&1; do
        (($(now) - start < limit)) || fail "nothing after $limit ms: $*"
        sleep .05
    done
    took=$(($(now) - start))
}
says() { grep -q -- "$1" < <(screen); }
silent() { ! says "$1"; }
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
until_ms 5000 test -s "$T/ready"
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
F() { rex --autostart=false --timeout=2s -S "$there" "$@"; }
SOCK=unix:/none
until_ms 5000 F ls
# The program writes down every key it is given, so a replayed one cannot hide.
F new --shell none calm-otter -- sh -c 'printf "first\nsecond\n\033[1mbold\033[0m \033[32mgreen\033[0m\n"; seq 1 40; echo at-the-top; stty -echo -icanon; exec cat >"$1"' _ "$T/typed" >/dev/null
"$HERE/xvfb.sh" -noreset -screen 0 900x420x24 3>"$T/display" >"$T/x.log" 2>&1 & pids+=("$!")
until_ms 5000 test -s "$T/display"
DISPLAY=:$(cat "$T/display")
export DISPLAY
[ "$KMX_THEME" = dark ] && colors=(-o background=#0d1117 -o foreground=#e6edf3) || colors=(-o background=#ffffff -o foreground=#1f2328)
kitty -o linux_display_server=x11 -o allow_remote_control=socket-only -o "listen_on=unix:$RUN/mykitty" -o confirm_os_window_close=0 \
    -o font_size=8 "${colors[@]}" --class kmx-lost "$ROOT/bin/kirx" rex attach -S "$far" calm-otter >"$T/kitty.log" 2>&1 & kp=$!; pids+=("$kp")
SOCK=unix:$RUN/mykitty-$kp
until_ms 8000 says at-the-top
win=$(timeout 20 xdotool search --sync --onlyvisible --class kmx-lost | head -1) && [ -n "$win" ] || fail "kitty opened no window"
xdotool windowfocus "$win"
key() { xdotool key --clearmodifiers "$@"; }
shot() { [ -z "$KMX_SHOTS" ] || { sleep .4; import -window "$win" "$KMX_SHOTS/$1.png"; }; }
history() { kitty @ --to "$SOCK" get-text --extent all | grep -c '^first$'; }
key a
until_ms 3000 grep -q a "$T/typed"
shot live

ip neigh replace 192.0.2.2 lladdr 02:00:00:00:00:01 dev here nud permanent       # packets leave, and nobody hears them
until_ms 36000 says "Connection lost."
((took > 15000)) || fail "gave up after only $took ms of silence"
echo "  ok   an idle pane noticed the silent line after $((took / 1000)) s, and kept its screen"
says at-the-top || fail "the last screen is gone"
shot lost
xdotool type --delay 5 'rm -rf build'
until_ms 2000 says "ot sent."
shot refused
ip link set here down
key ctrl+p
until_ms 2000 says "Not trying again."
shot paused
key ctrl+p
until_ms 30000 says "Trying again every 15 s."
ip neigh flush dev here
ip link set here up
until_ms 5000 silent "Trying"
echo "  ok   back ${took} ms after the network, in the middle of a 15 s pause"
until_ms 2000 says at-the-top
[ "$(history)" = 1 ] || fail "the history is there $(history) times"
key b
until_ms 3000 grep -q b "$T/typed"
[ "$(cat "$T/typed")" = ab ] || fail "the program was given '$(cat "$T/typed")', not 'ab'"
echo "  ok   nothing typed meanwhile reached the program, and the history is there once"
shot back

F kill calm-otter >/dev/null
until_ms 3000 says "Press Enter to close."
echo "PASS: a lost line keeps the pane, says so, and comes back"
