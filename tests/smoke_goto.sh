#!/usr/bin/env bash
# Go to Directory card (`kittymux goto` / palette "Go to Directory") in a real kitty (socket-only, private config/state/socket):
# opens Go to Directory from the palette, filters to a nested folder, drills in with Tab, presses Enter to `cd` the origin pane,
# verifies the shell's working directory changed to that folder, and checks no other kitty was touched.
# Control: SMOKE_GOTO_CONTROL=1 presses Esc instead of Enter and MUST FAIL. Needs Xvfb, xdotool, kitty >= 0.49, python3; else SKIP.
set -u
unset HYPRLAND_INSTANCE_SIGNATURE
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-goto.XXXXXX"); CFG=$T/cfg STATE=$T/state RUN=$T/run
mkdir -p "$CFG" "$STATE" "$RUN" "$T/root/nested-target/deep" && chmod 700 "$STATE" "$RUN"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; screen 2>/dev/null | grep -v "^ *$" | head -20; [ -s "$T/k.log" ] && tail -5 "$T/k.log"; exit 1; }
for n in $(seq 500 529); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1200x800x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
for f in "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
sed "s|@KITTYMUX_HOME@|$HOME_DIR|g" "$HOME_DIR/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"
printf 'allow_remote_control socket-only\nlisten_on unix:${XDG_RUNTIME_DIR}/mykitty\nconfirm_os_window_close 0\ninclude %s/kittymux.conf\ninclude %s/kittymux-keys.conf\ngeninclude %s/python/kittymux_layout.py\n' "$HOME_DIR" "$CFG" "$HOME_DIR" > "$CFG/kitty.conf"
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do [ -S "$s" ] && case "$s" in "$RUN"/*) ;; *) kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null;; esac; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY="$DISP" XDG_RUNTIME_DIR="$RUN" KITTY_CONFIG_DIRECTORY="$CFG" KITTYMUX_STATE="$STATE" KITTYMUX_NOTIFY=0 KITTYMUX_PXBAR=0 KITTYMUX_SOCKET_DIRS="$RUN" \
  kitty -o linux_display_server=x11 --class kmx-goto --directory "$T/root" sh >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 80); do ls "$RUN"/mykitty-* >/dev/null 2>&1 && break; sleep 0.25; done; sleep 2
SOCK=unix:$(ls "$RUN"/mykitty-* | head -1)
X() { DISPLAY=$DISP xdotool "$@"; }
K() { X key --clearmodifiers "$@"; }
W=$(X search --onlyvisible --class kmx-goto | head -1); X windowsize "$W" 1200 800; X windowfocus "$W" 2>/dev/null; sleep 0.6
screen() { kitty @ --to "$SOCK" get-text --match cmdline:palette-kit --extent screen 2>/dev/null; }
pane_cwd() { kitty @ --to "$SOCK" ls | python3 -c 'import sys,json; print(json.load(sys.stdin)[0]["tabs"][0]["windows"][0]["cwd"])'; }

K ctrl+alt+shift+space
for _ in $(seq 40); do screen | grep -q "Search tabs" && break; sleep 0.25; done
X type --delay 60 "go to directory"; sleep 0.5; K Return
for _ in $(seq 40); do screen | grep -q "nested-target" && break; sleep 0.25; done
screen | grep -q "nested-target" || fail "Go to Directory card did not list nested-target"
echo "  ok   palette 'Go to Directory' opens and lists subdirectories"

X type --delay 60 "nested-target"; sleep 0.4; K Tab
for _ in $(seq 30); do screen | grep -q "deep" && break; sleep 0.25; done
screen | grep -q "deep" || fail "Tab did not drill into nested-target"
echo "  ok   Tab drills into the highlighted directory"

X type --delay 60 "deep"; sleep 0.4
if [ "${SMOKE_GOTO_CONTROL:-0}" != "1" ]; then
  K Return
else
  K Escape
fi
for _ in $(seq 30); do [ "$(pane_cwd)" = "$T/root/nested-target/deep" ] && break; sleep 0.25; done
[ "$(pane_cwd)" = "$T/root/nested-target/deep" ] || fail "origin pane did not cd to deep (cwd=$(pane_cwd))"
echo "  ok   Enter cd'd the origin pane into nested-target/deep"

[ "$(others)" = "$OTHERS_BEFORE" ] || fail "another kitty on this machine was touched ($OTHERS_BEFORE -> $(others))"
echo "  ok   no other kitty on this machine was touched"
echo "PASS: Go to Directory card — open, filter, drill in with Tab, cd origin pane (real kitty)"
