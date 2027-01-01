#!/usr/bin/env bash
# The command palette (ctrl+alt+shift+space → python/palette-kit.py → `kittymux act`) with REAL key and mouse events in a real kitty (socket-only, private config/state/socket):
# the chord opens it and lists the tabs and a needs-you event, typing filters, ONE Esc closes even with text in the query, the chord again closes it instead of stacking,
# Enter focuses a tab, Enter on a needs-you event jumps to its window, a click does it, a fixed action runs (quiet popups, then bring them back), and `kittymux act` refuses
# anything that is not one of the palette's own actions. Ends with a tripwire on every OTHER kitty on the machine. Needs Xvfb, xdotool, kitty >= 0.49, python3; else SKIP.
set -u
# An Xvfb kitty is not a client of the developer's Hyprland. A jump must not ask that compositor.
unset HYPRLAND_INSTANCE_SIGNATURE
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-palette.XXXXXX"); CFG=$T/cfg STATE=$T/state RUN=$T/run
mkdir -p "$CFG" "$STATE" "$RUN" "$T/a" "$T/b" "$T/c" "$T/data/fonts" "$T/cache" && chmod 700 "$STATE" "$RUN"
if [ "${SMOKE_REX:-}" != 1 ]; then export KITTYMUX_REX_ENDPOINT=unix://$T/unused-rex.sock; fi
cp "$HOME_DIR/assets/kittymux-icons.ttf" "$T/data/fonts/"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; [ -n "${KPID:-}" ] && { echo "--- palette screen:"; screen | head -16; echo "--- tabs:"; tabs; }; [ -s "$T/k.log" ] && tail -5 "$T/k.log"; [ -s "$STATE/sidebar-kit-err.log" ] && tail -5 "$STATE/sidebar-kit-err.log"; exit 1; }
for n in $(seq 500 529); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1200x800x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
for f in "$HOME_DIR"/python/tab_bar.py "$HOME_DIR"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
sed "s|@KITTYMUX_HOME@|$HOME_DIR|g" "$HOME_DIR/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"
printf 'allow_remote_control socket-only\nlisten_on unix:${XDG_RUNTIME_DIR}/mykitty\nconfirm_os_window_close 0\nfont_family JetBrainsMono Nerd Font Mono\ninclude %s/kittymux.conf\ninclude %s/kittymux-keys.conf\ngeninclude %s/python/kittymux_layout.py\n' "$HOME_DIR" "$CFG" "$HOME_DIR" > "$CFG/kitty.conf"
if [ "${SMOKE_THEME:-}" = light ]; then
    printf 'foreground #4c4f69\nbackground #eff1f5\nactive_border_color #1e66f5\ncolor9 #d20f39\ncolor10 #40a02b\ncolor11 #df8e1d\ncolor12 #1e66f5\n' >> "$CFG/kitty.conf"
fi
cat > "$T/session" <<S
new_tab main
cd $T/a
launch --title shell sh
new_tab api
cd $T/b
launch --title api-shell sh
new_tab web
cd $T/c
launch --title web-shell sh
focus_tab 0
S
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do [ -S "$s" ] && case "$s" in "$RUN"/*) ;; *) kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))';; esac; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY=$DISP XDG_RUNTIME_DIR=$RUN XDG_DATA_HOME=$T/data XDG_CACHE_HOME=$T/cache KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_STATE=$STATE KITTYMUX_NOTIFY=0 KITTYMUX_PXBAR=0 KITTYMUX_USAGE_LIVE=0 \
  KITTYMUX_SOCKET_DIRS=$RUN \
  kitty -o linux_display_server=x11 --class kmx-palette --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 80); do ls "$RUN"/mykitty-* >/dev/null 2>&1 && break; sleep 0.25; done; sleep 3
SOCK=unix:$(ls "$RUN"/mykitty-* | head -1)
X() { DISPLAY=$DISP xdotool "$@"; }
W=$(X search --onlyvisible --class kmx-palette | head -1); X windowsize "$W" 1190 790; sleep 0.4; X windowsize "$W" 1200 800; X windowfocus "$W" 2>/dev/null; sleep 0.8
nwin() { kitty @ --to "$SOCK" ls | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'; }
active() { kitty @ --to "$SOCK" ls | python3 -c 'import sys,json
for o in json.load(sys.stdin):
    for t in o["tabs"]:
        if t["is_active"]: print(t["title"])'; }
tabs() { kitty @ --to "$SOCK" ls | python3 -c 'import sys,json
for o in json.load(sys.stdin):
    for t in o["tabs"]: print(" ", t["title"], len(t["windows"]), "(active)" if t["is_active"] else "")'; }
screen() { kitty @ --to "$SOCK" get-text --match cmdline:palette-kit --extent screen 2>/dev/null; }
wait_open() { for _ in $(seq 40); do screen | grep -Eq "Search tabs|Filter or create" && return 0; sleep 0.25; done; return 1; }
wait_text() { for _ in $(seq 40); do screen | grep -q -- "$1" && return 0; sleep 0.25; done; return 1; }
wait_gone() { for _ in $(seq 40); do screen | grep -q -- "$1" || return 0; sleep 0.25; done; return 1; }
wait_closed() { for _ in $(seq 20); do [ -z "$(screen)" ] && return 0; sleep 0.25; done; return 1; }
wait_active() { for _ in $(seq 24); do [ "$(active)" = "$1" ] && return 0; sleep 0.25; done; return 1; }
win_of_tab() { kitty @ --to "$SOCK" ls | python3 -c 'import sys,json
for o in json.load(sys.stdin):
    for t in o["tabs"]:
        if t["title"] == sys.argv[1]: print(t["windows"][0]["id"])' "$1"; }
K() { X key --clearmodifiers "$@"; }
shot() { [ -n "${SMOKE_SHOT:-}" ] && command -v import >/dev/null 2>&1 && { DISPLAY=$DISP import -window root "$SMOKE_SHOT.$1.png" 2>/dev/null; }; return 0; }
CHORD=ctrl+alt+shift+space
base=$(nwin)
[ "$(active)" = main ] || fail "setup: the rig should start on the 'main' tab (active: $(active))"

# The new page shortcuts share the reader with each other and the original chords.
K ctrl+shift+p; wait_open || fail "Ctrl+Shift+P did not open the palette"
K ctrl+shift+p; wait_closed || fail "Ctrl+Shift+P did not toggle the palette"
K ctrl+comma; wait_text "Settings" || fail "Ctrl+, did not open Settings"
K ctrl+shift+p; wait_open || fail "could not switch from Settings to the palette"
[ "$(nwin)" = $((base + 1)) ] || fail "a second card stacked over Settings"
K ctrl+comma; wait_gone "Search tabs" && wait_text "Settings" || fail "could not switch back to Settings"
[ "$(nwin)" = $((base + 1)) ] || fail "a second card stacked over the palette"
K ctrl+comma; wait_closed || fail "Ctrl+, did not toggle Settings"
[ "$(nwin)" = "$base" ] || fail "a card stayed open"
echo "  ok   Ctrl+Shift+P and Ctrl+, switch and close one card"

# a needs-you event about the api tab's window, written with the real inbox module (pid = this kitty, so a jump can find it)
API_WIN=$(win_of_tab api); [ -n "$API_WIN" ] || fail "setup: no api tab"
KPID_REAL=$(python3 -c 'import re,sys;print(re.search(r"mykitty-(\d+)", sys.argv[1]).group(1))' "$SOCK")
HOME_DIR_FOR_PY=$HOME_DIR python3 - "$STATE" "$KPID_REAL" "$API_WIN" <<'PY'
import os, sys, time
sys.path.insert(0, os.path.join(os.environ["HOME_DIR_FOR_PY"], "python"))
import kittymux_inbox as I
state, pid, win = sys.argv[1], int(sys.argv[2]), sys.argv[3]
ev = I.make_event("permission", "claude", win, "screen", time.time() - 120, pid=pid, tab="api", title="Do you want to proceed?", body="rm -rf node_modules")
I.add(state, ev)
PY

# 1. the chord opens the palette: the search field, the needs-you event, and every tab
K $CHORD; wait_open || fail "$CHORD did not open the palette"
wait_text "Needs you" || fail "the needs-you event never appeared (is 'kittymux pick --json' working in the rig?)"
out=$(screen)
for t in main api web; do echo "$out" | grep -q "$t" || fail "the palette should list the tab $t"; done
echo "$out" | grep -q "rm -rf node_modules" || fail "the needs-you event text is missing"
echo "$out" | grep -q "Actions" || fail "the Actions group is missing"
shot palette
echo "  ok   $CHORD opens the palette: the event, the three tabs and the actions are listed"

if [ "${SMOKE_REX:-}" = 1 ]; then
  wait_text "calm-otter" || fail "local Rex session missing"
  wait_text "remote-build" || fail "remote Rex session missing"
  wait_text "Rex · studio" || fail "remote Rex host header missing"
  shot rex-sessions
  K 1; wait_text "Rex session" || fail "1 did not open Rex session details"
  wait_text "1 block" || fail "Rex session details did not show the window"
  K Escape; wait_closed || fail "Escape did not close Rex details"
  K $CHORD; wait_text "Filter or create" || fail "Rex filter did not reopen"
  NAME=synthetic-garden-${SMOKE_THEME:-dark}
  X type --delay 45 "$NAME"
  wait_text "New session $NAME" || fail "unmatched Rex session name did not offer to create"
  shot rex-create
  K Return; wait_text "1 block" || fail "Enter did not create the Rex session"
  rex --autostart=false -S "$KITTYMUX_REX_ENDPOINT" ls --json | grep -q "$NAME" || fail "new Rex session missing from server"
  K Escape; wait_closed || fail "Escape did not close new Rex session details"
  K $CHORD; wait_open || fail "palette did not reopen after the Rex tests"
  wait_text "Needs you" || fail "opening Rex changed the existing attention event"
  echo "  ok   Rex hosts, digit shortcut, explicit filter-or-create, and session details"
fi

# 2. typing filters; ONE Esc closes immediately even with text in the query
X type --delay 70 "web"; wait_gone "api-shell" || true
sleep 0.4
out=$(screen)
echo "$out" | grep -q "web" || fail "typing 'web' should keep the web tab"
echo "$out" | grep -q "rm -rf node_modules" && fail "typing web should filter out the api event"
K Escape; wait_closed || fail "one Esc with text in the query should close the palette immediately"
[ "$(nwin)" = "$base" ] || fail "window count changed after closing ($(nwin) vs $base)"
echo "  ok   typing filters; one Esc closes immediately; no window left behind"

# 2b. in a split (focus the smaller pane), the palette covers the largest pane
MAIN_WIN=$(win_of_tab main); [ -n "$MAIN_WIN" ] || fail "setup: no main tab window"
kitty @ --to "$SOCK" launch --match "id:$MAIN_WIN" --location=vsplit --bias=25 --title small-pane sh >/dev/null 2>&1
for _ in $(seq 30); do
  cnt=$(kitty @ --to "$SOCK" ls | python3 -c 'import json,sys; print(sum(len([w for w in t["windows"] if not w.get("is_overlay")]) for o in json.load(sys.stdin) for t in o["tabs"] if t["is_active"]))')
  [ "${cnt:-0}" -ge 2 ] && break
  sleep 0.1
done
[ "${cnt:-0}" -ge 2 ] || fail "setup: second split pane did not open in the active main tab (count=${cnt:-0})"
read -r BIG SMALL BIGC SMALLC <<EOF
$(kitty @ --to "$SOCK" ls | python3 -c '
import json, sys
ws = [w for o in json.load(sys.stdin) for t in o["tabs"] if t["is_active"] for w in t["windows"] if not w.get("is_overlay")]
big = max(ws, key=lambda w: w["columns"] * w["lines"])
small = min(ws, key=lambda w: w["columns"] * w["lines"])
print(big["id"], small["id"], big["columns"], small["columns"])
')
EOF
[ "$BIG" != "$SMALL" ] || fail "setup: expected two distinct panes in the active tab (big=$BIG small=$SMALL)"
kitty @ --to "$SOCK" focus-window --match "id:$SMALL" >/dev/null 2>&1
focused=0
for _ in $(seq 20); do
  if kitty @ --to "$SOCK" ls | python3 -c 'import json,sys; sys.exit(0 if any(w.get("id")==int(sys.argv[1]) and w.get("is_focused") for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"]) else 1)' "$SMALL"; then
    focused=1; break
  fi
  sleep 0.1
done
[ "$focused" = 1 ] || fail "setup: small-pane ($SMALL) did not receive focus"
if [ "$BIGC" -le "$SMALLC" ]; then
  kitty @ --to "$SOCK" resize-window --match "id:$SMALL" --increment -40 --axis horizontal >/dev/null 2>&1 || \
    kitty @ --to "$SOCK" action --match "id:$SMALL" resize_window narrower 40 >/dev/null 2>&1
  for _ in $(seq 20); do
    read -r BIGC SMALLC <<EOF
$(kitty @ --to "$SOCK" ls | python3 -c '
import json, sys
ws = [w for o in json.load(sys.stdin) for t in o["tabs"] if t["is_active"] for w in t["windows"] if not w.get("is_overlay")]
big = max(ws, key=lambda w: w["columns"] * w["lines"])
small = min(ws, key=lambda w: w["columns"] * w["lines"])
print(big["columns"], small["columns"])
')
EOF
    [ "$BIGC" -gt "$SMALLC" ] && break
    sleep 0.1
  done
fi
[ "$BIGC" -gt "$SMALLC" ] || fail "setup: could not make uneven split (big=$BIGC small=$SMALLC cols)"
K $CHORD; wait_open || fail "palette did not open in a split"
read -r OVLC <<EOF
$(kitty @ --to "$SOCK" ls | python3 -c '
import json, sys
for o in json.load(sys.stdin):
    for t in o["tabs"]:
        if not t["is_active"]:
            continue
        ov = next((w for w in t["windows"] if "palette-kit" in " ".join(w.get("cmdline") or [])), None)
        if ov:
            print(ov["columns"]); break
')
EOF
[ -n "$OVLC" ] && [ "$OVLC" -ge "$BIGC" ] || fail "palette should open over the largest pane (overlay ${OVLC:-?} vs big $BIGC cols)"
rm -f "$T/geo.json"; kitty @ --to "$SOCK" kitten --match "id:$SMALL" "$HOME_DIR/tests/probe_geometry.py" "$T/geo.json" >/dev/null 2>&1
geo_ok=0
for _ in $(seq 30); do
  if python3 -c 'import json,sys; json.load(open(sys.argv[1]))' "$T/geo.json" 2>/dev/null; then
    geo_ok=1; break
  fi
  sleep 0.1
done
[ "$geo_ok" = 1 ] || fail "geometry probe did not produce valid JSON"
python3 - "$T/geo.json" "$BIGC" "$SMALLC" <<'PY' || fail "palette overlay geometry did not match the largest pane"
import json, os, sys
if int(sys.argv[2]) <= int(sys.argv[3]):
    sys.exit(0)
if not os.path.isfile(sys.argv[1]):
    sys.exit(1)
d = json.load(open(sys.argv[1]))
checked = False
for tab in d.values():
    panes = [w for w in tab["windows"] if not w["overlay"]]
    if len(panes) < 2:
        continue
    areas = [((w["g"][2]-w["g"][0])*(w["g"][3]-w["g"][1]), w) for w in panes]
    areas.sort(reverse=True)
    big = areas[0][1]
    overlays = [w for w in tab["windows"] if w["overlay"]]
    if not overlays:
        sys.exit(1)
    o = overlays[0]
    oa = (o["g"][2]-o["g"][0]) * (o["g"][3]-o["g"][1])
    ba = (big["g"][2]-big["g"][0]) * (big["g"][3]-big["g"][1])
    checked = True
    sys.exit(0 if abs(oa - ba) < max(120, ba * 0.08) else 1)
sys.exit(0 if checked else 1)
PY
X type --delay 70 "main"
query_ok=0
for _ in $(seq 40); do
  snap=$(screen)
  if printf '%s\n' "$snap" | python3 -c '
import sys
lines = sys.stdin.read().splitlines()
text = "\n".join(lines)
main_lines = [ln for ln in lines if "main" in ln]
sys.exit(0 if len(main_lines) >= 2 and "rm -rf node_modules" not in text else 1)
'; then
    query_ok=1; break
  fi
  sleep 0.2
done
[ "$query_ok" = 1 ] || fail "typing 'main' did not filter to the main tab row"
K Return; wait_closed || fail "Enter in a split should close the palette"
wait_active main || fail "palette action should still target the origin tab (active: $(active))"
echo "  ok   in a split the palette covers the largest pane and actions still hit the origin pane"
base=$(nwin)

# 3. the chord again closes it instead of stacking a second palette
K $CHORD; wait_open || fail "palette did not reopen"
K $CHORD; wait_closed || fail "pressing the chord again did not close it"
[ "$(nwin)" = "$base" ] || fail "the second chord stacked another overlay ($(nwin) windows, base $base)"
echo "  ok   the chord again closes the palette (no stacking)"

# 4. Enter on a tab focuses it, after the overlay is gone
K $CHORD; wait_open || fail "palette did not reopen"
X type --delay 70 "web"; sleep 0.6
K Return; wait_closed || fail "Enter did not close the palette"
wait_active web || fail "Enter on the web tab should focus it (active: $(active))"
[ "$(nwin)" = "$base" ] || fail "window count changed ($(nwin) vs $base)"
echo "  ok   Enter on a tab closes the palette and focuses that tab"

# 5. Enter on the needs-you event jumps to the api window (and marks it read)
K $CHORD; wait_open || fail "palette did not reopen"
wait_text "Needs you" || fail "event missing on the second open"
K Return; wait_closed || fail "Enter on the event did not close the palette"
wait_active api || fail "Enter on the needs-you event should jump to the api tab (active: $(active))"
python3 - "$STATE" "$HOME_DIR" <<'PY' || fail "the jumped-to event should be marked read"
import os, sys
sys.path.insert(0, os.path.join(sys.argv[2], "python"))
import kittymux_inbox as I
ev = [e for e in I.load(sys.argv[1]) if e["kind"] == "permission"]
sys.exit(0 if ev and all(e["status"] != "unread" for e in ev) else 1)
PY
echo "  ok   Enter on a needs-you event jumps to its window and marks it read"

# 6. a click does it: filter to one row, click it (and a click beside the card closes it, checked after)
K $CHORD; wait_open || fail "palette did not reopen"
X type --delay 70 "main"; sleep 0.7
rm -f "$T/geo.json"; kitty @ --to "$SOCK" kitten --match title:web-shell "$HOME_DIR/tests/probe_geometry.py" "$T/geo.json" >"$T/probe.out" 2>&1; sleep 0.5
screen > "$T/pal.txt"                     # the row is found where the card DREW it (the card floats; its rows are not at a fixed line)
XY=$(python3 - "$T/geo.json" "$T/pal.txt" <<'PY'
import json, sys
d = json.load(open(sys.argv[1]))
lines = open(sys.argv[2], encoding="utf-8").read().split("\n")
row = max((i for i, ln in enumerate(lines) if "main" in ln), default=None)     # the last one: the first is the search line
if row is None:
    sys.exit(1)
for t in d.values():
    for w in t["windows"]:
        if w["overlay"]:
            l, tp, r, b = w["g"]; cw, ch = (r - l) / w["cols"], (b - tp) / w["lines"]
            print(int(l + w["cols"] * cw / 2), int(tp + row * ch + ch / 2)); sys.exit(0)
sys.exit(1)
PY
) || fail "could not find the palette's first row ($(cat "$T/probe.out" 2>/dev/null | tail -3))"
set -- $XY
X mousemove "$1" "$2"; sleep 0.25; X mousedown 1; sleep 0.08; X mousemove_relative 2 1; sleep 0.08; X mouseup 1; sleep 0.8
wait_closed || fail "a click on a row should close the palette"
wait_active main || fail "clicking the main row should focus the main tab (active: $(active))"
echo "  ok   a (slightly wobbly) left click on a row does it"

# 7. a fixed action: quiet the popups (a flag in the private state), then bring them back
K $CHORD; wait_open || fail "palette did not reopen"
X type --delay 70 "quiet popups"; sleep 0.6
K Return; wait_closed || fail "the mute action did not close the palette"
for _ in $(seq 20); do ls "$STATE" | grep -qi "mute" && break; sleep 0.25; done
ls "$STATE" | grep -qi "mute" || fail "the 'quiet popups' action should leave a mute flag in the state dir ($(ls "$STATE" | tr '\n' ' '))"
K $CHORD; wait_open || fail "palette did not reopen"
X type --delay 70 "bring popups"; sleep 0.6
K Return; wait_closed || fail "the unmute action did not close the palette"
for _ in $(seq 20); do ls "$STATE" | grep -qi "mute" || break; sleep 0.25; done
ls "$STATE" | grep -qi "mute" && fail "the 'bring popups back' action should remove the mute flag ($(ls "$STATE" | tr '\n' ' '))"
echo "  ok   the fixed actions run (quiet the popups, bring them back)"

if [ "${SMOKE_REX:-}" = 1 ]; then
  settings() { kitty @ --to "$SOCK" get-text --match title:kittymux-settings --extent screen 2>/dev/null; }
  wait_settings() { for _ in $(seq 40); do settings | grep -q "$1" && return 0; sleep .25; done; return 1; }
  K $CHORD; wait_open || fail "palette did not reopen for Settings"
  X type --delay 50 "settings"
  wait_text "Settings" || fail "Settings action missing"
  K Return; wait_settings "Settings" || fail "Settings card did not open"
  K shift+g; wait_settings "Rex Server · Running" || fail "Server section did not report a running server"
  wait_settings "Connected clients" || fail "Server section did not show the client count"
  shot rex-settings
  K shift+g Return; wait_settings "ends shells" || fail "Stop did not ask for confirmation"
  shot rex-stop
  K Escape
  for _ in $(seq 20); do settings | grep -q "ends shells" || break; sleep .25; done
  rex --autostart=false -S "$KITTYMUX_REX_ENDPOINT" server status --json >/dev/null || fail "cancel stopped the throwaway server"
  K Escape
  for _ in $(seq 20); do [ -z "$(settings)" ] && break; sleep .25; done
  [ -z "$(settings)" ] || fail "Settings card did not close"
  echo "  ok   Settings shows server state and clients, and Escape cancels Stop"
fi

# 8. `kittymux act` refuses anything that is not a palette action, and changes nothing
for bad in '{"op":"rm"}' '{"op":"run","id":"rm -rf ~"}' '{"op":"spawn","agent":"--help","where":"tab"}' '{"op":"reopen","key":"../../etc/passwd"}' 'not json'; do
  KITTYMUX_STATE=$STATE XDG_RUNTIME_DIR=$RUN KITTYMUX_SOCKET_DIRS=$RUN "$HOME_DIR/bin/kittymux" act "$bad" >/dev/null 2>&1; rc=$?
  [ "$rc" = 2 ] || fail "kittymux act should refuse $bad with status 2 (got $rc)"
done
[ "$(nwin)" = "$base" ] || fail "a refused action changed the window count"
echo "  ok   kittymux act refuses five hostile actions and changes nothing"

# 9. View activity (Rex's): the palette's action opens the activity card; a stand-in agent (a `sleep` named claude: nothing real runs) that
#    waits on you is listed under Needs you with its folder; Enter jumps to it; one Esc closes the card
kitty @ --to "$SOCK" launch --match title:api-shell --title fake-agent --cwd "$T/b" bash -c "printf ' Bash command\\n   npx prisma db push\\n Do you want to proceed?\\n ❯ 1. Yes\\n   2. No\\n'; exec -a claude sleep 600" >/dev/null
AG_WIN=""; for _ in $(seq 20); do AG_WIN=$(kitty @ --to "$SOCK" ls | python3 -c 'import sys,json
print(next((w["id"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"] if w["title"] == "fake-agent"), ""))'); [ -n "$AG_WIN" ] && break; sleep 0.25; done
[ -n "$AG_WIN" ] || fail "setup: the stand-in agent did not start"
kitty @ --to "$SOCK" focus-window --match title:web-shell >/dev/null; sleep 0.4
seen_agent() { KITTYMUX_STATE=$STATE XDG_RUNTIME_DIR=$RUN KITTYMUX_SOCKET_DIRS=$RUN "$HOME_DIR/bin/kittymux" activity --json 2>/dev/null | grep -q '"state": "waiting"'; }
for _ in $(seq 60); do seen_agent && break; sleep 0.25; done
seen_agent || fail "the scanner never saw the stand-in agent waiting (kittymux activity --json)"
HOME_DIR_FOR_PY=$HOME_DIR python3 - "$STATE" "$KPID_REAL" "$AG_WIN" <<'PY'
import os, sys, time
sys.path.insert(0, os.path.join(os.environ["HOME_DIR_FOR_PY"], "python"))
import kittymux_inbox as I
state, pid, win = sys.argv[1], int(sys.argv[2]), sys.argv[3]
I.add(state, I.make_event("permission", "claude", win, "screen", time.time() - 180, pid=pid, tab="api", title="Run the migration?", body="db push"))
PY
K $CHORD; wait_open || fail "palette did not reopen"
X type --delay 70 "view activity"; sleep 0.6
K Return
for _ in $(seq 40); do screen | grep -q "Activity  " && break; sleep 0.25; done
screen | grep -q "Activity  " || fail "the palette's View activity did not open the activity card"
wait_text "Needs you" || fail "the waiting stand-in agent is not under Needs you"
screen | grep -q "3m" || fail "the activity row should say the agent has waited 3m"
shot activity
K Return; wait_closed || fail "Enter in the activity card should close it"
wait_active api || fail "Enter on the waiting agent should jump to its tab (active: $(active))"
K $CHORD; wait_open || fail "palette did not reopen"
X type --delay 70 "view activity"; sleep 0.6; K Return
for _ in $(seq 40); do screen | grep -q "Activity  " && break; sleep 0.25; done
K Escape; wait_closed || fail "one Esc should close the activity card"
echo "  ok   View activity lists the waiting agent under Needs you, jumps on Enter, closes on one Esc"

[ "$(others)" = "$OTHERS_BEFORE" ] || fail "another kitty on this machine was touched (windows $OTHERS_BEFORE -> $(others))"
echo "  ok   no other kitty on this machine was touched"
echo "PASS: command palette — the chord opens and closes it, typing filters, one Esc closes, split uses the largest pane, Enter and a click focus a tab or jump to an event, fixed actions run, hostile actions are refused"
