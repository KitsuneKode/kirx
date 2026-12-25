#!/usr/bin/env bash
# Where tabs are, in the text sidebar of a real kitty (the drawn one switched off): a heading with the project's name where it changes.
# Seven tabs in different repositories, a plain folder, a split and a linked worktree. Reads what the bar drew from the
# KITTYMUX_BAR_DUMP hook. Needs Xvfb, xdotool, kitty, git, python3; else SKIP.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty git python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-place.XXXXXX"); CFG=$T/cfg STATE=$T/state SOCK=unix:$T/sock
mkdir -p "$CFG" "$STATE" && chmod 700 "$STATE"; touch "$STATE/pxbar-off"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; [ -s "$STATE/tab_bar-error.log" ] && sed 's/^/  | /' "$STATE/tab_bar-error.log" | tail -12; [ -f "$STATE/bar-dump.json" ] && cat "$STATE/bar-dump.json"; exit 1; }
for n in $(seq 201 229); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1400x900x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
for _ in $(seq 40); do [ -S "/tmp/.X11-unix/X${DISP#:}" ] && break; sleep 0.25; done      # Xvfb accepts connections a moment after it starts
for f in tab_bar.py $(cd "$HOME_DIR/python" && ls kittymux_*.py); do
  ln -s "$HOME_DIR/python/$f" "$CFG/$f"
done
printf 'window_padding_width 10\nconfirm_os_window_close 0\nallow_remote_control socket-only\ninclude %s/kittymux.conf\nwatcher %s/python/pane-state.py\ntab_bar_edge left\ntab_bar_min_tabs 1\ngeninclude %s/python/kittymux_layout.py\n' \
  "$HOME_DIR" "$HOME_DIR" "$HOME_DIR" > "$CFG/kitty.conf"
mkdir -p "$T/work/alpha/app" "$T/work/bravo/app" "$T/work/alpha/pane" "$T/plain/notes"
for r in alpha bravo; do git -C "$T/work/$r" init -q -b main || fail "git init"; done
# a repo of its own with a linked worktree (a repo needs a commit before it can have one)
mkdir -p "$T/work/delta" || fail "mkdir delta"
git -C "$T/work/delta" init -q -b main || fail "git init delta"
git -C "$T/work/delta" -c user.name=t -c user.email=t@t -c commit.gpgsign=false commit -q --allow-empty -m init || fail "git commit"
git -C "$T/work/delta" worktree add -q -b wtbranch "$T/work/wt" || fail "git worktree add"
cat > "$T/session" <<S
new_tab
cd $T/work/alpha/app
launch sh
new_tab
cd $T/work/bravo/app
launch sh
new_tab
cd $T/work/alpha
launch sh
new_tab
cd $T/plain/notes
launch sh
new_tab
cd $T/work/alpha/pane
launch sh
launch --location=vsplit sh
new_tab
cd $T/work/bravo
launch bash -c 'printf "· Pondering… (12s · ↓ 1.2k tokens)\n"; exec -a claude sleep 86400'
new_tab delta
cd $T/work/wt
launch sh
focus_tab 0
S
REAL_RUNTIME=${XDG_RUNTIME_DIR:-/nonexistent}      # the README's recommended socket home: the tripwire must watch it too
others() { for s in /tmp/mykitty-* "${REAL_RUNTIME:-/nonexistent}"/mykitty-*; do [ -S "$s" ] && [ "$s" != "${SOCK#unix:}" ] && kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))'; done | tr '\n' ' '; }
OTHERS_BEFORE=$(others)
env -u WAYLAND_DISPLAY __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY="$DISP" \
  KITTY_CONFIG_DIRECTORY="$CFG" KITTYMUX_STATE="$STATE" KITTYMUX_NOTIFY=0 KITTYMUX_BAR_DUMP=1 \
  kitty -o linux_display_server=x11 --class kmx-place --listen-on "$SOCK" --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
for _ in $(seq 240); do [ -S "$T/sock" ] && break; sleep 0.25; done; sleep 3
X() { DISPLAY=$DISP xdotool "$@"; }
W=$(X search --class kmx-place | head -1)
X windowsize "$W" 1390 890; sleep 0.4; X windowsize "$W" 1400 900; sleep 1.2       # a real size (and a first redraw), as the other rigs do
# a known bar width (30 columns): without a saved layout kitty's own, narrower width applies (same trick as smoke_resize.sh)
python3 -c "import sys;sys.path.insert(0,'$HOME_DIR/python');import kittymux_layout as L;L.save('$STATE',$KPID,L.Layout('left','full',22))"
kitty @ --to "$SOCK" load-config >/dev/null 2>&1; sleep 1; kitty @ --to "$SOCK" load-config >/dev/null 2>&1; sleep 1.5
rows() { python3 - "$STATE/bar-dump.json" "$1" <<'PY'
import json, sys, time
want, last = sys.argv[2], ""
for _ in range(150):
    try:
        d = json.load(open(sys.argv[1]))
        last = " ".join(d[k]["heading"].strip() or "-" for k in sorted(d, key=int))
        if last == want:
            sys.exit(0)
    except (OSError, ValueError, KeyError):
        pass
    time.sleep(0.1)
sys.exit(f"headings: {last!r}, wanted {want!r}")
PY
}

# 1. a heading where the project changes, and none while it stays the same (alpha's root, then alpha/pane further down)
rows "alpha bravo alpha notes alpha bravo delta" || fail "headings"
echo "  ok   every tab sits under its project's name; a linked worktree sits under its repository"

# 2. no other kitty on this machine was touched
[ "$(others)" = "$OTHERS_BEFORE" ] || fail "this rig changed the windows of ANOTHER kitty (before: $OTHERS_BEFORE after: $(others))"
echo "  ok   no other kitty on this machine was touched"
echo "PASS: the text sidebar names the project where it changes"
