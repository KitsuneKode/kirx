#!/usr/bin/env bash
# The pixel tab bar (pxbar switch) in a real kitty: the picture is up, a click on a row activates the tab DRAWN there (the
# picture's rows don't line up with kitty's cells), the empty space under the rows activates nothing, the close cross closes a
# plain tab, and a busy agent's cross asks first (a second click closes). Clicks wobble, as hands do (tests/smoke_click.sh).
# Its own Xvfb, kitty, socket and state dir; it ends by checking that no other kitty was touched. Needs Xvfb, xdotool, kitty,
# python3 with cairo/pango/rsvg (gi); else SKIP.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
python3 -c "import cairo, gi; gi.require_version('Pango', '1.0'); gi.require_version('Rsvg', '2.0')" 2>/dev/null || { echo "SKIP: cairo/pango/rsvg not installed"; exit 0; }
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-pxbar.XXXXXX"); CFG=$T/cfg STATE=$T/state SOCK=unix:$T/sock
export KITTY_CACHE_DIRECTORY=$T/cache    # not ~/.cache/kitty: a size remembered there (18860 px tall) broke the pixel bar
mkdir -p "$CFG" "$STATE" "$T/work" && chmod 700 "$STATE"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
# tripwire: every OTHER kitty's window count, taken before this rig's kitty exists; checked on PASS and on FAIL alike
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty*; do [ -S "$s" ] && [ "$s" != "${SOCK#unix:}" ] && kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json
try: print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))
except Exception: print("?")'; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
tripwire() { [ "$(others)" = "$OTHERS_BEFORE" ] || { echo "FAIL: this rig changed the windows of ANOTHER kitty on this machine (before: $OTHERS_BEFORE after: $(others))"; return 1; }; }
fail() { echo "FAIL: $*"; [ -s "$STATE/tab_bar-error.log" ] && tail -20 "$STATE/tab_bar-error.log"; tripwire; exit 1; }
for n in $(seq 201 239); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1400x900x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
for f in "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
printf 'window_padding_width 10\nconfirm_os_window_close 0\nallow_remote_control socket-only\ninclude %s/kittymux.conf\nwatcher %s/python/pane-state.py\ntab_bar_edge left\ntab_bar_min_tabs 1\ngeninclude %s/python/kittymux_layout.py\n' \
  "$HOME_DIR" "$HOME_DIR" "$HOME_DIR" > "$CFG/kitty.conf"
cat > "$T/session" <<S
new_tab alpha
cd $T/work
launch sh
new_tab bravo
cd $T/work
launch sh
new_tab agent
cd $T/work
launch bash -c 'printf "· Pondering… (12s · ↓ 1.2k tokens)\n"; exec -a claude sleep 86400'
new_tab delta
cd $T/work
launch sh
new_tab echo
cd $T/work
launch sh
focus_tab 0
S
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY=$DISP \
  KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_STATE=$STATE KITTYMUX_SOCKET_DIRS=$T KITTYMUX_NOTIFY=0 KITTYMUX_PXBAR=on \
  kitty -o linux_display_server=x11 --class kmx-pxbar --listen-on "$SOCK" --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 240); do [ -S "$T/sock" ] && break; sleep 0.25; done
[ -S "$T/sock" ] || fail "kitty never opened its control socket ($(tail -3 "$T/k.log" 2>/dev/null))"
X() { DISPLAY=$DISP xdotool "$@"; }
W=""; for _ in $(seq 80); do W=$(X search --class kmx-pxbar 2>/dev/null | head -1); [ -n "$W" ] && break; sleep 0.25; done
[ -n "$W" ] || fail "kitty's window never appeared"
X windowsize "$W" 1390 890; sleep 0.4; X windowsize "$W" 1400 900

probe() { kitty @ --to "$SOCK" kitten "$HOME_DIR/tests/probe_pxbar.py" "$T/px.json" >/dev/null 2>&1; }
ls_json() { kitty @ --to "$SOCK" ls; }
active() { ls_json | python3 -c 'import sys,json
for t in json.load(sys.stdin)[0]["tabs"]:
    if t["is_active"]: print(t["title"])'; }
titles() {   # the tab titles; FAILS (no output) when kitty can't be asked, so a crash never reads as "the tab is gone"
  local j; j=$(ls_json 2>/dev/null) || return 1
  printf '%s' "$j" | python3 -c 'import sys,json;print(" ".join(t["title"] for t in json.load(sys.stdin)[0]["tabs"]))'
}
has_tabs() {   # has_tabs "present…" -- "absent…": true when every present title is there and no absent one is
  local now; now=$(titles) || fail "kitty did not answer 'ls' (did it crash?)"
  local want=1 t
  for t in "$@"; do
    [ "$t" = -- ] && { want=0; continue; }
    case " $now " in *" $t "*) [ $want = 1 ] || return 1 ;; *) [ $want = 0 ] || return 1 ;; esac
  done
}
band() {   # "y0 y1 right" of the row drawn for the tab with this TITLE
  probe
  ls_json > "$T/ls.json"
  python3 - "$T/px.json" "$T/ls.json" "$1" <<'P'
import json, sys
px, ls, title = json.load(open(sys.argv[1])), json.load(open(sys.argv[2])), sys.argv[3]
tid = next(t["id"] for t in ls[0]["tabs"] if t["title"] == title)
w = next(iter(px["windows"].values()))
h = next(h for h in w["hits"] if h[0] == "tab" and h[3] == tid)
print(h[1], h[2], w["right"])
P
}
wobble_click() {   # press, drift 8 px, release: a hand's click, past kitty's own 5 px click tolerance and under a drag
  X mousemove --window "$W" "$1" "$2"; sleep 0.1; X mousedown 1; X mousemove --window "$W" $(( $1 + 7 )) $(( $2 + 3 )); sleep 0.08; X mouseup 1; sleep 0.1
}
until_true() {   # a condition with a deadline (5 s), never a sleep that happened to be long enough
  local i; for i in $(seq 40); do "$@" && return 0; sleep 0.125; done; "$@"
}
is_active() { [ "$(active)" = "$1" ]; }
quiet_wait() {   # a NEGATIVE check (nothing may change): there is no event to wait for, so give it this long to go wrong
  sleep 0.8
}

# 0. the picture is up and has a band per tab (control: no picture would mean every check below proved nothing). A slow
# runner renders later: poll for it with a deadline, never a sleep that happened to be long enough
rows5() { probe && python3 -c "import json,sys;d=json.load(open('$T/px.json'));w=list(d['windows'].values());sys.exit(0 if w and sum(h[0]=='tab' for h in w[0]['hits'])==5 else 1)" 2>/dev/null; }
for _ in $(seq 120); do rows5 && break; sleep 0.25; done
rows5 || fail "no pixel bar picture with 5 tab rows within 30 s (probe: $(cat "$T/px.json" 2>/dev/null))"
echo "  ok   the picture is up with a row per tab (render $(python3 -c "import json;print(round(list(json.load(open('$T/px.json'))['windows'].values())[0]['ms'],1))" "$T/px.json") ms)"

for _ in $(seq 100); do [ "$(kitty @ --to "$SOCK" kitten "$HOME_DIR/tests/settled.py" 2>/dev/null)" = yes ] && break; sleep 0.2; done    # the close cross is drawn by a shader

# 1. a click on a row activates the tab drawn there
read -r y0 y1 right < <(band bravo)
wobble_click 90 $(( (y0 + y1) / 2 ))
until_true is_active bravo || fail "a click on the row drawn for 'bravo' left '$(active)' active"
echo "  ok   a click on a row activates that tab"

# 2. the empty space under the rows activates nothing (kitty's blank cells there belong to some tab)
read -r y0 y1 right < <(band echo)
wobble_click 90 $(( y1 + 120 )); quiet_wait
[ "$(active)" = bravo ] || fail "a click below the rows activated '$(active)'"
echo "  ok   the space under the rows activates nothing"

# the newest scan time of a verdict that judged an agent working in this kitty, or nothing (scan-<pid>.json, rewritten at least every 3 s)
working_scan() { python3 -c 'import json,sys
d=json.load(open(sys.argv[1])); t=[v.get("ts_scan",0) for v in d.values() if isinstance(v,dict) and v.get("state")=="working"]
print(max(t)) if t else sys.exit(1)' "$STATE/scan-$KPID.json" 2>/dev/null; }

# 3-4 need kitty >= 0.49.2: below it kittymux keeps its own cell divider (kittymux_layout.NATIVE_EDGE_MIN), whose resize grab
# zone is centred a cell inside the bar's edge and covers the row ends where the cross sits, and the divider comes first
# (kittymux_barsize._pxbar_click). kitty 0.49.1 draws the cross but cannot click it; doctor already asks for 0.49.2 there.
if kitty --version | python3 -c 'import re,sys;v=tuple(map(int,re.search(r"(\d+)\.(\d+)\.(\d+)",sys.stdin.read()).groups()));sys.exit(0 if v>=(0,49,2) else 1)'; then
  # 3. the close cross closes a plain tab
  read -r y0 y1 right < <(band delta)
  wobble_click $(( right - 16 )) $(( y0 + 16 ))
  until_true has_tabs alpha bravo agent echo -- delta || fail "the close cross did not close 'delta' alone (tabs: $(titles))"
  echo "  ok   the close cross closes a plain tab"

  # 4. a busy agent's cross asks first; a second click inside the guard's window closes it. The guard asks only for an agent the
  #    scanner has judged working, so wait for that verdict (with a deadline), not a fixed time (CodeRabbit on #56)
  w=""; for _ in $(seq 160); do w=$(working_scan) && break; sleep 0.25; done
  [ -n "$w" ] || fail "the scanner never judged the agent working, so its cross could not ask first"
  read -r y0 y1 right < <(band agent)
  wobble_click $(( right - 16 )) $(( y0 + 16 )); quiet_wait
  has_tabs alpha bravo agent echo || fail "one click on a working agent's cross closed it without asking (tabs: $(titles))"
  if [[ $(kitty --version) == *"0.51.1"* ]]; then               # a card at the row: Right then Enter closes, a click anywhere else would cancel
    DISPLAY=$DISP xdotool key Right Return
  else
    read -r y0 y1 right < <(band agent)
    wobble_click $(( right - 16 )) $(( y0 + 16 ))
  fi
  until_true has_tabs alpha bravo echo -- agent || fail "the working agent's tab did not close alone after the answer (tabs: $(titles))"
  echo "  ok   a busy agent's cross asks first, the answer closes it"
else
  echo "  skip the close cross (kitty < 0.49.2: the cell divider's grab zone owns the row ends)"
  kitty @ --to "$SOCK" close-tab --match title:delta >/dev/null 2>&1
  kitty @ --to "$SOCK" close-tab --match title:agent >/dev/null 2>&1
  until_true has_tabs alpha bravo echo -- delta agent || fail "could not close delta and agent for the steps after (tabs: $(titles))"
fi

# 5. the header's collapse control folds the bar to the rail, and the rail's mascot opens it again (kittymux_layout saves the mode)
mode() { python3 -c "import sys;sys.path.insert(0,'$HOME_DIR/python');import kittymux_layout as L;l=L.load('$STATE',$KPID);print(l.mode if l else 'none')"; }
control() {   # "x y" of a control's centre in DEVICE px (the picture's hits; xdotool on X11 clicks in device px too)
  probe
  python3 - "$T/px.json" "$1" <<'P'
import json, sys
w = next(iter(json.load(open(sys.argv[1]))["windows"].values()))
h = next(h for h in w["hits"] if h[0] == "act" and h[4] == sys.argv[2])
print(int((h[5] + h[6]) / 2), int((h[1] + h[2]) / 2))
P
}
read -r cx cy < <(control collapse) || fail "no collapse control in the picture"
wobble_click "$cx" "$cy"
for _ in $(seq 40); do [ "$(mode)" = compact ] && break; sleep 0.25; done
[ "$(mode)" = compact ] || fail "the collapse control did not fold the bar to the rail (mode: $(mode))"
for _ in $(seq 40); do read -r cx cy < <(control collapse 2>/dev/null) && [ "$cx" -lt 60 ] && break; sleep 0.25; done
wobble_click "$cx" "$cy"
for _ in $(seq 40); do [ "$(mode)" = full ] && break; sleep 0.25; done
[ "$(mode)" = full ] || fail "the rail's mascot did not open the bar again (mode: $(mode))"
echo "  ok   the header folds the bar to the rail and the rail's mascot opens it"

# 6. one tab left under `tab_bar_min_tabs 2`: kitty hides the bar, and the picture must go with it and STAY gone. kitty still
#    runs the bar's draw while it is hidden; the release before 2026-11-20 put the picture back on the next redraw, a ghost
#    sidebar behind the terminal's text (the owner's screen). Run against that release, this step must FAIL.
if command -v import >/dev/null 2>&1 && python3 -c "import PIL" 2>/dev/null; then
  sed -i 's/^tab_bar_min_tabs 1$/tab_bar_min_tabs 2/' "$CFG/kitty.conf"
  kitty @ --to "$SOCK" load-config >/dev/null 2>&1
  # a working agent in the tab that stays: the scanner redraws the bar on its own while it works (the owner's tab ran Devin)
  kitty @ --to "$SOCK" launch --match title:alpha --location=vsplit bash -c 'printf "· Pondering… (12s · ↓ 1.2k tokens)\n"; exec -a claude sleep 86400' >/dev/null 2>&1
  kitty @ --to "$SOCK" close-tab --match title:bravo >/dev/null 2>&1
  kitty @ --to "$SOCK" close-tab --match title:echo >/dev/null 2>&1
  until_true has_tabs alpha -- bravo echo || fail "could not get down to one tab (tabs: $(titles))"
  # evidence, with deadlines, that the scanner kept redrawing the hidden bar: the agent is judged working, and the scan of it
  # moved on by two heartbeats (scan-<pid>.json is rewritten at least every 3 s) after the bar was hidden
  t0=$(python3 -c 'import time; print(time.monotonic())')     # the bar is hidden now; kitty's scan times are on this same clock
  w=""; for _ in $(seq 160); do w=$(working_scan) && break; sleep 0.25; done
  [ -n "$w" ] || fail "the scanner never judged the remaining agent working, so nothing proves the hidden bar was redrawn"
  t1=""; for _ in $(seq 160); do t1=$(working_scan) && python3 -c "import sys; sys.exit(0 if $t1 >= $t0 + 7 else 1)" && break; t1=""; sleep 0.25; done
  [ -n "$t1" ] || fail "the scanner stopped passing over the working agent within 7 s of the bar hiding (last scan $w, hidden at $t0)"
  DISPLAY=$DISP import -window root "$T/ghost.png" || fail "could not take the screenshot of the hidden bar's place"
  px() { python3 -c 'import sys; from PIL import Image; print(Image.open(sys.argv[1]).convert("RGB").getpixel((int(sys.argv[2]), int(sys.argv[3]))))' "$T/ghost.png" "$1" "$2"; }   # PIL: ImageMagick 6 (CI) has no `magick`
  side=$(px 40 600) && mid=$(px 600 600) || fail "could not read the screenshot's pixels"
  [ -n "$side" ] && [ -n "$mid" ] || fail "the screenshot gave no pixels (side='$side' mid='$mid')"    # the bar's old place; the pane
  [ "$side" = "$mid" ] || fail "with the bar hidden its picture stayed behind the terminal (x=40: $side, x=600: $mid)"
  echo "  ok   one tab left: the hidden bar's picture is gone and stays gone"
elif [ -n "${CI:-}" ]; then
  fail "the hidden-bar check needs ImageMagick's import and python3 PIL, and CI must not skip it"
else
  echo "  skip the hidden-bar check (needs ImageMagick's import and python3 PIL)"
fi

# quitting: kitty resets cairo on its way out and used to abort (core dump) on the fonts the picture still held
kitty @ --to "$SOCK" action quit >/dev/null 2>&1
for _ in $(seq 40); do kill -0 "$KPID" 2>/dev/null || break; sleep 0.25; done
if kill -0 "$KPID" 2>/dev/null; then fail "kitty did not quit within 10s"; fi
wait "$KPID" 2>/dev/null; rc=$?; KPID=""
grep -q "cairo-hash\|Assertion" "$T/k.log" && fail "kitty aborted on quit ($(grep -m1 Assertion "$T/k.log"))"
[ "$rc" -lt 128 ] || fail "kitty died on quit with signal $((rc - 128))"
echo "  ok   kitty quits cleanly (no cairo assertion, exit $rc)"
tripwire || exit 1
echo "  ok   no other kitty on this machine was touched"
echo "PASS: the pixel tab bar maps clicks to the rows it draws, its close cross closes (busy agents ask first), and kitty quits cleanly"
