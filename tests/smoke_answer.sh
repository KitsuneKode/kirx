#!/usr/bin/env bash
# A fake Claude reads one raw key. Only the rig's final positive control may deliver it.
#   bash tests/smoke_answer.sh          # expect: PASS
# Its own Xvfb, kitty, socket and state dir; it ends by checking that no other kitty was touched. Needs Xvfb, kitty, python3.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-answer.XXXXXX"); CFG=$T/cfg STATE=$T/state BIN=$T/bin
mkdir -p "$CFG" "$STATE" "$BIN" && chmod 700 "$STATE"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty*; do [ -S "$s" ] && kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
tripwire() { [ "$(others)" = "$OTHERS_BEFORE" ] || { echo "FAIL: this rig changed the windows of ANOTHER kitty on this machine (before: $OTHERS_BEFORE after: $(others))"; return 1; }; }
fail() { echo "FAIL: $*"; tripwire; exit 1; }
bash "$HOME_DIR/tests/xvfb.sh" -screen 0 1300x820x24 3>"$T/display" >/dev/null 2>&1 & XPID=$!
for _ in {1..100}; do [ -s "$T/display" ] && break; sleep .05; done
DISP=:$(cat "$T/display")
[[ $DISP =~ ^:[1-9][0-9]{3}$ ]] || fail "no high test display"
# the fake Claude: its real permission menu (once the rig says the scanner has seen it), then one key read raw; it prints what it got and draws a plain screen
cat > "$BIN/claude" <<'S'
#!/usr/bin/env bash
GO="$(dirname "$0")/../draw"                  # the rig makes it once the scanner has seen this pane: a prompt seen at first sight is not
for _ in $(seq 600); do [ -e "$GO" ] && break; sleep 0.1; done                          # replayed (deadline: the rig fails long before)
printf ' Bash command\n   rm -rf "build  \n   cache"\n   Clears the build cache, %s\n Do you want to proceed?\n ❯ 1. Yes\n   2. Yes, and don'"'"'t ask again for rm commands\n   3. No, and tell Claude what to do differently (esc)\n' "$(printf 'z%.0s' $(seq 230))"   # one row wider than the pane
IFS= read -rsn1 k
printf '\033[2J\033[HGOT:%q\n' "$k"
while :; do sleep 1; done
S
chmod +x "$BIN/claude"
for f in "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
printf 'allow_remote_control socket-only\nlisten_on unix:%s/mykitty\ninclude %s/kittymux.conf\nwatcher %s/python/pane-state.py\ntab_bar_edge left\ntab_bar_min_tabs 1\n' "$T" "$HOME_DIR" "$HOME_DIR" > "$CFG/kitty.conf"   # listen_on in the conf: kitty names it mykitty-<pid>
printf 'new_tab claude\nlaunch %s/claude\nnew_tab shell\nlaunch\nfocus_tab 2\n' "$BIN" > "$T/session"   # you are elsewhere: the prompt is an Inbox event
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY=$DISP \
  KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_STATE=$STATE KITTYMUX_SOCKET_DIRS=$T KITTYMUX_NOTIFY=0 \
  kitty -o linux_display_server=x11 -o remember_window_size=no -o initial_window_width=1240 -o initial_window_height=780 --class kmx-answer --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
SOCK=""; for _ in $(seq 240); do SOCK=$(ls "$T"/mykitty-* 2>/dev/null | head -1); [ -S "$SOCK" ] && break; sleep 0.25; done
[ -S "$SOCK" ] || fail "kitty never opened its control socket"
SOCK="unix:$SOCK"
ans() { env -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID KITTYMUX_STATE=$STATE KITTYMUX_SOCKET_DIRS=$T "$HOME_DIR/bin/kittymux" answer "$@" 2>&1; }
pane() { kitty @ --to "$SOCK" get-text --match "id:$WID" 2>/dev/null; }
WID=$(kitty @ --to "$SOCK" ls | python3 -c 'import sys,json
print(next(w["id"] for o in json.load(sys.stdin) for t in o["tabs"] if t["title"].startswith("claude") for w in t["windows"]))')
# the scanner publishes the waiting row (control: without it nothing below proves anything)
# the scanner has seen the pane (its row is published, nothing drawn yet): only now the prompt, so it is news, not a first sight
SEEN=""; for _ in $(seq 80); do SEEN=$(python3 -c "import json;d=json.load(open('$STATE/agents.json'));print(next((r['state'] or 'seen' for r in d['agents'] if r['window_id']==$WID),''))" 2>/dev/null); [ -n "$SEEN" ] && break; sleep 0.25; done
[ -n "$SEEN" ] || fail "the scanner never published the fake Claude's pane"
[ "$SEEN" != waiting ] || fail "the fake Claude read as waiting before it drew its prompt"
: > "$T/draw"
KEY=""; for _ in $(seq 80); do KEY=$(python3 -c "import json,sys;d=json.load(open('$STATE/agents.json'));print(next((r['key'] for r in d['agents'] if r['state']=='waiting' and r['window_id']==$WID),''))" 2>/dev/null); [ -n "$KEY" ] && break; sleep 0.25; done
[ -n "$KEY" ] || fail "the fake Claude never read as waiting in agents.json"
echo "  ok   $KEY reads as waiting"
# the Inbox's binding: the scanner's fingerprint of the whole request (as kitty's watcher read it) at the pane's width must be what
# `answer` reads back through `kitty @ get-text` and `kitty @ ls`; a wrong width or fingerprint is refused before anything is typed.
# The two spaces drawn where the command wraps are spacing the card cannot show, so the Inbox offers only Jump (no pin of its own).
PIN=""; for _ in $(seq 80); do PIN=$(PYTHONPATH="$HOME_DIR/python" python3 -c "import kittymux_inbox as I, kittymux_answer as A
e = next((e for e in I.load('$STATE') if e.get('kind') == 'permission' and str(e.get('w')) == '$WID' and e.get('prompt_fp')), None)
print(f\"{e['prompt_fp']}:{e['prompt_cols']}:{e.get('prompt_jump', '')}:{A.event_expect(e)}\" if e else '')" 2>/dev/null); [ -n "$PIN" ] && break; sleep 0.25; done
[ -n "$PIN" ] || fail "the scanner made no bound permission event for the fake Claude"
case $PIN in *:*:spacing:None) PIN=${PIN%:spacing:None} ;; *) fail "the wrapped two-space request was not Jump-only for spacing ($PIN)" ;; esac
echo "  ok   the two spaces drawn at the wrap make the event Jump-only (bound, no Allow/Deny)"
# a row wider than the pane wraps on screen but is one row in kitty's text, for the scanner and for `kitty @ get-text` alike: the pin
# below matches only if they agree, and the card keeps it one row (kittymux_state.request_card), never two joined by a space
LONG="Clears the build cache, $(printf 'z%.0s' $(seq 230))"
pane | grep -qx "   $LONG" || fail "kitty's text split a row the pane wrapped ($(pane | grep -c zzz) lines with it)"
PYTHONPATH="$HOME_DIR/python" python3 -c "import kittymux_inbox as I, sys
e = next(e for e in I.load('$STATE') if e.get('kind') == 'permission' and str(e.get('w')) == '$WID' and e.get('prompt_fp'))
sys.exit(0 if '$LONG' in [r.strip() for r in e['body'].split(chr(10))] else 1)" || fail "the card did not keep the wrapped row whole"
echo "  ok   a row the pane wrapped is one row in kitty's text and on the card"
out=$(ans "$KEY" allow --prompt-id "$PIN" --dry-run); rc=$?
[ $rc = 3 ] && printf '%s' "$out" | grep -q "open its pane" || fail "the scanner's pin $PIN did not match the live pane (rc $rc: $out)"
out=$(ans "$KEY" allow --prompt-id "${PIN%%:*}:$(( ${PIN##*:} + 1 ))"); rc=$?
[ $rc = 3 ] && printf '%s' "$out" | grep -q "resized" || fail "a pin made at another width was not refused as a resize (rc $rc: $out)"
out=$(ans "$KEY" allow --prompt-id "0123456789abcdef:${PIN##*:}"); rc=$?
[ $rc = 3 ] && printf '%s' "$out" | grep -q "prompt changed" || fail "a pin for another request was not refused (rc $rc: $out)"
# the request is read exactly as drawn: the two spaces the fake Claude drew before its line break are there, a line with nothing drawn
# after it has no padding, and a pin made for the same request with ONE space there is another request
pane | grep -q 'rm -rf "build  $' || fail "kitty did not keep the spaces drawn at a line's end ($(pane | grep -n build | cat -A))"
pane | grep -q '^ Bash command$' || fail "kitty padded a line past what was drawn ($(pane | grep -n Bash | cat -A))"
ONE=$(pane | PYTHONPATH="$HOME_DIR/python" python3 -c "import sys, kittymux_inbox as I, kittymux_state as S
print(I.prompt_fp(S.request_text(sys.stdin.read().replace('build  \n', 'build \n'))))")
out=$(ans "$KEY" allow --prompt-id "$ONE:${PIN##*:}"); rc=$?
[ $rc = 3 ] && printf '%s' "$out" | grep -q "prompt changed" || fail "one space less at a line's end was not refused (rc $rc: $out)"
pane | grep -q "GOT:" && fail "a refused bound answer still typed into the pane"
echo "  ok   the Inbox's pin ($PIN) matches the live pane; another width, request or line-end space is refused and nothing is typed"
out=$(ans "$KEY" allow --expect "Delete the database?"); rc=$?
[ $rc = 3 ] || fail "a different question was not refused (rc $rc: $out)"
pane | grep -q "GOT:" && fail "a refused answer still typed into the pane"
echo "  ok   a changed question is refused and nothing is typed"
for action in allow deny text; do
    out=$(ans "$KEY" "$action" --prompt-id "$PIN"); rc=$?
    [ "$rc" = 3 ] && echo "$out" | grep -q "answer in the pane" || fail "$action did not redirect to the pane ($out)"
    pane | grep -q "GOT:" && fail "$action typed into a screen prompt"
done
kitty @ --to "$SOCK" ls | python3 -c "import json,sys
assert any(t['is_active'] and w['is_active'] and w['id']==$WID for o in json.load(sys.stdin) for t in o['tabs'] for w in t['windows'])" || fail "did not focus the prompt"
# Positive control. If the fake agent stopped reading, this test could never detect unsafe typing.
kitty @ --to "$SOCK" send-text --match "id:$WID" z
for _ in $(seq 40); do pane | grep -q 'GOT:z' && break; sleep 0.125; done
pane | grep -q 'GOT:z' || fail "the fake prompt did not receive the control key"
out=$(ans "$KEY" allow); rc=$?
[ $rc = 3 ] || [ $rc = 1 ] || fail "an answer with no prompt on screen was not refused (rc $rc: $out)"
echo "  ok   with the prompt gone, an answer is refused"
tripwire || exit 1
echo "  ok   no other kitty on this machine was touched"
echo "PASS: a screen answer opens its pane without sending any keys"
