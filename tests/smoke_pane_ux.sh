#!/usr/bin/env bash
# Pane controls, the usage page and a pane header that follows a limit, using real keys in a private kitty.
set -eu
ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null || { echo "SKIP: $dep missing"; exit 0; }; done
RUN=$(mktemp -d /tmp/kmx-paneux.XXXXXX)
CFG=$RUN/cfg STATE=$RUN/state SOCK=unix:$RUN/sock
mkdir -p "$CFG" "$STATE" "$RUN/home"
KPID="" XPID=""
cleanup() { [ -z "$KPID" ] || kill "$KPID" 2>/dev/null || true; [ -z "$XPID" ] || kill "$XPID" 2>/dev/null || true; rm -rf "$RUN"; }
code=0
trap 'code=$?; if [ "$code" -ne 0 ]; then tail -35 "$RUN/kitty.log" 2>/dev/null; cat "$STATE/tab_bar-error.log" 2>/dev/null || true; fi; cleanup' EXIT
others() { for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do if [ -S "$s" ] && [ "$s" != "${SOCK#unix:}" ]; then kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'; fi; done; }
BEFORE=$(others)
for n in $(seq 420 449); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1400x900x24 >"$RUN/x.log" 2>&1 & XPID=$!
sleep 1
for f in "$ROOT"/python/tab_bar.py "$ROOT"/python/window_title_bar.py "$ROOT"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
sed "s|@KITTYMUX_HOME@|$ROOT|g" "$ROOT/kittymux-keys.conf.tpl" > "$CFG/keys.conf"
printf 'allow_remote_control socket-only\nconfirm_os_window_close 0\nwindow_padding_width 10\ninclude %s/kittymux.conf\ninclude %s/keys.conf\nwatcher %s/python/pane-state.py\ntab_bar_edge left\ntab_bar_min_tabs 1\nwindow_title_bar_min_windows 1\ngeninclude %s/python/kittymux_layout.py\n' "$ROOT" "$CFG" "$ROOT" "$ROOT" > "$CFG/kitty.conf"
cat > "$RUN/session" <<'S'
new_tab synthetic-project
layout splits
launch --title pane-one sh
launch --location=hsplit --title pane-two sh
launch --location=hsplit --title pane-three sh
S
# Hold only the private usage refresh so synthetic quota data remains observable.
mkdir -p "$RUN/bin"
PYTHON_REAL=$(command -v python3)
# shellcheck disable=SC2016 # Variables belong to the generated private wrapper.
printf '#!/bin/sh\ncase "$1" in */kittymux_usagecollect.py) sleep 20; exit 0;; esac\nexec "%s" "$@"\n' "$PYTHON_REAL" > "$RUN/bin/python3"
chmod +x "$RUN/bin/python3"
python3 - "$STATE/agent-usage.json" <<'PY'
import json,sys,time
json.dump({"ts":time.time(),"providers":[{"name":"codex","rows":[{"label":"5h","pct":100,"reset":"resets in 42 minutes"}]},{"name":"claude","rows":[{"label":"week","pct":24,"reset":"resets tomorrow"}],"note":"local snapshot"}]},open(sys.argv[1],'w'))
PY
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_PID -u KITTY_LISTEN_ON -u KITTYMUX_TARGET HOME="$RUN/home" PATH="$RUN/bin:$PATH" KITTYMUX_USAGE_LIVE=0 KITTYMUX_PXBAR=0 DISPLAY="$DISP" KITTY_CONFIG_DIRECTORY="$CFG" KITTYMUX_STATE="$STATE" KITTYMUX_HOME="$ROOT" KITTYMUX_SOCKET_DIRS="$RUN" KITTYMUX_NOTIFY=0 KITTYMUX_PANETITLE_DUMP=1 KITTYMUX_BAR_DUMP=1 LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa kitty -o linux_display_server=x11 --class kmx-paneux --listen-on "$SOCK" --session "$RUN/session" > "$RUN/kitty.log" 2>&1 & KPID=$!
for _ in $(seq 60); do [ ! -S "$RUN/sock" ] || break; sleep .25; done
[ -S "$RUN/sock" ] || { cat "$RUN/kitty.log"; exit 1; }
sleep 2
X() { DISPLAY="$DISP" xdotool "$@"; }
RC() { kitty @ --to "$SOCK" "$@"; }
W=$(X search --class kmx-paneux | head -1)
X windowsize "$W" 1400 900
X windowfocus "$W"
sleep 1
SNAP() { RC kitten "$ROOT/tests/pane_snapshot.py" 1; }
for _ in $(seq 20); do
  SNAP > "$RUN/before.json"
  python3 -c "import json,sys;s=json.load(open(sys.argv[1]));sys.exit(len(s['windows'])!=3 or len(s['rects'])!=3)" "$RUN/before.json" 2>/dev/null && break
  sleep .25
done
python3 -c "import json,sys;s=json.load(open(sys.argv[1]));assert len(s['windows'])==len(s['rects'])==3, s" "$RUN/before.json"
X key ctrl+alt+shift+semicolon
sleep 1.5
RC get-text --match title:kittymux-panes | grep -q 'Pane controls'
X key r
sleep .8
SNAP > "$RUN/rotated.json"
python3 - "$RUN/before.json" "$RUN/rotated.json" <<'PY'
import json,sys
before,after=[json.load(open(p)) for p in sys.argv[1:]]
assert before['rects']!=after['rects'], 'native rotate changed no geometry'
assert {w['id'] for w in before['windows']}=={w['id'] for w in after['windows']}
PY
X key ctrl+alt+shift+semicolon
sleep .4
X key Escape
sleep .4
RC ls | python3 -c 'import json,sys;assert sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"])==3'
# Usage is a page of the card. An old-format cache (no numeric sidecars) still reads: Codex at 100 %, its reset as a countdown.
card() { RC get-text --match cmdline:palette-kit --extent screen 2>/dev/null || true; }
X key ctrl+alt+u
for _ in $(seq 40); do card > "$RUN/usage.txt"; if grep -q '100%' "$RUN/usage.txt"; then break; fi; sleep .25; done
grep -q '100%' "$RUN/usage.txt" && grep -q '42m' "$RUN/usage.txt" || { echo 'FAIL: the usage page:'; cat "$RUN/usage.txt"; exit 1; }
X key Escape
for _ in $(seq 24); do [ -n "$(card)" ] || break; sleep .25; done
RC ls | python3 -c 'import json,sys;assert sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"])==3'
# A screen-derived agent limit updates native pane captions without a title change.
# `exec -a` is bash's: the panes run `sh`, which is dash on the CI runner (bash on a desktop), where it fails and the pane never looks like an agent
RC send-text --match id:2 "printf '\nUsage limit reached\n'; exec bash -c 'exec -a codex sleep 60'"$'\n'
for _ in $(seq 100); do                                   # ~30 s: the scan, then the title bar's redraw, on a slow runner
    if python3 - "$STATE/scan-$KPID.json" "$STATE/panetitle-dump.json" <<'PYCODE'
import json,sys
try:
    scan,titles=[json.load(open(p)) for p in sys.argv[1:]]
    assert scan['2']['state']=='limited'
    assert '●' in titles['2']      # the mark for "needs you"
except (OSError,KeyError,ValueError,AssertionError):
    sys.exit(1)
PYCODE
    then break; fi
    sleep .3
done
python3 - "$STATE/panetitle-dump.json" "$STATE/scan-$KPID.json" <<'PYCODE'
import json,sys
d = json.load(open(sys.argv[1]))
try:
    scan = json.load(open(sys.argv[2])).get('2')
except (OSError, ValueError):
    scan = 'unreadable'
assert '●' in d['2'], 'native caption did not refresh its limit state; the scan says window 2 is: ' + repr(scan)[:300] + '; its caption: ' + repr(d['2'])[:200]
PYCODE
[ "$(others)" = "$BEFORE" ] || { echo 'FAIL: another kitty was touched'; exit 1; }
[ ! -s "$STATE/tab_bar-error.log" ] || { cat "$STATE/tab_bar-error.log"; exit 1; }
echo 'PASS: pane controls rotate and cancel, the usage page, a live limit in the pane header; other kitties untouched'
