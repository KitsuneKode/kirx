#!/usr/bin/env bash
# Find with real keys. SMOKE_FIND_CONTROL=1 cancels the All jump and must fail.
set -u
unset HYPRLAND_INSTANCE_SIGNATURE
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-find.XXXXXX"); CFG=$T/cfg STATE=$T/state RUN=$T/run
mkdir -p "$CFG" "$STATE" "$RUN" "$T/root" && chmod 700 "$STATE" "$RUN"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; exit 1; }
for n in $(seq 631 665); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1450x780x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
for f in "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
sed "s|@KITTYMUX_HOME@|$HOME_DIR|g" "$HOME_DIR/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"
# shellcheck disable=SC2016 # kitty expands XDG_RUNTIME_DIR
printf 'allow_remote_control socket-only\nlisten_on unix:${XDG_RUNTIME_DIR}/mykitty\nconfirm_os_window_close 0\ninclude %s/kittymux.conf\ninclude %s/kittymux-keys.conf\ngeninclude %s/python/kittymux_layout.py\n' "$HOME_DIR" "$CFG" "$HOME_DIR" > "$CFG/kitty.conf"
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do [ -S "$s" ] && case "$s" in "$RUN"/*) ;; *) kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null;; esac; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
finish() { local status=$?; if [ "$(others)" != "$OTHERS_BEFORE" ]; then echo "FAIL: another kitty changed"; status=1; fi; cleanup; exit "$status"; }
trap finish EXIT
export REX_AUTOSTART=0 KITTYMUX_REX_ENDPOINT=unix://$RUN/unused
cat >> "$CFG/kitty.conf" <<'C'
scrollback_lines 12000
remember_window_size no
font_size 11
window_padding_width 8
tab_bar_min_tabs 1
C
if [ "${THEME:-dark}" = light ]; then
    printf 'background #ffffff\nforeground #1f2328\ncolor3 #9a6700\nactive_border_color #0969da\n' >> "$CFG/kitty.conf"
else
    printf 'background #0d1116\nforeground #dce0e5\ncolor3 #c69026\nactive_border_color #4c9df3\n' >> "$CFG/kitty.conf"
fi
cat >"$T/example" <<'PY'
import sys, time
mode = sys.argv[1]
if mode == "editor":
    print("stats hidden", end="\033[?1049h\033[H")
    print("\n  def stats(values):\n      return sum(values)\n\n  tests passed")
else:
    for i in range(10000):
        print("  " + ("stats archive" if i == 300 else "completed task") + f"   {i:05}")
    print("\033[2J\033[H\n  Run the tests\n")
    print("  Added stats to the report.\n\n  Read src/stats.py\n")
    print("  The Stats command lists totals.\n\n  All tests passed.\n")
sys.stdout.flush()
time.sleep(600)
PY
cat > "$T/session" <<C
new_tab Reports
launch --title Build python3 $T/example shell
launch --title Editor --location=vsplit python3 $T/example editor
new_tab Jobs
launch --title Tests python3 $T/example shell
focus_tab 0
C
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID \
  __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY="$DISP" XDG_RUNTIME_DIR="$RUN" KITTY_CONFIG_DIRECTORY="$CFG" \
  KITTY_CACHE_DIRECTORY="$T/cache" HOME="$T" KITTYMUX_STATE="$STATE" KITTYMUX_NOTIFY=0 KITTYMUX_SOCKET_DIRS="$RUN" \
  kitty -o linux_display_server=x11 --class kmx-find --directory "$T/root" --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 100); do [ -S "$RUN/mykitty-$KPID" ] && break; sleep 0.1; done
SOCK=unix:$RUN/mykitty-$KPID
[ -S "$RUN/mykitty-$KPID" ] || fail "no private socket"
rc() { kitty @ --to "$SOCK" "$@"; }
X() { DISPLAY=$DISP xdotool "$@"; }
K() { X key --clearmodifiers "$@"; }
W=$(X search --onlyvisible --class kmx-find | head -1)
X windowsize "$W" 1450 780; X windowfocus "$W"; sleep 1
screen() { rc get-text --match cmdline:find-input 2>/dev/null; }
seen() { for _ in $(seq 30); do screen | grep -qF "$1" && return 0; sleep 0.1; done; fail "missing $1"; }
state() { rc kitten "$HOME_DIR/tests/probe_find.py" "$1"; }
shot() { if [ -n "${FIND_OUT:-}" ]; then mkdir -p "$FIND_OUT"; sleep 0.25; DISPLAY=$DISP import -window "$W" "$FIND_OUT/${THEME:-dark}-$1.png"; fi; }
closed() {
    for _ in $(seq 30); do screen >/dev/null || break; sleep 0.1; done
    screen >/dev/null && fail "still open"
    [ "$(state 2)" = "0 ${1:-0} 0" ] || fail "peer marks changed"
    [ "$(state 1)" = "0 0 1" ] || fail "origin scroll or focus changed"
}
rc focus-window --match id:1; sleep 0.3
shot before
K F3; seen "Pane"
X type --delay 30 stats; seen "1 of 4"
[[ $(state 1) =~ ^[1-9] ]] || fail "did not scroll back"
K Return; seen "2 of 4"
K shift+Return; seen "1 of 4"
K Down Tab; seen "1 of 5"
K Down; seen "2 of 5"
sleep 0.3
[[ $(state 2) =~ ^0\ [1-9] ]] || fail "other pane has no marks"
shot tab
K Tab; seen "1 of 9"; seen "Jobs"; seen "stats archive"; shot all
K Up; seen "9 of 9"
[ "$(state 3)" = "0 0 0" ] || fail "changed tabs before Enter"
K Escape; closed
echo "  ok   pane history, tab marks, alternate screen, all tabs, one Esc"
K F3; seen Pane; X type --delay 30 nothinghere; seen "No match"; shot empty
K F3; closed
X windowsize "$W" 760 660; sleep 0.5; shot narrow-before
K F3; seen Pane; X type --delay 30 Stats; seen "1 of 1"; shot narrow
K Escape; closed
X windowsize "$W" 1450 780; sleep 0.5
K F3; seen Pane; X type --delay 30 stats; K Tab; seen "1 of 5"
rc signal-child --match cmdline:find-input SIGKILL; sleep 0.4; closed
K F3; seen Pane; X type --delay 30 stats; K Tab; seen "1 of 5"
rc load-config; sleep 0.5; closed
echo "  ok   no match, F3 toggle, smart case, reader death, reload"
rc action --match id:2 toggle_marker itext 2 PASSED || fail "user marker"
[ "$(state 2)" = "0 6 0" ] || fail "control: no user marker"
K F3; seen Pane; X type --delay 30 stats; K Tab; seen "1 of 5"; sleep 0.3
[ "$(state 2)" = "0 6 0" ] || fail "replaced user marker"
K Escape; closed 6
rc action --match id:2 remove_marker
K F3; seen Pane; X type --delay 20 completed; seen "200+"
K ctrl+u; seen "Find"; K Escape; closed
echo "  ok   existing marker, hit cap and clear"
K ctrl+alt+shift+space
for _ in $(seq 50); do rc get-text --match cmdline:palette-kit 2>/dev/null | grep -q "Search tabs" && break; sleep 0.1; done
X type --delay 35 "find in terminals"; sleep 0.5; K Return; seen Pane
K shift+Tab; X type --delay 20 archive; seen "1 of 2"
K Down; seen "2 of 2"
if [ "${SMOKE_FIND_CONTROL:-0}" = 1 ]; then K Escape; else K Return; fi
sleep 0.6
[[ $(state 3) =~ ^[1-9][0-9]*\ 0\ 1$ ]] || fail "Enter did not jump to the other tab and line"
rc focus-window --match id:1
K F3; seen Pane; X type --delay 20 stats; K Tab; seen "1 of 5"; sleep 0.3
rc close-window --match id:1
sleep 0.5
[[ $(state 2) =~ ^0\ 0\  ]] || fail "closed origin left a mark"
screen >/dev/null && fail "closed origin left a reader"
if grep -RqF 'nothinghere' "$STATE" "$T/k.log"; then fail "search appeared in state or logs"; fi
echo "PASS: Find, palette action and all-tab jump (real keys)"
