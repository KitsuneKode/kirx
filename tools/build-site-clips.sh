#!/usr/bin/env bash
# Record and render all six kirX showcase clips from private 2x HiDPI (1920x1080 @ 192 DPI) Xvfb kitties.
# One command regenerates every clip:
#   - Site 16:9 (960x540 webm + mp4 + webp poster): clean real kitty, no watermark, hard-cut loop
#   - X 4:5 (1080x1350 mp4) and 1:1 (1080x1080 mp4): Sidelong Damson frame, persistent 1-line hook,
#     smooth 2x camera move, tactile keycaps only while pressed, quiet corner kirX mark
#   - Phone-width (390 px) contact sheet for each X 4:5 clip (1 frame per 0.5 s)
#
# Usage:
#   bash tools/build-site-clips.sh [CLIP...]
#   CLIPs: 1 2 3 4 5 6  (or: undo survive waiting drag reconnect palette)
# Env overrides:
#   CLIPS_SITE_OUT=...   (default: site/public/assets/clips)
#   CLIPS_X_OUT=...      (default: .clips-x)
#   CLIPS_SHEET_OUT=...  (default: $CLIPS_X_OUT/../contact-sheets)
#   CLIPS_LANE_LOCK=...  (default: /tmp/kirx-rigs-4.lock)
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export TMPDIR=/var/tmp/kirx-t
export KITTYMUX_REX=0
mkdir -p "$TMPDIR"

SITE_OUT=${CLIPS_SITE_OUT:-"$REPO/site/public/assets/clips"}
X_OUT=${CLIPS_X_OUT:-"$REPO/.clips-x"}
SHEET_OUT=${CLIPS_SHEET_OUT:-"$X_OUT/../contact-sheets"}
LANE_LOCK=${CLIPS_LANE_LOCK:-/tmp/kirx-rigs-4.lock}
mkdir -p "$SITE_OUT" "$X_OUT" "$SHEET_OUT"

for dep in Xvfb xdotool xprop kitty ffmpeg ffprobe python3 flock; do
  command -v "$dep" >/dev/null 2>&1 || { echo "FAIL: missing dependency $dep" >&2; exit 1; }
done

if [ ! -f "$REPO/native/target/release/libkirx_paint.so" ]; then
  echo "==> Building native release encoder/painter..."
  cargo build --release --manifest-path "$REPO/native/Cargo.toml"
fi

# Internal mode: record one clip inside the lane lock (outputs raw 1920x1080 mp4 + render spec JSON, then exits fast)
if [ "${1:-}" = "--record" ]; then
  CLIP_ID=$2
  RAW_OUT=$3
  META_OUT=$4
  shift 4
else
  CLIPS=("$@")
  [ "${#CLIPS[@]}" -gt 0 ] || CLIPS=(1 2 3 5 6)
  RAW_DIR=$(mktemp -d "${TMPDIR}/kirx-clips-raw.XXXXXX")
  trap 'rm -rf "$RAW_DIR"' EXIT
  for c in "${CLIPS[@]}"; do
    echo "==> Recording clip $c (lane 4, 2x 1920x1080 @ 192 DPI)"
    raw_file="$RAW_DIR/$c.mp4"
    meta_file="$RAW_DIR/$c.json"
    flock -o "$LANE_LOCK" timeout 120 bash "$0" --record "$c" "$raw_file" "$meta_file"
    python3 - "$REPO" "$raw_file" "$meta_file" "$SITE_OUT" "$X_OUT" "$SHEET_OUT" <<'PY'
import json, subprocess, sys
from pathlib import Path
repo, raw_file, meta_file, site_out, x_out, sheet_out = sys.argv[1:]
m = json.loads(Path(meta_file).read_text())
print(f"==> Rendering {m['slug']} (outside lane lock)")
cmd = [
    sys.executable, f"{repo}/tools/render_clip.py", raw_file, m["slug"],
    "--site-out", site_out, "--x-out", x_out, "--sheet-out", sheet_out,
    "--hook", m["hook"],
    "--camera", json.dumps(m["camera"]),
    "--keys", json.dumps(m["keys"]),
    "--trim-start", str(m.get("trim_start", 0.0)),
    "--max-dur", str(m.get("max_dur", 6.5)),
]
if m.get("vanish_black"):
    cmd.append("--vanish-black")
subprocess.run(cmd, check=True)
PY
    rm -f "$raw_file" "$meta_file"
  done
  python3 - "$REPO" "$SITE_OUT" "$X_OUT" <<'PY'
import json, subprocess, sys, time
from pathlib import Path
repo, site_out, x_out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
sha = subprocess.check_output(["git", "-C", str(repo), "rev-parse", "--short", "HEAD"], text=True).strip()
entries = []
for webm in sorted(site_out.glob("*.webm")):
    slug = webm.stem
    mp4 = site_out / f"{slug}.mp4"
    poster = site_out / f"{slug}.webp"
    x45 = x_out / f"{slug}-x-4x5.mp4"
    x11 = x_out / f"{slug}-x-1x1.mp4"
    entries.append({
        "slug": slug,
        "webm": f"/assets/clips/{slug}.webm",
        "mp4": f"/assets/clips/{slug}.mp4",
        "poster": f"/assets/clips/{slug}.webp",
        "width": 960,
        "height": 540,
        "webm_kb": round(webm.stat().st_size / 1024, 1),
        "mp4_kb": round(mp4.stat().st_size / 1024, 1) if mp4.exists() else None,
        "poster_kb": round(poster.stat().st_size / 1024, 1) if poster.exists() else None,
        "x_4x5_kb": round(x45.stat().st_size / 1024, 1) if x45.exists() else None,
        "x_1x1_kb": round(x11.stat().st_size / 1024, 1) if x11.exists() else None,
    })
manifest = {
    "placeholder": True,
    "note": "Recorded before sidebar (#174) and motion (#179) branches merge; regenerate with: bash tools/build-site-clips.sh",
    "commit": sha,
    "recorded_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    "command": "bash tools/build-site-clips.sh",
    "clips": entries,
}
(site_out / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
print("wrote", site_out / "manifest.json", f"({len(entries)} clips)")
PY
  exit 0
fi

# ------------------------------------------------------------------------------
# Isolated 2x HiDPI (1920x1080 @ 192 DPI) single-clip recording harness
# ------------------------------------------------------------------------------
W=1920
H=1080
DPI=192
T=$(mktemp -d "${TMPDIR}/kirx-clip.XXXXXX")
CFG=$T/cfg
STATE=$T/state
RUN=$T/run
WORK=$T/home/code
XPID=""
KPID=""
FPID=""
RPID=""
SOCK=""

# shellcheck source=tests/others.sh
source "$REPO/tests/others.sh"
others_before

cleanup() {
  local st=$?
  if [ -n "$FPID" ]; then kill -INT "$FPID" 2>/dev/null || true; wait "$FPID" 2>/dev/null || true; fi
  if [ -n "$KPID" ]; then stop_test_kitty "$KPID" || st=1; fi
  for p in $RPID $XPID; do [ -n "$p" ] && kill "$p" 2>/dev/null || true; done
  wait 2>/dev/null || true
  others_same || st=1
  rm -rf "$T"
  exit "$st"
}
trap cleanup EXIT

fail() {
  echo "FAIL [$CLIP_ID]: $*" >&2
  [ -s "$T/k.log" ] && tail -12 "$T/k.log" >&2
  exit 1
}

mkdir -p "$CFG" "$STATE" "$RUN" "$WORK" "$T/data/fonts" "$T/cache" "$T/xstate" "$T/xcfg"
chmod 700 "$RUN" "$STATE"
cp "$REPO/assets/kittymux-icons.ttf" "$T/data/fonts/"
INTER=$HOME/.local/share/fonts/Inter
[ -d "$INTER" ] && ln -s "$INTER" "$T/data/fonts/"
for f in tab_bar.py window_title_bar.py $(cd "$REPO/python" && ls kittymux_*.py); do
  ln -s "$REPO/python/$f" "$CFG/$f"
done

cat > "$CFG/theme.conf" <<'C'
foreground #dce0e5
background #0d1116
cursor #dce0e5
selection_foreground #0d1116
selection_background #dce0e5
active_border_color #4c9df3
inactive_border_color #2a2f36
active_tab_background #0a0d13
inactive_tab_background #0a0d13
color1 #f47067
color2 #57ab5a
color3 #c69026
color4 #539bf5
color8 #6b737c
color9 #ff7b72
color10 #56d364
color11 #e3b341
color12 #6cb6ff
C

sed "s|@KITTYMUX_HOME@|$REPO|g" "$REPO/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"

cat > "$CFG/kitty.conf" <<C
font_family JetBrainsMono Nerd Font Mono
font_size 15.5
window_padding_width 8
confirm_os_window_close 0
allow_remote_control socket-only
cursor_blink_interval 0
mouse_hide_wait 0.12
listen_on unix:$RUN/mykitty
remember_window_size no
initial_window_width $W
initial_window_height $H
enabled_layouts splits,grid,stack
include theme.conf
include $REPO/kittymux.conf
watcher $REPO/python/pane-state.py
tab_bar_edge left
tab_bar_min_tabs 1
window_title_bar_min_windows 1
window_title_bar_align left
geninclude $REPO/python/kittymux_layout.py
include kittymux-keys.conf
C

unset $(git rev-parse --local-env-vars) 2>/dev/null || true
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_AUTHOR_NAME=dev GIT_AUTHOR_EMAIL=dev@example.invalid GIT_COMMITTER_NAME=dev GIT_COMMITTER_EMAIL=dev@example.invalid
for r in orchard api; do
  mkdir -p "$WORK/$r/src"
  git -C "$WORK/$r" init -q -b main
  git -C "$WORK/$r" commit -q --allow-empty -m init
done

# Configure kirx preset + native pane cards + crisp sidebar width
PYTHONPATH="$REPO/python" python3 - "$STATE" <<'PY'
import sys
import kittymux_layout as L, kittymux_switches as S
state = sys.argv[1]
S.apply_preset(state, "kirx")
L.save(state, 0, L.Layout("left", "full", 21))
PY
touch "$STATE/cards-on"

# Start isolated Xvfb at 1920x1080 and set Xft.dpi=192 for crisp 2x HiDPI UI + fonts
bash "$REPO/tests/xvfb.sh" -noreset -screen 0 "${W}x${H}x24" 3>"$T/display" >/dev/null 2>&1 &
XPID=$!
for _ in $(seq 60); do [ -s "$T/display" ] && break; sleep 0.1; done
[ -s "$T/display" ] || fail "Xvfb did not start"
DISP=:$(cat "$T/display")
DISPLAY=$DISP xprop -root -f RESOURCE_MANAGER 8s -set RESOURCE_MANAGER "Xft.dpi:	$DPI" || fail "could not set DPI"

X() { DISPLAY=$DISP xdotool "$@"; }
K() { kitty @ --to "$SOCK" "$@"; }
win() { X search --onlyvisible --class kmx-clip 2>/dev/null | head -1; }

start_kitty() {
  local session_file=$1
  local extra_rex=${2:-"unix://$T/no-rex.sock"}
  env -i PATH="$PATH" HOME="$T/home" USER=dev SHELL=/bin/sh LANG=C.UTF-8 TERM=xterm-256color \
    DISPLAY="$DISP" __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS=2 \
    XDG_RUNTIME_DIR="$RUN" XDG_DATA_HOME="$T/data" XDG_CACHE_HOME="$T/cache" \
    XDG_STATE_HOME="$T/xstate" XDG_CONFIG_HOME="$T/xcfg" KITTY_CACHE_DIRECTORY="$T/cache" \
    KITTY_CONFIG_DIRECTORY="$CFG" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN" \
    KITTYMUX_NOTIFY=0 KITTYMUX_USAGE_LIVE=0 KITTYMUX_REX_ENDPOINT="$extra_rex" REX_AUTOSTART=0 \
    PYTHONPYCACHEPREFIX="$T/pyc" \
    kitty -o linux_display_server=x11 --class kmx-clip --session "$session_file" >"$T/k.log" 2>&1 &
  KPID=$!
  SOCK=unix:$RUN/mykitty-$KPID
  for _ in $(seq 160); do [ -S "${SOCK#unix:}" ] && break; sleep 0.1; done
  [ -S "${SOCK#unix:}" ] || fail "kitty never opened its socket"
  for _ in $(seq 80); do [ -n "$(win)" ] && break; sleep 0.1; done
  for _ in $(seq 80); do [ "$(K kitten "$REPO/tests/settled.py" 2>/dev/null || true)" = yes ] && break; sleep 0.15; done
  local wid; wid=$(win)
  X windowmove "$wid" 0 0 windowsize "$wid" $((W - 10)) $((H - 10))
  sleep 0.25
  X windowsize "$wid" "$W" "$H"
  X mousemove $((W - 2)) $((H - 2))
  X windowfocus "$wid" 2>/dev/null || true
  PYTHONPATH="$REPO/python" python3 - "$STATE" "$KPID" <<'PY'
import sys
import kittymux_layout as L
L.save(sys.argv[1], int(sys.argv[2]), L.Layout("left", "full", 21))
PY
  K load-config; sleep 0.35; K load-config; sleep 0.7
}

start_rec() {
  local raw=$1
  ffmpeg -loglevel error -y -f x11grab -framerate 30 -video_size "${W}x${H}" -i "$DISP" \
    -c:v libx264 -preset ultrafast -crf 11 -pix_fmt yuv420p "$raw" &
  FPID=$!
  sleep 0.15
}

stop_rec() {
  if [ -n "$FPID" ]; then
    kill -INT "$FPID" 2>/dev/null || true
    wait "$FPID" 2>/dev/null || true
    FPID=""
  fi
}

cat > "$T/agent" <<'A'
#!/usr/bin/env bash
b() { printf %s "$1" | base64 -w0 | tr -d =; }
agent=$1; state=$2; title=$3; msg=$4; body=$5; trigger_file=${6:-}
printf '\033]2;%s\033\\' "$title"
printf '\033[?25l'
printf '%b' "$body"
sleep 0.35
r=; [ "$state" = idle ] || r=$(printf '\033]7501;state=%s:app=%s:msg=%s\033\\' "$state" "$agent" "$(b "$msg")")
exec -a "$agent" bash -c '
  printf "%s" "$1"
  if [ -n "$2" ]; then
    while [ ! -f "$2" ]; do sleep 0.05; done
    bash "$2"
  fi
  exec -a "$0" sleep 86400
' "$agent" "$r" "$trigger_file"
A
chmod +x "$T/agent"

case "$CLIP_ID" in
  1|undo)
    touch "$STATE/closeguard-off"
    cat > "$T/counter.sh" <<'SH'
#!/usr/bin/env bash
printf '\033]2;Run checks\033\\'
printf '\033[?25l'
printf '\033[33m~/code/api\033[0m \033[35mmain\033[0m ❯ bun test --watch\n\n'
printf '\033[2msrc/filters.test.ts:\033[0m\n'
printf '  \033[32m✓\033[0m skips archived rows by default\n'
printf '  \033[32m✓\033[0m trims blank query strings\n'
printf '  \033[32m✓\033[0m preserves sort order on tie\n'
printf '\033[2msrc/imports.test.ts:\033[0m\n'
printf '  \033[32m✓\033[0m backs off on 429 responses\n'
printf '  \033[32m✓\033[0m resumes partial batch cleanly\n\n'
n=38
while true; do
  n=$((n + 1))
  printf '\r\033[1;32m✓ %d checks passed\033[0m   \033[2m0 fail · watching src/\033[0m\033[K' "$n"
  sleep 0.30
done
SH
    chmod +x "$T/counter.sh"
    cat > "$T/session" <<S
os_window_class kmx-clip
new_tab
cd $WORK/orchard
launch $T/agent claude working 'Snapshots' 'Checking empty state' '\033[2m❯ Update the empty state\033[0m\n\n\033[1m● Update\033[0m(src/Search.tsx)\n  \033[31m31 − No results\033[0m\n  \033[32m31 + Try another search\033[0m\n\n● Checking two snapshot files…\n'
new_tab
cd $WORK/api
launch $T/counter.sh
new_tab
cd $WORK/api
launch $T/agent git idle 'git status' '' '\033[33m~/code/api\033[0m \033[35mmain\033[0m ❯ git status\n\nOn branch main\nYour branch is ahead of origin/main by 2 commits.\n\nChanges not staged for commit:\n  \033[31mmodified:   src/filters.ts\033[0m\n  \033[31mmodified:   src/filters.test.ts\033[0m\n  \033[31mmodified:   src/imports.ts\033[0m\n'
focus_tab 1
S
    start_kitty "$T/session"
    sleep 1.4
    start_rec "$T/raw.mp4"
    sleep 1.3
    X key --clearmodifiers ctrl+shift+q
    sleep 2.0
    X key --clearmodifiers ctrl+alt+shift+BackSpace
    sleep 2.4
    stop_rec
    cp "$T/raw.mp4" "$RAW_OUT"
    cat > "$META_OUT" <<'JSON'
{
  "slug": "01-undo",
  "hook": "Closed the wrong tab.",
  "max_dur": 5.7,
  "camera": [
    [0.0, 1.0, 0.50, 0.50],
    [0.40, 1.0, 0.50, 0.50],
    [0.95, 1.95, 0.52, 0.36],
    [1.55, 1.95, 0.52, 0.36],
    [2.10, 2.35, 0.14, 0.88],
    [3.35, 2.35, 0.14, 0.88],
    [3.90, 1.95, 0.52, 0.36],
    [5.70, 1.95, 0.52, 0.36]
  ],
  "keys": [
    {"start": 1.15, "end": 1.75, "keys": ["Ctrl", "Shift", "Q"]},
    {"start": 3.15, "end": 3.85, "keys": ["Ctrl", "Alt", "Shift", "Backspace"]}
  ]
}
JSON
    ;;

  2|survive)
    command -v rex >/dev/null || fail "rex missing"
    REX_SOCK="unix://$T/rex.sock"
    env -i PATH="$PATH" HOME="$T/home" USER=dev LANG=C.UTF-8 REX_AUTOSTART=0 DO_NOT_TRACK=1 \
      rex -S "$REX_SOCK" server run --listen "$REX_SOCK" --state-dir "$T/rex-state" --restore=false --no-fs >"$T/rex.log" 2>&1 &
    RPID=$!
    for _ in $(seq 60); do [ -S "$T/rex.sock" ] && break; sleep 0.1; done
    [ -S "$T/rex.sock" ] || fail "private rex server did not start"
    rex -S "$REX_SOCK" new --json work >/dev/null
    cat > "$T/rex-counter.sh" <<'SH'
#!/usr/bin/env bash
printf '\033[?25l'
printf '\033[33m~/code/api\033[0m \033[35mmain\033[0m ❯ bun test --watch\n\n'
printf '\033[2msrc/search.test.ts:\033[0m\n'
printf '  \033[32m✓\033[0m ignores empty queries\n'
printf '  \033[32m✓\033[0m trims leading whitespace\n'
printf '  \033[32m✓\033[0m ranks exact title hits first\n'
printf '\033[2msrc/sync.test.ts:\033[0m\n'
printf '  \033[32m✓\033[0m preserves session state on reload\n\n'
n=16
while true; do
  n=$((n + 1))
  printf '\r\033[1;32m✓ %d checks passed\033[0m  \033[2m0 fail · rex\033[0m\033[K' "$n"
  sleep 0.30
done
SH
    chmod +x "$T/rex-counter.sh"
    rex -S "$REX_SOCK" run -s work --label "Run checks" --keep-open --shell=none --json -- "$T/rex-counter.sh" >/dev/null
    sleep 0.6
    cat > "$T/session" <<S
os_window_class kmx-clip
new_tab Run checks
cd $WORK/api
launch --title "Run checks" $REPO/bin/kirx rex attach -S "$REX_SOCK" work
new_tab Snapshots
cd $WORK/orchard
launch $T/agent claude working 'Snapshots' 'Checking empty state' '\033[1m❯ Update the empty state\033[0m\n'
new_tab search.ts
cd $WORK/orchard
launch $T/agent neovim idle 'search.ts' '' '\033[35mfunction\033[0m \033[33msearch\033[0m(q) { return index.find(q.trim()) }\n'
focus_tab 0
S
    start_kitty "$T/session" "$REX_SOCK"
    sleep 1.4
    start_rec "$T/raw_a.mp4"
    sleep 1.85
    # Kill kitty with SIGKILL — window genuinely disappears from X11
    kill -9 "$KPID" 2>/dev/null || true
    wait "$KPID" 2>/dev/null || true
    KPID=""
    sleep 0.35
    stop_rec
    # Reopen kitty on the exact same live rex workspace (counter kept climbing in the background)
    start_kitty "$T/session" "$REX_SOCK"
    sleep 0.3
    start_rec "$T/raw_b.mp4"
    sleep 2.5
    stop_rec
    # Stitch real pre-kill + 0.53s black gap (which render_clip turns into empty Sidelong field) + real reopened kitty
    python3 - "$T/raw_a.mp4" "$T/raw_b.mp4" "$RAW_OUT" <<'PY'
import subprocess, sys
raw_a, raw_b, out = sys.argv[1:]
# Detect where kill -9 turned raw_a black, trim right at the drop, insert 16 black frames, then append raw_b
W, H = 1920, 1080
def read_raw(p):
    pr = subprocess.Popen(["ffmpeg", "-loglevel", "error", "-i", p, "-vf", "fps=30", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"], stdout=subprocess.PIPE)
    fb = W * H * 3
    out_f = []
    while True:
        b = pr.stdout.read(fb)
        if len(b) < fb: break
        out_f.append(b)
    pr.wait()
    return out_f
fa = read_raw(raw_a)
fb = read_raw(raw_b)
# Find first black frame in fa
cut = len(fa)
for i, buf in enumerate(fa):
    # sample every 4096th byte
    if (sum(buf[::4096]) / (len(buf) // 4096)) < 4.5:
        cut = i
        break
black = bytes(W * H * 3)
frames = fa[:cut] + [black] * 16 + fb
enc = subprocess.Popen(
    ["ffmpeg", "-loglevel", "error", "-y", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}", "-r", "30", "-i", "-",
     "-c:v", "libx264", "-preset", "ultrafast", "-crf", "11", "-pix_fmt", "yuv420p", out],
    stdin=subprocess.PIPE,
)
for b in frames:
    enc.stdin.write(b)
enc.stdin.close()
enc.wait()
assert enc.returncode == 0
PY
    cat > "$META_OUT" <<'JSON'
{
  "slug": "02-survive",
  "hook": "kill -9 kitty.",
  "max_dur": 5.0,
  "vanish_black": true,
  "camera": [
    [0.0, 1.0, 0.50, 0.50],
    [0.40, 1.0, 0.50, 0.50],
    [0.95, 1.95, 0.52, 0.36],
    [5.00, 1.95, 0.52, 0.36]
  ],
  "keys": [
    {"start": 1.50, "end": 2.35, "keys": ["kill -9 kitty"]}
  ]
}
JSON
    ;;

  3|waiting)
    TRIG="$T/ask-now.sh"
    cat > "$T/ask-script.sh" <<'SH'
#!/usr/bin/env bash
b() { printf %s "$1" | base64 -w0 | tr -d =; }
printf '\n\033[33mBash command\033[0m\n  bun test -u\n  \033[2mUpdate two snapshots in Search.test.tsx\033[0m\n\nDo you want to proceed?\n\033[1;35m❯ 1. Yes\033[0m\n  2. No\n'
printf '\033]7501;state=blocked:app=claude:kind=permission:msg=%s\033\\' "$(b 'Run bun test -u?')"
SH
    chmod +x "$T/ask-script.sh"
    cat > "$T/session" <<S
os_window_class kmx-clip
new_tab
cd $WORK/orchard
launch $T/agent codex working 'Fix empty search' 'Checking blank queries' '\033[2m› Fix blank searches\033[0m\n\n\033[1m• Explored\033[0m\n  \033[2m└ Read src/search.ts, src/search.test.ts\033[0m\n\n• Spaces slip past the empty check.\n  I will trim the query before lookup.\n\n\033[1m• Edited\033[0m src/search.ts \033[32m+2\033[0m \033[31m−1\033[0m\n  18  \033[35mconst\033[0m q = input.value\n  \033[31m19 − if (!q) return []\033[0m\n  \033[32m19 + const term = q.trim()\033[0m\n  \033[32m20 + if (!term) return []\033[0m\n\n• Working \033[2m(12s · esc to interrupt)\033[0m\n'
new_tab
cd $WORK/orchard
launch $T/agent claude working 'Snapshots' 'Checking snapshots' '\033[2m❯ Update the empty state\033[0m\n\n\033[1m● Update\033[0m(src/Search.tsx)\n  \033[31m31 − No results\033[0m\n  \033[32m31 + Try another search\033[0m\n\n● Two snapshots changed.\n' "$TRIG"
new_tab
cd $WORK/api
launch $T/agent cursor working 'Add query filters' 'Running filter tests' '\033[1m• Edited\033[0m src/filters.ts\n  Running filter tests…\n'
new_tab
cd $WORK/api
launch $T/agent gemini working 'Check contrast' 'Checking light theme' '● Checking text contrast pairs…\n'
focus_tab 0
S
    start_kitty "$T/session"
    sleep 1.8
    start_rec "$T/raw.mp4"
    sleep 1.3
    cp "$T/ask-script.sh" "$TRIG"
    sleep 1.7
    X key --clearmodifiers ctrl+alt+y
    sleep 2.6
    stop_rec
    cp "$T/raw.mp4" "$RAW_OUT"
    cat > "$META_OUT" <<'JSON'
{
  "slug": "03-waiting",
  "hook": "Four agents. One question.",
  "max_dur": 5.6,
  "camera": [
    [0.0, 1.0, 0.50, 0.50],
    [0.40, 1.0, 0.50, 0.50],
    [0.95, 2.30, 0.16, 0.28],
    [2.95, 2.30, 0.16, 0.28],
    [3.50, 1.88, 0.54, 0.45],
    [5.60, 1.88, 0.54, 0.45]
  ],
  "keys": [
    {"start": 2.90, "end": 3.55, "keys": ["Ctrl", "Alt", "Y"]}
  ]
}
JSON
    ;;

  4|drag)
    echo "mouse_hide_wait 0" >> "$CFG/kitty.conf"
    cat > "$T/session" <<S
os_window_class kmx-clip
new_tab
layout splits
cd $WORK/orchard
launch $T/agent codex working 'Fix empty search' 'Checking blank queries' '\033[2m› Fix blank searches\033[0m\n\n\033[1m• Edited\033[0m src/search.ts \033[32m+2\033[0m \033[31m−1\033[0m\n  18  \033[35mconst\033[0m q = input.value\n  \033[31m19 − if (!q) return []\033[0m\n  \033[32m19 + const term = q.trim()\033[0m\n  \033[32m20 + if (!term) return []\033[0m\n\n• Working \033[2m(12s · esc to interrupt)\033[0m\n'
launch --location=vsplit $T/agent neovim idle 'search.ts' '' '\033[2m17\033[0m \033[35mfunction\033[0m \033[33msearch\033[0m(input) {\n\033[2m18\033[0m   \033[35mconst\033[0m q = input.value\n\033[2m19\033[0m   \033[35mconst\033[0m term = q.\033[33mtrim\033[0m()\n\033[2m20\033[0m   \033[35mif\033[0m (!term) \033[35mreturn\033[0m []\n\033[2m21\033[0m   \033[35mreturn\033[0m index.\033[33mfind\033[0m(term)\n\033[2m22\033[0m }\n\n\033[7m NORMAL  search.ts        19:12 \033[0m\n'
new_tab
cd $WORK/api
launch $T/agent claude working 'Retry imports' 'Testing retry delay' '\033[2m❯ Add exponential backoff\033[0m\n\n\033[1m● Read\033[0m(src/imports.ts)\n\033[1m● Edited\033[0m src/imports.ts \033[32m+9\033[0m \033[31m−2\033[0m\n\n● Running retry.test.ts…\n  \033[32m✓\033[0m retries twice on 429\n  \033[32m✓\033[0m caps delay at 4 seconds\n'
focus_tab 0
S
    start_kitty "$T/session"
    sleep 1.4
    # Probe the real card header of pane 2 AND the drop target y of Tab 2 in the FULL sidebar!
    cat > "$T/probe_drag.py" <<'PY'
import json, sys
from kittens.tui.handler import result_handler
def main(args): return ""
@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    tm = boss.active_tab_manager
    osw = tm.os_window_id
    rt = sys.modules.get("_kittymux_pxbar_rt")
    st = (rt.windows.get(osw, {}) if rt else {}) or {}
    cards = st.get("cards", {})
    hits = [h for h in st.get("hits", []) if getattr(h, "kind", None) == "tab"]
    tab2_hit = hits[-1]
    bx = st.get("right", 480) // 2
    # Check both kitty's _drop_spans for tab 2 AND the visual drawn row of tab 2
    tab2_id = tab2_hit.tab_id
    visual_y = (tab2_hit.y0 + tab2_hit.y1) // 2
    drop_y = visual_y
    if hasattr(tm.tab_bar, "_drop_spans"):
        _, spans = tm.tab_bar._drop_spans(bx, visual_y)
        for tid, s0, s1 in spans:
            if tid == tab2_id:
                drop_y = int((s0 + s1) // 2)
                break
    rw = list(tm.active_tab.windows)[-1]
    card = cards.get(rw.id) or cards.get(str(rw.id))
    assert card is not None, f"cards not active for {rw.id}: {list(cards.keys())}"
    l, t, r, b = card[1]
    return json.dumps([bx, drop_y, visual_y, (l + r) // 2, (t + b) // 2])
PY
    read -r BAR_X DROP_Y VIS_Y RIGHT_X HDR_Y < <(K kitten "$T/probe_drag.py" | python3 -c 'import json,sys; a=json.load(sys.stdin); print(*a)')
    echo "clip4 probe: bar_x=$BAR_X drop_y=$DROP_Y vis_y=$VIS_Y right_x=$RIGHT_X hdr_y=$HDR_Y" >&2
    start_rec "$T/raw.mp4"
    sleep 1.0
    # Smoothly drag pane 2's real rounded card header onto Tab 2 in the full sidebar
    X mousemove "$RIGHT_X" "$HDR_Y" mousedown 1
    sleep 0.35
    for step in $(seq 1 12); do
      nx=$(( RIGHT_X + (BAR_X - RIGHT_X) * step / 12 ))
      ny=$(( HDR_Y + (VIS_Y - HDR_Y) * step / 12 ))
      X mousemove "$nx" "$ny"
      sleep 0.08
    done
    sleep 0.35
    X mouseup 1
    sleep 0.65
    K ls | python3 -c 'import json,sys; ts=[(t["title"], len(t["windows"])) for t in json.load(sys.stdin)[0]["tabs"]]; print("clip4 full-bar tabs:", ts); assert len(ts) == 2 and ts[1][1] == 2, ts' >&2
    # Move cursor neatly onto Tab 2's visual row if needed and hold on the split result
    X mousemove "$((W - 2))" "$((H - 2))"
    sleep 2.2
    stop_rec
    cp "$T/raw.mp4" "$RAW_OUT"
    cat > "$META_OUT" <<'JSON'
{
  "slug": "04-drag",
  "hook": "Drag a split to another tab.",
  "max_dur": 5.8,
  "camera": [
    [0.0, 1.0, 0.50, 0.50],
    [0.40, 1.0, 0.50, 0.50],
    [0.95, 2.00, 0.58, 0.28],
    [1.35, 2.00, 0.58, 0.28],
    [2.60, 2.00, 0.34, 0.28],
    [3.15, 2.00, 0.34, 0.28],
    [3.75, 1.65, 0.50, 0.36],
    [5.80, 1.65, 0.50, 0.36]
  ],
  "keys": []
}
JSON
    ;;

  5|reconnect)
    command -v rex >/dev/null || fail "rex missing"
    unshare -Urn true || fail "unshare -Urn unavailable"
    env -i PATH="$PATH" HOME="$T/home" USER=dev T="$T" REPO="$REPO" DISP="$DISP" W="$W" H="$H" \
      CFG="$CFG" STATE="$STATE" RUN="$RUN" WORK="$WORK" LANG=C.UTF-8 SHELL=/bin/sh TERM=xterm-256color \
      REX_AUTOSTART=0 DO_NOT_TRACK=1 TMPDIR="$T" \
      unshare -Urn --pid --fork --mount-proc --kill-child bash -s <<'NS'
set -euo pipefail
export XDG_RUNTIME_DIR=$RUN KITTYMUX_SOCKET_DIRS=$RUN KITTY_CACHE_DIRECTORY=$T/cache KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_STATE=$STATE
export LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa DISPLAY=$DISP
far=tunnel://127.0.0.1:8010
there=http://192.0.2.2:8010
pids=()
RELAY_PID=""
cleanup_ns() {
  [ -n "$RELAY_PID" ] && kill "$RELAY_PID" 2>/dev/null || true
  for p in "${pids[@]}"; do kill "$p" 2>/dev/null || true; done
  wait 2>/dev/null || true
}
trap cleanup_ns EXIT
ip link set lo up
ip link add here type veth peer name there
ip address add 192.0.2.1/24 dev here
ip link set here up
unshare -n bash -ec '
  echo ready >"$T/ready"
  while ! ip link show there >/dev/null 2>&1; do sleep .02; done
  ip link set lo up
  ip address add 192.0.2.2/24 dev there
  ip link set there up
  exec rex --autostart=false server run --listen "$1" --allow-anonymous --state-dir "$T/far" --restore=false --no-fs
' _ "$there" >"$T/far.log" 2>&1 & farpid=$!; pids+=("$farpid")
for _ in $(seq 100); do [ -s "$T/ready" ] && break; sleep .05; done
ip link set there netns "$farpid"

python3 - "$T/cut" <<'RELAY' >"$T/relay.log" 2>&1 &
import asyncio, os, sys
CUT = sys.argv[1]
conns = set()

async def pump(r, w):
    try:
        while data := await r.read(65536):
            if os.path.exists(CUT):
                break
            w.write(data)
            await w.drain()
    except Exception:
        pass
    finally:
        try: w.close()
        except Exception: pass

async def watch_cut():
    while True:
        if os.path.exists(CUT) and conns:
            for w in list(conns):
                try: w.close()
                except Exception: pass
            conns.clear()
        await asyncio.sleep(0.05)

async def relay(r, w):
    if os.path.exists(CUT):
        await asyncio.sleep(0.4)
        w.close()
        return
    try:
        peer, target = await asyncio.wait_for(asyncio.open_connection("192.0.2.2", 8010), 1.0)
    except (OSError, TimeoutError):
        w.close()
        return
    conns.add(w); conns.add(target)
    try:
        await asyncio.gather(pump(r, target), pump(peer, w), return_exceptions=True)
    finally:
        conns.discard(w); conns.discard(target)

async def main():
    asyncio.create_task(watch_cut())
    async with await asyncio.start_server(relay, "127.0.0.1", 8010, reuse_address=True) as s:
        await s.serve_forever()

asyncio.run(main())
RELAY
RELAY_PID=$!

F() { rex --autostart=false --timeout=2s -S "$there" "$@"; }
for _ in $(seq 80); do F ls >/dev/null 2>&1 && break; sleep .1; done
F new --shell none buildbox -- bash -c '
  printf "\033[?25l"
  printf "\033[33mbuildbox\033[0m ~/code/api ❯ bun test --watch\n\n"
  printf "\033[2msrc/filters.test.ts:\033[0m\n"
  printf "  \033[32m✓\033[0m skips archived rows by default\n"
  printf "  \033[32m✓\033[0m trims blank query strings\n"
  printf "  \033[32m✓\033[0m preserves sort order on tie\n"
  printf "\033[2msrc/imports.test.ts:\033[0m\n"
  printf "  \033[32m✓\033[0m backs off on 429 responses\n"
  printf "  \033[32m✓\033[0m retries twice on 429\n"
  printf "\033[2msrc/sync.test.ts:\033[0m\n"
  printf "  \033[32m✓\033[0m keeps pane state across reconnect\n"
  printf "  \033[32m✓\033[0m flushes queued output on resume\n\n"
  n=24
  while true; do
    n=$((n + 1))
    printf "\r\033[1;32m✓ %d checks passed\033[0m  \033[2m(buildbox)\033[0m\033[K" "$n"
    sleep 0.30
  done
' >/dev/null
cat > "$T/rec-session" <<S
os_window_class kmx-clip
new_tab search.ts
cd $WORK/orchard
launch $T/agent neovim idle 'search.ts' '' '\033[35mconst\033[0m q = input.value.trim()\n'
new_tab Run tests · buildbox
cd $WORK/api
launch --title "Run tests · buildbox" $REPO/bin/kirx rex attach -S "$far" buildbox
focus_tab 1
S
kitty -o linux_display_server=x11 --class kmx-clip --session "$T/rec-session" >"$T/k.log" 2>&1 &
kp=$!; pids+=("$kp")
SOCK=unix:$RUN/mykitty-$kp
for _ in $(seq 120); do [ -S "${SOCK#unix:}" ] && break; sleep .1; done
for _ in $(seq 80); do [ "$(kitty @ --to "$SOCK" kitten "$REPO/tests/settled.py" 2>/dev/null || true)" = yes ] && break; sleep .15; done
for _ in $(seq 80); do kitty @ --to "$SOCK" get-text 2>/dev/null | grep -q "checks passed" && break; sleep .1; done
wid=$(xdotool search --onlyvisible --class kmx-clip 2>/dev/null | head -1)
xdotool windowmove "$wid" 0 0 windowsize "$wid" $((W - 10)) $((H - 10))
sleep 0.25
xdotool windowsize "$wid" "$W" "$H" mousemove $((W - 2)) $((H - 2))
PYTHONPATH="$REPO/python" python3 - "$STATE" "$kp" <<'PY'
import sys
import kittymux_layout as L
L.save(sys.argv[1], int(sys.argv[2]), L.Layout("left", "full", 21))
PY
kitty @ --to "$SOCK" load-config; sleep 0.35; kitty @ --to "$SOCK" load-config; sleep 0.8
ffmpeg -loglevel error -y -f x11grab -framerate 30 -video_size "${W}x${H}" -i "$DISP" \
  -c:v libx264 -preset ultrafast -crf 11 -pix_fmt yuv420p "$T/raw.mp4" &
fp=$!; pids+=("$fp")
sleep 0.9
touch "$T/cut"
ip link set here down
for _ in $(seq 50); do kitty @ --to "$SOCK" get-text 2>/dev/null | grep -Eq "Connection lost|not running|Trying" && break; sleep .1; done
sleep 1.7
ip link set here up
rm -f "$T/cut"
for _ in $(seq 100); do kitty @ --to "$SOCK" get-text 2>/dev/null | grep -Eq "Connection lost|not running|Trying" || break; sleep .1; done
sleep 2.3
kill -INT "$fp" 2>/dev/null || true; wait "$fp" 2>/dev/null || true
NS
    cp "$T/raw.mp4" "$RAW_OUT"
    cat > "$META_OUT" <<'JSON'
{
  "slug": "05-reconnect",
  "hook": "Wi-Fi gone. Work isn't.",
  "max_dur": 6.6,
  "camera": [
    [0.0, 1.0, 0.50, 0.50],
    [0.35, 1.0, 0.50, 0.50],
    [0.95, 1.65, 0.555, 0.72],
    [6.60, 1.65, 0.555, 0.72]
  ],
  "keys": []
}
JSON
    ;;

  6|palette)
    cat > "$T/session" <<S
os_window_class kmx-clip
new_tab
cd $WORK/orchard
launch $T/agent codex working 'Fix empty search' 'Checking blank queries' '\033[2m› Fix blank searches\033[0m\n\n\033[1m• Edited\033[0m src/search.ts \033[32m+2\033[0m \033[31m−1\033[0m\n  18  \033[35mconst\033[0m q = input.value\n  \033[31m19 − if (!q) return []\033[0m\n  \033[32m19 + const term = q.trim()\033[0m\n  \033[32m20 + if (!term) return []\033[0m\n\n• Working \033[2m(12s · esc to interrupt)\033[0m\n'
new_tab
cd $WORK/orchard
launch $T/agent claude working 'Snapshots' 'Running tests' '● Running snapshot tests…\n'
new_tab
cd $WORK/api
launch $T/agent opencode done 'Schema review' 'Index looks good' '\033[2m› Review migrations/queries.sql\033[0m\n\n\033[1;32m✓\033[0m Index on query_id covers lookup\n\033[1;32m✓\033[0m Foreign keys match cascade rules\n\033[1;32m✓\033[0m No blocking locks on deploy\n\n\033[2mReady to merge.\033[0m\n'
new_tab
cd $WORK/api
launch $T/agent cursor working 'Retry imports' 'Testing retry delay' '● Testing retry backoff…\n'
focus_tab 0
S
    start_kitty "$T/session"
    sleep 1.6
    start_rec "$T/raw.mp4"
    sleep 0.75
    X key --clearmodifiers ctrl+alt+shift+space
    for _ in $(seq 40); do K ls | grep -q kittymux_modal && break; sleep 0.05; done
    sleep 0.85
    X type --delay 170 "sch"
    sleep 0.85
    X key Return
    sleep 2.2
    stop_rec
    cp "$T/raw.mp4" "$RAW_OUT"
    cat > "$META_OUT" <<'JSON'
{
  "slug": "06-palette",
  "hook": "Three letters. You're there.",
  "max_dur": 5.5,
  "camera": [
    [0.0, 1.0, 0.50, 0.50],
    [0.35, 1.0, 0.50, 0.50],
    [0.95, 1.90, 0.50, 0.33],
    [2.90, 1.90, 0.50, 0.33],
    [3.45, 1.95, 0.53, 0.35],
    [5.50, 1.95, 0.53, 0.35]
  ],
  "keys": [
    {"start": 0.65, "end": 1.30, "keys": ["Ctrl", "Alt", "Shift", "Space"]},
    {"start": 1.60, "end": 2.35, "keys": ["s", "c", "h"]},
    {"start": 2.85, "end": 3.40, "keys": ["Enter"]}
  ]
}
JSON
    ;;

  *)
    fail "unknown clip '$CLIP_ID' (use 1..6 or undo|survive|waiting|drag|reconnect|palette)"
    ;;
esac
