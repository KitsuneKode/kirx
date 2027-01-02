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
# shellcheck source=tests/others.sh
source "$HOME_DIR/tests/others.sh"
others_before
cleanup() { [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; others_same || exit 1; }
trap cleanup EXIT
bash "$HOME_DIR/tests/xvfb.sh" -noreset -screen 0 900x600x24 3>"$T/display" >/dev/null 2>&1 & XPID=$!
for _ in $(seq 60); do [ -s "$T/display" ] && break; sleep .1; done
[ -s "$T/display" ] || { echo "SKIP: Xvfb would not start"; exit 0; }
DISP=:$(cat "$T/display")
rig=undo_rig
if [[ ${1:-} == actions ]]; then rig=close_actions; fi
if [[ ${1:-} == windows ]]; then rig=rail_windows; fi
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa \
  LIBGL_ALWAYS_SOFTWARE=1 DISPLAY="$DISP" DBUS_SESSION_BUS_ADDRESS=unix:path=/nonexistent python3 "$HOME_DIR/tests/$rig.py" tree "$T" "${@:2}" \
  || { grep -Eh "Fatal Python|File .*\.py|Segmentation|Traceback|Error:" "$T"/*/log | tail -45; echo "FAIL: $rig"; exit 1; }
if [[ $rig == rail_windows ]]; then echo "PASS: every window's rail fits it, whatever the others' fonts"
else echo "PASS: undo close brings the same program back to the same place, and ends what nobody wants back"; fi
