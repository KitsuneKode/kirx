#!/usr/bin/env bash
# Private kitty. ACTIONS_TREE=<base checkout> must fail at the first palette search.
set -eu
for dep in Xvfb xdotool kitty python3; do command -v "$dep" >/dev/null || { echo "SKIP: $dep unavailable"; exit 0; }; done
source_tree=$(cd "$(dirname "$0")/.." && pwd)
tree=${ACTIONS_TREE:-$source_tree}
T=$(mktemp -d "${TMPDIR:-/tmp}/ka.XXXXXX")
RUN=$T/run CFG=$T/cfg
mkdir -m700 "$RUN" "$CFG" "$T/home" "$T/state"
others() {
    for s in /tmp/mykitty-* "${XDG_RUNTIME_DIR:-/nonexistent}"/mykitty-*; do
        if [[ -S $s && $s != "$RUN"/* ]]; then
            kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json;print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))' 2>/dev/null || :
        fi
    done
}
before=$(others)
cleanup() {
    status=$?
    if [[ $(others) != "$before" ]]; then echo 'FAIL: another kitty changed'; status=1; fi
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
bash "$source_tree/tests/xvfb.sh" -screen 0 960x640x24 3>"$T/display" >"$T/log" 2>&1 & xp=$!
for _ in {1..80}; do [[ -s $T/display ]] && break; sleep .05; done
[[ -s $T/display ]] || { echo "FAIL: Xvfb would not start"; exit 1; }
DISPLAY=:$(cat "$T/display")
export DISPLAY LIBGL_ALWAYS_SOFTWARE=1 __GLX_VENDOR_LIBRARY_NAME=mesa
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
    for _ in {1..70}; do "$@" && return; sleep .08; done
    echo "FAIL: $*"; screen | head -18; exit 1
}
shown() { screen | grep -Fq -- "$1"; }
closed() { [[ -z $(screen) ]]; }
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
start=$(date +%s%N)
if [[ -z ${ACTIONS_TREE:-} ]]; then
    new_action
    kirx actions try sample --json > "$T/first" & first=$!
    if [[ $KITTYMUX_PXBAR == 1 ]]; then sleep 1; else wait_for shown "Approve and run"; fi
    if [[ $KITTYMUX_PXBAR == 1 ]]; then sleep 3; fi
    shot approval
    key Next Next Next Return
    wait "$first"
    grep -q 'Hello from' "$T/first"
    echo "starter through approval $((($(date +%s%N)-start)/1000000)) ms"
    echo 'key = "ctrl+shift+f8"' >> "$XDG_CONFIG_HOME/kirx/actions/sample/action.toml"
    printf '\nfrom pathlib import Path\nPath.home().joinpath("ran").write_text(ctx["origin"])\n' >> "$XDG_CONFIG_HOME/kirx/actions/sample/hello.py"
    mkdir -p "$XDG_CONFIG_HOME/kirx/actions/broken"
    printf 'title = false\n' > "$XDG_CONFIG_HOME/kirx/actions/broken/action.toml"
    kirx actions check sample
else
    "$source_tree/bin/kirx" actions new sample
fi
key ctrl+shift+p
if [[ $KITTYMUX_PXBAR == 1 ]]; then sleep 1; else wait_for shown "Search tabs"; fi
if [[ -z ${ACTIONS_TREE:-} ]]; then
    xdotool type --delay 35 broken
    if [[ $KITTYMUX_PXBAR == 1 ]]; then shot disabled; else wait_for shown "Invalid files"; fi
    key Return ctrl+u
    if [[ $KITTYMUX_PXBAR == 1 ]]; then sleep .5; else wait_for shown "Search tabs"; fi
fi
xdotool type --delay 35 sample
if [[ $KITTYMUX_PXBAR == 1 ]]; then shot search; else wait_for shown "Hello from sample"; fi
key Return
if [[ $KITTYMUX_PXBAR == 1 ]]; then sleep 1; else wait_for shown "Approve and run"; fi
[[ ! -e $HOME/ran ]]
key Next Next Next Return
wait_for grep -qs palette "$HOME/ran"
grep -q "actions key sample" "$CFG/kirx-actions.conf"
rc action load_config_file
sleep .7
key ctrl+shift+F8
wait_for grep -qs key "$HOME/ran"
echo "  ok  checked key"
kirx peek 1
if [[ $KITTYMUX_PXBAR == 1 ]]; then sleep 1; shot tab; else wait_for shown "Hello from sample"; fi
key Next Return
wait_for grep -qs tab-menu "$HOME/ran"
echo "  ok  tab menu"
# This request originates in a real shell script inside the pane, with
# kitty's own environment. No test-side window or socket hint is needed.
printf '%s\n' 'kirx ask "Branch name" > answer' > "$HOME/question.sh"
rc send-text --match id:1 $'sh question.sh\r'
if [[ $KITTYMUX_PXBAR == 1 ]]; then sleep .7; shot ask; else wait_for shown "Type your answer"; fi
xdotool type --delay 35 demo
key Return
wait_for grep -qxs demo "$HOME/answer"
printf 'one\ntwo\n' | kirx pick > "$T/choice" & pick=$!
if [[ $KITTYMUX_PXBAR == 1 ]]; then sleep .7; shot pick; else wait_for shown two; fi
key Down Return
wait "$pick"
grep -qx two "$T/choice"
kirx ask "Cancel this" > "$T/cancel" & ask=$!
if [[ $KITTYMUX_PXBAR == 1 ]]; then sleep .7; else wait_for shown 'Cancel this'; fi
key Escape
code=0; wait "$ask" || code=$?
[[ $code == 130 && ! -s $T/cancel ]]
code=0; kirx ask Wait --timeout 1 || code=$?
[[ $code == 124 ]]
wait_for closed
for mode in pane float; do
    rc focus-window --match id:1
    sed -i "s/^show = .*/show = \"$mode\"/" "$XDG_CONFIG_HOME/kirx/actions/sample/action.toml"
    kirx actions try sample --json > "$T/$mode" & child=$!
    if [[ $KITTYMUX_PXBAR == 1 ]]; then sleep 1; else wait_for shown "Approve and run"; fi
    key Next Next Next Return
    wait "$child"
    grep -q 'Hello from' "$T/$mode"
    echo "  ok  $mode"
done
echo 'PASS: custom action, reapproval, key, ask, pick, cancellation and timeout'
