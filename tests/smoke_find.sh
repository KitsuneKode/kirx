#!/usr/bin/env bash
# Find with real keys. SMOKE_FIND_CONTROL=1 cancels the All jump and must fail.
set -u
unset HYPRLAND_INSTANCE_SIGNATURE
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3 import; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-find.XXXXXX"); CFG=$T/cfg STATE=$T/state RUN=$T/run
mkdir -p "$CFG" "$STATE" "$RUN" "$T/root" && chmod 700 "$STATE" "$RUN"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; tail -10 "$T/k.log"; exit 1; }
for n in $(seq 631 665); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
dpi=${KMX_DPI:-96}
wide=$((1450*dpi/96)); narrow=$((1020*dpi/96)); height=$((780*dpi/96))
Xvfb "$DISP" -noreset -dpi "$dpi" -screen 0 "${wide}x${height}x24" >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
if [ "$dpi" != 96 ]; then DISPLAY=$DISP xprop -root -f RESOURCE_MANAGER 8s -set RESOURCE_MANAGER "Xft.dpi: $dpi" || fail "DPI"; fi
mkdir -p "$T/data/fonts"
cp "$HOME_DIR/assets/kittymux-icons.ttf" "$T/data/fonts/"
for face in Inter NotoSansCJK; do
    [ ! -d "$HOME/.local/share/fonts/$face" ] || ln -s "$HOME/.local/share/fonts/$face" "$T/data/fonts/"
done
for f in "$HOME_DIR"/python/window_title_bar.py "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
sed "s|@KITTYMUX_HOME@|$HOME_DIR|g" "$HOME_DIR/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"
# shellcheck disable=SC2016 # kitty expands XDG_RUNTIME_DIR
printf 'allow_remote_control socket-only\nlisten_on unix:${XDG_RUNTIME_DIR}/mykitty\nconfirm_os_window_close 0\ninclude %s/kittymux.conf\ninclude %s/kittymux-keys.conf\ngeninclude %s/python/kittymux_layout.py\n' "$HOME_DIR" "$CFG" "$HOME_DIR" > "$CFG/kitty.conf"
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do [ -S "$s" ] && case "$s" in "$RUN"/*) ;; *) kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null;; esac; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
finish() { local status=$?; if [ "$(others)" != "$OTHERS_BEFORE" ]; then echo "FAIL: another kitty changed"; status=1; fi; cleanup; exit "$status"; }
trap finish EXIT
export REX_AUTOSTART=0 KITTYMUX_REX_ENDPOINT=unix://$RUN/unused
if [ "${FIND_CARDS:-0}" = 1 ]; then
    touch "$STATE/cards-on"
fi
cat >> "$CFG/kitty.conf" <<'C'
scrollback_lines 12000
remember_window_size no
font_family JetBrains Mono
font_size 11
cursor_blink_interval 0
tab_bar_edge left
window_title_bar_min_windows 1
window_title_bar_align left
window_padding_width 8
tab_bar_min_tabs 1
C
if [ "${THEME:-dark}" = light ]; then
    printf 'background #ffffff\nforeground #1f2328\ncolor3 #9a6700\ncolor4 #0969da\ncolor2 #1a7f37\ncolor8 #6e7781\nmark1_background #f5e5af\nmark1_foreground #1f2328\nactive_border_color #0969da\n' >> "$CFG/kitty.conf"
else
    printf 'background #0d1116\nforeground #dce0e5\ncolor3 #c69026\ncolor4 #79c0ff\ncolor2 #56d364\ncolor8 #8b949e\nmark1_background #574c23\nmark1_foreground #dce0e5\nactive_border_color #4c9df3\n' >> "$CFG/kitty.conf"
fi
cat >"$T/example" <<'PY'
import sys, time
from pathlib import Path
while not Path("ready").exists():
    time.sleep(.05)
mode = sys.argv[1]
if mode == "editor":
    print("stats hidden", end="\033[?1049h\033[H")
    print("\n  \033[1msrc/stats.py\033[m\n")
    print("  \033[90m 1  \033[34mdef\033[m median(values):")
    print("  \033[90m 2      \033[mitems = sorted(values)")
    print("  \033[90m 3      \033[mmid = len(items) // 2")
    print("  \033[90m 4      \033[34mreturn\033[m items[mid]\n")
    print("  \033[32m✓\033[m  8 tests passed")
else:
    for i in range(10000):
        label = "stats archive" if i == 300 else "completed task"
        print("  " + ("checkpoint" if 320 <= i < 323 else label) + f"   {i:05}")
    print("\033[2J\033[H\n  \033[1mClaude Code\033[m   \033[90m~/code/metrics\033[m\n")
    print("  \033[38;2;220;132;84m❯\033[m  Review the stats tests.\n")
    print("  \033[32m●\033[m \033[1mRead\033[m(\033[4msrc/stats.py\033[m)")
    print("    \033[2m└  42 lines\033[m\n")
    print("  \033[32m●\033[m \033[1mStats\033[m   \033[7m test \033[m   \033[48;5;24;38;5;231m 8 passed \033[m\n")
    print("    The \033[34mmedian\033[m test covers odd lists.")
    print("    Add an even-length case too.\n")
    print("    \033]8;;https://example.org\033\\Review notes\033]8;;\033\\   界  cafe\u0301\n")
# Report only how many mouse events the program received, never the input itself. \x01 is answered once all input before it was
# read; \x02 prints three more lines.
import os, tty
tty.setraw(0)
print("\033[?1000h\033[?1006h", end="", flush=True)
mouse = 0
received = set()
while data := os.read(0, 1024):
    received.update(data)
    if {4, 6, 14, 16} <= received:
        Path("received-" + mode).touch()
    mouse += data.count(b"\033[<")
    Path("mouse-" + mode).write_text(str(mouse))
    for _ in range(data.count(b"\x01")):
        Path("read-" + mode).touch()
    if b"\x03" in data:
        print("\033[999;1H\r\ncheckpoint", end="", flush=True)
    for _ in range(data.count(b"\x02")):
        print("\033[999;1H\r\nlate one\r\nlate two\r\nlate three", end="", flush=True)
PY
cat > "$T/session" <<C
new_tab Reports
launch --title "Review the median tests" python3 $T/example claude
launch --title nvim --location=vsplit python3 $T/example editor
new_tab Jobs
launch --title Tests python3 $T/example codex
focus_tab 0
C
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID \
  __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY="$DISP" XDG_RUNTIME_DIR="$RUN" KITTY_CONFIG_DIRECTORY="$CFG" \
  KITTY_CACHE_DIRECTORY="$T/cache" LP_NUM_THREADS=2 XDG_DATA_HOME="$T/data" HOME="$T" KITTYMUX_STATE="$STATE" KITTYMUX_NOTIFY=0 KITTYMUX_SOCKET_DIRS="$RUN" \
  kitty -o linux_display_server=x11 --class kmx-find --directory "$T/root" --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 100); do [ -S "$RUN/mykitty-$KPID" ] && break; sleep 0.1; done
SOCK=unix:$RUN/mykitty-$KPID
[ -S "$RUN/mykitty-$KPID" ] || fail "no private socket"
rc() { kitty @ --to "$SOCK" "$@"; }
click() { X mousemove --window "$W" "$1" "$2" click 1; }
X() { DISPLAY=$DISP xdotool "$@"; }
K() { X key --clearmodifiers "$@"; }
for _ in $(seq 100); do [ "$(rc kitten "$HOME_DIR/tests/settled.py" 2>/dev/null)" = yes ] && break; sleep 0.2; done
W=$(X search --onlyvisible --class kmx-find | head -1)
X windowsize "$W" "$wide" "$height"; X windowfocus "$W"
screen() { rc get-text --match cmdline:find-input 2>/dev/null; }
state() { rc kitten "$HOME_DIR/tests/probe_find.py" "$1"; }
seen() {
    local v
    for _ in $(seq 40); do v=$(state view); [[ $v == *"$1"* ]] && return 0; sleep 0.1; done
    fail "missing $1 ($v)"
}
shot() {
    local path=$T/$1.png
    sleep 0.2
    DISPLAY=$DISP import -window "$W" "$path" || fail screenshot
    if [ -n "${FIND_OUT:-}" ]; then
        mkdir -p "$FIND_OUT"
        cp "$path" "$FIND_OUT/${THEME:-dark}-$dpi-$mode-$1.png"
    fi
}
until_true() { for _ in $(seq 60); do "$@" && return 0; sleep 0.1; done; return 1; }
all_read() { [ -e "$T/root/read-claude" ] && [ -e "$T/root/read-editor" ] && [ -e "$T/root/read-codex" ]; }
clicks() {   # mouse events all three programs have received, once each has read everything sent to it so far
    rm -f "$T"/root/read-*
    rc send-text --match "id:1 or id:2 or id:3" '\x01'
    until_true all_read || return 1
    python3 -c 'import sys; print(sum(int(open(p).read() or 0) for p in sys.argv[1:]))' "$T"/root/mouse-*
}
clicked() { [ "$(clicks)" -gt "$1" ]; }
shown() { state shown; }
jumped() { [[ $(state 3) =~ ^[1-9][0-9]*\ 0\ 1$ ]]; }
scene() {
    local size=$1
    shot "$size-before"
    K ctrl+shift+slash; seen "0 empty"
    local actual
    actual=$(state view | cut -d' ' -f1)
    if [ -n "${CI:-}${FIND_OUT:-}" ] && [ "$actual" != "$mode" ]; then fail "expected $mode but got $actual"; fi
    if [ "${FIND_CARDS:-0}" = 1 ]; then
        [ "$(state card)" = inside ] || fail "field outside card"
    fi
    shot "$size-open"
    python3 - "$T/$size" "$(state view)" <<'PY' || fail "empty field changed the terminal"
import sys
from PIL import Image, ImageChops
path, view = sys.argv[1:]
before, opened = (Image.open(path+"-"+suffix+".png").convert("RGB") for suffix in ("before","open"))
box = tuple(map(int, view.split()[-4:]))
diff = ImageChops.difference(before, opened)
assert diff.getbbox(), "field did not appear"
# Allow a single quantization step when kitty switches to layered GPU rendering.
diff.paste(0, box)
diff = diff.point(lambda c: c if c > 1 else 0)
assert not diff.getbbox(), f"outside Find changed at {diff.getbbox()}"
PY
    X type --delay 20 stats; seen "1 of 4"; K Return; seen "2 of 4"; shot "$size-pane"
    K Tab; seen "1 of 5"; K Down; seen "2 of 5"; shot "$size-tab"
    K Tab; seen "1 of 9"; shot "$size-all"
    K Tab ctrl+u; X type --delay 15 nothinghere; seen "No match"; shot "$size-empty"
    K Escape; closed
}
closed() {
    for _ in $(seq 30); do screen >/dev/null || break; sleep 0.1; done
    screen >/dev/null && fail "still open"
    [ "$(state 2)" = "0 ${1:-0} 0" ] || fail "peer marks changed"
    [ "$(state 1)" = "0 0 1" ] || fail "origin scroll or focus changed"
}
# A page is frozen when Find opens. Wait for actual geometry before
# releasing the writers, then for the last line AND the scrollback.
wide_ready() {
    local left top right cw ch
    read -r left top right cw ch < <(state geometry) || return 1
    (( right > wide / 2 && right - left >= 40 * cw ))
}
fixture_ready() { [[ "$(state fixture)" == "1+3 0+1 1+3" ]]; }
until_true wide_ready || fail "wide layout never reached the pane"
touch "$T/root/ready"
rc focus-window --match id:1
until_true fixture_ready || fail "incomplete PTY fixture: archive+screen counts $(state fixture)"
echo "  ok   display and all three PTYs ready"
mode=drawn
[ "${KITTYMUX_NO_PIXELS:-0}" != 1 ] || mode=cells
for ((i=1; i<${FIND_REPEATS:-1}; i++)); do
    K ctrl+shift+slash; seen "0 empty"
    X type --delay 20 stats; seen "1 of 4"
    K Escape; closed
    echo "  ok   repeated first search $i"
done
K ctrl+d ctrl+f ctrl+n ctrl+p
until_true test -e "$T/root/received-claude" || fail "plain Ctrl keys did not reach the program"
K ctrl+shift+f; seen "0 empty"
X type --delay 25 stats; seen "1 of 4"
K Tab; seen "1 of 5"; K Tab; seen "1 of 9"
K ctrl+shift+f; closed
echo "  ok   Ctrl+Shift+F searches history, panes and tabs, then closes"
# Find has a different reader. Changing cards must retire it before opening the next one.
palette_open() { rc ls | grep -Eq '"kittymux_modal_kind": *"palette"'; }
K ctrl+shift+f; seen "0 empty"; K ctrl+shift+p
until_true palette_open || fail "Find to palette"
[ "$(state view)" = closed ] || fail "Find still open behind palette"
K ctrl+shift+f; seen "0 empty"
rc get-text --match cmdline:palette-kit >/dev/null 2>&1 && fail "palette still open behind Find"
K ctrl+shift+f; closed
echo "  ok   Find and palette replace one another"
scene wide
X windowsize "$W" "$narrow" "$height"; sleep 0.6
scene narrow
X windowsize "$W" "$wide" "$height"; sleep 0.6
if [ "${FIND_SHOTS_ONLY:-0}" = 1 ]; then echo "PASS: $mode, $dpi dpi"; exit 0; fi
K ctrl+shift+slash; seen "0 empty"
X type --delay 30 stats; seen "1 of 4"
[[ $(state 1) =~ ^[1-9] ]] || fail "did not scroll back"
K Return; seen "2 of 4"
K shift+Return; seen "1 of 4"
K Down Tab; seen "1 of 5"
K Down; seen "2 of 5"
sleep 0.3
[[ $(state 2) =~ ^0\ [1-9] ]] || fail "other pane has no marks"
K Tab; seen "1 of 9"
K Up; seen "9 of 9"
[ "$(state 3)" = "0 0 0" ] || fail "changed tabs before Enter"
K Escape; closed
echo "  ok   pane history, tab marks, alternate screen, all tabs, one Esc"
K ctrl+shift+slash; seen "0 empty"; X type --delay 30 nothinghere; seen "No match"
K ctrl+shift+slash; closed
K ctrl+shift+slash; seen "0 empty"; X type --delay 30 Stats; seen "1 of 1"
K Escape; closed
K ctrl+shift+slash; seen "0 empty"; X type --delay 30 stats; K Tab; seen "1 of 5"
rc signal-child --match cmdline:find-input SIGKILL; sleep 0.4; closed
K ctrl+shift+slash; seen "0 empty"; X type --delay 30 stats; K Tab; seen "1 of 5"
rc load-config; sleep 0.5; closed
echo "  ok   no match, Find toggle, smart case, reader death, reload"
# New lines while Find is open: a scrolled-back pane returns to the text it showed, one at the bottom to the newest.
rc scroll-window --match id:1 40-; sleep 0.3
before=$(shown); K ctrl+shift+slash; seen "0 empty"; X type --delay 30 archive; seen "1 of 1"
rc send-text --match id:1 '\x02'; clicks >/dev/null || fail "the program did not print"
K Escape; until_true eval '! screen >/dev/null'; sleep 0.2
[ "$(shown)" = "$before" ] || fail "new output moved the view that Find restored"
[ "$(state 1)" = "43 0 1" ] || fail "expected the view 43 lines up, got $(state 1)"
rc scroll-window --match id:1 end
K ctrl+shift+slash; seen "0 empty"; X type --delay 30 archive; seen "1 of 1"
rc send-text --match id:1 '\x02'; clicks >/dev/null || fail "the program did not print"
K Escape; closed
# The same query over a deliberate three-then-four delivery. An open
# snapshot must stay put. Reopening must see everything already in kitty.
K ctrl+shift+slash; seen "0 empty"
rc send-text --match id:1 '\x03'
has_checkpoint() { rc get-text --match id:1 | grep -q checkpoint; }
until_true has_checkpoint || fail "late checkpoint never reached the screen"
X type --delay 20 checkpoint; seen "1 of 3"
K Escape; closed
K ctrl+shift+slash; seen "0 empty"
X type --delay 20 checkpoint; seen "1 of 4"
K Escape; closed
echo "  ok   new output stays out of the open snapshot and appears on reopen"
rc create-marker --match id:2 itext 2 PASSED || fail "user marker"
[ "$(state 2)" = "0 6 0" ] || fail "control: no user marker"
K ctrl+shift+slash; seen "0 empty"; X type --delay 30 stats; K Tab; seen "1 of 5"; sleep 0.3
[ "$(state 2)" = "0 6 0" ] || fail "replaced user marker"
K Escape; closed 6
rc remove-marker --match id:2
K ctrl+shift+slash; seen "0 empty"; X type --delay 20 completed; seen "200+"
K ctrl+u; seen "0 empty"; K Escape; closed
echo "  ok   existing marker, hit cap and clear"
# Click the visible labels and the second tab's row. Check the actual
# program can see pointer events before and after the overlay owns them.
read -r left top right cw ch < <(state geometry)
n=$(clicks) || fail "a program stopped reading"
click "$((left+12))" "$((top+ch*5))"
until_true clicked "$n" || fail "control: terminal did not receive mouse input"
n=$(clicks)
K ctrl+shift+slash; seen "0 empty"
X type --delay 25 archive; seen "1 of 1"
if [ "$mode" = drawn ]; then
    step=$((46*dpi/96))
    cy=$((top+step/2)); last=$((right-step*3/4))
    result=$((top+step*140/46))
else
    step=$((5*cw)); cy=$((top+ch/2)); last=$((right-2*cw))
    result=$((top+ch*5+ch/2))
fi
click "$((last-step))" "$cy"; seen "1 1 of 1"
click "$((last-step*2))" "$cy"; seen "0 1 of 1"
click "$last" "$cy"; seen "2 1 of 2"
click "$((right-10*cw))" "$result"
until_true jumped || fail "result click did not jump"
rc scroll-window --match id:3 end
rc focus-window --match id:1
K ctrl+shift+slash; seen "0 empty"
click "$((left+12))" "$((top+ch*5))"; closed
K ctrl+shift+slash; seen "0 empty"
click "$((wide-80))" "$((height/2))"; closed
[ "$(clicks)" = "$n" ] || fail "click leaked through Find"
click "$((left+12))" "$((top+ch*5))"
until_true clicked "$n" || fail "mouse still captured"
echo "  ok   scope clicks, result jump, outside dismissal, no mouse input leaked"
K ctrl+alt+shift+space
for _ in $(seq 50); do rc get-text --match cmdline:palette-kit 2>/dev/null | grep -q "Search tabs" && break; sleep 0.1; done
X type --delay 35 "find in terminals"; sleep 0.5; shot palette; K Return; seen "0 empty"
K shift+Tab; X type --delay 20 archive; seen "1 of 2"
K Down; seen "2 of 2"
if [ "${SMOKE_FIND_CONTROL:-0}" = 1 ]; then K Escape; else K Return; fi
until_true jumped || fail "Enter did not jump to the other tab and line"
rc focus-window --match id:1
K ctrl+shift+slash; seen "0 empty"; X type --delay 20 stats; K Tab; seen "1 of 5"; sleep 0.3
rc close-window --match id:1
sleep 0.5
[[ $(state 2) =~ ^0\ 0\  ]] || fail "closed origin left a mark"
screen >/dev/null && fail "closed origin left a reader"
if grep -q "Pending mode change" "$T/k.log"; then fail "unbalanced synchronized updates"; fi
if grep -RqF 'nothinghere' "$STATE" "$T/k.log"; then fail "search appeared in state or logs"; fi
echo "PASS: Find, palette action and all-tab jump (real keys)"
