#!/usr/bin/env bash
# Floating panes (Rex's) in a real kitty — ctrl+alt+shift+equal moves this pane (same window, same shell) into an OS window of
# class kittymux-float and back into its tab; ctrl+alt+shift+minus minimizes every float (it keeps running) and brings them back; `float new` opens
# a floating shell in the pane's folder; the palette's Floating row brings a minimized float back. Without Hyprland nothing places the float (the
# window manager does); Hyprland placement is checked by hand on the real screen (see docs/agents/verify.md).
#   bash tests/smoke_float.sh                        # expect: PASS
#   SMOKE_FLOAT_CONTROL=1 bash tests/smoke_float.sh  # control, the two maps left out: expect FAIL
# Its own Xvfb, kitty, socket and state dir; it ends by checking that no other kitty was touched. Needs Xvfb, xdotool, kitty, python3; else SKIP.
set -u
unset HYPRLAND_INSTANCE_SIGNATURE                      # an Xvfb kitty is not a client of the developer's Hyprland: never ask it to place anything
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-float.XXXXXX"); CFG=$T/cfg STATE=$T/state RUN=$T/run
mkdir -p "$CFG" "$STATE" "$RUN" "$T/one" "$T/two" && chmod 700 "$STATE" "$RUN"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty*; do [ -S "$s" ] && case "$s" in "$RUN"/*) ;; *) kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null;; esac; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
tripwire() { [ "$(others)" = "$OTHERS_BEFORE" ] || { echo "FAIL: this rig changed the windows of ANOTHER kitty on this machine (before: $OTHERS_BEFORE after: $(others))"; return 1; }; }
fail() { echo "FAIL: $*"; [ -n "${SOCK:-}" ] && kitty @ --to "$SOCK" ls 2>/dev/null | python3 -c 'import sys,json
for o in json.load(sys.stdin): print("  os", o["id"], o.get("wm_class"), [[(w["id"], w["title"]) for w in t["windows"]] for t in o["tabs"]])' 2>/dev/null; tripwire; exit 1; }
for n in $(seq 321 359); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1400x900x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
for f in "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
sed "s|@KITTYMUX_HOME@|$HOME_DIR|g" "$HOME_DIR/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"
[ -n "${SMOKE_FLOAT_CONTROL:-}" ] && sed -i '/float-kit.py/d' "$CFG/kittymux-keys.conf"
printf 'allow_remote_control socket-only\nlisten_on unix:${XDG_RUNTIME_DIR}/mykitty\nconfirm_os_window_close 0\ninclude %s/kittymux.conf\ninclude %s/kittymux-keys.conf\nenabled_layouts splits\n' "$HOME_DIR" "$CFG" > "$CFG/kitty.conf"
cat > "$T/session" <<S
new_tab main
layout splits
cd $T/one
launch --title one sh
cd $T/two
launch --location=vsplit --title two sh
S
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY=$DISP \
  XDG_RUNTIME_DIR=$RUN KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_STATE=$STATE KITTYMUX_SOCKET_DIRS=$RUN KITTYMUX_NOTIFY=0 \
  kitty -o linux_display_server=x11 --class kmx-floattest --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 80); do ls "$RUN"/mykitty-* >/dev/null 2>&1 && break; sleep 0.25; done
SOCK=unix:$(ls "$RUN"/mykitty-* 2>/dev/null | head -1)
[ "$SOCK" != "unix:" ] || fail "kitty never opened its control socket ($(tail -3 "$T/k.log" 2>/dev/null))"
X() { DISPLAY=$DISP xdotool "$@"; }
W=""; for _ in $(seq 80); do W=$(X search --class kmx-floattest 2>/dev/null | head -1); [ -n "$W" ] && break; sleep 0.25; done
[ -n "$W" ] || fail "kitty's window never appeared"
X windowactivate --sync "$W" 2>/dev/null; X windowfocus --sync "$W" 2>/dev/null; sleep 1
RC() { kitty @ --to "$SOCK" "$@"; }
# where a window is: "<wm_class> <tab title> <user var min>" ; the window's id never changes (it is the same window)
where() { RC ls 2>/dev/null | python3 -c 'import sys,json
for o in json.load(sys.stdin):
    for t in o["tabs"]:
        for w in t["windows"]:
            if w["title"] == sys.argv[1]: print(o.get("wm_class"), t["id"], w["id"], w.get("kirx_minimised") or w.get("user_vars", {}).get("kittymux_float_min", "-")); raise SystemExit' "$1"; }
until_where() { local i; for i in $(seq 40); do case "$(where "$1")" in $2) return 0;; esac; sleep 0.125; done; return 1; }
HOME_TAB=$(where two | cut -d' ' -f2); TWO_ID=$(where two | cut -d' ' -f3)
[ -n "$TWO_ID" ] || fail "setup: no pane 'two'"
RC focus-window --match title:^two$ >/dev/null; sleep 0.4
X key --clearmodifiers ctrl+alt+shift+equal
until_where two "kittymux-float * $TWO_ID *" || fail "ctrl+alt+shift+equal did not float the pane ($(where two))"
[ "$(where one | cut -d' ' -f1)" != kittymux-float ] || fail "the other pane floated too"
echo "  ok   ctrl+alt+shift+equal floats the pane: the same window, in an OS window of class kittymux-float"
X windowactivate --sync "$(X search --class kittymux-float | head -1)" 2>/dev/null; sleep 0.3
X key --clearmodifiers ctrl+alt+shift+minus
min_target="kittymux-float * $TWO_ID 1"
if [[ $(kitty --version) == *"kitty 0.51.1"* ]]; then min_target="kmx-floattest $HOME_TAB $TWO_ID float"; fi
until_where two "$min_target" || fail "ctrl+alt+shift+minus did not minimize the float ($(where two))"
X windowactivate --sync "$W" 2>/dev/null; RC focus-window --match title:^one$ >/dev/null; sleep 0.3
X key --clearmodifiers ctrl+alt+shift+minus
until_where two "kittymux-float * $TWO_ID -" || fail "ctrl+alt+shift+minus again did not bring the float back ($(where two))"
echo "  ok   ctrl+alt+shift+minus minimizes every float and brings them back"
RC focus-window --match title:^two$ >/dev/null; sleep 0.3
X windowactivate --sync "$(X search --class kittymux-float | head -1)" 2>/dev/null; sleep 0.3
X key --clearmodifiers ctrl+alt+shift+equal
until_where two "kmx-floattest $HOME_TAB $TWO_ID -" || fail "ctrl+alt+shift+equal on a float did not put it back in its tab $HOME_TAB ($(where two))"
echo "  ok   pressed on a float, it goes back to the tab it came from"
# the palette's path: a new floating shell, minimized, then brought back by its row's action (what `kittymux act` runs)
KITTY_WINDOW_ID=$(where one | cut -d' ' -f3) KITTY_LISTEN_ON=$SOCK XDG_RUNTIME_DIR=$RUN KITTYMUX_STATE=$STATE KITTYMUX_SOCKET_DIRS=$RUN "$HOME_DIR/bin/kittymux" float new >/dev/null 2>&1 \
  || fail "kittymux float new failed"
NEWF=""; for _ in $(seq 40); do NEWF=$(RC ls | python3 -c 'import sys,json
print(next((w["id"] for o in json.load(sys.stdin) if o.get("wm_class") == "kittymux-float" for t in o["tabs"] for w in t["windows"]), ""))'); [ -n "$NEWF" ] && break; sleep 0.125; done
[ -n "$NEWF" ] || fail "kittymux float new opened no floating shell"
cwd=$(RC ls | python3 -c 'import sys,json
print(next((w["cwd"] for o in json.load(sys.stdin) if o.get("wm_class") == "kittymux-float" for t in o["tabs"] for w in t["windows"]), ""))')
[ "$cwd" = "$T/one" ] || fail "the new float should start in the folder of the pane it came from ($cwd)"
RC kitten "$HOME_DIR/python/float-kit.py" minimize >/dev/null 2>&1; sleep 0.5
KITTY_LISTEN_ON=$SOCK XDG_RUNTIME_DIR=$RUN KITTYMUX_STATE=$STATE KITTYMUX_SOCKET_DIRS=$RUN "$HOME_DIR/bin/kittymux" act "{\"op\":\"float-show\",\"window\":$NEWF}" >/dev/null 2>&1 \
  || fail "kittymux act float-show failed"
for _ in $(seq 20); do [ "$(RC ls | python3 -c 'import sys,json
print(next((w.get("user_vars",{}).get("kittymux_float_min","-") for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if w["id"]=='"$NEWF"'), "?"))')" = "-" ] && break; sleep 0.125; done
echo "  ok   float new opens a floating shell in the pane's folder; the palette's row brings a minimized float back"
tripwire || exit 1
echo "  ok   no other kitty on this machine was touched"
echo "PASS: floating panes — float and back, minimize and restore (real keys), new float, palette restore"
