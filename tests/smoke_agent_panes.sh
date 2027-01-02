#!/usr/bin/env bash
# Real guide workflow with private stand-ins. No provider credentials or live launches.
set -euo pipefail
ROOT=$(cd "$(dirname "$0")/.." && pwd)
for dep in Xvfb kitty python3 git jq; do
    command -v "$dep" >/dev/null || { echo "SKIP: missing $dep"; exit 0; }
done
# Run from the original pane with the identifiers supplied by kitty itself.
if [[ ${1:-} == --driver ]]; then
    T=$2
    exec >"$T/driver.log" 2>&1
    trap 'echo $? > "$T/result"; sleep 3' EXIT
    sock=unix:$T/run/mykitty-$KITTY_PID
    [[ $KITTYMUX_SOCKET_DIRS == "$T/run" && -S ${sock#unix:} ]]
    for _ in {1..100}; do [[ -s $T/state/tabs.json ]] && break; sleep .2; done
    ls_kitty() { kitty @ --to "$sock" ls; }
    origin=$KITTY_WINDOW_ID
    focus() {
        ls_kitty | jq -e --argjson id "$origin" '[.[].tabs[] | select(.is_active).windows[] | select(.is_active).id] == [$id]' >/dev/null
    }
    kx() {
        local out
        echo "checking $1" >&2
        out=$(kirx "$@") || { echo "FAIL: $1 $out" >&2; return 1; }
        focus || { echo "FAIL: $1 moved focus" >&2; return 1; }
        printf '%s\n' "$out"
    }
    focus
    echo "$origin" > "$T/watch"
    if kirx open --json -- true >/dev/null; then echo "FAIL: no grant required"; exit 1; fi
    kirx grant
    kirx grant --list --json | jq -e --arg key "w$KITTY_PID.$origin" '.grants == [{"key": $key, "agent": ""}]'
    # Another pane that only says it is this one is not let in.
    liar=$(kx open --tab --json -- env "KITTY_WINDOW_ID=$origin" kirx open --json -- true | jq -er .id)
    kx wait "$liar" --exit --json | jq -e '.exit_status == 1'
    kx read "$liar" --json | jq -e '.text | contains("does not run in the pane")'
    kx close "$liar" --json >/dev/null
    # Negative control: a foreign pane cannot be closed or typed into.
    if kirx send "$origin" unsafe --json >/dev/null || kirx close "$origin" --json >/dev/null; then
        echo "FAIL: missing ownership guard"; exit 1
    fi
    review=$(kx open --split --json -- "$T/bin/claude" 'Review the current diff for regressions. Report findings only.' | jq -er .id)
    kx wait "$review" --state working --json | jq -e '.agent.state == "working"'
    if kirx send "$review" 1 --enter --json >/dev/null; then echo 'FAIL: typed into agent'; exit 1; fi
    cursor=$(kirx events --timeout 0 | jq -er .cursor)
    kx wait "$review" --state "done" --state waiting --state error --state limited --timeout 30 --json | jq -e '.agent.state == "done"'
    kx read "$review" --json | jq -e '.text | contains("Reviewed")'
    # A reader that was away gets what it missed, from the cursor alone.
    kx events --after "$cursor" --pane "$review" --once --timeout 5 | jq -se --arg id "${review##*:}" \
        '.[0].type == "live" and (.[1:] | any(.type == "state" and .state == "done" and (.key | endswith("." + $id))))'
    kx changes --window "${review##*:}" --diff --json | grep test_ok.py >/dev/null
    "$ROOT/bin/mux-context" | grep -F "$review" >/dev/null
    kx tabs --json | jq -e '.windows | length == 1'
    kx inbox --json | jq -e '.events | type == "array"'
    touch "$T/ask"
    kx wait "$review" --state waiting --json | jq -e '.agent.state == "waiting"'
    if kirx send "$review" 1 --enter --json >/dev/null; then echo 'FAIL: answered permission'; exit 1; fi
    tests=$(kx open --split --target "$review" --json -- python3 -m unittest | jq -er .kid)
    kx wait "$tests" --exit --json | jq -e '.exit_status == 0'
    kx read "$tests" --json | jq -e '.text | contains("REDACTED") and contains("OK") and (contains("hidden") | not)'
    failed=$(kx open --tab --json -- sh -c 'sleep .6; exit 7' | jq -er .id)
    kx wait "$failed" --exit --json | jq -e '.exit_status == 7'
    kx wait "$failed" --exit --timeout 0 --json | jq -e '.exit_status == 7'
    server=$(kx open --tab --json -- "$T/bin/npm" run dev | jq -er .id)
    kx read "$server" --json | jq -e '.text | contains("Server ready")'
    kx send "$server" h --enter --json >/dev/null
    kx read "$server" --json | jq -e '.text | contains("Server help")'
    for pane in "$tests" "$review" "$server" "$failed"; do kx close "$pane" --json >/dev/null; done
    ls_kitty | jq -e '[.[].tabs[].windows[]] | length == 1'
    kirx revoke --all
    if kirx open --json -- true >/dev/null; then echo "FAIL: revoked grant still opens panes"; exit 1; fi
    [[ ! -e $T/moved ]] || { echo 'FAIL: focus watcher saw another pane'; exit 1; }
    exit 0
fi

T=$(mktemp -d)
RUN=$T/run
source "$ROOT/tests/others.sh"
others_before
mkdir -m 700 "$RUN" "$T"/{cfg,state,bin,repo,home}
cleanup() {
    if [[ -n ${KP:-} ]]; then kill "$KP" 2>/dev/null || :; fi
    if [[ -n ${XP:-} ]]; then kill "$XP" 2>/dev/null || :; fi
    rm -rf "$T"
    others_same || exit 1
}
trap cleanup EXIT
unset WAYLAND_DISPLAY HYPRLAND_INSTANCE_SIGNATURE DBUS_SESSION_BUS_ADDRESS KITTY_PID KITTY_LISTEN_ON KITTY_WINDOW_ID KITTYMUX_TARGET KITTYMUX_TARGET_PID CLAUDE_CONFIG_DIR CODEX_HOME
export HOME=$T/home XDG_CONFIG_HOME=$T/home/.config XDG_RUNTIME_DIR=$RUN KITTYMUX_SOCKET_DIRS=$RUN KITTYMUX_LEGACY_SOCKET_DIR=$RUN
export KITTY_CACHE_DIRECTORY=$T/cache KITTYMUX_STATE=$T/state KITTY_CONFIG_DIRECTORY=$T/cfg KITTYMUX_NOTIFY=0 REX_AUTOSTART=0
export PATH=$T/bin:$ROOT/bin:$PATH
bash "$ROOT/tests/xvfb.sh" -screen 0 1400x900x24 3>"$T/display" >/dev/null 2>&1 & XP=$!
for _ in {1..80}; do [[ -s $T/display ]] && break; sleep .1; done
[[ -s $T/display ]] || { echo "FAIL: Xvfb unavailable"; exit 1; }
DISPLAY=:$(cat "$T/display")
export DISPLAY __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1
ln -s "$ROOT"/python/*.py "$T/cfg/"
# shellcheck disable=SC2016
printf 'allow_remote_control socket-only\nlisten_on unix:${XDG_RUNTIME_DIR}/mykitty\ninclude %s/kittymux.conf\ngeninclude %s/python/kittymux_layout.py\ntab_bar_min_tabs 1\n' "$ROOT" "$ROOT" > "$T/cfg/kitty.conf"
cat > "$T/cfg/focus.py" <<'PY'
from pathlib import Path
base = Path(__file__).parent.parent

def on_focus_change(boss, window, data):
    if data["focused"] and (base / "watch").exists() and str(window.id) != (base / "watch").read_text().strip():
        (base / "moved").touch()
PY
printf 'watcher %s/cfg/focus.py\n' "$T" >> "$T/cfg/kitty.conf"
cat > "$T/bin/claude" <<'FAKE'
#!/bin/sh
printf '✻ Cogitating… (12s · esc to interrupt)\n'
sleep 3
# During the run: an edit from before it began is no change of this agent's when its pane was seen before it started.
echo '# edit' >> test_ok.py
sleep 1
printf '\033cReviewed the diff\n? for shortcuts\n'
while [ ! -e "$HOME/../ask" ]; do sleep .1; done
printf '\033cDo you want to proceed?\n ❯ 1. Yes\n   2. No\n'
sleep 120
FAKE
cat > "$T/bin/npm" <<'FAKE'
#!/bin/sh
printf 'Server ready. Press h for help.\n'
read -r line
[ "$line" = h ] && printf 'Server help\n'
sleep 120
FAKE
chmod +x "$T/bin/"*
cd "$T/repo"
git init -q
printf 'import unittest\nclass Check(unittest.TestCase):\n    def test_ok(self): print("API_KEY=" + "hidden")\n' > test_ok.py
git add test_ok.py
git -c user.name=test -c user.email=t@t -c commit.gpgsign=false commit -qm initial
kitty -o linux_display_server=x11 --class kirx-agent bash "$ROOT/tests/smoke_agent_panes.sh" --driver "$T" >"$T/log" 2>&1 & KP=$!
for _ in {1..100}; do [[ -s $T/state/tabs.json ]] && break; sleep .2; done
[[ -s $T/state/tabs.json ]] || { tail -5 "$T/log"; exit 1; }
for _ in {1..80}; do grep -q 'Grant this?' "$T/driver.log" 2>/dev/null && break; sleep .1; done
if grep -q 'Grant this?' "$T/driver.log"; then
    if [[ -n ${SHOT:-} ]]; then cp "$T/driver.log" "$SHOT"; fi
    kitty @ --to "unix:$RUN/mykitty-$KP" send-text --match id:1 $'yes\r'
fi
for _ in {1..600}; do
    [[ -s $T/result ]] && break
    kill -0 "$KP" 2>/dev/null || break
    sleep .2
done
cat "$T/driver.log"
[[ $(cat "$T/result") == 0 ]] || { tail -5 "$T/log"; exit 1; }

echo 'PASS: guide, ownership, status, redaction, focus and other kitty window counts'
