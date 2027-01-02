#!/usr/bin/env bash
# Undo close, in a REAL private kitty, by the process table: a closed pane or tab goes on out of sight and comes back as the very same program,
# in the same place and size, also over a reload; when its time is up, when its OS window closes and when kitty quits it ends; the eleventh ends
# the oldest; off means off; whatever is kept is in the list. The control, in the same run: closed by `kitty @` the program is gone.
#   SMOKE_UNDO_CONTROL=1 bash tests/smoke_undo.sh  # the setting off from the start: expect FAIL
# Ends only what it started. Needs Xvfb, xdotool, kitty, python3; else SKIP.
set -u
unset HYPRLAND_INSTANCE_SIGNATURE
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-undo.XXXXXX"); XPID=""
cleanup() { [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
for n in $(seq 321 360); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 900x600x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do [ -S "$s" ] && kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null; done | tr '\n' ' '; }
before=$(others)
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa \
  LIBGL_ALWAYS_SOFTWARE=1 DISPLAY="$DISP" DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent python3 "$HOME_DIR/tests/undo_rig.py" tree "$T" \
  || { grep -v glfw "$T/kirx/log" | tail -25; echo "FAIL: what was closed did not come back as it was, or did not end when it should"; exit 1; }
[ "$(others)" = "$before" ] || { echo "FAIL: another kitty changed (before: $before after: $(others))"; exit 1; }
echo "PASS: undo close brings the same program back to the same place, and ends what nobody wants back"
