#!/usr/bin/env bash
# Answering an agent from outside its pane, in a real kitty with real keys and a stand-in Claude that runs real hooks (tests/fake_agent.py):
# a reply lands in its prompt and is not sent, and not in a menu kirX does not know; a menu, with a counter running above it, takes no allow and no words, and one Escape for a deny that names its request; the card adds the
# permission hook after one yes, with a backup; a mouse button held on Allow while another request takes the place of that one decides nothing; then the card and
# `kirx answer` decide exactly the request they show, and looking at the pane hands the question back to the agent. Ends with a control that must be
# seen (an Enter that does send, a typed yes that does allow) and a tripwire on every other kitty.
#   bash tests/smoke_answers.sh                          expect: PASS (about 50 s)
#   KMX_SHOT=DIR KMX_THEME=dark|light KMX_SIZE=1240x800  also draws the card as pictures into DIR (and checks the same things, by effect)
# Private HOME, settings, state and socket; its own screen (tests/xvfb.sh). Needs Xvfb, xdotool, kitty, python3 (pictures: ImageMagick); else SKIP.
set -u
unset HYPRLAND_INSTANCE_SIGNATURE
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-ans.XXXXXX"); CFG=$T/cfg STATE=$T/state RUN=$T/run H=$T/home
mkdir -p "$CFG" "$STATE" "$RUN" "$H/.claude" "$H/code/web" "$T/bin" "$T/fake" "$T/data/fonts"; chmod 700 "$STATE" "$RUN"
SIZE=${KMX_SIZE:-1240x800} SHOT=${KMX_SHOT:-} THEME=${KMX_THEME:-dark}
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty*; do [ -S "$s" ] && kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
fail() { echo "FAIL: $*"; echo "--- card:"; card | head -14; echo "--- pane:"; pane | tail -12; echo "--- log:"; tail -5 "$T/fake/log" 2>/dev/null; tail -4 "$T/k.log"; for l in "$STATE"/*err*.log; do [ -s "$l" ] && tail -8 "$l"; done; exit 1; }
cp "$HOME_DIR/tests/fake_agent.py" "$T/bin/claude"; chmod +x "$T/bin/claude"
cp "$HOME_DIR/assets/kittymux-icons.ttf" "$T/data/fonts/"; INTER=$HOME/.local/share/fonts/Inter; [ -d "$INTER" ] && ln -s "$INTER" "$T/data/fonts/"
printf '{"theme": "dark"}' > "$H/.claude/settings.json"; BEFORE=$(sha256sum < "$H/.claude/settings.json")
for f in "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
sed "s|@KITTYMUX_HOME@|$HOME_DIR|g" "$HOME_DIR/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"
cat > "$CFG/kitty.conf" <<C
allow_remote_control socket-only
listen_on unix:$RUN/mykitty
confirm_os_window_close 0
font_family JetBrainsMono Nerd Font Mono
font_size 10.5
remember_window_size no
include $HOME_DIR/kittymux.conf
watcher $HOME_DIR/python/pane-state.py
geninclude $HOME_DIR/python/kittymux_layout.py
include kittymux-keys.conf
C
if [ "$THEME" = light ]; then
  printf 'foreground #1f2328\nbackground #ffffff\nactive_border_color #0969da\nactive_tab_background #f6f8fa\ninactive_tab_background #f6f8fa\ncolor9 #d1242f\ncolor10 #1a7f37\ncolor11 #bc6c00\ncolor12 #0969da\n'
else printf 'foreground #dce0e5\nbackground #0d1116\nactive_border_color #4c9df3\nactive_tab_background #0a0d13\ninactive_tab_background #0a0d13\ncolor9 #ff7b72\ncolor10 #56d364\ncolor11 #e3b341\ncolor12 #6cb6ff\n'; fi >> "$CFG/kitty.conf"
[ -n "$SHOT" ] || : > "$STATE/pxbar-off"
printf 'new_tab Fix the sync test\ncd %s\nlaunch claude\nnew_tab notes\ncd %s\nlaunch sh\nfocus_tab 1\n' "$H/code/web" "$H/code/web" > "$T/session"
bash "$HOME_DIR/tests/xvfb.sh" -noreset -screen 0 "${SIZE}x24" 3>"$T/display" >/dev/null 2>&1 & XPID=$!
for _ in {1..100}; do [ -s "$T/display" ] && break; sleep .05; done
DISP=:$(cat "$T/display"); [[ $DISP =~ ^:[1-9][0-9]{3}$ ]] || { echo "FAIL: no high test display"; exit 1; }
E=(env -i KITTYMUX_PAINTER="${KITTYMUX_PAINTER:-}" PATH="$T/bin:$PATH" HOME="$H" USER=me SHELL=/bin/sh LANG=C.UTF-8 XDG_RUNTIME_DIR="$RUN" XDG_DATA_HOME="$T/data" XDG_CACHE_HOME="$T/cache" XDG_CONFIG_HOME="$T/xcfg"
   KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN" KITTYMUX_NOTIFY=0 KITTYMUX_REX_ENDPOINT="unix://$T/no-rex.sock" FAKE_DIR="$T/fake")
"${E[@]}" TERM=xterm-256color DISPLAY="$DISP" __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS=2 KITTY_CONFIG_DIRECTORY="$CFG" \
  kitty -o linux_display_server=x11 --class kmx-ans --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
SOCK=unix:$RUN/mykitty-$KPID
for _ in $(seq 200); do [ -S "${SOCK#unix:}" ] && break; sleep .1; done; [ -S "${SOCK#unix:}" ] || fail "kitty never opened its socket"
X() { DISPLAY=$DISP xdotool "$@"; }
K() { kitty @ --to "$SOCK" "$@"; }
kirx() { "${E[@]}" "$HOME_DIR/bin/kirx" "$@" 2>&1; }
for _ in $(seq 60); do W=$(X search --onlyvisible --class kmx-ans 2>/dev/null | head -1); [ -n "$W" ] && break; sleep .1; done
until_() { local n=$1; shift; for _ in $(seq "$n"); do "$@" >/dev/null 2>&1 && return 0; sleep .15; done; return 1; }
cells() { K ls | python3 -c 'import json,sys; print(*next((w["columns"], w["lines"]) for t in json.load(sys.stdin)[0]["tabs"] if t["is_active"] for w in t["windows"] if w["is_active"]))'; }
CELLS=$(cells); resized() { [ "$(cells)" != "$CELLS" ]; }
X windowmove "$W" 0 0 windowsize "$W" $((${SIZE%x*} - 100)) $((${SIZE#*x} - 100)); until_ 40 resized || fail "kitty did not take another size"; X windowsize "$W" "${SIZE%x*}" "${SIZE#*x}" mousemove 5 $((${SIZE#*x} - 5)); X windowfocus "$W" 2>/dev/null
WID=$(K ls | python3 -c 'import sys,json; print(next(w["id"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if any("claude" in " ".join(p["cmdline"]) for p in w["foreground_processes"])))')
KEY=w$KPID.$WID
pane() { K get-text --match "id:$WID" 2>/dev/null; }
card() { K get-text --match cmdline:palette-kit 2>/dev/null; }
in_pane() { pane | grep -qF -- "$1"; }
in_card() { card | grep -qF -- "$1"; }
logged() { grep -qxF -- "$1" "$T/fake/log"; }
open_() { K ls | grep -q kittymux_modal; }
closed() { ! open_; }
looking() { K ls | python3 -c "import json,sys; sys.exit(0 if any(t['is_active'] and w['is_active'] and w['id']==$WID for o in json.load(sys.stdin) for t in o['tabs'] for w in t['windows']) else 1)"; }
offers() { kirx answer "$KEY" --json | python3 -c "import json,sys; d=json.load(sys.stdin); sys.exit(0 if d['$1'] else 1)"; }
idle() { [ "$(field state)" != waiting ]; }
field() { kirx answer "$KEY" --json | python3 -c "import json,sys; d=json.load(sys.stdin); print(d['$1'] if '$1' != 'request' else d['request']['id'])"; }
unread() { kirx inbox --json | python3 -c "import json,sys; sys.exit(0 if any('$1' in e.get('body','') and e['status']=='unread' for e in json.load(sys.stdin)['events']) else 1)"; }
pick() { open_ || fail "the card is gone before Enter: $*"; X key Return; }          # an Enter must never reach the agent because the card had closed
# A picture cannot be read back: only there, and only to look at it, does time stand in for what would be on screen (`see`, `pause`).
pause() { [ -z "$SHOT" ] || sleep "$1"; }
settled() { sleep .7; }         # the card takes no answer for its first 0.6 s (SETTLE_S). Counted from a page that is already on screen, so a slow machine only makes it longer
see() { [ -n "$SHOT" ] && { sleep "${2:-1.3}"; return 0; }; until_ 40 in_card "$1" || fail "the card does not show: $1"; }
snap() { [ -z "$SHOT" ] || { mkdir -p "$SHOT"; DISPLAY=$DISP import -window "$W" "$SHOT/$THEME-${SIZE%x*}-$1.png"; }; }
unwatched() { ! looking && { [ ! -d "$STATE/asks" ] || [ "$(cat "$STATE/asks/.looking-$KPID")" != "$WID" ]; }; }       # kitty's word, and what it tells the hooks
away() { K focus-tab --match title:notes; until_ 40 unwatched || fail "the agent's pane is still the one in front"; }
typed_bytes() { python3 -c 'import json,sys; sys.exit(0 if sys.argv[1].encode().decode("unicode_escape") in "".join(r[1] for r in map(json.loads, open(sys.argv[2])) if r[0]=="key") else 1)' "$1" "$T/fake/log"; }      # over all reads: one paste can arrive in several
counted() { [ "$(pane | grep -oE '^✻ [0-9]+' | tr -dc 0-9)" -ge 20 ]; }
about() {   # the activity page, then Tab on its first row: this agent
  K kitten --match "title:^sh$ or recent:0" "$HOME_DIR/python/modal-kit.py" activity >/dev/null 2>&1; until_ 40 open_ || fail "no card"
  see "Fix the sync test"; pause 1; X key Tab; see "Go to its pane"; }

# 1. a reply goes to the prompt, and is not sent
until_ 80 offers reply_id || fail "no reply is offered at the agent's prompt ($(kirx answer "$KEY"))"
about; snap finished; X key Down; pick "reply"; see "Type your reply"; snap reply-empty
X type --delay 12 "Good. Now run the linter on the changed files, fix what it finds, and tell me which rule was broken most often"; see "most often"; snap reply-typed
X keydown Return; until_ 40 in_pane "most often" || fail "the reply is not in the prompt"; sleep 1          # longer than a key takes to repeat (0.66 s): each repeat would send
open_ || fail "the agent's pane came to the front under a held Enter"; grep -q '"sent"' "$T/fake/log" && fail "a held Enter sent the reply"
X keyup Return; until_ 40 closed || fail "the card stayed open: $(printf 'a second try' | kirx answer "$KEY" text - --stay); $(kirx answer "$KEY" --json)"
until_ 40 in_pane "most often" || fail "the reply is not in the prompt"
until_ 20 looking || fail "the reply did not take you to its pane"
grep -q '"sent"' "$T/fake/log" && fail "the reply was sent"
typed_bytes '\x1b[200~Good. Now run the linter' || fail "the reply was not one paste"
echo "  ok   a reply from the card is in the prompt, unsent, and its pane is in front"
away; out=$(printf 'and the docs' | kirx answer "$KEY" text -); [ $? = 3 ] && [[ $out == *"already text"* ]] || fail "a draft was mixed with other words ($out)"
X key Return; until_ 20 grep -q '"sent"' "$T/fake/log" || fail "CONTROL: an Enter at the prompt was not seen, so nothing above proves it was not sent"
echo "  ok   a draft is left alone; control: your own Enter sends"
away; until_ 60 offers reply_id || fail "no reply is offered after the Enter"; seen=$(field reply_id); keys=$(grep -c '"key"' "$T/fake/log")
echo odd >> "$T/fake/do"; until_ 40 in_pane "Choose a mode" || fail "no unknown menu"
out=$(kirx answer "$KEY" text yes, go on --reply-id "$seen"); [ $? = 3 ] || fail "words were put in a menu kirX does not know ($out)"
[ "$(grep -c '"key"' "$T/fake/log")" = "$keys" ] || fail "something was typed into a menu kirX does not know"
echo "  ok   a menu kirX does not know, below an old prompt, takes no words"

# 2. without the hook: a menu takes a deny that names its request, and nothing else; the card offers the hook
away; echo "ask rm -rf build" >> "$T/fake/do"; until_ 60 logged '["menu", "rm -rf build"]' || fail "no menu"
keys=$(grep -c '"key"' "$T/fake/log"); until_ 60 counted || fail "the counter above the menu does not run"
until_ 40 offers menu_id || fail "no deny is offered at a menu"; menu=$(field menu_id)
for how in "allow" "allow --request-id $menu" "deny" "deny --request-id 0123456789abcdef" "text go on"; do
  # shellcheck disable=SC2086  # two words on purpose
  out=$(kirx answer "$KEY" $how); [ $? = 3 ] || fail "$how was not refused at a menu ($out)"; away
done
[ "$(grep -c '"key"' "$T/fake/log")" = "$keys" ] || fail "something was typed into a menu"
kirx answer "$KEY" deny --request-id "$menu" | grep -q "Cancelled with Escape" || fail "deny did not reach the menu that shows its request"
until_ 20 in_pane "The menu took '\\x1b'" || fail "the menu did not get exactly one Escape"
tail -n 1 "$T/fake/log" | grep -qF "u001b" && [ "$(grep -c '"key"' "$T/fake/log")" = $((keys + 1)) ] || fail "more than one Escape was typed"
kirx answer "$KEY" deny --request-id "$menu" >/dev/null; [ "$(grep -c '"key"' "$T/fake/log")" = $((keys + 1)) ] || fail "a second deny was typed after the menu had gone"
echo "  ok   a menu takes no allow and no words, and one Escape for a deny that names its request"
away; until_ 60 idle || fail "the agent is not back at its prompt after the Escape"      # past the grace for a repaint, so the next menu is a new request
echo "ask rm -rf dist" >> "$T/fake/do"; until_ 60 logged '["menu", "rm -rf dist"]' || fail "no second menu"; until_ 40 offers menu_id || fail "no deny is offered at the second menu"
until_ 40 unread "rm -rf dist" || fail "the inbox has no unread event for the second menu: $(kirx inbox --json | tail -c 900)"
[ "$(sha256sum < "$H/.claude/settings.json")" = "$BEFORE" ] || fail "the settings changed before the yes"
about; see "rm -rf dist"; see "Deny"; see "Allow and deny from here" 3; snap request-no-hook; X key Down Down; pick "allow and deny from here"; see "$H/.claude/settings.json"; see "Add the hook"; snap hook
[ "$(sha256sum < "$H/.claude/settings.json")" = "$BEFORE" ] || fail "the settings changed before the yes"
printf '{"theme": "light"}' > "$H/.claude/settings.json"; BEFORE=$(sha256sum < "$H/.claude/settings.json")          # the agent writes it while you read
settled; pick "add the hook to a file that changed"; see "The file changed meanwhile" .9; snap hook-again
[ "$(sha256sum < "$H/.claude/settings.json")" = "$BEFORE" ] || fail "a yes for other words changed the settings"
settled; pick "add the hook"
until_ 60 grep -q "mux-ask claude" "$H/.claude/settings.json" || fail "the yes did not add the hook"
see "No restart"; snap hook-added
cat "$H"/.claude/settings.json.bak-* | sha256sum | grep -qF "${BEFORE%% *}" || fail "no exact backup"
X key Escape; until_ 40 closed || fail "one Esc did not close the card"
echo "  ok   one yes on the card adds the hook beside an exact backup"
keys=$(grep -c '"key"' "$T/fake/log"); about; see "Deny"; settled; X key Down; pick "deny on the card"
until_ 40 in_pane "The menu took '\\x1b'" || fail "Deny on the card did not cancel the menu"
see "Cancelled with Escape" .8; snap cancelled
[ "$(grep -c '"key"' "$T/fake/log")" = $((keys + 1)) ] && tail -n 1 "$T/fake/log" | grep -qF "u001b" || fail "Deny on the card typed something other than one Escape"
X key Escape; until_ 40 closed || fail "the card stayed open after the deny"; until_ 60 idle
echo "  ok   Deny on the card cancels a menu no hook holds, with one Escape"

# 3. with it, no restart: the same agent's next request is decided on the card, whole and by its id
echo "ask npm run deploy -- --region eu-west-1" >> "$T/fake/do"; until_ 60 offers request || fail "the hook did not hold the request"
first=$(field request)
until_ 40 grep -q "\"hook_id\":\"$first\"" "$STATE/inbox-snapshot.json" || fail "no inbox event bound to this hook"
about; see "Run: npm run deploy -- --region eu-west-1"; see "in $H/code/web"; see "Allow"; snap request
settled; X key Down; pick "allow"; until_ 40 logged '["decision", "allow"]' || fail "Allow on the card did not reach the agent"
see "Sent to Claude"; snap allowed; X key Escape; until_ 40 closed
echo "ask git push" >> "$T/fake/do"; until_ 60 offers request || fail "the second request was not held"
out=$(kirx answer "$KEY" allow --request-id "$first"); [ $? = 3 ] || fail "the first request's id decided the second ($out)"
kirx answer "$KEY" deny --request-id "$(field request)" | grep -q "Sent to the permission hook" || fail "deny was not sent"
until_ 40 logged '["decision", "deny"]' || fail "the deny did not reach the agent"
echo "  ok   the card allows and kirx denies the exact request; an older id decides nothing"
# a button held down on Allow while another request takes the place of the one you read: the new one is not decided by letting go
allow_at() {        # AT: the middle of the Allow row in this window, by its line in the card's text, or in a picture by where the pick is drawn
  local row x y b
  if [ -n "$SHOT" ]; then
    DISPLAY=$DISP import -window "$W" "$T/a.png"; X key Down; pause .5; DISPLAY=$DISP import -window "$W" "$T/b.png"
    IFS='x+' read -r _ b _ y < <(convert "$T/a.png" "$T/b.png" -compose difference -composite -threshold 2% -format '%@' info:); AT="$((${SIZE%x*} / 2)) $((y + b * 2 / 5))"
  else
    cat > "$T/place.py" <<'PY'
from kittens.tui.handler import result_handler
def main(args): return ""
@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    w = next(w for w in boss.all_windows if "palette-kit" in " ".join(w.child.cmdline or w.child.argv))
    g, title = w.geometry, w.geometry.ynum - w.screen.lines       # a title bar takes the first row
    wide, high = (g.right - g.left) // g.xnum, (g.bottom - g.top) // g.ynum
    return f"{g.left + (g.right - g.left) // 2} {g.top + title * high} {high}"
PY
    row=$(card | grep -nE '(^|[^a-z])Allow( |$)' | tail -1 | cut -d: -f1); [ -n "$row" ] || fail "the card has no Allow row"
    read -r x y H < <(K kitten "$T/place.py"); AT="$x $((y + (row - 1) * H + H / 2))"
  fi; }
on_allow() { in_card "permission hook"; }
off_allow() { ! on_allow; }
# shellcheck disable=SC2086  # $AT is two numbers
over_allow() { X mousemove $AT; until_ 40 on_allow || { [ -n "$SHOT" ] && pause .5; } || fail "the pointer is not on the Allow row"; }
aside() { X mousemove ${AT% *} $((${AT#* } - ${H:-40})); until_ 40 off_allow || fail "the pointer did not leave the Allow row"; }               # the row above it. What was pressed before is taken by now: one queue
decisions() { grep -c '"decision"' "$T/fake/log"; }
another() { offers request && [ "$(field request)" != "$first" ]; }
echo "ask make lint" >> "$T/fake/do"; until_ 60 offers request || fail "the request for the mouse was not held"; first=$(field request)
about; see "Run: make lint"; allow_at; over_allow; settled; X mousedown 1; aside; over_allow; snap held-down          # aside and back: by then the press has been taken
kirx answer "$KEY" deny --request-id "$first" >/dev/null; echo "ask make test" >> "$T/fake/do"; until_ 60 another || fail "no second request"; had=$(decisions)
see "Run: make test"; settled; snap held-replaced; X mouseup 1; aside; snap let-go; over_allow
[ "$(decisions)" = "$had" ] && offers request || fail "letting go of a button held since the request before decided this one"
open_ || fail "letting go closed the card"
one_more() { [ "$(decisions)" = $((had + 1)) ]; }
X click 1; until_ 40 one_more || fail "CONTROL: a whole click on Allow was not seen"
[ "$(grep '"decision"' "$T/fake/log" | tail -1)" = '["decision", "allow"]' ] || fail "the click was not on Allow: $(tail -1 "$T/fake/log")"
see "Sent to Claude"; X mousemove 5 $((${SIZE#*x} - 5)) key Escape; until_ 40 closed
echo "  ok   a button held down since the request before decides nothing; control: a whole click allows"
# 4. an Allow is a person's: not a file with the right name, not a command without a terminal, not one an agent started; your typed yes in a pane is
printf '#!/bin/sh\n"$@"\n:\n' > "$T/bin/codex"; chmod +x "$T/bin/codex"
typed() { K send-text --match title:^sh$ "$1" >/dev/null; K send-key --match title:^sh$ enter >/dev/null; }
notes() { K get-text --match title:^sh$ 2>/dev/null; }
in_notes() { notes | grep -qF -- "$1"; }
echo "ask make check" >> "$T/fake/do"; until_ 60 offers request || fail "the request for the typed yes was not held"
had=$(decisions); id=$(field request); printf 'allow %s\n' "$id" > "$STATE/asks/$KEY.answer"
until_ 20 test ! -e "$STATE/asks/$KEY.answer" || fail "the hook left a file it did not ask for"
out=$(kirx answer "$KEY" allow --request-id "$id"); [ $? = 3 ] && [[ $out == *"only you can allow"* ]] || fail "an allow without a terminal was not refused ($out)"
typed "codex '$HOME_DIR/bin/kirx' answer $KEY allow"; until_ 40 in_notes "an agent started this" || fail "an allow an agent started was not refused: $(notes | tail -5)"
[ "$(decisions)" = "$had" ] && offers request || fail "something other than a person decided the request"
typed "'$HOME_DIR/bin/kirx' answer $KEY allow"; until_ 40 in_notes "Allow this? [y/N]" || fail "the terminal did not ask: $(notes | tail -5)"
[ "$(decisions)" = "$had" ] || fail "the request was decided before the yes"
typed y; until_ 40 in_notes "Sent to the permission hook" || fail "CONTROL: a typed yes was not taken: $(notes | tail -5)"
until_ 20 one_more && [ "$(grep '"decision"' "$T/fake/log" | tail -1)" = '["decision", "allow"]' ] || fail "the typed yes did not reach the agent"
echo "  ok   a bare file, a script and an agent cannot allow; control: a typed yes in a pane can"
if [ -z "$SHOT" ]; then
  had=$(decisions)
  printf 'ask echo %01900d end-of-command\n' 0 >> "$T/fake/do"
  until_ 60 offers request || fail "long command was not held"
  about; see "Next page"; card | grep -qE "^[ ]*Allow[ ]*$" && fail "Allow before the last page"
  for _ in {1..12}; do
    in_card "Next page" || break
    X key Page_Down; sleep .3
  done
  see "end-of-command"; see "Allow"; settled; X key Down; pick "allow the reviewed command"
  until_ 40 one_more || fail "the reviewed command did not reach the hook"
  see "Sent to Claude"; X key Escape; until_ 40 closed
  echo "  ok   the full command precedes Allow"
fi
echo "ask make release" >> "$T/fake/do"; until_ 60 offers request || fail "the third request was not held"
K focus-window --match "id:$WID"; until_ 20 logged '["menu", "make release"]' || fail "looking at the pane did not hand the question back"
offers request && fail "a request is still offered from outside after the agent took it back"
echo "  ok   looking at the pane hands the question back to the agent within three seconds"
[ "$(others)" = "$OTHERS_BEFORE" ] || { echo "FAIL: another kitty changed"; exit 1; }
for l in "$STATE"/*error.log; do [ -s "$l" ] && { tail -12 "$l"; echo "FAIL: kirX logged an error"; exit 1; }; done
echo "PASS: replies wait in the prompt, and only a live hook request is decided from outside"
