#!/usr/bin/env bash
# Pictures of the whole of kirX from ONE private kitty: the sidebar with nothing, one agent and eight agents in every state, long names, two and
# four panes, and every page of the palette. Look at them; that is what this is for.
#   bash tests/look.sh dark|light OUT_DIR [SCENE...]      no scene = all of them (about 40 s)
#   KMX_TREE=/other/checkout draws another tree (before/after); KMX_SIZE=2000x1400 KMX_DPI=192 draws at twice the size; KMX_CPU=10 also prints the idle CPU, memory and redraw time
#   KMX_FONT=24 is the font size: cells so wide leave the narrowest rail
#   KMX_OPACITY=0.85 draws the scenes on glass (shown over black); KMX_POINTER="150 195" rests the pointer there for the picture
# HOME, state, cache, sockets and the Rex endpoint are all private: nothing of yours can appear in a picture. Invented names only.
# Needs Xvfb, xdotool, kitty, git, ImageMagick (`import`); else SKIP.
set -u
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
SW=${KMX_SIZE:-1240x800}; SH=${SW#*x} SW=${SW%x*}
TREE=${KMX_TREE:-$REPO}; THEME=${1:-dark}; OUT=${2:-look}; shift $(($# < 2 ? $# : 2))
SCENES=${*:-"eight eight-26 eight-38 by-activity rail one empty two four menu close palette palette-typed activity request usage settings keys themes goto palette-cells"}
for dep in Xvfb xdotool kitty git import python3; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
mkdir -p "$OUT"; OUT=$(cd "$OUT" && pwd)
T=$(mktemp -d "${TMPDIR:-/tmp}/kl.XXXXXX"); CFG=$T/cfg SOCK="" STATE=$T/world/state W=$T/home/code
XPID="" KPID="" GPID=""
# shellcheck disable=SC2329  # EXIT trap
cleanup() {
  local status=$?
  if [ -n "${OTHERS_BEFORE+x}" ]; then others_same || status=1; fi
  if [ -n "$KPID" ]; then stop_test_kitty "$KPID" || status=1; fi
  for p in $GPID $XPID; do kill "$p" 2>/dev/null; done; wait 2>/dev/null
  # What kitty started may outlive it for a moment and still write into $T (bytecode, state): wait for those, then stop a stuck one.
  for n in $(seq 50); do
    local left; left=$(grep -lzsF "PYTHONPYCACHEPREFIX=$T/" /proc/[0-9]*/environ | cut -d/ -f3)
    [ -n "$left" ] || break
    # shellcheck disable=SC2086  # a list of pids
    [ "$n" -lt 50 ] || { echo "FAIL: still running 5 s after kitty ended:"; ps -o pid=,args= -p "${left//$'\n'/,}"; kill -9 $left 2>/dev/null; status=1; }
    sleep 0.1
  done
  if [ -n "${KEEP:-}" ]; then echo "kept $T"; else rm -rf "$T"; fi
  exit "$status"
}
trap cleanup EXIT
fail() { echo "FAIL: $*"; tail -8 "$T/k.log" 2>/dev/null; for l in "$STATE"/*error.log "$STATE"/*err.log; do [ -s "$l" ] && tail -15 "$l"; done; exit 1; }
mkdir -p "$CFG" "$W" "$T/data/fonts" "$T/run"; chmod 700 "$T/run"
python3 "$REPO/tools/demo_world.py" "$T/world" >/dev/null || fail "demo world"
cat > "$STATE/agent-usage.json" <<C
{"ts": $(date +%s), "live": {}, "providers": [
 {"name": "codex", "note": "plus", "sample_ts": $(date +%s), "rows": [{"label": "5h", "pct": 99, "rem_s": 2640, "window_s": 18000}, {"label": "wk", "pct": 62, "rem_s": 370000, "window_s": 604800}]},
 {"name": "claude", "sample_ts": $(date +%s), "rows": [{"label": "5h", "pct": 48, "rem_s": 9000, "window_s": 18000}, {"label": "wk", "pct": 21, "rem_s": 512000, "window_s": 604800}]},
 {"name": "devin", "rows": [{"label": "today", "text": "5 sess · 37.6M tok", "tok": 37600000, "sess": 5}]}]}
C
cp "$TREE/assets/kittymux-icons.ttf" "$T/data/fonts/"
if [[ " $SCENES " == *" projects "* || "$SCENES" == *agents-* ]] && command -v fc-match >/dev/null; then
  cjk=$(fc-match -f '%{file}' ':lang=ja')
  [ -f "$cjk" ] && ln -s "$cjk" "$T/data/fonts/"
fi
INTER=$HOME/.local/share/fonts/Inter; [ -d "$INTER" ] && ln -s "$INTER" "$T/data/fonts/"
for f in tab_bar.py window_title_bar.py $(cd "$TREE/python" && ls kittymux_*.py); do ln -s "$TREE/python/$f" "$CFG/$f"; done

if [ "$THEME" = light ]; then cat > "$CFG/theme.conf" <<'C'
foreground #1f2328
background #ffffff
cursor #1f2328
selection_foreground #ffffff
selection_background #0969da
active_border_color #0969da
inactive_border_color #d1d9e0
active_tab_background #f6f8fa
inactive_tab_background #f6f8fa
color1 #cf222e
color2 #1a7f37
color3 #9a6700
color4 #0969da
color8 #6e7781
color9 #d1242f
color10 #1a7f37
color11 #bc6c00
color12 #0969da
C
else cat > "$CFG/theme.conf" <<'C'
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
fi
cat > "$CFG/kitty.conf" <<C
font_family JetBrainsMono Nerd Font Mono
font_size ${KMX_FONT:-10.5}
window_padding_width 8
confirm_os_window_close 0
allow_remote_control socket-only
cursor_blink_interval 0
listen_on unix:$T/run/mykitty
remember_window_size no
include theme.conf
include $TREE/kittymux.conf
watcher $TREE/python/pane-state.py
tab_bar_edge left
tab_bar_min_tabs 1
window_title_bar_min_windows 1
window_title_bar_align left
geninclude $TREE/python/kittymux_layout.py
include kittymux-keys.conf
C
sed "s|@KITTYMUX_HOME@|$TREE|g" "$TREE/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"
unset $(git rev-parse --local-env-vars)
export GIT_CONFIG_GLOBAL=/dev/null GIT_CONFIG_SYSTEM=/dev/null GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t
for r in web api site infra; do mkdir -p "$W/$r/src"; git -C "$W/$r" init -q -b main; git -C "$W/$r" commit -q --allow-empty -m init; done
git -C "$W/site" checkout -q -b feat/onboarding

# a stand-in agent: AGENT STATE TITLE MESSAGE [KIND]. It reports its state the way real ones do (OSC 7501), then sleeps under the agent's name.
cat > "$T/agent" <<'A'
#!/usr/bin/env bash
b() { printf %s "$1" | base64 -w0 | tr -d =; }
printf '\033]2;%s\033\\' "$3"
if [[ -n ${KMX_INK_CHECK:-} ]]; then
  # Full-block text keeps the foreground sample independent of the selected font.
  printf '\033[0m██\033[2m██\033[0;34m██\033[2m██\033[0;31m██\033[0m\n'
elif [ -n "${KMX_CARDS_SCENE:-}" ]; then
  if [ -n "${LD_AUDIT:-}" ]; then printf '\033[7m  \033[0m'; fi
  printf '\033[1m%s\033[0m\n\033[2m%s\033[0m\n' "$3" "$4"
else
  printf '\n  \033[1m%s\033[0m\n  \033[2m%s\033[0m\n' "$3" "$4"
fi
if [ "$3" = 'Polish the pricing page' ]; then      # Ideas pastes only where it sees the agent's own prompt
  rule=$(printf '─%.0s' {1..30}); stty -echo; printf '\033[?2004h\n%s\n❯ \n%s\n  ? for shortcuts' "$rule" "$rule"
fi
if [[ -n ${KMX_ABOVE:-} ]]; then exec python3 "$KMX_ABOVE" writer; fi
sleep "${6:-0.4}"
r=; [ "$2" = idle ] || r=$(printf '\033]7501;state=%s:app=%s%s:msg=%s\033\\' "$2" "$1" "${5:+:kind=$5}" "$(b "$4")")
if [[ -n ${KMX_TOP_WORK:-} && "$3" == "Redesign the pricing page" && "$2" == working ]]; then
  # Keep the task name steady while the agent streams output and reports work.
  exec -a "$1" bash -c 'printf %s "$1"; for i in {1..600}; do printf "Checking module %s\n\033]7501;state=working:app=%s:msg=%s\033\\" "$i" "$0" "$(printf "%s" "Checking module $i" | base64 | tr -d "\n")"; sleep .2; done; exec -a "$0" sleep 86400' "$1" "$r"
fi
# Report under the agent's own name, as agents do: a report from before the exec is taken for one a dead agent left behind.
exec -a "$1" bash -c 'printf %s "$1"; exec -a "$0" sleep 86400' "$1" "$r"
A
chmod +x "$T/agent"
A() { printf 'new_tab\ncd %s\nlaunch %s/agent %s\n' "$W/$1" "$T" "$2"; }
P() { printf 'launch --location=%s %s/agent %s\n' "$1" "$T" "$2"; }
session() {   # the one window a group of scenes needs
  printf 'os_window_class kl-look\n'
  case $1 in
  rail-1|rail-8|rail-30)
    A web "claude working 'Review pricing' 'Checking the pricing copy'"
    P vsplit "bash idle 'Run checks' ''"
    if [[ $1 != rail-1 ]]; then
      A api "codex blocked 'Roll out the new region' 'Run kubectl apply?' permission"
      A api "sh idle 'Shell' ''"
      A api "unknown-app idle 'Preview' ''"
      A site "claude done 'Fix sync' 'All tests pass'"
      A site "codex error 'Upgrade the bundler' 'Build failed'"
      A infra "claude working 'Review imports' 'Reading files'"
      A infra "bash idle 'Shell' ''"
      if [[ $1 == rail-30 ]]; then
        for i in {9..30}; do A infra "codex working 'Build $i' 'Compiling'"; done
      fi
    fi ;;
  agents-1|agents-8|agents-30)
    A web "claude working 'Redesign the pricing page' 'Editing Pricing.svelte'"
    P vsplit "codex blocked 'データ移行の確認' 'Run the migration against the staging copy before we switch the new region?' permission"
    if [[ $1 != agents-1 ]]; then
      A api "claude error 'Upgrade the bundler' 'npm registry timed out'"
      A web "codex done 'Fix the flaky sync test' 'All tests pass'"
      for ((i=4; i<=${1#agents-}; i++)); do A infra "gemini idle 'Δοκιμή $i with a very long title for a narrow window' ''"; done
    fi
    printf 'focus_tab 0\n' ;;
  projects)
    A web "claude working 'Split subagents for stats' 'Fixing the median'"
    P vsplit "codex idle 'Check the totals' ''"
    P hsplit "bash idle 'Run checks' ''"
    printf 'focus_matching_window id:1\n'
    A web "nvim idle 'geometry.py' ''"
    A api "codex blocked 'Check the build' 'Run the tests?' permission"
    A site "claude error 'Upgrade the bundler' 'Build failed'"
    A infra "bash idle 'Shell' ''"
    printf 'focus_tab 1\n' ;;
  eight)
    A web   "claude working 'Redesign the pricing page' 'Editing Pricing.svelte'"
    A api   "codex blocked 'Write the migration tests' 'Run the migration against the staging copy?' permission"
    A site  "claude blocked 'Build the onboarding flow with the new sign-up steps' 'Which plan should a trial start on, Team or Solo?' question"
    A infra "gemini working 'Roll out the new region' 'Applying manifests'"
    A api   "codex done 'Fix the flaky sync test' 'All 214 tests pass'"
    A web   "claude error 'Upgrade the bundler' 'npm registry timed out'"
    A infra "cursor-agent idle 'Profile the sync loop' ''"
    A site  "opencode done 'Tidy the changelog' 'Wrote 3 entries'"
    printf 'new_tab\ncd %s\nlaunch sh\nnew_tab\ncd %s\nlaunch bash -c "exec -a nvim sleep 86400"\nfocus_tab 0\n' "$W/web" "$W/api" ;;
  one)
    A web   "claude working 'Redesign the pricing page' 'Editing Pricing.svelte'"
    printf 'new_tab\ncd %s\nlaunch sh\nfocus_tab 0\n' "$W/web" ;;
  empty) printf 'new_tab\ncd %s\nlaunch sh\n' "$W/web" ;;
  cards-ideas)
    A web "claude working 'Polish the pricing page' 'Editing Pricing.svelte'"
    A web "codex blocked 'Check the checkout flow before the Friday release' 'Run the checkout tests?' permission"
    A api "codex idle 'Test the migration' ''"
    A site "gemini done 'Rebuild the docs' 'All checks passed'"
    printf 'focus_tab 0\n' ;;
  cards-*)
    printf 'new_tab\nlayout grid\ncd %s\n' "$W/web"
    local count=${1#cards-}
    [[ "$count" =~ ^[1-8]$ ]] || fail "invalid card count"
    for ((i=0; i<count; i++)); do
      case $((i%4)) in
        0) task="claude working 'Review changes' 'Running checks'" ;;
        1) task="codex working 'Write tests' 'Checking imports'" ;;
        2) task="gemini done 'Build docs' 'Build passed'" ;;
        3) task="bash idle 'Dev server' 'Listening locally'" ;;
      esac
      printf 'launch %s/agent %s\n' "$T" "$task"
    done
    printf 'focus_matching_window id:1\n'
    if [[ -n ${KMX_CARDS_BENCH:-} ]]; then
      printf 'new_tab\nlayout grid\ncd %s\n' "$W/api"
      for i in {1..8}; do printf 'launch %s/agent codex done Tests Passed\n' "$T"; done
    else
      A api "codex done Tests Passed"
    fi
    if [[ -n ${KMX_RAIL_MANY:-} ]]; then
      A api "codex blocked 'Design' 'Run lint?' permission"
      for task in Deploy Audit Compare; do A api "codex working '$task' 'Reviewing tests'"; done
      A web "claude error 'Fix build' 'Build failed'"
      for task in Restore Migrate Verify Report Clean; do A infra "claude working '$task' 'Running tests'"; done
    fi
    printf "focus_tab 0\n" ;;
  two|four)
    A web   "claude working 'Redesign the pricing page' 'Editing Pricing.svelte'"; P vsplit "codex blocked 'Write the migration tests' 'Run the migration?' permission"
    [ "$1" = two ] || { P hsplit "gemini done 'Roll out the new region' 'Applied'"; printf 'focus_matching_window title:pricing\nlaunch --location=hsplit sh\n'; } ;;
  esac
}
if [ -n "${KMX_PROJECT_ACTIONS:-}" ]; then
  mkdir "$T/bin"
  printf '%s\n' '#!/bin/sh' 'echo "Usage: codex fork [SESSION_ID]"' >"$T/bin/codex"
  chmod 700 "$T/bin/codex"
  export PATH="$T/bin:$PATH"
fi
cat > "$T/set.py" <<'PY'
import sys
sys.path.insert(0, sys.argv[1] + "/python")
import kittymux_layout as L, kittymux_switches as S
state, pid, cols = sys.argv[2], int(sys.argv[3]), sys.argv[4]
if cols == "preset":
    S.apply_preset(state, "kirx")      # an older tree drew nothing by default; this one always looks like this
elif cols in ("top", "bottom"):
    L.save(state, pid, L.Layout(cols, "full"))
elif cols == "rail":
    L.save(state, pid, L.Layout("left", "compact", 22))
else:
    L.save(state, pid, L.Layout("left", "full", int(cols) - 8))
PY
python3 "$T/set.py" "$TREE" "$STATE" 0 preset || fail "preset"

# Choose an explicit high display. The readiness signal alone can replace an Xwayland socket.
bash "$REPO/tests/xvfb.sh" -noreset -screen 0 "${KMX_SIZE:-1240x800}"x24 3>"$T/display" >/dev/null 2>&1 & XPID=$!
for _ in $(seq 60); do [ -s "$T/display" ] && break; sleep 0.1; done
[ -s "$T/display" ] || fail "no display"
DISP=:$(cat "$T/display")
if [ -n "${KMX_OPACITY:-}" ]; then   # kitty is opaque on a screen without a compositor, and a glass picture would not be one
  DISPLAY=$DISP python3 "$REPO/tests/hold_compositor.py" >"$T/held" 2>&1 & GPID=$!
  for _ in $(seq 40); do grep -q held "$T/held" && break; sleep 0.1; done
  grep -q held "$T/held" || fail "no transparency on this display"
fi
if [ -n "${KMX_DPI:-}" ]; then   # a picture at the wrong scale must not pass for one at this scale
  command -v xprop >/dev/null 2>&1 || fail "KMX_DPI needs xprop"
  DISPLAY=$DISP xprop -root -f RESOURCE_MANAGER 8s -set RESOURCE_MANAGER "Xft.dpi:	$KMX_DPI" || fail "could not set the DPI"
  DISPLAY=$DISP xprop -root RESOURCE_MANAGER | grep -q "Xft.dpi:.*$KMX_DPI" || fail "the display did not take the DPI"
fi
cp "$CFG/kitty.conf" "$T/kitty.base"
boot() {
session "$1" > "$T/session"
cp "$T/kitty.base" "$CFG/kitty.conf"      # a card scene adds options: the next scene starts clean
local cards=""
if [[ "$1" == cards-* || "$1" == rail-* || "$1" == agents-* ]]; then
  cards=1
  touch "$STATE/cards-on"
  if [[ -n ${KMX_RAIL_PAIR:-} ]]; then
    # Let the eight-pane fixture print both lines before the resize probe.
    # A default-sized startup grid can have just one visible cell row.
    printf 'initial_window_width %s\ninitial_window_height %s\n' "$SW" "$SH" >> "$CFG/kitty.conf"
  fi
  if [[ -n ${KMX_FOCUS_COLOR:-} ]]; then touch "$STATE/card-focus-color-on"; fi
  if [[ -n ${KMX_ABOVE:-} ]]; then
    # Private binding for Settings, normally opened from the palette or CLI.
    echo "map f6 kitten $TREE/python/modal-kit.py settings" >> "$CFG/kitty.conf"
    # kitty hides a pointer that rests for 3 s, which unlights its row. A starved machine can take that long to draw a menu.
    echo "mouse_hide_wait 0" >> "$CFG/kitty.conf"
  fi
  echo "enabled_layouts grid,stack,splits" >> "$CFG/kitty.conf"
  echo "background_opacity ${KMX_OPACITY:-1}" >> "$CFG/kitty.conf"
  if [[ ${KMX_KEYS:-} == plain || ${KMX_KEYS:-} == own ]]; then touch "$STATE/pxbar-off"; fi      # smoke_frames.sh: no sidebar picture
  if [[ ${KMX_KEYS:-} == own ]]; then             # and a shader of the user's own, that changes nothing
    mkdir -p "$CFG/shaders"
    printf '%s\n' '#language slang 2026' 'import kitty_custom_shader_types;' 'public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) { return color; }' > "$CFG/shaders/own.slang"
    printf 'startgroup\n    animation_step 0\n    shaders own\nendgroup\n' > "$CFG/shaders/own.pipeline"
    echo "custom_shaders own.pipeline" >> "$CFG/kitty.conf"
  fi
else
  rm -f "$STATE/cards-on"
fi
echo "background_opacity ${KMX_OPACITY:-1}" >> "$CFG/kitty.conf"
local audit=""
if [[ -n ${KMX_RAIL_BENCH:-} || -n ${KMX_TOGGLE:-} || -n ${KMX_ABOVE:-} || -n ${KMX_SHIFT:-} || ( "$1" == cards-4 && -n "${KMX_CARDS_CHECK:-}" ) ]]; then
  gcc -Wall -Werror -shared -fPIC "$REPO/tests/cards_capture.c" -o "$T/frames.so" || fail compiler
  audit=$T/frames.so
fi
if [[ -n ${KMX_COST:-}${KMX_WINDOWS:-}${KMX_KEYS:-} ]]; then
  gcc -Wall -Werror -shared -fPIC "$REPO/tests/gl_count.c" -o "$T/gl.so" || fail compiler
  audit=$T/gl.so
fi
env -i KMX_TOP_WORK="${KMX_TOP_WORK:-}" KMX_RAIL_BENCH="${KMX_RAIL_BENCH:-}" KMX_INK_CHECK="${KMX_INK_CHECK:-}" KMX_ABOVE="${KMX_ABOVE:-}" KMX_SHIFT="${KMX_SHIFT:-}" LD_AUDIT="$audit" CARDS_RECORD="$OUT/record-frames" CARDS_FRAMES_OUT="${KMX_ABOVE_FRAMES:-$OUT/resize.frames}" PATH="$PATH" HOME="$T/home" USER=me SHELL=/bin/sh LANG=C.UTF-8 TERM=xterm-256color DISPLAY="$DISP" __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 LP_NUM_THREADS="${KMX_THREADS:-2}" \
  XDG_RUNTIME_DIR="$T/run" XDG_DATA_HOME="$T/data" XDG_CACHE_HOME="$T/cache" XDG_STATE_HOME="$T/xstate" XDG_CONFIG_HOME="$T/xcfg" KITTY_CACHE_DIRECTORY="$T/cache" \
  KITTY_CONFIG_DIRECTORY="$CFG" KMX_CARDS_SCENE="$cards" KITTYMUX_STATE="$STATE" KITTYMUX_USAGE_HOME="$T/world/home" KITTYMUX_SOCKET_DIRS="$T/run" KITTYMUX_NOTIFY=0 KITTYMUX_READY_S="${KMX_ABOVE:+30}" KITTYMUX_PROFILE="${KMX_CPU:+1}" \
  KITTYMUX_PAINTER="${KITTYMUX_PAINTER:-}" KITTYMUX_REX_ENDPOINT="unix://$T/no-rex.sock" REX_AUTOSTART=0 PYTHONPYCACHEPREFIX="$T/pyc" \
  kitty -o linux_display_server=x11 --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
SOCK=unix:$T/run/mykitty-$KPID
for _ in $(seq 200); do [ -S "${SOCK#unix:}" ] && break; sleep 0.1; done
[ -S "${SOCK#unix:}" ] || fail "kitty never opened its socket"
}
stop() { local pid=$KPID; KPID=""; stop_test_kitty "$pid" || exit 1; }
X() { DISPLAY=$DISP xdotool "$@"; }
K() { kitty @ --to "$SOCK" "$@"; }
win() { X search --class kl-look 2>/dev/null | head -1; }
place() {   # full screen, resized twice so kitty lays everything out, then let the agents report
  for _ in $(seq 60); do [ -n "$(win)" ] && break; sleep 0.1; done
  if [ -f "$TREE/python/kittymux_start.py" ]; then      # the shaders come on a moment after the window: pictures wait for them
    for _ in $(seq 100); do [ "$(K kitten "$REPO/tests/settled.py" 2>/dev/null)" = yes ] && break; sleep 0.2; done
  fi
  X windowmove "$(win)" 0 0 windowsize "$(win)" $((SW - 10)) $((SH - 10)); sleep 0.3; X windowsize "$(win)" "$SW" "$SH" mousemove $((SW - 340)) $((SH - 100)); X windowfocus "$(win)" 2>/dev/null; COLS_NOW=""
}
COLS_NOW=""
cols() { [ "$COLS_NOW" = "$1" ] && return; COLS_NOW=$1; python3 "$T/set.py" "$TREE" "$STATE" "$KPID" "$1"; K load-config; sleep 0.4; K load-config; sleep 0.8; }
pane() { K ls | python3 -c 'import sys,json
print([w["id"] for o in json.load(sys.stdin) for t in o["tabs"] if t["is_active"] for w in t["windows"] if w["is_active"]][0])'; }
shot() {   # the pixels around the pointer's resting place, so a redraw elsewhere is not taken for its highlight
  local -a at; local x y; read -ra at <<< "$KMX_POINTER"; x=$((at[0] > 40 ? at[0] - 40 : 0)); y=$((at[1] > 16 ? at[1] - 16 : 0))
  DISPLAY=$DISP import -window root -crop "80x32+$x+$y" rgb:- | sha256sum
}
still() {   # still [OTHER]: the hash of those pixels once two pictures in a row agree (and differ from OTHER); nothing after 6 s
  local now last=
  for _ in $(seq 40); do now=$(shot); [ "$now" = "$last" ] && [ "$now" != "${1:-}" ] && { echo "$now"; return 0; }; last=$now; sleep 0.15; done
  return 1
}
hover() {   # rest the pointer and wait until its highlight is on screen
  [ -n "${KMX_POINTER:-}" ] || return 0
  local size rest; size=$(X getdisplaygeometry); X mousemove $((${size% *} - 1)) $((${size#* } - 1)); sleep 0.3
  rest=$(still) || { echo "FAIL: the picture never came to rest" >&2; exit 1; }
  local x y; read -r x y <<< "$KMX_POINTER"; X mousemove "$x" "$y"
  still "$rest" >/dev/null || { echo "FAIL: nothing changed under the pointer at $KMX_POINTER" >&2; exit 1; }
}
cat > "$T/place.py" <<'PY'
from kittens.tui.handler import result_handler
def main(args): return ""
@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    w = next((w for w in boss.all_windows if (w.title == "Ideas" if args[1] == "ideas" else "kittymux_modal" in w.user_vars)), None)
    return f"{w.geometry.right - w.geometry.left}x{w.geometry.bottom - w.geometry.top}+{w.geometry.left}+{w.geometry.top}" if w else ""
PY
SEEN=""
drawn() {   # drawn PANE [LOOKS]: wait until Ideas (or the card) shows something else than at the last call and that many looks in a row agree
  local at now last="" same=1
  for _ in {1..100}; do
    at=$(K kitten "$T/place.py" "$1")
    if [ -n "$at" ]; then
      now=$at$(DISPLAY=$DISP import -window root -crop "$at" rgb:- | sha256sum)
      if [ "$now" = "$last" ]; then same=$((same + 1)); else same=1; fi
      if [ "$same" -ge "${2:-2}" ] && [ "$now" != "$SEEN" ]; then SEEN=$now; return; fi
      last=$now
    fi
    sleep .1
  done
  fail "$1 did not draw anything new"
}
snap() { local target=root; [[ "$1" == *-narrow ]] && target=$(win); hover; DISPLAY=$DISP import -window "$target" "$OUT/$THEME-$1.png" && echo "  $THEME-$1.png"; }
page() {   # page NAME KIND [TEXT] [KEY]: open a palette page over the window, picture it, close it
  K kitten --match "id:$(pane)" "$TREE/python/modal-kit.py" "$2" >/dev/null 2>&1
  for _ in $(seq 40); do K ls | grep -q kittymux_modal && break; sleep 0.1; done; sleep "${LOOK_WAIT:-1.8}"; [ -n "${3:-}" ] && { X type --delay 40 "$3"; sleep 0.6; }
  [ -n "${4:-}" ] && { local -a keys; read -ra keys <<< "$4"; X key "${keys[@]}"; sleep 0.8; }
  snap "$1"; X key Escape; for _ in $(seq 30); do K ls | grep -q kittymux_modal || break; sleep 0.1; done;
}
look() { DISPLAY=$DISP import -window root rgb:- | sha256sum; }
quiet() {   # the look of the window once two in a row agree
  local now last=""
  for _ in {1..60}; do now=$(look); [ "$now" = "$last" ] && { echo "$now"; return; }; last=$now; sleep 0.1; done
  return 1
}
opened() {   # opened BEFORE WHAT: wait until a card is there, the window no longer looks like BEFORE and two looks agree
  local now last=""
  for _ in {1..100}; do
    if K ls | grep -q kittymux_modal; then now=$(look); [ "$now" != "$1" ] && [ "$now" = "$last" ] && return; last=$now; fi
    sleep 0.1
  done
  fail "$2 never came"
}
left() {   # left WHAT: Escape, and wait until the card is gone
  X key Escape
  for _ in {1..60}; do K ls | grep -q kittymux_modal || return 0; sleep 0.1; done
  fail "$1 stayed"
}
card() {   # card RIGHT X Y: the pointer to a row of the rail, then wait until what is right of the bar has changed and two pictures in a row agree
  local now last="" rest; rest=$(DISPLAY=$DISP import -window root -crop "320x$SH+$1+0" rgb:- | sha256sum); X mousemove "$2" "$3"
  for _ in $(seq 60); do
    now=$(DISPLAY=$DISP import -window root -crop "320x$SH+$1+0" rgb:- | sha256sum)
    [ "$now" != "$rest" ] && [ "$now" = "$last" ] && return 0
    last=$now; sleep 0.1
  done
  return 1
}
idle() {   # CPU over KMX_CPU seconds with nothing happening (kitty stops its cursor blinking after 15), memory, and the time one redraw of the sidebar takes
  local hz t0 t1; cols 38; sleep 18; hz=$(getconf CLK_TCK); t0=$(awk '{print $14+$15}' "/proc/$KPID/stat"); sleep "$KMX_CPU"; t1=$(awk '{print $14+$15}' "/proc/$KPID/stat")
  echo "$1: idle CPU $(python3 -c "print(round(($t1-$t0)*100/$hz/$KMX_CPU,2))") %   RSS $(awk '/^Rss:/{print int($2/1024)}' "/proc/$KPID/smaps_rollup") MB   private $(awk '/^Private_(Clean|Dirty):/{s+=$2} END{print int(s/1024)}' "/proc/$KPID/smaps_rollup") MB"
  { head -1 "$STATE/tab_bar-profile.log"; tail -1 "$STATE/tab_bar-profile.log"; } 2>/dev/null | uniq
  if [ -n "${KMX_HOOK:-}" ]; then "$KMX_HOOK" "$KPID" "$T"; fi      # a profiler of your own: gets kitty's pid and the rig's folder
}
other_panes() {
  python3 "$REPO/tests/kitty_tripwire.py" "$SOCK" "$@"
}
resized() {   # resized W H: size the window, then wait until kitty has laid out every pane again and two pictures agree
  local was now last="" laid=""
  was=$(K ls | grep -E '"(columns|lines)"' | sha256sum)
  X windowsize "$(win)" "$1" "$2"
  for _ in $(seq 60); do
    [ -n "$laid" ] || [ "$(K ls | grep -E '"(columns|lines)"' | sha256sum)" = "$was" ] || laid=yes
    now=$(DISPLAY=$DISP import -window root rgb:- | sha256sum)
    [ -n "$laid" ] && [ "$now" = "$last" ] && X getwindowgeometry "$(win)" | grep -q "Geometry: $1x$2\$" && return
    last=$now; sleep 0.15
  done
  fail "the window never settled at $1x$2"
}
projects() {
  local before
  before=$(other_panes) || fail "other kitty snapshot"
  # Use the same fake agents as the palette. Never open a saved command from the picture fixture.
  PYTHONPATH="$TREE/python" python3 - "$STATE" "$W" <<'PY' || fail "projects fixture"
import sys, time
from pathlib import Path
import kittymux_projects as projects
import kittymux_journal as journal
state, base = sys.argv[1], Path(sys.argv[2])
path = str(base / "web")
plan = projects.shell(path)
left = plan["panes"][0]
left.update(argv=["claude"])
plan["panes"].extend([dict(left, argv=["pnpm", "dev"], where="vsplit"),
                      dict(left, argv=["nvim"], where="hsplit", anchor=1)])
projects.update(state, path, start=plan)
now = time.time()
records = {}
for i, (agent, title, days) in enumerate((("claude", "Name the sessions after the folders", 1),
                                          ("codex", "Find why the bar flickers on resize", 4),
                                          ("claude", "Write the release notes", 9))):
    records[f"{agent}:example{i}"] = dict(cwd=path, agent=agent, argv=[agent], tab=title, last=int(now)-days*86400)
assert journal.flush(state, records, now, wait=1)
PY
  if [ -n "${KMX_PROJECT_ACTIONS:-}" ]; then
    PYTHONPATH="$TREE/python" python3 - "$STATE" "$W/web" <<'PY' || fail "named setup fixture"
import sys
import kittymux_projects as projects
import kittymux_setups as setups
setups.save(sys.argv[1], "morning", projects.load(sys.argv[1])[sys.argv[2]]["start"])
PY
    K launch --type=tab --cwd="$W/web" bash -c 'exec -a codex sleep 600 8>"$HOME/rollout-2026-01-01-0a1b2c3d-0000-4000-8000-000000000001.jsonl"' >/dev/null
    for size in wide narrow; do
      if [ "$size" = narrow ]; then resized 480 "$SH"; fi
      for word in setup fork worktree; do page "$word-$size" palette "$word"; done
    done
    K close-tab --match state:active
    resized "$SW" "$SH"
    return
  fi
  page projects projects
  page project projects web Return
  page project-empty projects infra Return
  PYTHONPATH="$TREE/python" python3 - "$STATE" "$W" <<'PY' || fail "many projects fixture"
import sys
from pathlib import Path
import kittymux_projects as projects
for name in ["青空の下で共有するプロジェクトの長い名前と設計ノート"] + [f"studio-{i:02d}" for i in range(1, 16)]:
    path = Path(sys.argv[2], name)
    path.mkdir(exist_ok=True)
    projects.update(sys.argv[1], str(path), start=projects.shell(str(path)))
PY
  page projects-twenty projects
  page project-long projects "" "Down Down Down Down Return"
  resized "$((480 * ${KMX_DPI:-96} / 96))" "$SH"
  page projects-narrow projects
  page project-narrow projects web Return
  page project-long-narrow projects "" "Down Down Down Down Return"
  resized "$SW" "$SH"
  other_panes "$before" || fail "another kitty changed"
}
group() { case $1 in rail-*|projects|one|empty|two|four|cards-*|agents-*) echo "$1" ;; *) echo eight ;; esac; }
NOW=""
# shellcheck source=tests/others.sh
source "$REPO/tests/others.sh"
others_before
for s in $SCENES; do
  g=$(group "$s")
  if [ "$g" != "$NOW" ]; then [ -n "$NOW" ] && stop; boot "$g"; place; NOW=$g; cols 30; sleep 2.5; [ -n "${KMX_CPU:-}" ] && idle "$g"; fi
  case $s in
    cards-ideas)
      (cd "$W/web" && export KITTYMUX_STATE="$STATE" && {
        for idea in "Show annual savings on each plan" "Keep the trial link visible on mobile" "Test keyboard navigation" "Check the plan names in Japanese" "Review the empty state"; do
          "$TREE/bin/kirx" board ideas add "$idea" || exit 1
        done
        "$TREE/bin/kirx" board ideas tick 1 && "$TREE/bin/kirx" board ideas tick 3 && "$TREE/bin/kirx" board ideas done 5
      }) >/dev/null || fail "seed Ideas"
      origin=$(pane)
      K kitten --match "id:$origin" "$TREE/python/modal-kit.py" palette || fail palette
      drawn modal 6; X type --delay 50 Ideas; drawn modal 6; snap ideas-palette; X key Return
      for _ in {1..80}; do K ls | grep -q kittymux_board && break; sleep .1; done
      K ls | grep -q kittymux_board || fail "Ideas did not open"
      drawn ideas 8       # its agents' titles come a moment after the panel
      [ "$(pane)" = "$origin" ] || fail "Ideas took focus"
      snap "$s"; K kitten "$REPO/tests/probe_card_geometry.py" > "$OUT/$THEME-$s.json" || fail geometry
      ideas() { K "$1" --match 'title:^Ideas$' "${@:2}"; }
      ideas send-key x; drawn ideas; snap "$s-question"; ideas send-key c; drawn ideas; snap "$s-put"; ideas send-key up; drawn ideas
      for _ in {1..8}; do
        n=$(ideas ls | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["tabs"][0]["windows"][0]["columns"])')
        [ "$n" != 30 ] || break
        ideas resize-window --increment $((30 - n)) >/dev/null; drawn ideas
      done
      [ "$n" = 30 ] || fail "Ideas has $n columns"
      snap "$s-30"; ideas send-key c; drawn ideas; snap "$s-30-put"
      touch "$STATE/pxbar-off"; ideas send-key r; drawn ideas; ideas send-key c; drawn ideas; snap "$s-30-text"
      rm "$STATE/pxbar-off"; ideas send-key r; drawn ideas; ideas resize-window --axis reset; drawn ideas
      for count in 0 1 200; do
        PYTHONPATH="$TREE/python" python3 - "$STATE" "$W/web" "$count" <<'PYBOARD' || fail "replace Ideas"
import os, sys, tempfile
import kittymux_board as board
path = board.location(sys.argv[1], board.project(sys.argv[2]))
count = int(sys.argv[3])
with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
    for i in range(count):
        title = "Show annual savings on each plan" if not i else f"Review checkout layout at {320+8*i} px"
        print(board.Idea(title, i < 10 and count > 1).line(), file=f)
os.replace(f.name, path)
PYBOARD
        drawn ideas
        snap "$s-$count"
      done ;;
    cards-*) cols 30; snap "$s"; K kitten "$REPO/tests/probe_card_geometry.py" > "$OUT/$THEME-$s.json" || fail geometry
      if [[ -n ${KMX_RAIL_PAIR:-} ]]; then
        cols rail; snap "$s-rail"
        K kitten "$REPO/tests/probe_card_geometry.py" > "$OUT/$THEME-$s-rail.json" || fail geometry
      fi
      if [[ -n ${KMX_COST:-} ]]; then DISPLAY=$DISP python3 "$REPO/tests/cost.py" "$SOCK" "$(win)" "$KPID" "$OUT" "$T" || fail cost; fi
      if [[ -n ${KMX_KEYS:-} ]]; then DISPLAY=$DISP python3 "$REPO/tests/key_frames.py" "$SOCK" "$(win)" "$OUT/resize.frames" || fail keys; fi
      if [[ -n ${KMX_WINDOWS:-} ]]; then
        DISPLAY=$DISP python3 "$REPO/tests/two_windows.py" "$SOCK" "$(win)" "$OUT/resize.frames" "$OUT" "$T/agent" "$SW" "$SH" || fail "two windows"
        echo ok > "$OUT/windows.ok"
      fi
      if [[ -n ${KMX_TOGGLE:-} ]]; then DISPLAY=$DISP python3 "$REPO/tests/check_toggle.py" "$SOCK" "$OUT" || fail toggle; fi
      if [[ -n ${KMX_CARDS_BENCH:-} ]]; then
        K kitten "$REPO/tests/probe_cards_redraw.py" "$STATE" || fail redraw
        for _ in {1..1200}; do [ -s "$STATE/redraw.json" ] && break; sleep .1; done
        cp "$STATE/redraw.json" "$OUT/" || fail timings
      fi
      if [[ -n ${KMX_SHIFT:-} ]]; then
        DISPLAY=$DISP python3 "$REPO/tests/shift.py" "$SOCK" "$OUT" "$W" "$(win)" "${KMX_ABOVE_FRAMES:-$OUT/resize.frames}" || fail "layout shift"
      fi
      if [[ -n ${KMX_ABOVE:-} ]]; then
        DISPLAY=$DISP python3 "$KMX_ABOVE" "$SOCK" "$OUT" "$THEME" "$T" "$s" "$(win)" "$KPID" || fail "floating card"
      fi
      if [[ -n ${KMX_MENUS:-} ]]; then
        DISPLAY=$DISP python3 "$REPO/tests/menu_pointer.py" "$SOCK" "$OUT" "$THEME" "$SH" || fail "context menus"
      fi
      if [[ -n ${KMX_CARD_CLICKS:-} ]]; then
        DISPLAY=$DISP python3 "$REPO/tests/card_clicks.py" "$SOCK" "$OUT" "$THEME" "$T" || fail "card pointer events"
      fi
      if [ -n "${KMX_CARDS_CHECK:-}" ]; then
        bash "$REPO/tests/cards-check" "$DISP" "$SOCK" "$OUT" "$s" "$REPO" "$(win)" "$STATE" "$KPID" "$CFG" || fail "$s check"
      fi ;;
    top|bottom)
      cols "$s"; snap "$s"
      if [[ -n ${KMX_TOP_BENCH:-} ]]; then
        sleep 3
        K kitten "$REPO/tests/probe_topbar.py" start || fail "start CPU sample"
        sleep "$KMX_TOP_BENCH"
        echo -n "$s "
        K kitten "$REPO/tests/probe_topbar.py" stop || fail "stop CPU sample"
        if [[ -z ${KMX_IDLE_ONLY:-} ]]; then K kitten "$REPO/tests/probe_topbar.py" bench || fail "update time"; fi
      fi
      resized "$((480 * ${KMX_DPI:-96} / 96))" "$SH"
      snap "$s-narrow"
      if [[ -n ${KMX_TOP_TEXT:-} ]]; then
        [[ $(K kitten "$REPO/tests/probe_topbar.py") == null ]] || fail "expected text tabs"
      elif [[ -n ${KMX_TOP_CHECK:-} ]]; then
        DISPLAY=$DISP python3 "$REPO/tests/check_topbar.py" "$SOCK" "$OUT" "$s" || fail "$s pointer"
      fi
      resized "$SW" "$SH" ;;
    agents-*)
      : > "$STATE/bar-activity"
      K load-config
      sleep 1
      widths="25 30 41"
      if [[ ${KMX_DPI:-96} == 128 ]]; then widths="19 23 30"; fi
      for width in $widths; do
        cols "$width"
        K kitten "$REPO/tests/probe_sidebar.py" | python3 -c 'import json,sys
d=json.load(sys.stdin)
assert d["width"] and "Needs you" in d["groups"], "activity sidebar missing (build the cards encoder for one tab)"
print("sidebar", d["width"], "px")' || fail "activity geometry"
        snap "$s-$width"
      done
      if [[ $s == agents-8 ]]; then
        DISPLAY=$DISP python3 "$REPO/tests/sidebar_pointer.py" "$SOCK" "$OUT" "$THEME" || fail "activity pointer events"
      fi
      rm "$STATE/bar-activity" ;;
    projects) projects ;;
    empty)
      if [[ -n ${KMX_REAL_APPS:-} ]]; then
        before=$(other_panes) || fail "other kitty snapshot"
        DISPLAY=$DISP python3 "$REPO/tests/real_apps.py" "$SOCK" "$(win)" "$T" "$KMX_REAL_APPS"
        status=$?
        other_panes "$before" || fail "another kitty changed"
        [ "$status" = 0 ] || fail "real apps"
      else
        cols 30; snap "$s"
      fi ;;
    eight|one|two|four) cols 30; snap "$s" ;;
    eight-26) cols 26; snap "$s" ;;
    eight-38) cols 38; snap "$s" ;;
    by-activity) : > "$STATE/bar-activity"; cols 30; K load-config; sleep 0.8; snap "$s"; rm "$STATE/bar-activity" ;;
    rail-*) cols rail; snap "$s"
      if [[ -n ${KMX_RAIL_PICTURES:-} ]]; then
        K kitten "$REPO/tests/probe_pxbar.py" "$OUT/$THEME-$s.json" || fail "rail geometry"
        read -r x y < <(python3 - "$OUT/$THEME-$s.json" <<'PYTHON'
import json, sys
state = next(iter(json.load(open(sys.argv[1]))["windows"].values()))
tabs = [h for h in state["hits"] if h[0] == "tab"]
row = tabs[min(1, len(tabs) - 1)]
print(state["right"] // 2, (row[1] + row[2]) // 2)
PYTHON
        )
        card "$((2 * x))" "$x" "$y" || fail "no preview beside the row"
        snap "$s-peek"
      fi
      if [[ -n ${KMX_RAIL_CHECK:-}${KMX_RAIL_BENCH:-} ]]; then
        DISPLAY=$DISP python3 "$REPO/tests/compact.py" "$SOCK" "$OUT" "$THEME" "$KPID" || fail "compact rail"
      fi ;;
    rail) cols rail; snap "$s" ;;
    palette-typed) cols 30; page "$s" palette "pane" ;;
    menu) cols 30; X mousemove $((110 * ${KMX_DPI:-96} / 96)) $((210 * ${KMX_DPI:-96} / 96))
      before=$(quiet) || fail "the window never came to rest"; X click 3; opened "$before" "the menu"; snap "$s"; left "the menu" ;;
    close) : > "$STATE/bar-activity"; cols 30; K load-config; sleep 0.8      # a busy agent's tab asks on its row
      before=$(quiet) || fail "the window never came to rest"; X key ctrl+shift+q; opened "$before" "the question"; snap "$s"; left "the question"
      rm "$STATE/bar-activity"; K load-config; sleep 0.8 ;;
    request) cols 30; page "$s" activity "" Tab ;;
    eight-cells) cols 30; : > "$STATE/pxbar-off"; K load-config; sleep 1; snap "$s"; rm "$STATE/pxbar-off"; K load-config; sleep 1 ;;
    *-cells) cols 30; : > "$STATE/pxbar-off"; page "$s" "${s%-cells}"; rm "$STATE/pxbar-off" ;;
    *) cols 30; page "$s" "$s" ;;
  esac
done
[ -s "$STATE/tab_bar-error.log" ] && { echo "the bar raised:"; tail -15 "$STATE/tab_bar-error.log"; }
kill -0 "$KPID" 2>/dev/null || fail "kitty died"
# a run asked to use the native painter must not have passed with Cairo's (plain and own draw no picture at all)
[[ ${KITTYMUX_PAINTER:-} != rust || ${KMX_KEYS:-} == plain || ${KMX_KEYS:-} == own ]] || {
  K kitten "$REPO/tests/probe_painter.py" "$T/painter.json" && python3 -c 'import json, sys; sys.exit(json.load(open(sys.argv[1]))["painter"] != "rust")' "$T/painter.json"
} || fail "kitty did not draw with the native painter"
exit 0
