#!/usr/bin/env bash
# ctrl+alt+/ with REAL key events: it opens the card on its shortcuts page, the chord again or ONE Esc closes it (it used to need
# several), typing filters, PgDn moves. Needs Xvfb, xdotool, kitty.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-keys.XXXXXX"); CFG=$T/cfg STATE=$T/state SOCK=unix:$T/sock
mkdir -p "$CFG" "$STATE" && chmod 700 "$STATE"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; exit 1; }
for n in $(seq 161 199); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1200x800x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
sed "s|@KITTYMUX_HOME@|$HOME_DIR|g" "$HOME_DIR/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"
printf 'allow_remote_control socket-only\ninclude %s/kittymux-keys.conf\n' "$CFG" > "$CFG/kitty.conf"
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY=$DISP \
  KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_STATE=$STATE KITTYMUX_PXBAR=0 KITTYMUX_NOTIFY=0 \
  kitty -o linux_display_server=x11 --class kmx-keys --listen-on "$SOCK" >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 240); do [ -S "$T/sock" ] && break; sleep 0.25; done; sleep 2
X() { DISPLAY=$DISP xdotool "$@"; }
W=$(X search --onlyvisible --class kmx-keys | head -1); X windowfocus "$W" 2>/dev/null; sleep 0.5
nwin() { kitty @ --to "$SOCK" ls | python3 -c 'import sys,json;print(sum(len(t["windows"]) for t in json.load(sys.stdin)[0]["tabs"]))'; }
screen() { kitty @ --to "$SOCK" get-text --match cmdline:palette-kit --extent screen 2>/dev/null; }
seen() { for _ in $(seq 32); do screen | grep -q -- "$1" && return 0; sleep 0.25; done; return 1; }
closed() { for _ in $(seq 24); do [ "$(nwin)" = "$base" ] && return 0; sleep 0.25; done; return 1; }
K() { X key --clearmodifiers "$@"; }
base=$(nwin)
K ctrl+alt+slash; seen "Keys  " || fail "ctrl+alt+/ did not open the shortcuts ($(screen | grep -v "^ *$" | tail -24))"
seen "Go to the next agent that needs you" || fail "the list has no shortcuts"
echo "  ok   ctrl+alt+/ opens the card on the shortcuts"
K ctrl+alt+slash; closed || fail "the chord again should close the card, not stack one ($(nwin) windows, $base before)"
echo "  ok   the chord again closes it"
K ctrl+alt+slash; seen "Keys  " || fail "it did not open again"
first=$(screen | md5sum); for _ in 1 2 3 4 5 6 7 8; do K Next; done; for _ in $(seq 12); do [ "$(screen | md5sum)" != "$first" ] && break; sleep 0.25; done
[ "$(screen | md5sum)" != "$first" ] || fail "PgDn did not move the list"
X type --delay 60 "sidebar"; sleep 0.5
screen | grep -qi "sidebar" || fail "the filter lost its own word"
echo "  ok   PgDn moves, typing filters"
K Escape; closed || fail "one Esc with text in the field should close the card"
echo "PASS: ctrl+alt+/ opens the shortcuts in the one card; the chord or one Esc closes it; typing filters"
