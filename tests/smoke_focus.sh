#!/usr/bin/env bash
# Back / Forward / Reopen Closed Pane (Rex's), pressed as real keys in a real kitty: ctrl+alt+shift+comma walks back through the panes you were
# in (across tabs), ctrl+alt+shift+period forward again, and ctrl+alt+shift+backspace brings the pane you closed back, in its folder and its tab.
#   bash tests/smoke_focus.sh                        # expect: PASS
#   SMOKE_FOCUS_CONTROL=1 bash tests/smoke_focus.sh  # control, the three maps left out: expect FAIL
# Its own Xvfb, kitty, socket and state dir; it ends by checking that no other kitty was touched. Needs Xvfb, xdotool, kitty, python3; else SKIP.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-focus.XXXXXX"); CFG=$T/cfg STATE=$T/state SOCK=unix:$T/sock
mkdir -p "$CFG" "$STATE" "$T/one" "$T/two" "$T/three" && chmod 700 "$STATE"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
# tripwire: every OTHER kitty's window count, taken before this rig's kitty exists; checked on PASS and on FAIL alike
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty*; do [ -S "$s" ] && [ "$s" != "${SOCK#unix:}" ] && kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
tripwire() { [ "$(others)" = "$OTHERS_BEFORE" ] || { echo "FAIL: this rig changed the windows of ANOTHER kitty on this machine (before: $OTHERS_BEFORE after: $(others))"; return 1; }; }
fail() { echo "FAIL: $*"; [ -s "$STATE/tab_bar-error.log" ] && tail -20 "$STATE/tab_bar-error.log"; tripwire; exit 1; }
for n in $(seq 281 319); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1200x800x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
for f in "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
printf 'confirm_os_window_close 0\nallow_remote_control socket-only\ninclude %s/kittymux.conf\nwatcher %s/python/pane-state.py\ntab_bar_min_tabs 1\nenabled_layouts splits\n' \
  "$HOME_DIR" "$HOME_DIR" > "$CFG/kitty.conf"
if [ -z "${SMOKE_FOCUS_CONTROL:-}" ]; then          # the template's own lines, so the rig tests what ships
  grep -E '^map ctrl\+alt\+shift\+(comma|period|backspace) ' "$HOME_DIR/kittymux-keys.conf.tpl" | sed "s|@KITTYMUX_HOME@|$HOME_DIR|g" >> "$CFG/kitty.conf"
  [ "$(grep -c '^map ctrl+alt+shift+\(comma\|period\|backspace\) ' "$CFG/kitty.conf")" = 3 ] || fail "the template does not map the three chords"
fi
cat > "$T/session" <<S
new_tab alpha
layout splits
cd $T/one
launch --title one sh
cd $T/two
launch --location=vsplit --title two sh
new_tab bravo
cd $T/three
launch --title three sh
focus_tab 0
S
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY=$DISP \
  KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_STATE=$STATE KITTYMUX_SOCKET_DIRS=$T KITTYMUX_NOTIFY=0 \
  kitty -o linux_display_server=x11 --class kmx-focus --listen-on "$SOCK" --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 240); do [ -S "$T/sock" ] && break; sleep 0.25; done
[ -S "$T/sock" ] || fail "kitty never opened its control socket ($(tail -3 "$T/k.log" 2>/dev/null))"
X() { DISPLAY=$DISP xdotool "$@"; }
W=""; for _ in $(seq 80); do W=$(X search --class kmx-focus 2>/dev/null | head -1); [ -n "$W" ] && break; sleep 0.25; done
[ -n "$W" ] || fail "kitty's window never appeared"
X windowactivate --sync "$W" 2>/dev/null; X windowfocus --sync "$W" 2>/dev/null
RC() { kitty @ --to "$SOCK" "$@"; }
focused() { RC ls 2>/dev/null | python3 -c 'import sys,json
for o in json.load(sys.stdin):
    for t in o["tabs"]:
        for w in t["windows"]:
            if t["is_active"] and w["is_focused"]: print(w["title"]); raise SystemExit
print("")'; }
until_focused() { local i; for i in $(seq 40); do [ "$(focused)" = "$1" ] && return 0; sleep 0.125; done; [ "$(focused)" = "$1" ]; }
sleep 2                                            # the bar's first draw starts the scanner, which installs the history watchers
for t in one two three one; do RC focus-window --match "title:^$t\$" >/dev/null 2>&1; until_focused "$t" || fail "precondition: could not focus '$t'"; sleep 0.3; done
press() { X key --clearmodifiers "$1"; }
press ctrl+alt+shift+comma
until_focused three || fail "back from 'one' went to '$(focused)', not 'three' (another tab: the history crosses tabs)"
press ctrl+alt+shift+comma
until_focused two || fail "back again went to '$(focused)', not 'two'"
press ctrl+alt+shift+period
until_focused three || fail "forward went to '$(focused)', not back to 'three'"
echo "  ok   back and forward walk the panes you were in, across tabs (real key events)"
RC focus-window --match 'title:^two$' >/dev/null 2>&1; until_focused two || fail "precondition: could not focus 'two'"
RC close-window --match 'title:^two$' >/dev/null 2>&1
sleep 0.5
count() { RC ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"] if t["title"]=="alpha"))'; }
[ "$(count)" = 1 ] || fail "precondition: tab alpha should have one pane left after the close ($(count))"
press ctrl+alt+shift+BackSpace
for _ in $(seq 40); do [ "$(count)" = 2 ] && break; sleep 0.125; done
[ "$(count)" = 2 ] || fail "ctrl+alt+shift+backspace did not bring a pane back into tab alpha ($(count) panes)"
cwd=$(RC ls 2>/dev/null | python3 -c 'import sys,json
for o in json.load(sys.stdin):
    for t in o["tabs"]:
        if t["title"] == "alpha":
            print(" ".join(w["cwd"] for w in t["windows"] if w["title"] != "one"))')
[ "$cwd" = "$T/two" ] || fail "the reopened pane is in '$cwd', not the closed pane's folder '$T/two'"
echo "  ok   reopen brings the closed pane back in its tab and its folder"
tripwire || exit 1
echo "  ok   no other kitty on this machine was touched"
echo "PASS: back / forward / reopen closed pane (real key events)"
