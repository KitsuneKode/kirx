#!/usr/bin/env bash
# SMOKE_PROJECTS_CONTROL=1 cancels the save and must fail. Only our Xvfb, sockets and home.
set -eu
export GIT_CONFIG_GLOBAL=/dev/null
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in kitty Xvfb xdotool python3 git; do
    command -v "$dep" >/dev/null || { echo "SKIP: $dep missing"; exit 0; }
done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-projects.XXXXXX")
RUN=$T/run CFG=$T/config STATE=$T/state HOME_TEST=$T/home
mkdir -m700 "$RUN" "$CFG" "$STATE" "$HOME_TEST" "$HOME_TEST/code" "$HOME_TEST/code/quiet lake"
XPID="" KPID=""
cleanup() {
    for pid in "$KPID" "$XPID"; do
        if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
    done
    rm -rf -- "$T"
}
trap cleanup EXIT
others() {
    for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do
        if [ -S "$s" ]; then
            kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null || true
        fi
    done
}
before=$(others)
fail() {
    echo "FAIL: $*" >&2
    if [ -s "$T/x.log" ]; then head -45 "$T/x.log"; fi
    if [ -n "$KPID" ]; then K get-text | head -22; tail -8 "$T/kitty.log"; fi
    exit 1
}
wait_for() {
    for _ in {1..50}; do if "$@" 2>/dev/null; then return; fi; sleep .1; done
    fail "timed out waiting for $*"
}
bash "$ROOT/tests/xvfb.sh" -screen 0 1240x850x24 3>"$T/display" >"$T/x.log" 2>&1 & XPID=$!
wait_for test -s "$T/display"
DISPLAY=:$(cat "$T/display")
export DISPLAY
cat >"$T/claude" <<'FAKE'
#!/bin/sh
echo "Synthetic resume $*"
exec sleep 300
FAKE
chmod 700 "$T/claude"
private=(env -i GIT_CONFIG_GLOBAL=/dev/null PATH="$T:$PATH" HOME="$HOME_TEST" SHELL=/bin/sh LANG=C.UTF-8 TERM=xterm-kitty
    XDG_RUNTIME_DIR="$RUN" KITTYMUX_SOCKET_DIRS="$RUN" KITTYMUX_STATE="$STATE" KITTY_CONFIG_DIRECTORY="$CFG"
    KITTY_CACHE_DIRECTORY="$T/cache" KITTYMUX_PXBAR=0 KITTYMUX_NOTIFY=0 KITTYMUX_REX_ENDPOINT="unix://$T/no-rex.sock"
    DISPLAY="$DISPLAY" LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa)
for module in "$ROOT"/python/kittymux_*.py; do ln -s "$module" "$CFG/"; done
sed "s|@KITTYMUX_HOME@|$ROOT|g" "$ROOT/kittymux-keys.conf.tpl" >"$CFG/keys.conf"
sed "s|@KITTYMUX_HOME@|$ROOT|g; s|@KITTYMUX_LEADER@|ctrl+space|g" "$ROOT/kittymux-leader.conf.tpl" >"$CFG/leader.conf"
cat >"$CFG/kitty.conf" <<'CONF'
allow_remote_control socket-only
listen_on unix:${XDG_RUNTIME_DIR}/mykitty
enabled_layouts splits
confirm_os_window_close 0
include keys.conf
include leader.conf
CONF
"${private[@]}" kitty -o linux_display_server=x11 --class kmx-projects --directory "$HOME_TEST" sh >"$T/kitty.log" 2>&1 & KPID=$!
SOCK=unix:$RUN/mykitty-$KPID
wait_for test -S "${SOCK#unix:}"
K() { "${private[@]}" kitty @ --to "$SOCK" "$@"; }
key() { xdotool key --clearmodifiers "$@"; }
type_text() { xdotool type --delay 25 "$1"; }
has() { K get-text | grep -Fq "$1"; }
tabs() { K ls | python3 -c 'import json,sys
tabs=json.load(sys.stdin)[0]["tabs"]
print(*(len(t["windows"]) for t in tabs))'; }
counts() { [ "$(tabs)" = "$*" ]; }
window() { W=$(xdotool search --onlyvisible --class kmx-projects | head -1); [ -n "$W" ]; }
wait_for window
xdotool windowsize "$W" 1240 850
xdotool windowfocus "$W"
wait_for counts 1
LOCAL=$(K ls | python3 -c 'import json,sys;print(json.load(sys.stdin)[0]["tabs"][0]["windows"][0]["id"])')
cli() { "${private[@]}" KITTY_LISTEN_ON="$SOCK" KITTY_WINDOW_ID="$LOCAL" "$ROOT/bin/kirx" "$@"; }
# Three real processes, two different split axes, a space and literal shell text in paths.
for program in editor server tests; do cp /bin/cat "$T/$program"; done
mkdir "$HOME_TEST/\$(echo literal)"
K launch --type=tab --cwd="$HOME_TEST" "$T/editor" >/dev/null
K launch --location=vsplit --bias=40 --cwd="$HOME_TEST/code/quiet lake" "$T/server" >/dev/null
K launch --location=hsplit --bias=60 --cwd="$HOME_TEST/\$(echo literal)" "$T/tests" >/dev/null
wait_for counts 1 3
shape() { K ls | PYTHONPATH="$ROOT/python" python3 -c 'import json,sys,kittymux_projects
print(json.dumps(kittymux_projects.capture(json.load(sys.stdin)[0]["tabs"][-1]), sort_keys=True))'; }
original=$(shape)
key ctrl+alt+shift+space
wait_for has "Search tabs"
type_text "save tab as setup"
wait_for has "Save tab as setup"
key Return
wait_for has "Name"
type_text "morning"
key Return
wait_for test -s "$STATE/setups/morning.json"
wait_for counts 1 3
K close-tab --match "state:active"
wait_for counts 1
cli setup morning
wait_for counts 1 3
if [ "${SMOKE_SETUP_CONTROL:-0}" = 1 ]; then original="changed"; fi
[ "$(shape)" = "$original" ] || fail "programs, folders or split changed"
K close-tab --match "state:active"
wait_for counts 1
printf '\n' >> "$STATE/setups/morning.json"
key ctrl+alt+shift+space
wait_for has "Search tabs"
type_text "morning"
wait_for has "Setup"
key Return
wait_for has "Review morning"
key Escape
wait_for counts 1
key ctrl+alt+shift+space
wait_for has "Search tabs"
type_text "morning"
key Return
wait_for has "Review morning"
type_text "run"
key Return
wait_for counts 1 3
[ "$(shape)" = "$original" ] || fail "reviewed setup changed"
K close-tab --match "state:active"
wait_for counts 1
[ "$(others)" = "$before" ] || fail "another kitty changed"
echo "PASS: named setup restores three programs, folders and split geometry. An external edit asks first"
# Only a stand-in holding one synthetic rollout can offer the fork action.
repo="$HOME_TEST/sample"
mkdir "$repo"
git -C "$repo" init -q -b main
git -C "$repo" -c user.name=Tester -c user.email=test@example.invalid commit -qm initial --allow-empty
printf '.env\n' >>"$repo/.git/info/exclude"
printf 'sample\n' >"$repo/.env"
chmod 600 "$repo/.env"
cat >"$T/codex" <<'FAKE'
#!/usr/bin/env bash
if [[ "$*" = "fork --help" ]]; then echo 'Usage: codex fork [SESSION_ID]'; exit; fi
printf 'Stand-in %s\n' "$*"
exec -a codex sleep 300
FAKE
chmod 700 "$T/codex"
sid=0a1b2c3d-0000-4000-8000-000000000001
source_id=$(K launch --type=tab --cwd="$repo" bash -c 'exec -a codex sleep 300 8>"$1"' _ "$T/rollout-2026-01-01-$sid.jsonl")
wait_for counts 1 1
key ctrl+alt+shift+space
wait_for has "Search tabs"
type_text "fork"
wait_for has "Shared files"
key Return
wait_for counts 1 2
wait_for has "Stand-in fork $sid"
K focus-window --match "id:$source_id"
(cd "$repo" && cli worktree files .env)
key ctrl+alt+shift+space
wait_for has "Search tabs"
type_text "fork in new"
wait_for has "Fork in new worktree"
key Return
wait_for has "Branch"
type_text trial
key Return
wait_for counts 1 2 1
wait_for has "Stand-in fork $sid"
cmp "$repo/.env" "$repo/.worktrees/trial/.env"
printf 'new value\n' >>"$repo/.worktrees/trial/.env"
if (cd "$repo" && cli worktree put-away trial </dev/null 2>"$T/asked"); then fail "closed an agent without asking"; fi
grep -Eq "Codex in pane [0-9]+ is running there. Close it yourself" "$T/asked" || fail "it does not name the pane: $(cat "$T/asked")"
if (cd "$repo" && cli worktree put-away trial --yes 2>"$T/asked"); then fail "--yes closed an agent"; fi
grep -Eq "Codex in pane [0-9]+ is running there" "$T/asked" && [ -e "$repo/.worktrees/trial/.env" ] || fail "--yes moved something: $(cat "$T/asked")"
wait_for counts 1 2 1
export -f cli; export ROOT SOCK LOCAL; declare -p private >"$T/private"
(cd "$repo" && { for _ in {1..50}; do grep -q "Type y or yes" "$T/asked" && break; sleep .2; done; echo yes; } | script -qec "bash -c '. $T/private; cli worktree put-away trial'" /dev/null >"$T/asked") || fail "a typed yes was not enough: $(cat "$T/asked")"
wait_for counts 1 2
trashed="$HOME_TEST/.local/share/Trash"
[ ! -e "$repo/.worktrees/trial" ] && grep -q new "$trashed/files/trial/.env" || fail "the folder is not in the private Trash"
grep -Fxq "Path=$repo/.worktrees/trial" "$trashed/info/trial.trashinfo" || fail "a file manager could not restore it"
(cd "$repo" && cli projects restore trial)
grep -q new "$repo/.worktrees/trial/.env" && [ ! -e "$trashed/files/trial" ] || fail "restore lost the edit"
git -C "$repo/.worktrees/trial" status --porcelain || fail "git does not work after the restore"
K close-tab --match "window_id:$source_id"
wait_for counts 1
[ "$(others)" = "$before" ] || fail "another kitty changed"
echo "PASS: exact fork in a split and a prepared worktree, asks, closes only its tab, Trash and back"
open_projects() {
    K focus-window --match "id:$LOCAL"
    "${private[@]}" KITTY_LISTEN_ON="$SOCK" KITTY_WINDOW_ID="$LOCAL" "$ROOT/bin/kirx" projects
    wait_for has "Open a folder"
}
if [ "${SMOKE_PROJECTS_BENCH:-0}" = 1 ]; then
    "${private[@]}" PYTHONPATH="$ROOT/python" STATE="$STATE" SOCKET="$SOCK" python3 - <<'BENCH'
import json, os, pathlib, subprocess, time
import kittymux_projects as plans
state = pathlib.Path(os.environ["STATE"])
paths = [str(pathlib.Path.home())]
for i in range(49):
    path = pathlib.Path.home() / f"sample-{i}"
    path.mkdir()
    paths.append(str(path))
    plans.update(state, str(path), start=plans.shell(str(path)))
records = {f"codex:example{i}": dict(agent="codex", cwd=paths[i%50], tab=f"Topic {i}", argv=["codex"],
                                   last=time.time()-i) for i in range(2000)}
(state / "agent-sessions.json").write_text(json.dumps(dict(records=records)))
def wait_for(text):
    for _ in range(60):
        screen = subprocess.check_output(["kitty", "@", "--to", os.environ["SOCKET"], "get-text"])
        if text in screen:
            return
        time.sleep(.01)
    raise SystemExit("Projects did not appear")
def press(key):
    subprocess.run(["xdotool", "key", "--delay", "0", key], check=True)
press("ctrl+alt+shift+space")
wait_for(b"Search tabs")
subprocess.run(["xdotool", "type", "projects"], check=True)
wait_for(b"Projects")
time.sleep(.4)
samples = []
for i in range(10):
    start = time.perf_counter()
    press("Return")
    wait_for(b"sample-0")
    samples.append(round((time.perf_counter() - start)*1000, 1))
    press("BackSpace")
    wait_for(b"Projects")
print("Projects, 50 folders and 2000 conversations, Enter to visible text in ms", samples)
press("Escape")
BENCH
    [ "$(others)" = "$before" ] || fail "another kitty changed"
    exit
fi
key ctrl+alt+shift+p
wait_for has "Open a folder"
key ctrl+alt+shift+p
wait_for counts 1
key ctrl+space shift+p
wait_for has "Open a folder"
key ctrl+space shift+p
wait_for counts 1
key ctrl+alt+shift+space
wait_for has "Search tabs"
type_text projects
wait_for has Projects
key Return
wait_for has "Open a folder"
type_text "open a folder"
key Return
wait_for has "Open here"
type_text code
key Tab
wait_for has "quiet lake"
type_text quiet
key Return
wait_for counts 1 1
K launch --location=vsplit --cwd="$HOME_TEST/code/quiet lake" sh >/dev/null
wait_for counts 1 2
key ctrl+alt+shift+space
wait_for has "Search tabs"
type_text projects
key Return
wait_for has "quiet lake"
type_text quiet
key Return
wait_for has "Save this as"
if command -v rex >/dev/null; then
    has "Run every pane in Rex" || fail "did not explain why Put away is unavailable"
elif has "Run every pane in Rex"; then
    fail "showed a Rex hint without Rex"
fi
if has "Put away"; then fail "offered to close a local pane"; fi
type_text "save this"
if [ "${SMOKE_PROJECTS_CONTROL:-0}" = 1 ]; then key Escape; else key Return; fi
wait_for test -s "$STATE/projects.json"
wait_for counts 1 2
key ctrl+alt+shift+space
wait_for has "Search tabs"
type_text projects
key Return
wait_for has "quiet lake"
type_text quiet
key Return
wait_for has "Start opens"
if has "Save this as"; then fail "offered to save a plan that is already saved"; fi
key Escape
wait_for counts 1 2
open_projects
type_text quiet
key Return
wait_for has "Start opens"
key Return
wait_for counts 1 2
focused() { K ls | python3 -c 'import sys,json; assert json.load(sys.stdin)[0]["tabs"][-1]["is_active"]'; }
wait_for focused
K close-tab --match "state:active" >/dev/null
wait_for counts 1
open_projects
type_text quiet
key Return
wait_for has "Start opens"
key Return
wait_for counts 1 2
K ls | python3 -c 'import sys,json
t=json.load(sys.stdin)[0]["tabs"][-1]
assert all(w["cwd"].endswith("/quiet lake") for w in t["windows"])
assert t["layout"]=="splits" and t["layout_state"]["pairs"].get("horizontal",True)'
[ "$(others)" = "$before" ] || fail "another kitty changed"
# Only the absolute path of our stand-in can run.
python3 - "$STATE" "$HOME_TEST/code/quiet lake" "$T/claude" <<'PYTHON'
import json, pathlib, sys, time
record = dict(agent="claude", cwd=sys.argv[2], argv=[sys.argv[3]], tab="Check the colours",
              last=int(time.time()), sid="calm-otter")
pathlib.Path(sys.argv[1], "agent-sessions.json").write_text(json.dumps(dict(records={"claude:calm-otter":record})))
PYTHON
open_projects
type_text quiet
key Return
wait_for has "Pick up again"
has "Today" || fail "missing date for today's conversation"
type_text colours
key Return
wait_for has "Enter resume"
key Return
wait_for has "Synthetic resume --resume calm-otter"
[ "$(others)" = "$before" ] || fail "another kitty changed"
echo "PASS: Projects toggle by chord and leader, palette and CLI, browse, save, focus existing restore a split and resume a stand-in agent"
