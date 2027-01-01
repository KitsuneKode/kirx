#!/usr/bin/env bash
# Closing a pane ends what ran in it, in a REAL private kitty, by the process table: a polite program at once; one that ignores the hangup,
# one that ignores everything, and their children after one second; two tabs share that second; a reload or a quit in the middle changes
# nothing. What was detached (setsid, nohup, disown) runs on and is listed, and `kirx left end` ends it. Another kitty's programs are never touched.
# The control is that other kitty, without kirX: after its close the stubborn program must still run, or this rig could not see one.
# Runs once without the user's systemd (the process tree only) and, where there is one, once with it (kitty's scope per pane).
# Ends only what it started. Needs Xvfb, kitty, python3; else SKIP.
set -u
unset HYPRLAND_INSTANCE_SIGNATURE
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-end.XXXXXX"); XPID=""
cleanup() { [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
for n in $(seq 241 280); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 900x600x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
bus=unix:path=/run/user/$(id -u)/bus
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do [ -S "$s" ] && kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null; done | tr '\n' ' '; }
before=$(others)
run() { mkdir -p "$T/$1"; env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID \
  __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY="$DISP" DBUS_SESSION_BUS_ADDRESS="$2" python3 "$HOME_DIR/tests/ending_rig.py" "$1" "$T/$1" || exit 1; }
run tree unix:path=/nonexistent & first=$!
second=""
if [ -S "${bus#unix:path=}" ]; then run scope "$bus" & second=$!; fi
bad=0; wait "$first" || bad=1; [ -z "$second" ] || wait "$second" || bad=1
[ "$bad" = 0 ] || { echo "FAIL: closing did not end what it should, or ended what it should not"; exit 1; }
[ "$(others)" = "$before" ] || { echo "FAIL: another kitty changed (before: $before after: $(others))"; exit 1; }
echo "PASS: closing ends what ran there, spares and lists what was detached$([ -n "$second" ] || echo " (no user systemd here: the scope was not tested)")"
