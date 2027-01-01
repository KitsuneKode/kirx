#!/usr/bin/env bash
# Private kitty. ACTIONS_TREE=<base checkout> must fail at the first palette search.
set -eu
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null || { echo "SKIP: $dep unavailable"; exit 0; }; done
source_tree=$(cd "$(dirname "$0")/.." && pwd)
tree=${ACTIONS_TREE:-$source_tree}
T=$(mktemp -d "${TMPDIR:-/tmp}/ka.XXXXXX")
RUN=$T/run CFG=$T/cfg
mkdir -m700 "$RUN" "$CFG" "$T/home" "$T/state"
# Every other kitty's window count, by socket. One that somebody else opens or quits meanwhile is not ours to answer for.
others() {
    for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do
        if [[ -S $s && $s != "$RUN"/* ]]; then
            n=$(kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null) && echo "$s $n"
        fi
    done | sort
}
before=$(others)
cleanup() {
    status=$?
    changed=$(join <(echo "$before") <(others) | awk 'NF == 3 && $2 != $3')
    if [[ -n $changed ]]; then echo "FAIL: another kitty changed: $changed"; status=1; fi
    if ((status)); then tail -12 "$T/log" || :; fi
    for pid in ${kp:-} ${xp:-}; do kill "$pid" 2>/dev/null || :; done
    wait || :
    rm -rf "$T"
    exit "$status"
}
trap cleanup EXIT
unset HYPRLAND_INSTANCE_SIGNATURE WAYLAND_DISPLAY KITTY_LISTEN_ON KITTY_WINDOW_ID KITTY_PID KITTYMUX_TARGET KITTYMUX_TARGET_PID
export HOME=$T/home KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_STATE=$T/state KITTYMUX_SOCKET_DIRS=$RUN PATH="$tree/bin:$PATH"
export XDG_CONFIG_HOME=$HOME/.config XDG_CACHE_HOME=$T/cache KITTYMUX_NOTIFY=0 KITTYMUX_SOCKETLINK=0 KITTYMUX_PXBAR=${ACTION_PIXELS:-0}
export KITTYMUX_REX_ENDPOINT=unix://$T/unused REX_AUTOSTART=0
bash "$source_tree/tests/xvfb.sh" -noreset -screen 0 960x640x24 3>"$T/display" >"$T/log" 2>&1 & xp=$!
for _ in {1..80}; do [[ -s $T/display ]] && break; sleep .05; done
[[ -s $T/display ]] || { echo "FAIL: Xvfb would not start"; exit 1; }
DISPLAY=:$(cat "$T/display")
export DISPLAY LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa
if [[ -n ${ACTION_DPI:-} ]]; then xprop -root -f RESOURCE_MANAGER 8s -set RESOURCE_MANAGER "Xft.dpi:	$ACTION_DPI"; xprop -root RESOURCE_MANAGER | grep -q "$ACTION_DPI"; fi
for f in "$tree"/python/{tab_bar,kittymux_*}.py; do ln -s "$f" "$CFG/"; done
sed "s|@KITTYMUX_HOME@|$tree|g" "$tree/kittymux-keys.conf.tpl" > "$CFG/kittymux-keys.conf"
cat > "$CFG/kitty.conf" <<C
allow_remote_control socket-only
listen_on unix:$RUN/mykitty
confirm_os_window_close 0
include $tree/kittymux.conf
include kittymux-keys.conf
geninclude $tree/python/kittymux_layout.py
C
if [[ ${SMOKE_THEME:-} == light ]]; then printf 'foreground #1f2328\nbackground #ffffff\n' >> "$CFG/kitty.conf"; fi
XDG_RUNTIME_DIR=$RUN kitty -o linux_display_server=x11 --class kirx-actions --directory "$HOME" sh >>"$T/log" 2>&1 & kp=$!
for _ in {1..120}; do [[ -S $RUN/mykitty-$kp ]] && break; sleep .1; done
export KITTY_LISTEN_ON=unix:$RUN/mykitty-$kp KITTY_WINDOW_ID=1
rc() { kitty @ --to "$KITTY_LISTEN_ON" "$@"; }
screen() { rc get-text --match cmdline:palette-kit 2>/dev/null || :; }
key() { xdotool key --clearmodifiers "$@"; }
wait_for() {
    for _ in {1..100}; do "$@" && return; sleep .08; done
    echo "FAIL: $*"; screen | head -18; exit 1
}
approve() { sleep .6; key Tab Return; }
shown() { screen | grep -Fq -- "$1"; }
closed() { [[ -z $(screen) ]]; }
newest() { rc ls | python3 -c 'import json,sys; print(max(w["id"] for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"]))'; }
shot() { if [[ -n ${ACTION_SHOTS:-} ]]; then sleep .4; import -window root "$ACTION_SHOTS-$1.png"; fi; }
wait_for rc ls >/dev/null
sleep .7
w=$(xdotool search --onlyvisible --class kirx-actions | head -1)
xdotool windowsize "$w" "${ACTION_WIDTH:-940}" 620 windowfocus "$w"
sleep .5
new_action() {
    kirx actions new sample
    kirx actions check sample
}
if [[ ${ACTION_BENCH:-} == 1 ]]; then
    for count in 0 100; do
        if ((count)); then
            folder=$XDG_CONFIG_HOME/kirx/actions
            for i in {1..100}; do
                mkdir -p "$folder/test$i"
                printf 'title="Sample %s"\nrun=["true"]\n' "$i" > "$folder/test$i/action.toml"
            done
            "$source_tree/bin/kirx" actions check --json | python3 -c 'import json,sys; assert len(json.load(sys.stdin)["actions"]) == 100'
        fi
        for _ in {1..11}; do
            start=$(date +%s%N)
            key ctrl+shift+p
            for _ in {1..100}; do shown "Search tabs" && break; done
            echo "$count $((($(date +%s%N)-start)/1000000))"
            shown "Search tabs" || exit 1
            key Escape; wait_for closed
        done
    done
    exit 0
fi
px() { [[ $KITTYMUX_PXBAR == 1 ]]; }
up() { rc ls | grep -q "\"kittymux_modal_kind\": \"$1\""; }
ready() { # the card with this text is up. A picture has no text: then its program said which card it is, and has had time to draw it
    if px; then wait_for up "$([[ $1 == "Search tabs" ]] && echo palette || echo ask)"; sleep .8; else wait_for shown "$1"; fi
}
A=$XDG_CONFIG_HOME/kirx/actions
start=$(date +%s%N)
if [[ -z ${ACTIONS_TREE:-} ]]; then
    new_action
    kirx actions try sample --json > "$T/first" & first=$!
    ready "Approve and run"
    shot approval
    approve
    wait "$first"
    grep -q 'Hello from' "$T/first"
    echo "starter through approval $((($(date +%s%N)-start)/1000000)) ms"
    echo 'key = "ctrl+shift+f9"' >> "$A/sample/action.toml"
    printf '\nfrom pathlib import Path\nPath.home().joinpath("ran").write_text(ctx["origin"])\n' >> "$A/sample/hello.py"
    mkdir -p "$A/broken"
    printf 'title = false\n' > "$A/broken/action.toml"
    kirx actions check sample
else
    "$source_tree/bin/kirx" actions new sample
fi
key ctrl+shift+p
ready "Search tabs"
if [[ -z ${ACTIONS_TREE:-} ]]; then
    xdotool type --delay 35 broken
    if px; then shot disabled; else wait_for shown "Invalid files"; fi
    key Return ctrl+u
    if px; then sleep .5; else wait_for shown "Search tabs"; fi
fi
xdotool type --delay 35 sample
if px; then shot search; else wait_for shown "Hello from sample"; fi
key Return
ready "changed. Run it?"
shot changed
[[ ! -e $HOME/ran ]]
# The pointer on Approve, moved by one pixel, then Enter: Enter still means Cancel.
if ! px; then
    read -r x y < <(screen | python3 -c 'import sys
for y, line in enumerate(sys.stdin):
    if "Approve and run" in line: print(line.index("Approve") + 3, y)')
    read -r cols lines < <(rc ls | python3 -c 'import json,sys; w=json.load(sys.stdin)[0]["tabs"][0]["windows"][0]; print(w["columns"], w["lines"])')
    read -r wide high < <(xdotool getwindowgeometry "$w" | sed -n 's/.*Geometry: \([0-9]*\)x\([0-9]*\)/\1 \2/p')
    xdotool mousemove $(((x * 2 + 1) * wide / (cols * 2))) $(((y * 2 + 1) * high / (lines * 2)))
    sleep .6; xdotool mousemove_relative 1 0; sleep .2; key Return
    wait_for closed; sleep .5
    [[ ! -e $HOME/ran ]]
    echo "  ok  hovering Approve and pressing Enter cancels"
    key ctrl+shift+p; ready "Search tabs"; xdotool type --delay 35 sample; wait_for shown "Hello from sample"; key Return; ready "changed. Run it?"
    sleep .6; xdotool mousemove_relative -- -1 0; xdotool click 1
else
    approve
fi
wait_for grep -qs palette "$HOME/ran"
echo "  ok  search, and a click on Approve"
grep -q "actions key sample" "$CFG/kirx-actions.conf"
xdotool mousemove 5 5
rc action load_config_file
sleep .7
key ctrl+shift+F9
wait_for grep -qs key "$HOME/ran"
echo "  ok  checked key"
kirx peek 1
if px; then sleep 1; shot tab; else wait_for shown "Hello from sample"; fi
key Down Down Down Down Return
wait_for grep -qs tab-menu "$HOME/ran"
echo "  ok  tab menu, above Close"
# An action has no way into kitty unless it asks for it.
mkdir -p "$A/env"
printf '%s\n' 'title = "Env"' 'run = ["sh", "-c", "env | grep -c ^KITTY_LISTEN_ON; kirx ask Hello --timeout 1; echo code $?"]' > "$A/env/action.toml"
kirx actions try env --json > "$T/env" & child=$!
ready "Approve and run"; approve; wait "$child" || :
grep -q 'code 4' "$T/env"
sed -i '$a needs = ["open-panes"]' "$A/env/action.toml"
kirx actions try env --json > "$T/env" & child=$!
ready "It can control kitty"; shot control; approve; wait "$child" || :
grep -q 'code 124' "$T/env"
echo "  ok  kitty only when asked for"
# This request originates in a real shell script inside the pane, with
# kitty's own environment. No test-side window or socket hint is needed.
printf '%s\n' 'kirx ask "Branch name" > answer' > "$HOME/question.sh"
rc send-text --match id:1 $'sh question.sh\r'
ready "Branch name"; shot ask; sleep .5
xdotool type --delay 35 demo
card=$(newest)
printf 'one\ntwo' | rc send-text --match "id:$card" --bracketed-paste=enable --stdin
sleep .3; shot typed
key Return
wait_for grep -qxs "demoone two" "$HOME/answer"
echo "  ok  ask keeps both lines of a paste"
printf 'one\ntwo\n' | kirx pick "Which one?" > "$T/choice" & pick=$!
ready two; shot pick; sleep .5
key Down Return
wait "$pick"
grep -qx two "$T/choice"
kirx ask "Cancel this" > "$T/cancel" & ask=$!
ready 'Cancel this'
key Escape
code=0; wait "$ask" || code=$?
[[ $code == 130 && ! -s $T/cancel ]]
code=0; kirx ask Wait --timeout 1 || code=$?
[[ $code == 124 ]]
wait_for closed
code=0; (sleep 3 | kirx pick --timeout 1) || code=$?
[[ $code == 124 ]]
echo "  ok  pick, Escape, timeout"
for mode in pane float; do
    rc focus-window --match id:1
    sed -i "s/^show = .*/show = \"$mode\"/" "$A/sample/action.toml"
    kirx actions try sample --json > "$T/$mode" & child=$!
    ready "Approve and run"; approve
    wait "$child"
    grep -q 'Hello from' "$T/$mode"
    rc get-text --match "id:$(newest)" | grep -q '^Exit 0  Hello from'           # it stays readable after it finished
    echo "  ok  $mode"
done
# Closing the pane ends the program and what it started, with nothing of it left on disk.
mark=417.$((RANDOM % 900 + 100))
mkdir -p "$A/stay"
printf '%s\n' 'title = "Stay"' "run = [\"sh\", \"-c\", \"trap '' HUP TERM; setsid sleep $mark & sleep $mark\"]" 'show = "pane"' 'needs = ["read-screen"]' > "$A/stay/action.toml"
rc focus-window --match id:1; rc send-text --match id:1 'echo only-on-screen\r'
kirx actions try stay --json > "$T/stay" & child=$!
ready "Approve and run"; approve
wait_for pgrep -f "^sleep $mark" >/dev/null
[[ $(pgrep -cf "^sleep $mark") == 2 ]]
if grep -rqs only-on-screen "$T/state"; then echo "FAIL: screen text on disk"; exit 1; fi
rc close-window --match cmdline:action_runner
for _ in {1..60}; do pgrep -f "^sleep $mark" >/dev/null || break; sleep .1; done
if pgrep -af "sleep $mark"; then echo "FAIL: the program outlived its pane"; pkill -9 -f "^sleep $mark"; exit 1; fi
code=0; wait "$child" || code=$?
[[ $code == 129 ]]
[[ -z $(find "$T/state" -name 'run-*' -o -name 'question-*' -o -name 'job-*') ]]
echo "  ok  closing the pane ends it all"
echo 'PASS: custom action, reapproval, key, ask, pick, cancellation and timeout'
