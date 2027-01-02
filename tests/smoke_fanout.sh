#!/usr/bin/env bash
# `kittymux fanout` in a real kitty: one task to four fake agents (tests/fake_reader.py: they ask before reading outside their folder, like the real ones), each started in its OWN git
# worktree/branch in its own tab. Each reads the whole task without asking, or has it in its prompt unsent (agy); no process has it on its command line. Then `fanout compare` sees what each did (committed or not) relative to the base, `clean` keeps a worktree with uncommitted work, and the main
# checkout is never touched. Private kitty/state/socket; ends with the cross-kitty tripwire. Needs Xvfb, kitty, git, python3.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb kitty git python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-fan.XXXXXX"); CFG=$T/cfg STATE=$T/state RUN=$T/run REPO=$T/repo
mkdir -p "$CFG" "$STATE" "$RUN" "$T/bin" "$T/ran" "$REPO" && chmod 700 "$STATE" "$RUN"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; exit 1; }
bash "$HOME_DIR/tests/xvfb.sh" -screen 0 1200x800x24 3>"$T/display" >/dev/null 2>&1 & XPID=$!
for _ in {1..100}; do [ -s "$T/display" ] && break; sleep .05; done
DISP=:$(cat "$T/display")
[[ $DISP =~ ^:[1-9][0-9]{3}$ ]] || fail "no high test display"
G="git -c user.email=t@t -c user.name=t -c commit.gpgsign=false"
( cd "$REPO" && git init -q -b main && git config gc.auto 0 && printf 'one\n' > a.txt && git add . && $G commit -qm init )
for a in claude devin opencode agy; do cp "$HOME_DIR/tests/fake_reader.py" "$T/bin/$a"; chmod +x "$T/bin/$a"; done
export FANOUT_LOG=$T/ran FANOUT_STAY=1
printf 'allow_remote_control socket-only\nlisten_on unix:${XDG_RUNTIME_DIR}/mykitty\ninclude %s/kittymux.conf\ngeninclude %s/python/kittymux_layout.py\n' "$HOME_DIR" "$HOME_DIR" > "$CFG/kitty.conf"
for f in "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
printf 'new_tab main\ncd %s\nlaunch --title shell sh\nnew_tab !scratch\nlaunch sh\nfocus_tab 0\n' "$REPO" > "$T/session"
export PATH="$T/bin:$PATH"
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY=$DISP XDG_RUNTIME_DIR=$RUN KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_STATE=$STATE KITTYMUX_NOTIFY=0 \
  KITTYMUX_SOCKET_DIRS=$RUN kitty -o linux_display_server=x11 --class kmx-fan --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 80); do ls "$RUN"/mykitty-* >/dev/null 2>&1 && break; sleep 0.25; done
SOCK=unix:$(ls "$RUN"/mykitty-* | head -1)
for _ in $(seq 80); do kitty @ --to "$SOCK" ls 2>/dev/null | grep -q '!scratch' && break; sleep 0.1; done
KMX() { env XDG_RUNTIME_DIR=$RUN KITTYMUX_SOCKET_DIRS=$RUN KITTYMUX_STATE=$STATE KITTYMUX_TARGET=$SOCK KITTYMUX_NOTIFY=0 python3 "$HOME_DIR/bin/kittymux" "$@"; }
others() { for s in /tmp/mykitty-*; do [ -S "$s" ] && [ "$s" != "${SOCK#unix:}" ] && kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
ntabs() { kitty @ --to "$SOCK" ls | python3 -c 'import sys,json;print(len(json.load(sys.stdin)[0]["tabs"]))'; }
before=$(ntabs)
PROMPT='refactor the parser; keep `tests` green'
KMX fanout "$PROMPT" claude,devin,opencode,agy --name t1 --cwd "$REPO" >"$T/out" 2>&1 || { cat "$T/out"; fail "fanout failed"; }
[ "$(ntabs)" = $((before + 4)) ] || fail "expected four new tabs"
kitty @ --to "$SOCK" ls | python3 -c 'import sys,json
t=[x["title"] for x in json.load(sys.stdin)[0]["tabs"]]
raise SystemExit(0 if t[-1].startswith("!scratch") and "claude · t1" in t and "devin · t1" in t and "opencode · t1" in t else 1)' || fail "the tabs are not titled '<agent> · t1' with scratch still last"
python3 - "$T/ran" "$REPO" "$PROMPT" <<'PY' || fail "an agent did not get the task as it should"
import json, os, sys, time
folder, repo, task = sys.argv[1:]


def records():
    """What each agent wrote down, or None while one is missing or being written. agy writes again for every piece of the paste."""
    try:
        found = [json.load(open(os.path.join(folder, name))) for name in os.listdir(folder)]
    except ValueError:
        return None
    return found if len(found) == 4 and all(len(got.get("typed", "")) >= len(task) + 12 for got in found if got["agent"] == "agy") else None


until = time.monotonic() + 20
while not (found := records()):
    assert time.monotonic() < until, f"four agents did not write down what they got: {os.listdir(folder)}"
    time.sleep(.05)
for got in found:
    agent = got["agent"]
    assert got["cwd"] == f"{repo}/.worktrees/t1-{agent}", got
    assert not got["asked"] and task not in str(got["argv"]), got
    if agent == "agy":
        assert got["typed"] == f"\x1b[200~{task}\x1b[201~", got          # one paste, and no Enter
    else:
        assert got["task"] == task + "\n", got
PY
grep -q "agy: the task is in its prompt. Press Enter there to send." "$T/out" || { cat "$T/out"; fail "fanout did not say who has to press Enter"; }
on_command_line() { for p in /proc/[0-9]*/cmdline; do tr '\0' ' ' < "$p" 2>/dev/null | grep -qF -- "$1" && return 0; done; return 1; }
on_command_line "refactor the parser" && fail "the task is on a command line while the agents run"
bash -c 'exec -a "$0" sleep 20' "a control task" & CONTROL=$!
for _ in $(seq 40); do on_command_line "a control task" && break; sleep .05; done
on_command_line "a control task" || fail "CONTROL: a task on a command line was not seen, so the check above proves nothing"
kill "$CONTROL"
echo "  ok   four agents, worktrees and tabs; each has the whole task, none asked to read it, and it is on no command line (control seen)"
[ -z "$(cd "$REPO" && git status --porcelain)" ] || fail "the main checkout was touched (git status is not clean)"
[ -z "$(cd "$REPO/.worktrees/t1-claude" && git status --porcelain)" ] || fail "the task file shows in git status"
for a in claude devin opencode agy; do ( cd "$REPO" && git rev-parse --verify -q "refs/heads/t1-$a" >/dev/null ) || fail "branch t1-$a is missing"; done
echo "  ok   the main checkout is untouched; one branch per agent"
printf 'x\ny\n' >> "$REPO/.worktrees/t1-claude/a.txt"                                                 # claude: uncommitted +2
( cd "$REPO/.worktrees/t1-devin" && printf 'z\n' > n.py && git add . && $G commit -qm devin )        # devin: committed +1
out=$(KMX fanout compare t1) || fail "compare failed"
echo "$out" | grep -E "^ +claude +1 file \+2" >/dev/null || { echo "$out"; fail "compare does not show claude's uncommitted +2"; }
echo "$out" | grep -E "^ +devin +1 file \+1" >/dev/null || { echo "$out"; fail "compare does not show devin's committed +1"; }
echo "$out" | grep -E "^ +opencode +no changes" >/dev/null || { echo "$out"; fail "compare does not show opencode as unchanged"; }
KMX fanout list | grep -q "^  t1 " || fail "fanout list does not show t1"
KMX fanout clean t1 | grep -q "dry run" || fail "clean without --yes must be a dry run"
KMX fanout clean t1 --yes | grep -q "kept claude" || fail "clean removed a worktree with uncommitted work"
[ -d "$REPO/.worktrees/t1-claude" ] && [ -d "$REPO/.worktrees/t1-devin" ] && [ ! -d "$REPO/.worktrees/t1-opencode" ] || fail "clean must keep dirty and unmerged worktrees"
[ -e "$REPO/.worktrees/t1-opencode/.kirx/task.md" ] && fail "clean left a task file"
KMX fanout clean t1 --yes --force >/dev/null && [ ! -d "$REPO/.worktrees/t1-claude" ] || fail "clean --force did not remove the rest"
KMX fanout - claude <<< "p" --name t2 --base nosuchref --cwd "$REPO" >/dev/null 2>&1; [ $? = 1 ] || fail "a bad --base must be refused"
echo "  ok   compare sees uncommitted and committed work; clean is a dry run, keeps dirty and unmerged worktrees, --force removes them"
[ "$(others)" = "$OTHERS_BEFORE" ] || fail "this rig changed the windows of ANOTHER kitty on this machine"
echo "  ok   no other kitty on this machine was touched"
echo "PASS: fanout starts one agent per worktree with its prompt, compares and cleans them, and never touches the main checkout"
