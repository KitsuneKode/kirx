#!/usr/bin/env bash
# `kirx screenshot` in a real kitty writes a valid PNG that only its owner can read.
# Needs Xvfb, kitty >= 0.49.2, ImageMagick (identify); else SKIP (or FAIL in CI).
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
missing() { if [ -n "${CI:-}" ]; then echo "FAIL: $1 not installed"; exit 1; else echo "SKIP: $1 not installed"; exit 0; fi; }
for dep in Xvfb kitty python3 identify; do command -v "$dep" >/dev/null 2>&1 || missing "$dep"; done
kitty --version | python3 -c 'import re,sys;v=tuple(map(int,re.search(r"(\d+)\.(\d+)\.(\d+)",sys.stdin.read()).groups()));sys.exit(0 if v>=(0,49,2) else 1)' \
    || { echo "SKIP: needs kitty >= 0.49.2"; exit 0; }
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-extras.XXXXXX"); CFG=$T/cfg STATE=$T/state SOCK=unix:$T/sock
export KITTY_CACHE_DIRECTORY=$T/cache    # not ~/.cache/kitty: a size remembered there (18860 px tall) broke the pixel bar
mkdir -p "$CFG" "$STATE" && chmod 700 "$STATE"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; [ -f "$T/k.log" ] && tail -5 "$T/k.log"; exit 1; }
for n in $(seq 161 199); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1200x800x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
ln -s "$HOME_DIR/python/kittymux_layout.py" "$CFG/"     # linked like an install: the shipped shaders are found next to the real file
printf 'allow_remote_control socket-only\ncursor_blink_interval 0\nenabled_layouts splits\nbackground #f0f0f0\nforeground #202020\ngeninclude %s/kittymux_layout.py\n' "$CFG" > "$CFG/kitty.conf"
printf 'layout splits\nlaunch sh -c "seq 1 30; exec sh"\nlaunch --location=vsplit sh -c "seq 100 130; exec sh"\n' > "$T/session"   # text to step back
export KITTYMUX_STATE=$STATE KITTYMUX_TARGET=$SOCK KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_NOTIFY=0
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY=$DISP \
  kitty -o linux_display_server=x11 --class kmx-extras --listen-on "$SOCK" --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
nwin() { kitty @ --to "$SOCK" ls 2>/dev/null | python3 -c 'import sys,json
try: print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))
except Exception: print(0)'; }
for _ in $(seq 240); do [ -S "$T/sock" ] && [ "$(nwin)" -ge 2 ] && break; sleep 0.25; done
[ -S "$T/sock" ] && [ "$(nwin)" -ge 2 ] || fail "kitty did not start with 2 panes"
# the bin/kittymux target check wants a socket named mykitty-<pid> or an explicit one owned by us: explicit is allowed
"$HOME_DIR/bin/kittymux" screenshot "$T/off.png" >/dev/null 2>&1 || fail "kittymux screenshot failed"
[ "$(stat -c %a "$T/off.png")" = 600 ] || fail "screenshot is not private (mode $(stat -c %a "$T/off.png"))"
identify "$T/off.png" >/dev/null 2>&1 || fail "screenshot is not a valid image"
echo "PASS: screenshots are private valid PNGs"
