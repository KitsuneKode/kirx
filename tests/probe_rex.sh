#!/usr/bin/env bash
# Exercise the real CLI and OSC 7501 follower on private Unix sockets.
# Optional OUT_DIR also runs the Xvfb palette and pixel-bar screenshot rigs.
set -eu
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
OUT=${1:-}
command -v rex >/dev/null || { echo "SKIP: rex not installed"; exit 0; }
T=$(mktemp -d /tmp/kmx-rex.XXXXXX)
PIDS=()
cleanup() {
    for pid in "${PIDS[@]}"; do kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; done
    rm -rf "$T"
}
trap cleanup EXIT
unset REX_SERVER REX_SESSION REX_BLOCK REX_CLIENT REX_CONFIG
export REX_AUTOSTART=0 REX_RUNTIME_DIR=$T/runtime XDG_RUNTIME_DIR=$T/xdg XDG_STATE_HOME=$T/state
export XDG_CONFIG_HOME=$T/config XDG_DATA_HOME=$T/data ZDOTDIR=$T/config PYTHONPATH=$ROOT/python
mkdir -m 700 "$REX_RUNTIME_DIR" "$XDG_RUNTIME_DIR" "$XDG_CONFIG_HOME"
export KITTYMUX_REX_ENDPOINT=unix://$T/local.sock REX_HOME=unix://$T/local.sock
start() {
    local name=$1
    rex server run --listen "unix://$T/$name.sock" --state-dir "$T/$name" --restore=false --no-fs >"$T/$name.log" 2>&1 &
    PIDS+=("$!")
    for _ in $(seq 40); do [ -S "$T/$name.sock" ] && return; sleep .1; done
    cat "$T/$name.log"
    return 1
}
rex_at() { rex --autostart=false -S "unix://$T/$1.sock" "${@:2}"; }
start local
ln -s "$T/local.sock" "$REX_RUNTIME_DIR/server.sock"
start remote
rex_at local hosts add studio "unix://$T/remote.sock" >/dev/null
rex_at local new --shell none --cwd "$T" calm-otter -- sh -c '
    printf "\033]7501;id=demo:state=blocked\007"
    while [ ! -e "$1" ]; do sleep .1; done
    printf "\033]7501;id=demo:state=clear\007"
    sleep 600
' sh "$T/clear" >/dev/null
rex_at remote new --shell none --cwd "$T" remote-build -- sh -c '
    printf "\033]7501;state=working\007"
    sleep 600
' >/dev/null

python3 - "$T" <<'PY'
import os
import sys
import time
from pathlib import Path
import kittymux_rex as R

R._RETRY = 0.4
feed = R.Feed()
p = Path(sys.argv[1])
def wait(check, message):
    end = time.monotonic() + 10
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.05)
    raise AssertionError(message)

def session(label, state):
    return next((s for host in feed.hosts() for s in host.sessions
                 if s.label == label and s.state == state and s.windows == s.blocks == 1), None)

try:
    wait(lambda: session("calm-otter", "waiting"), "initial status or local counts missing")
    wait(lambda: session("remote-build", "working"), "remote host or remote counts missing")
    (p / "clear").touch()
    wait(lambda: session("calm-otter", ""), "live status removal missing")
    status = R.server_summary()
    assert status.state == "Running" and status.instance and status.uptime()
    assert status.clients is not None
    assert R.server_action("stop", "different-instance"), "stop should reject a stale server instance"
    assert R.server_summary().instance == status.instance
    client = R.Client.discover()
    assert client.hosts()[0][1] == "studio"
    # The normal CLI discovers its configured home when no explicit endpoint is set.
    assert R.Client(client.binary).hosts()[0][1] == "studio"
finally:
    followers = (feed.local, *feed.followers)
    feed.close()
    feed.thread.join(5)
    for follower in followers:
        follower.thread.join(5)
        assert not follower.thread.is_alive()
PY
echo "  ok   local and remote snapshots, initial OSC status and live removal, settings summary and stale stop rejection"

if [ -n "$OUT" ]; then
    mkdir -p "$OUT"
    # Reintroduce a blocked session so the palette and the bar render a state mark.
    rex_at local new --shell none --cwd "$T" needs-review -- sh -c 'printf "\033]7501;state=blocked\007"; sleep 600' >/dev/null
    KMX_SHOT_SCENE=home KMX_SHOT_PXBAR=1 KMX_SHOT_CARDS=1 KMX_SHOT_GLASS=1 KMX_SHOT_REX_ROWS=3 \
        bash "$ROOT/tests/shot_bar.sh" dark "$OUT/rex-bar-dark.png" 22
    KMX_SHOT_SCENE=home KMX_SHOT_PXBAR=1 KMX_SHOT_CARDS=1 KMX_SHOT_GLASS=1 KMX_SHOT_REX_ROWS=3 \
        bash "$ROOT/tests/shot_bar.sh" light "$OUT/rex-bar-light.png" 8
    SMOKE_REX=1 SMOKE_THEME=dark SMOKE_SHOT="$OUT/rex-dark" bash "$ROOT/tests/smoke_palette.sh"
    SMOKE_REX=1 SMOKE_THEME=light SMOKE_SHOT="$OUT/rex-light" bash "$ROOT/tests/smoke_palette.sh"
fi

python3 - "$T" <<'PY'
import subprocess
import sys
import time
from pathlib import Path
import kittymux_rex as R

R._RETRY = 0.2
root = Path(sys.argv[1])
feed = R.Feed()
proc = None

def wait(check):
    end = time.monotonic() + 8
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(0.05)
    raise AssertionError("Rex did not reconnect")

try:
    wait(lambda: feed.hosts())
    original = R.server_summary()
    assert R.server_action("stop", original.instance) == ""
    wait(lambda: not feed.hosts())
    assert R.server_summary().state == "Stopped"
    # Restart in the same isolated location with restore disabled.
    with (root / "restart.log").open("w") as log:
        client = R.Client.discover()
        proc = subprocess.Popen(client.command("server", "run", "--listen", client.endpoint, "--state-dir",
                                               str(root / "restart"), "--restore=false", "--no-fs"),
                                env=client.env(), stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        host = wait(lambda: next((h for h in feed.hosts() if h.id == "local"), None))
        assert not host.sessions
        assert R.server_summary().instance != original.instance
finally:
    feed.close()
    if proc is not None:
        proc.terminate()
        proc.wait(timeout=5)
PY
# The Settings start command explicitly starts a persistent server despite
# auto-start being disabled. Give it another isolated endpoint and state root.
export KITTYMUX_REX_ENDPOINT=unix://$T/explicit.sock XDG_STATE_HOME=$T/explicit-state
python3 - <<'PY'
import kittymux_rex as R

assert R.server_summary().state == "Stopped"
try:
    error = R.server_action("start")
    assert not error, error
    status = R.server_summary()
    assert status.state == "Running" and status.instance
finally:
    live = R.server_summary()
    if live.instance:
        assert not R.server_action("stop", live.instance)
PY
echo "PASS: Rex CLI on throwaway sockets, OSC 7501, stop and reconnect"
