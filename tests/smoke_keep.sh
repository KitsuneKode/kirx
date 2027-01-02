#!/usr/bin/env bash
# Keep this tab alive, for real: a private Rex server, a private kitty, a stand-in agent (tests/fake_claude.py) that notes every start,
# every end and every second copy. The menu item, the question, the move; then an agent that does not come up in Rex, one that gets busy
# after the question, one whose answer from Rex is lost on the way (tests/rex_relay.py), and kitty killed.
# All of it runs in bwrap with its own HOME, runtime folder, /tmp, processes and network, so no other Rex or kitty can be reached.
# SMOKE_KEEP_CONTROL=1 makes the first one not come up either: the rig must then fail.
set -eu
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
if [ "${1:-}" != caged ]; then
    for dep in rex kitty Xvfb xdotool python3 bwrap; do
        command -v "$dep" >/dev/null || { echo "SKIP: $dep missing"; exit 0; }
    done
    others() {
        for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do
            if [[ -S $s ]]; then
                timeout 3 kitty @ --to "unix:$s" ls | python3 -c 'import sys,json; print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'
            fi
        done
    }
    before=$(others)
    bwrap --unshare-all --die-with-parent --ro-bind / / --dev /dev --proc /proc --tmpfs /tmp --tmpfs /run --tmpfs /var/tmp --tmpfs /home \
        --ro-bind "$ROOT" "$ROOT" --dir /home/keep --dir /run/keep --chmod 700 /run/keep --dir /tmp/.X11-unix --clearenv \
        --setenv PATH /usr/local/bin:/usr/bin:/bin --setenv HOME /home/keep --setenv XDG_RUNTIME_DIR /run/keep --setenv LANG C.UTF-8 \
        --setenv SMOKE_KEEP_CONTROL "${SMOKE_KEEP_CONTROL:-}" --chdir / bash "$ROOT/tests/smoke_keep.sh" caged || exit 1
    [ "$(others)" = "$before" ] || { echo "FAIL: another kitty changed" >&2; exit 1; }
    exit 0
fi

# from here on in the cage; everything in it ends with it
T=$HOME CFG=$HOME/config LOG=$HOME/log KPID=""
mkdir "$CFG" "$T/project" "$T/bin" "$XDG_RUNTIME_DIR/rex"
for rc in .bashrc .zshrc; do printf '%s\n' 'PS1="shell-ready> "' > "$HOME/$rc"; done      # without one, zsh asks a question first
install -m755 "$ROOT/tests/fake_claude.py" "$T/bin/claude"
fail() {
    echo "FAIL: $*" >&2
    cat "$LOG" >&2 || true
    if [ -n "$KPID" ]; then K get-text --match state:focused >&2 || true; fi
    exit 1
}
until_ok() { local what=$1; shift; for _ in {1..100}; do if "$@" 2>/dev/null; then return; fi; sleep .12; done; fail "$what"; }
export PATH="$T/bin:$PATH" SHELL=/bin/bash KEEP_LOG="$LOG" REX_AUTOSTART=0 REX_SERVER="unix://$XDG_RUNTIME_DIR/rex/server.sock"
if rex --autostart=false server status >/dev/null 2>&1; then fail "a Rex server answers in here already"; fi
rex server run --listen "unix://$T/sock" --state-dir "$T/server" --restore=false --no-fs >"$T/rex.log" 2>&1 & RPID=$!
until_ok "no Rex server" test -S "$T/sock"
python3 "$ROOT/tests/rex_relay.py" "${REX_SERVER#unix://}" "$T/sock" "$T/lose" &
until_ok "no relay" test -S "${REX_SERVER#unix://}"
rex --autostart=false server status --json | grep -q "\"pid\": *$RPID\b" || fail "another Rex server answers"
# no graphics card in here, and the library of one may crash without it
export LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json
bash "$ROOT/tests/xvfb.sh" -screen 0 1050x720x24 3>"$T/display" >"$T/x.log" 2>&1 &
until_ok "no display" test -s "$T/display"
DISPLAY=:$(cat "$T/display"); export DISPLAY
export KITTYMUX_SOCKET_DIRS="$XDG_RUNTIME_DIR" KITTYMUX_STATE="$T/state" KITTY_CONFIG_DIRECTORY="$CFG" KITTYMUX_PXBAR=0 KITTYMUX_NOTIFY=0
for module in "$ROOT"/python/kittymux_*.py "$ROOT"/python/tab_bar.py; do ln -s "$module" "$CFG/"; done
cat >"$CFG/kitty.conf" <<CONF
allow_remote_control socket-only
listen_on unix:$XDG_RUNTIME_DIR/mykitty
enabled_layouts splits
confirm_os_window_close 0
tab_bar_style custom
tab_bar_min_tabs 1
watcher $ROOT/python/pane-state.py
CONF
kitty -o linux_display_server=x11 --class kmx-keep --directory "$T/project" bash >"$T/kitty.log" 2>&1 & KPID=$!
SOCK=unix:$XDG_RUNTIME_DIR/mykitty-$KPID
K() { kitty @ --to "$SOCK" "$@"; }
until_ok "no kitty" test -S "${SOCK#unix:}"
until_ok "kitty does not answer" K ls >/dev/null
xdotool windowfocus "$(xdotool search --onlyvisible --class kmx-keep | head -1)"
on_screen() { K get-text --match state:focused | grep -Fq -- "$1"; }
gone() { ! on_screen "$1"; }
picture() { K get-text --match state:focused | sed '/^$/d; s/^/       | /'; }
key() { xdotool key --clearmodifiers "$1"; }
said() { grep -q "^$1 .*$2" "$LOG"; }
# the only pane of tab $1: "ID rex" or "ID here"; nothing when it has more than one
pane() { K ls | python3 -c 'import json,sys
t=next(t for o in json.load(sys.stdin) for t in o["tabs"] if t["id"]==int(sys.argv[1]))
w,=t["windows"]
print(w["id"], "rex" if w["user_vars"].get("kittymux_rex_block") else "here")' "$1"; }
is() { [[ $(pane "$1") == *" $2" ]]; }
tab_of() { K ls | python3 -c 'import json,sys
print(next(t["id"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if w["id"]==int(sys.argv[1])))' "$1"; }
keep() {     # tab, its pane, what happens before the answer: the tab's menu, then the question, with keys
    KITTY_LISTEN_ON="$SOCK" KITTY_WINDOW_ID="$2" "$ROOT/bin/kirx" peek "$1" >/dev/null &
    until_ok "the menu has no such item" on_screen "Keep this tab alive"
    sleep .3
    key k                            # the first row that starts with it
    key Return
    until_ok "no question" on_screen "restarts in the same conversation"
    on_screen "Sleep pauses it" || fail "the question does not say that sleep still pauses it"
    ${3:-true}
    key y
}
starts() { [ "$(grep -c "^start $1 .*$2" "$LOG")" = "$3" ]; }
one=0a1b2c3d-0000-4000-8000-000000000001 two=0a1b2c3d-0000-4000-8000-000000000002
three=0a1b2c3d-0000-4000-8000-000000000003 four=0a1b2c3d-0000-4000-8000-000000000004
if [ -n "${SMOKE_KEEP_CONTROL:-}" ]; then touch "$T/refuse"; fi

# the agent is the pane's own process: its pane ends with it, and the tab must not
wid=$(K launch --type=tab --cwd "$T/project" claude --session-id $one)
until_ok "the agent did not start" said start "kitty .*$one"
tab=$(tab_of "$wid")
keep "$tab" "$wid"
until_ok "the agent did not come up in Rex" said start "rex .*$one $T/project"
until_ok "the tab does not show it" is "$tab" rex
until_ok "its screen is not the one in Rex" on_screen "conversation 0a1b2c3d in rex"
until_ok "the old pane or the overlay stayed" is "$tab" rex
sed -n 1,3p "$LOG" | cut -d' ' -f1,2 | tr '\n' ' ' | grep -qx "start kitty end kitty start rex " || fail "not one after the other"
echo "  ok   same tab, same conversation and folder, one copy at a time"

# under a shell, and it does not come up there: the pane is still here, and Enter carries on over it
touch "$T/refuse"
wid=$(K launch --type=tab --cwd "$T/project" bash)
K send-text --match "id:$wid" "claude --session-id $two\r"
until_ok "the second agent did not start" said start "kitty .*$two"
tab=$(tab_of "$wid")
keep "$tab" "$wid"
until_ok "no word about the failure" on_screen "It did not start in Rex."
said refused "rex .*$two" || fail "it was never tried in Rex"
starts kitty $two 1 || fail "it started again without being asked"
picture
key Return
until_ok "Enter did not carry on here" starts kitty $two 2
until_ok "its screen is not here" on_screen "conversation 0a1b2c3d in kitty"
rm "$T/refuse"
echo "  ok   when Rex cannot start it, it carries on in its own tab"

# it gets busy between the question and the answer: asked again, and Enter leaves it alone
wid=$(K launch --type=tab --cwd "$T/project" claude --session-id $three)
until_ok "the third agent did not start" said start "kitty .*$three"
tab=$(tab_of "$wid")
busy() { K set-user-vars --match "id:$wid" kittymux_status=working; sleep 1; }
keep "$tab" "$wid" busy
until_ok "no second question" on_screen "Move Claude Code now?"
on_screen "is working" || fail "it does not say why"
picture
key Return
until_ok "the overlay stayed" is "$tab" here
if said end "$three"; then fail "it was stopped without a yes"; fi
echo "  ok   one that got busy after the question is asked about again"

# Rex starts it and its answer is lost: said, asked once, nothing that would start it again, and its list is one key away
wid=$(K launch --type=tab --cwd "$T/project" bash)
K send-text --match "id:$wid" "claude --session-id $four\r"
until_ok "the fourth agent did not start" said start "kitty .*$four"
touch "$T/lose"
keep "$(tab_of "$wid")" "$wid"
until_ok "no word about the lost answer" on_screen "Rex may have it already"
on_screen "$four" || fail "the command is not there"
if on_screen "Carry on here"; then fail "it offers a second copy"; fi
picture
rm "$T/lose"
key Return
until_ok "Rex's list did not open" gone "Rex may have it already"
until_ok "the list does not show it" on_screen "claude"
picture
starts rex $four 1 || fail "not exactly one copy in Rex"
starts kitty $four 1 || fail "it came up here as well"
echo "  ok   a lost answer: one copy in Rex, its list and the command, nothing else"

# the point of it all
first=$(awk -v s=$one '$1=="start" && $2=="rex" && $4==s {print $3}' "$LOG")
kill -9 "$KPID"; wait "$KPID" 2>/dev/null || true; KPID=""
sleep 1
kill -0 "$first" 2>/dev/null || fail "the kept agent ended with kitty"
if said end rex; then fail "the kept agent ended"; fi
if grep -q "^TWICE" "$LOG"; then fail "two copies of one conversation"; fi
echo "  ok   kitty killed, the kept agent goes on, and never two copies"
echo "PASS: keep this tab alive"
