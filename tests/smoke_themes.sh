#!/usr/bin/env bash
# Theme picker card (`kittymux theme` / palette "Change theme") and live theme switching in a real kitty (socket-only, private state/socket):
# opens the Theme Picker card from the palette, filters to Light with tab, selects kirX Light, verifies kitty's live background changed to
# #f6f8fa and persisted in $STATE/theme.conf, resets cleanly, and verifies no other kitty was touched.
# Control: SMOKE_THEMES_CONTROL=1 skips selecting a theme and MUST FAIL. Needs Xvfb, xdotool, kitty >= 0.49, python3; else SKIP.
set -u
unset HYPRLAND_INSTANCE_SIGNATURE
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-themes.XXXXXX"); CFG=$T/cfg STATE=$T/state RUN=$T/run
mkdir -p "$CFG" "$STATE" "$RUN" && chmod 700 "$STATE" "$RUN"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; [ -s "$T/k.log" ] && tail -5 "$T/k.log"; exit 1; }
for n in $(seq 500 529); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1200x800x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
for f in "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
sed "s|@KITTYMUX_HOME@|$HOME_DIR|g" "$HOME_DIR/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"
printf 'allow_remote_control socket-only\nlisten_on unix:${XDG_RUNTIME_DIR}/mykitty\nconfirm_os_window_close 0\nbackground #111111\nforeground #eeeeee\ninclude %s/kittymux.conf\ninclude %s/kittymux-keys.conf\ngeninclude %s/python/kittymux_layout.py\n' "$HOME_DIR" "$CFG" "$HOME_DIR" > "$CFG/kitty.conf"
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do [ -S "$s" ] && case "$s" in "$RUN"/*) ;; *) kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null;; esac; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY="$DISP" XDG_RUNTIME_DIR="$RUN" KITTY_CONFIG_DIRECTORY="$CFG" KITTYMUX_STATE="$STATE" KITTYMUX_NOTIFY=0 KITTYMUX_PXBAR=0 KITTYMUX_SOCKET_DIRS="$RUN" \
  kitty -o linux_display_server=x11 --class kmx-themes sh >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 80); do ls "$RUN"/mykitty-* >/dev/null 2>&1 && break; sleep 0.25; done; sleep 2
SOCK=unix:$(ls "$RUN"/mykitty-* | head -1)
X() { DISPLAY=$DISP xdotool "$@"; }
K() { X key --clearmodifiers "$@"; }
W=$(X search --onlyvisible --class kmx-themes | head -1); X windowsize "$W" 1200 800; X windowfocus "$W" 2>/dev/null; sleep 0.6
screen() { kitty @ --to "$SOCK" get-text --match cmdline:palette-kit --extent screen 2>/dev/null; }
bg_color() { kitty @ --to "$SOCK" get-colors 2>/dev/null | awk '$1=="background"{print tolower($2); exit}'; }
[ "$(bg_color)" = "#111111" ] || fail "setup: initial background should be #111111 (got $(bg_color))"

# 1. Open palette -> Change theme -> Theme Picker card opens with colour swatches
K ctrl+alt+shift+space
for _ in $(seq 40); do screen | grep -q "Search tabs" && break; sleep 0.25; done
X type --delay 60 "change theme"; sleep 0.5; K Return
for _ in $(seq 40); do screen | grep -q "kirX Dark" && break; sleep 0.25; done      # the heading comes before its rows
screen | grep -q "Themes  " || fail "Change theme did not open the Theme Picker card"
screen | grep -q "kirX Dark" || fail "Theme Picker did not list kirX Dark"
echo "  ok   palette 'Change theme' opens the Theme Picker card"

# 2. Filter to kirX Light and apply it (unless control)
if [ "${SMOKE_THEMES_CONTROL:-0}" != "1" ]; then
  X type --delay 60 "kirx light"; sleep 0.5; K Return
else
  K Escape
fi
for _ in $(seq 30); do [ "$(bg_color)" = "#f6f8fa" ] && break; sleep 0.25; done
[ "$(bg_color)" = "#f6f8fa" ] || fail "live kitty background did not switch to kirX Light #f6f8fa (got $(bg_color))"
[ -f "$STATE/theme.conf" ] && grep -q "background #f6f8fa" "$STATE/theme.conf" || fail "theme.conf was not persisted in state dir"
echo "  ok   selecting kirX Light applied #f6f8fa live and persisted theme.conf"

# 3. Reset restores kitty.conf background #111111
KITTYMUX_STATE=$STATE XDG_RUNTIME_DIR=$RUN KITTYMUX_SOCKET_DIRS=$RUN "$HOME_DIR/bin/kittymux" theme reset >/dev/null || fail "kittymux theme reset failed"
for _ in $(seq 30); do [ "$(bg_color)" = "#111111" ] && break; sleep 0.25; done
[ "$(bg_color)" = "#111111" ] || fail "theme reset did not restore #111111 (got $(bg_color))"
[ ! -f "$STATE/theme.conf" ] || fail "theme.conf still exists after reset"
echo "  ok   kittymux theme reset restored kitty.conf colours"

[ "$(others)" = "$OTHERS_BEFORE" ] || fail "another kitty on this machine was touched ($OTHERS_BEFORE -> $(others))"
echo "  ok   no other kitty on this machine was touched"
echo "PASS: Theme Picker card, live colour switch, persistence, and reset (real kitty)"
