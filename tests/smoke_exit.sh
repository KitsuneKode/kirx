#!/usr/bin/env bash
# Nothing we draw may turn an exit into a crash. kitty resets cairo on its way out and aborts (a core dump, and a slow close) when
# a font is still in use, so every process that drew a picture has to let go first, whichever way it ends.
#   1. kitty itself, drawing the sidebar: quit, terminated, hung up, its last shell leaving
#   2. the card's own process, in a bare terminal: Escape, terminated, its terminal taken away
#   3. any process that drew text: at its end and on an error; control: one that keeps its fonts must abort, so the rig can see it
#   KMX_ROUNDS=3 bash tests/smoke_exit.sh      Needs Xvfb, kitty, python3 with cairo/pango/rsvg; else SKIP. No core dump is written.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb kitty python3 prlimit; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
python3 -c "import cairo, gi; gi.require_version('Pango', '1.0'); gi.require_version('Rsvg', '2.0')" 2>/dev/null || { echo "SKIP: cairo/pango/rsvg not installed"; exit 0; }
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-exit.XXXXXX"); XPID=""
. "$HOME_DIR/tests/others.sh"; others_before
cleanup() { local rc=$?; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; others_same || rc=1; exit "$rc"; }
trap cleanup EXIT
bash "$HOME_DIR/tests/xvfb.sh" -screen 0 1400x900x24 3>"$T/display" >/dev/null 2>&1 & XPID=$!
for _ in $(seq 100); do [ -s "$T/display" ] && break; sleep 0.1; done
[ -s "$T/display" ] || { echo "FAIL: no private display"; exit 1; }
DISP=:$(cat "$T/display")
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID \
  __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY="$DISP" prlimit --core=1:1 \
  python3 "$HOME_DIR/tests/exits.py" "${KMX_TREE:-$HOME_DIR}" "$T" "${KMX_ROUNDS:-3}"
