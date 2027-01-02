#!/usr/bin/env bash
# Ideas in a private kitty with kirX's own bar and scanner, fake agents and real PTYs.
# BOARD_CONTROL=1 adds the focus callback that once dropped agents from saved sessions. It must fail.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
TREE=${KMX_TREE:-$ROOT}
for tool in kitty Xvfb python3 xdotool; do
    command -v "$tool" >/dev/null || { echo "SKIP: missing $tool"; exit 77; }
done
T=$(mktemp -d "${TMPDIR:-/tmp}/board.XXXXXX")
KPID="" XPID=""
LAUNCHED_FROM=${KITTY_LISTEN_ON:-} RUNTIME=${XDG_RUNTIME_DIR:-/nonexistent}
. "$ROOT/tests/others.sh"; others_before
cleanup() {
    local rc=$?
    for pid in "$KPID" "$XPID"; do
        if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
    done
    [ -n "${KEEP:-}" ] || rm -rf -- "$T"
    KITTY_LISTEN_ON=$LAUNCHED_FROM XDG_RUNTIME_DIR=$RUNTIME others_same || [ "$rc" != 0 ] || rc=1
    exit "$rc"
}
trap cleanup EXIT
mkdir -m700 "$T"/{home,run,state,config,project,other}
unset KITTY_LISTEN_ON KITTY_WINDOW_ID KITTY_PID KITTYMUX_TARGET KITTYMUX_TARGET_PID WAYLAND_DISPLAY HYPRLAND_INSTANCE_SIGNATURE
export HOME=$T/home XDG_RUNTIME_DIR=$T/run KITTYMUX_SOCKET_DIRS=$T/run KITTYMUX_STATE=$T/state KITTYMUX_NOTIFY=0
export XDG_STATE_HOME=$T/state XDG_CONFIG_HOME=$T/config KITTY_CONFIG_DIRECTORY=$T/config KITTY_CACHE_DIRECTORY=$T/cache
export REX_AUTOSTART=0 LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa SHELL=/bin/sh ENV='' PS1='$ '
touch "$KITTYMUX_STATE/pxbar-off"
bash "$ROOT/tests/xvfb.sh" -screen 0 1350x840x24 3>"$T/display" 2>"$T/xlog" & XPID=$!
for _ in {1..100}; do [ ! -s "$T/display" ] || break; sleep .05; done
[ -s "$T/display" ] || { echo "FAIL: Xvfb did not start"; exit 1; }
DISPLAY=:$(cat "$T/display")
export DISPLAY
cd "$T/project"
cp "$ROOT/tests/board_agent.py" "$T/claude"
chmod +x "$T/claude"
ln -s "$T/claude" "$T/codex"
for f in "$TREE"/python/tab_bar.py "$TREE"/python/kittymux_*.py; do ln -s "$f" "$T/config/"; done
cat > "$T/config/kitty.conf" <<CONF
allow_remote_control socket-only
listen_on unix:$T/run/mykitty
confirm_os_window_close 0
update_check_interval 0
include $TREE/kittymux.conf
watcher $TREE/python/pane-state.py
tab_bar_min_tabs 1
map ctrl+shift+w kitten $TREE/python/close-kit.py window ctrl+shift+w
geninclude $TREE/python/kittymux_layout.py
font_size ${BOARD_FONT:-11}
initial_window_width 1200
initial_window_height 720
CONF
# What a rig needs from inside kitty: the next scan saves the session, or (the control) a focus callback on every agent's pane.
cat > "$T/inside.py" <<'PY'
from kittens.tui.handler import result_handler
def main(args): return ""
@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    if args[1] == "autosave":
        import kittymux_scan
        # A period ago, not 0: the clock starts at boot, and a CI machine is minutes old.
        vars(kittymux_scan._RT)["autosave"]["last"] -= kittymux_scan.AUTOSAVE_PERIOD
    elif args[1] == "place":
        w = next(w for w in boss.all_windows if w.title == "Ideas")
        g, title = w.geometry, w.geometry.ynum - w.screen.lines       # a title bar takes the first row
        wide, high = (g.right - g.left) // g.xnum, (g.bottom - g.top) // g.ynum
        return f"{g.left} {g.top + title * high} {wide} {high}"
    else:
        for w in boss.all_windows:
            if w.child.argv[0].endswith(("/claude", "/codex")):
                w.actions_on_focus_change.append(lambda *a: None)
PY
kitty -o linux_display_server=x11 /usr/bin/sleep 300 >"$T/log" 2>&1 & KPID=$!
export KITTY_LISTEN_ON=unix:$T/run/mykitty-$KPID KITTY_WINDOW_ID=1
rc() { kitty @ --to "$KITTY_LISTEN_ON" "$@"; }
for _ in {1..200}; do [ ! -S "$T/run/mykitty-$KPID" ] || break; sleep .05; done
[ -S "$T/run/mykitty-$KPID" ] || { echo "FAIL: private kitty unavailable"; exit 1; }
sleep .5
step() { echo "· $*"; }
fail() { echo "FAIL: $*"; pane || true; tail -5 "$T/log"; exit 1; }
board() { "$TREE/bin/kirx" board ideas "$@"; }
pane() { rc get-text --match title:^Ideas$ --extent screen; }
key() { rc send-key --match title:^Ideas$ "$@"; }
expect() {
    for _ in {1..60}; do
        if grep -Fq -- "$1" < <(pane 2>/dev/null | tr -s "\n " " "); then return; fi
        sleep .08
    done
    fail "expected $1"
}
windows() { rc ls | python3 -c 'import json,sys
ws=[(w,t["is_active"] and w["is_active"]) for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"]]
print(*([w["id"] for w,_ in ws if w["title"]=="Ideas"] if sys.argv[1]=="ideas" else [w["id"] for w,a in ws if a]))' "$1"; }
back() { rc focus-window --match title:^Ideas$; sleep .3; }
active() {
    for _ in {1..40}; do [ "$(windows active)" != "$1" ] || return 0; sleep .08; done
    fail "$2: pane $(windows active) is active, not $1"
}
mode() {
    printf '%s' "$2" > "$T/$1"
    for _ in {1..100}; do if grep -Fxq "$2" "$T/$1.ready" 2>/dev/null; then return; fi; sleep .03; done
    fail "the $1 agent did not draw $2"
}
got() { # NAME BYTES WHAT: exactly these bytes reached that agent
    printf '%b' "$2" > "$T/want"; touch "$T/$1.received"
    for _ in {1..25}; do if cmp -s "$T/want" "$T/$1.received"; then sleep .4; break; fi; sleep .08; done
    cmp "$T/want" "$T/$1.received" || { od -c "$T/$1.received" | tail -5; fail "$3"; }
    : > "$T/$1.received"
}
columns() { rc ls | python3 -c 'import json,sys
print(*(w["columns"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if w["title"]=="Ideas"))'; }
narrow() { # COLUMNS
    for _ in {1..8}; do
        [ "$(columns)" != "$1" ] || { sleep .4; return; }
        rc resize-window --match title:^Ideas$ --axis=horizontal --increment=$(($1 - $(columns))); sleep .3
    done
    fail "the panel has $(columns) columns, not $1"
}
stay() { [ "$(windows active)" = "$(windows ideas)" ] || fail "$1: pane $(windows active) is active, not Ideas"; }
click() { press "$1"; xdotool mouseup 1; }
press() { # WORDS: a real button goes down on the last row that holds them
    local row x y w h
    row=$(pane | grep -nF -- "$1" | tail -1 | cut -d: -f1) || true; [ -n "$row" ] || fail "no row says $1"
    read -r x y w h < <(rc kitten "$T/inside.py" place)
    xdotool mousemove --window "$WINDOW" $((x + 5*w + w/2)) $((y + (row-1)*h + h/2)) mousedown 1
}
agent() { printf idle > "$T/$2"; rc launch --keep-focus --type=tab --tab-title "$4" --cwd "$T/$3" "$T/$1" "$T/$2"; }

step 'two quick opens make one panel'
board add One >/dev/null; board add Two >/dev/null
( flock 9; : > "$T/held"; exec sleep 300 ) 9>"$(dirname "$(find "$T/state/boards" -name ideas.md)")/open.lock" & HOLD=$!   # a crash while it held the lock
for _ in {1..200}; do [ ! -e "$T/held" ] || break; sleep .05; done
[ -e "$T/held" ] || fail 'the lock was never held'
kill -9 "$HOLD"; wait "$HOLD" 2>/dev/null || true
board & A=$!; board & B=$!; wait "$A" "$B"
[ "$(windows ideas | wc -w)" = 1 ] || fail "panels: $(windows ideas)"
expect 'No agent is open in this project'
# The close key itself, then kitty's own action. No question, and a line still being typed is not lost.
# Ideas has the focus first, as it has for a person: kitty 0.49.1 ignores `action --match` and acts on the active pane.
front() { # the keys of this screen go to Ideas
    rc focus-window --match title:^Ideas$; xdotool windowfocus "$WINDOW"
    for _ in {1..60}; do
        if rc ls | python3 -c 'import json,sys
sys.exit(not any(w["title"]=="Ideas" and w["is_active"] and t["is_active"] and o["is_focused"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"]))'; then return; fi
        sleep .05
    done; fail 'Ideas does not have the keyboard'
}
closes() { front; xdotool key ctrl+shift+w
    for _ in {1..40}; do [ -n "$(windows ideas)" ] || return 0; sleep .08; done; fail "the close key did not close Ideas at once: $1"; }
WINDOW=$(xdotool search --pid "$KPID" | head -1)
key a; rc send-text --match title:^Ideas$ 'Half a thought'; expect 'Half a thought'; closes 'while typing'
"$TREE/bin/kirx" undo >/dev/null; expect 'Half a thought'; expect 'Enter Save'; closes 'after undo'
[ -z "$(board list | grep Half)" ] || fail 'saved although undo can still bring the line back'
rc kitten "$ROOT/tests/probe_undo.py" expire >/dev/null
for _ in {1..40}; do HALF=$(board list | grep -c 'Half a thought' || true); [ "$HALF" = 0 ] || break; sleep .08; done
[ "$HALF" = 1 ] || fail "a line being typed when the panel closed: $HALF copies in the list"
board >/dev/null; expect 'Half a thought'; key down down d; expect 'Deleted. u to undo'
rc focus-window --match title:^Ideas$; rc action close_window; for _ in {1..40}; do [ -n "$(windows ideas)" ] || break; sleep .08; done
[ -z "$(windows ideas)" ] || fail 'the panel did not close'
[ "$(windows active)" = 1 ] || fail 'the pane beside Ideas went instead'
board && [ "$(windows ideas | wc -w)" = 1 ] || fail 'Ideas did not open again while undo close still keeps the closed panel'
expect 'No agent is open in this project'
CLAUDE=$(agent claude first project 'Review the checkout flow'); CODEX=$(agent codex second project 'Fix tests')
agent claude foreign other Elsewhere >/dev/null
# The title is beside the action or under it, by the font's width. Unit tests pin both; BOARD_FONT=7 gives the wide one.
for words in "Put in Claude's prompt" 'Review the checkout flow' "Put in Codex's prompt" 'Fix tests'; do expect "$words"; done
if grep -Fq Elsewhere < <(pane); then fail 'an agent of another project is listed'; fi

step 'one press, one paste, no Enter, and you stay'
back; key up up; key c; expect "In Claude's prompt"; expect 'Go there'
got first '\033[200~One\033[201~' 'one idea'
key c c; stay 'a press moved'; got first '' 'the same press again'
key space; key down; key space; expect '2 ticked ideas on one line'; expect "Put in Claude's prompt"
key x x x; got second '\033[200~1) One 2) Two\033[201~' 'ticked ideas as one line, once'
key g; active "$CODEX" 'Go there'; got second '' 'the key that goes there was typed'

step 'no key and no button held in Ideas reaches an agent'
front
TICKED='\033[200~1) One 2) Two\033[201~'
back; xdotool key Up Up; xdotool keydown Tab; expect 'Enter Put in prompt'
xdotool keydown Return; sleep .1; xdotool keyup Tab; sleep 1.5     # Enter held, and another key let go meanwhile
stay 'a held Enter moved'; got first "$TICKED" 'a held Enter pastes once'
click "In Claude's"; expect 'Press g to go there'; stay 'a click went along with a held Enter'
xdotool keydown g; sleep .8; stay 'g goes when it comes up'; xdotool keyup g; active "$CLAUDE" 'g'; sleep 1; xdotool keyup Return
got first '' 'Enter or g reached the agent'
back; xdotool key Up Up; expect "Put in Claude's prompt"
press "Put in Codex's"; sleep 1; got second '' 'a button pastes when it comes up'; xdotool mouseup 1
got second "$TICKED" 'a held button pastes once'; stay 'a click moved'
press "In Codex's"; sleep 1; stay 'a held button moved'; xdotool mouseup 1; active "$CODEX" 'a click on Go there'; sleep .5
got second '' 'the button reached the agent'

# What the screen showed counts, also when another program ticks an idea just before the key is read.
LIST=$(find "$T/state/boards" -name ideas.md); PANEL=$(rc ls | python3 -c 'import json,sys
print(*(w["pid"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if w["title"]=="Ideas"))')
back; kill -STOP "$PANEL"; sed -i 's/\[x\] Two/[ ] Two/' "$LIST"; key c; kill -CONT "$PANEL"
expect 'The list changed. Nothing was pasted'; got first '' 'ideas that were not on screen'
sed -i 's/\[ \] Two/[x] Two/' "$LIST"; expect '2 ticked ideas'

step 'a click lands on the agent you see, at 12 and 30 columns with a long list'
for n in {1..30}; do echo "- [ ] Filler idea number $n" >> "$LIST"; done
expect 'Filler idea'
for cols in 30 12; do
    narrow "$cols"
    # Moving brings back the list of keys, the tallest text under the buttons.
    back; key up up up; expect Space; click Co; got second '\033[200~1) One 2) Two\033[201~' "Codex at $cols"
    key up up up; expect Space; click Cl; got first '\033[200~1) One 2) Two\033[201~' "Claude at $cols"
    expect 'Go there'; click Cl; active "$CLAUDE" "Go there at $cols columns"
done
narrow 40

step 'a draft stays, busy and status lines do not block'
rc send-text --match "id:$CLAUDE" ' half typed '
got first ' half typed ' draft
for state in plan bypass busy; do
    mode first "$state"; back; key up; key c
    got first '\033[200~1) One 2) Two\033[201~' "$state"
done
grep -Fq 'half typed 1) One 2) Two' < <(rc get-text --match "id:$CLAUDE") || fail 'the draft changed'

# The scanner keeps a question for 1.5 s after it leaves the screen.
step 'a question, a covered pane, an unknown state and a shell get nothing'
mode first question; back; key up; key c; expect 'Claude is asking you'; expect 'Nothing was pasted'
stay 'it went without being asked'; key enter; stay 'Enter went there'
key g; active "$CLAUDE" 'Go there'
none() { back; key up; expect "Put in Claude's prompt"; key c; expect 'Claude shows no prompt'; expect 'Nothing was pasted'; }
mode first keys; sleep 2; none
mode first menu; sleep 2; none
mode first under; sleep 2; none           # a menu that opened below the prompt it left on screen
mode first idle
rc launch --match "window_id:$CLAUDE" --type=overlay --keep-focus sleep 300 >/dev/null; none
got first '' 'nothing may reach an agent that is asking, covered or not reading'
SHELL_PANE=$(rc launch --keep-focus --type=tab --cwd "$T/project" /bin/sh -i)
printf idle > "$T/third"; printf idle > "$T/fourth"
rc send-text --match "id:$SHELL_PANE" "$T/claude $T/third; $T/claude $T/fourth\\r"; mode third idle
rc close-window --match "id:$CLAUDE" ; key r; expect "Put in Claude's prompt"; expect "c "
# Another Claude in the same pane is not the one on the button. The panel stands still meanwhile, so that its button is the old one.
sleep 1.5; kill -STOP "$PANEL"; printf exit > "$T/third"; mode fourth idle; key c; kill -CONT "$PANEL"
expect $'That Claude has closed\nThe list changed. Nothing was pasted'; got fourth '' 'the next agent in the pane got the idea'
key r; expect "Put in Claude's prompt"; key c; got fourth '\033[200~1) One 2) Two\033[201~' 'the new Claude, when asked'
ideas() { rc get-text --match "id:$SHELL_PANE" | grep -cF '1) One'; }
SHOWN=$(ideas); key up; printf exit > "$T/fourth"; sleep .2; key c
# The second when the panel saw it go before the key. Lines of a pattern are alternatives.
expect $'That Claude has closed\nNo matching agent in this project'
[ "$(ideas)" = "$SHOWN" ] || fail 'a shell got the idea'

step 'the panel follows its file, and says what is wrong in words'
FILE=$(board list --json | python3 -c 'import json,sys;print(json.load(sys.stdin)["path"])')
rm -rf "$(dirname "$FILE")"; expect 'Press a to add your first idea'
board add Again >/dev/null; expect '[ ] Again'; board add Later >/dev/null; expect '[ ] Later'
chmod 444 "$FILE"; key d; expect 'Ideas is read-only. Nothing was saved'; expect '[ ] Later'; chmod 640 "$FILE"
key e; expect 'Enter Save'; board add Other >/dev/null; rc send-text --match title:^Ideas$ ' edited'; key enter; expect 'edited'
[ "$(grep -c '' "$FILE")" = 3 ] || { cat "$FILE"; fail 'an edit made a copy'; }
[ -z "$(find "$(dirname "$FILE")" -name 'ideas-*')" ] || fail 'a save left a file'
[ "$(stat -c %a "$FILE")" = 640 ] || fail 'the file mode changed'

step 'every agent is in every saved session, with Ideas open and after a paste'
CLAUDE=$(agent claude first project 'Review the checkout flow'); key r; expect 'Review the checkout flow'
back; key c; expect "In Claude's prompt"
if [ "${BOARD_CONTROL:-0}" = 1 ]; then rc kitten "$T/inside.py" trap; fi
saved() { # FILE HOW
    for _ in {1..200}; do [ ! -s "$1" ] || break; sleep .15; done
    [ -s "$1" ] || fail "$2 saved nothing"
    python3 - "$1" "$T" "$2" <<'PY'
import sys
lines = [x for x in open(sys.argv[1]) if x.startswith("launch ")]
for name in ("claude", "codex"):
    want = 2 if name == "claude" else 1      # first and the other project's
    found = sum(f"{sys.argv[2]}/{name}" in x for x in lines)
    if found != want:
        sys.exit(f"FAIL: {sys.argv[3]}: {found} of {want} {name} panes in the session\n" + "".join(lines))
PY
}
"$TREE/bin/kirx" sessions save by-hand >/dev/null
saved "$T/state/sessions/by-hand.kitty-session" 'by hand'
AUTO=$T/state/sessions/autosave-$KPID.kitty-session
rm -f "$AUTO"; rc kitten "$T/inside.py" autosave; saved "$AUTO" 'autosave'
rm -f "$AUTO"; rc action quit; wait "$KPID" || true; KPID=""; saved "$AUTO" 'on exit'
echo 'PASS: one panel, one paste without Enter, questions and shells get nothing, files, and every agent in every saved session'
