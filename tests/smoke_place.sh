#!/usr/bin/env bash
# The folder line of vertical tabs, in a real kitty. Four tabs: two in DIFFERENT repos whose shells show the SAME title ("app"),
# one at a repo root (the title already says the project) and one plain folder outside any repo. Reads what the bar drew from the
# KITTYMUX_BAR_DUMP hook, then flips the switches (`kittymux features`) and checks each piece goes away on its own and that with
# everything off the bar draws the line it always did. Needs Xvfb, xdotool, kitty, git, python3; else SKIP.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb xdotool kitty git python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-place.XXXXXX"); CFG=$T/cfg STATE=$T/state SOCK=unix:$T/sock
mkdir -p "$CFG" "$STATE" && chmod 700 "$STATE"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; [ -s "$STATE/tab_bar-error.log" ] && sed 's/^/  | /' "$STATE/tab_bar-error.log" | tail -12; [ -f "$STATE/bar-dump.json" ] && cat "$STATE/bar-dump.json"; exit 1; }
for n in $(seq 201 229); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1400x900x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
for _ in $(seq 40); do [ -S "/tmp/.X11-unix/X${DISP#:}" ] && break; sleep 0.25; done      # Xvfb accepts connections a moment after it starts
for f in tab_bar.py kittymux_theme.py kittymux_deck.py kittymux_git.py kittymux_features.py kittymux_place.py kittymux_layout.py kittymux_barsize.py kittymux_agents.py kittymux_state.py kittymux_scan.py; do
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
reload() { kitty @ --to "$SOCK" load-config >/dev/null 2>&1; sleep 2.5; }
# `kittymux features` reloads every kitty it can find: confine its discovery to NOTHING (and drop KITTY_LISTEN_ON, which points at the kitty this rig was started from),
# so only this rig's own `reload` below touches a kitty
FEAT() { env -u KITTY_LISTEN_ON KITTYMUX_SOCKET_DIRS="$T/no-sockets" KITTYMUX_STATE="$STATE" "$HOME_DIR/bin/kittymux" features "$@" >/dev/null 2>&1; }
# Wait for a complete redraw with the expected rows. Keep the same snapshot for the split check.
rows() { python3 - "$STATE/bar-dump.json" "$T/rows.json" "$@" <<'PY'
import json, sys, time
from pathlib import Path

def render(r):
    return "%s|%s|%s|%s|%s|%s" % ("".join(t for t, _ in r["pieces"]), ",".join(role for _, role in r["pieces"]),
          r.get("emphasised"), "none" if r.get("hue") is None else "hue", r["legacy"], r.get("hidden"))

def ready(lines):
    def twin(project, suffix):
        return any(project + "/app" in line and line.endswith(suffix) for line in lines)

    mode = sys.argv[3]
    if mode == "twins":
        return all(twin(project, "|True|hue|False|False") for project in ("alpha", "bravo"))
    if mode == "single":
        return twin("alpha", "|False|hue|False|False")
    if mode == "no-hue":
        return all("|hue|" not in line for line in lines)
    if mode == "minimal":
        return twin("alpha", "|False|none|False|False")
    if mode == "legacy":
        return sum(line.endswith("|legacy|None|none|True|None") for line in lines) >= 4 and "alpha" not in "".join(lines)
    raise SystemExit("unknown bar check")

deadline = time.monotonic() + 15
last = "no dump"
while True:
    try:
        raw = Path(sys.argv[1]).read_text()
        dump = json.loads(raw)
        lines = [render(dump[k]) for k in sorted(dump, key=int)]
        last = "\n".join(lines)
        if len(lines) >= 7 and ready(lines):
            Path(sys.argv[2]).write_text(raw)
            print(last)
            break
    except (OSError, ValueError, KeyError, TypeError) as error:
        last = str(error)
    if time.monotonic() >= deadline:
        sys.exit("Timed out waiting for bar rows: " + last)
    time.sleep(0.1)
PY
}

# 1. defaults: project highlighted, the twins ("app" in alpha and bravo) emphasised, hue on
R=$(rows twins) || fail "initial folder lines"
echo "$R" | grep -q "^[^|]*alpha/app[^|]*|icon,project,inner,branch|True|hue|False|False$" || fail "alpha/app line wrong:
$R"
echo "$R" | grep -q "^[^|]*bravo/app[^|]*|icon,project,inner,branch|True|hue|False|False$" || fail "bravo/app line wrong:
$R"
echo "  ok   two tabs titled 'app' show their projects, both emphasised, with a hue"
# the repo-root tab and the plain folder: the title already says the project, so the line shows the rest
echo "$R" | grep -q "|branch|False|hue|False|True$" || fail "the repo-root tab should hide the project and show only the branch:
$R"
echo "$R" | grep -q "|where|False|hue|False|True$" || fail "the plain-folder tab should hide the project and show where it lives:
$R"
echo "  ok   a title that already says the project is not repeated (branch / location shown instead)"
# an agent tab is titled "Claude:bravo" but DRAWN "bravo" (the agent prefix is stripped): its line must not repeat the project either
[ "$(echo "$R" | grep -c '^[^|]*|branch|False|hue|False|True$')" -ge 2 ] || fail "the agent tab at a repo root repeats the project its title already shows (expected two hidden-project branch rows):
$R"
echo "  ok   an agent tab's title (agent prefix stripped) counts as saying the project too"
# a tab NAMED "delta" in delta's linked worktree `wt`: the title says the project, not the worktree — so the worktree is what the line shows
echo "$R" | grep -q '^wt[^|]*|worktree,branch|False|hue|False|True$' || fail "a tab named after the project in a linked worktree should still show the worktree:
$R"
echo "  ok   a linked worktree stays visible when the title already names the project"

# 1b. renaming a tab changes what it shows (kitty draws `tab.name or tab.title`): rename one twin and the other stops being a twin; clear the name and both are twins again
BRAVO=$(kitty @ --to "$SOCK" ls | python3 -c 'import sys,json
for o in json.load(sys.stdin):
    for t in o["tabs"]:
        if any(w["cwd"].endswith("/work/bravo/app") for w in t["windows"]): print(t["id"])')
[ -n "$BRAVO" ] || fail "could not find the bravo tab"
kitty @ --to "$SOCK" set-tab-title --match "id:$BRAVO" renamed >/dev/null 2>&1
rows single >/dev/null || fail "after renaming one twin the other should lose its emphasis"
kitty @ --to "$SOCK" set-tab-title --match "id:$BRAVO" "" >/dev/null 2>&1
rows twins >/dev/null || fail "after clearing the name the twins should be emphasised again"
echo "  ok   renaming a twin clears the emphasis, clearing the name brings it back"

# 1c. a split tab keeps the room its pane map needs: the folder line is laid out in what is left AFTER the pieces drawn behind it
python3 - "$T/rows.json" <<'PY' || fail "the folder line ignores the pieces drawn after it (see above)"
import json, sys
rows = list(json.load(open(sys.argv[1])).values())
def where(r): return "".join(t for t, role in r["pieces"] if role in ("project", "inner"))
# the split tab is found by its title, not by its line: with its pane map beside it only a few cells are left, and the bar
# shortens the line to the project alone ("alpha", the "/pane" dropped), which is exactly what this step allows
split = [r for r in rows if r.get("title") == "pane"]
plain = [r for r in rows if where(r) == "alpha/app"]
assert split and plain, ("rows missing", [(r.get("title"), where(r)) for r in rows])
for r in split + plain:
    assert "room" in r and "avail" in r, ("the dump has no room/avail", r)
assert all(r["room"] < r["avail"] for r in split), ("a split tab did not reserve room for its pane map", split)
assert all(r["room"] == r["avail"] for r in plain), ("a single-pane tab reserved room it does not need", plain)
assert all(any(role == "project" and t == "alpha" for t, role in r["pieces"]) for r in split), ("the project vanished from the split tab", split)
PY
echo "  ok   a split tab reserves room for its pane map and still shows its project"

# 2. collide off: the twins lose their emphasis, everything else stays
FEAT off collide; reload
rows single >/dev/null || fail "collide off should clear the emphasis"
echo "  ok   features off collide: no emphasis, the rest unchanged"
FEAT on collide

# 3. hue off: no hue anywhere
FEAT off hue; reload
rows no-hue >/dev/null || fail "hue off left a hue in a row"
echo "  ok   features off hue: no hue"
FEAT on hue

# 4. minimal preset = folder only
FEAT preset minimal; reload
rows minimal >/dev/null || fail "preset minimal should leave the folder line without hue or emphasis"
echo "  ok   preset minimal: the folder line alone"

# 5. everything off: the line this bar always drew (branch, or folder outside a repo) — no project, no roles
FEAT preset default; FEAT off folder; reload
rows legacy >/dev/null || fail "folder off should draw the original branch or location with no project"
echo "  ok   features off folder: the original branch / folder line, nothing new"

# 6. no other kitty on this machine was touched
[ "$(others)" = "$OTHERS_BEFORE" ] || fail "this rig changed the windows of ANOTHER kitty (before: $OTHERS_BEFORE after: $(others))"
echo "  ok   no other kitty on this machine was touched"
echo "PASS: tabs say where they are; every piece switches off on its own; all off is the old line"
