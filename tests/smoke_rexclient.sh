#!/usr/bin/env bash
# Level 3 local Rex client persistence in two sequential private Kitty instances (throwaway local rex-server):
#   1. Create a persistent Rex workspace (`kirx rex workspace --new`), split it (`kirx rex split`), write live output.
#   2. Quit Kitty #1 completely (proving processes do not die with the GUI).
#   3. Launch Kitty #2, run `kirx rex workspace`, and verify all panes reattach with the exact live output intact,
#      re-running `workspace` is idempotent (reuses existing panes), and `rex close` + `rex undo-close` resurrects a block.
# Needs rex, Xvfb, kitty, python3; else SKIP.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
export SHELL=/bin/sh          # your own prompt may redraw over the marker when a pane gets narrower
for dep in rex Xvfb kitty python3; do
  command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }
done
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-rexclient.XXXXXX")
CFG=$T/cfg STATE=$T/state RUN1=$T/run1 RUN2=$T/run2 REX_STATE=$T/rex-state
REX_SOCK=$T/rex.sock
mkdir -p "$CFG" "$STATE" "$RUN1" "$RUN2" "$REX_STATE" && chmod 700 "$STATE" "$RUN1" "$RUN2" "$REX_STATE"
XPID="" RPID="" KPID1="" KPID2=""
cleanup() {
  for p in "$KPID2" "$KPID1" "$RPID" "$XPID"; do [ -n "$p" ] && kill "$p" 2>/dev/null; done
  rm -rf "$T"
}
trap cleanup EXIT
fail() { echo "FAIL: $*"; [ -f "$T/rex.log" ] && tail -10 "$T/rex.log"; [ -f "$T/k2.log" ] && tail -10 "$T/k2.log"; exit 1; }

REAL_RUNTIME=${XDG_RUNTIME_DIR:-/nonexistent}
others() {
  for s in /tmp/mykitty-* "$REAL_RUNTIME"/mykitty-*; do
    if [ -S "$s" ]; then
      case "$s" in "$RUN1"/*|"$RUN2"/*) ;; *)
        kitty @ --to "unix:$s" ls 2>/dev/null | python3 -c 'import sys,json
try: print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))
except Exception: print("?")' 2>/dev/null ;;
      esac
    fi
  done | tr '\n' ' '
}
OTHERS_BEFORE=$(others)
mkdir -m700 "$T/home" "$T/runtime"
export HOME=$T/home XDG_RUNTIME_DIR=$T/runtime XDG_CONFIG_HOME=$T/home/.config XDG_STATE_HOME=$STATE
export REX_SERVER="unix://$REX_SOCK" REX_AUTOSTART=0 KITTYMUX_SOCKET_DIRS=$T/runtime
unset KITTY_LISTEN_ON KITTY_PID KITTY_WINDOW_ID KITTYMUX_TARGET KITTYMUX_TARGET_PID

for n in $(seq 161 199); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1200x800x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }

# Start throwaway local personal rex-server (no fs watch, no restore, isolated state dir)
REX_AUTOSTART=0 rex server run --listen "unix://$REX_SOCK" --state-dir "$REX_STATE" --restore=false --no-fs >"$T/rex.log" 2>&1 & RPID=$!
for _ in $(seq 40); do [ -S "$REX_SOCK" ] && break; sleep 0.2; done
[ -S "$REX_SOCK" ] || fail "throwaway rex server did not bind $REX_SOCK"

cat > "$CFG/kitty.conf" <<'EOF'
allow_remote_control socket-only
listen_on unix:${XDG_RUNTIME_DIR}/mykitty
enabled_layouts splits,stack
EOF

launch_kitty() {
  local run_dir=$1 log_file=$2
  env -u WAYLAND_DISPLAY -u HYPRLAND_INSTANCE_SIGNATURE -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID \
    -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 \
    DISPLAY=$DISP XDG_RUNTIME_DIR="$run_dir" KITTY_CONFIG_DIRECTORY="$CFG" KITTY_CACHE_DIRECTORY="$T/cache" \
    KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$run_dir" KITTYMUX_NOTIFY=0 \
    kitty -o linux_display_server=x11 --class kmx-rexclient >"$log_file" 2>&1 &
  echo $!
}

wait_sock() {
  local run_dir=$1
  for _ in $(seq 60); do
    local s
    s=$(ls "$run_dir"/mykitty-* 2>/dev/null | head -1)
    [ -S "$s" ] && { echo "unix:$s"; return 0; }
    sleep 0.2
  done
  return 1
}

# ── Kitty #1: create persistent workspace, split, run live command ──
KPID1=$(launch_kitty "$RUN1" "$T/k1.log")
SOCK1=$(wait_sock "$RUN1") || fail "kitty #1 socket did not appear"
W1=$(kitty @ --to "$SOCK1" ls | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["tabs"][0]["windows"][0]["id"])')

WS1=$(KITTY_LISTEN_ON="$SOCK1" KITTY_WINDOW_ID="$W1" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN1" \
  "$HOME_DIR/bin/kirx" rex workspace --new --label persist-lab -S "unix://$REX_SOCK" --json) || fail "kirx rex workspace --new failed"
OPENED1=$(printf '%s' "$WS1" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(len(d["opened"]), d["opened"][0])')
read -r N1 PANE1 <<< "$OPENED1"
[ "$N1" -ge 1 ] || fail "expected >= 1 opened pane in kitty #1 ($WS1)"

# Wait for Rex attached shell to be ready, then type a unique marker into the attached pane
sleep 1
kitty @ --to "$SOCK1" send-text --match "id:$PANE1" "echo PERSIST_MARKER_42\r" >/dev/null 2>&1
found=0
for _ in $(seq 30); do
  if kitty @ --to "$SOCK1" get-text --match "id:$PANE1" --extent screen 2>/dev/null | grep -q "PERSIST_MARKER_42"; then
    found=1; break
  fi
  sleep 0.2
done
[ "$found" = 1 ] || fail "PERSIST_MARKER_42 did not render in kitty #1"

# Create a persistent split via kirx rex split
PANE2=$(KITTY_LISTEN_ON="$SOCK1" KITTY_WINDOW_ID="$PANE1" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN1" \
  "$HOME_DIR/bin/kirx" rex split -S "unix://$REX_SOCK") || fail "kirx rex split failed"
[ -n "$PANE2" ] || fail "kirx rex split returned no kitty window id"
echo "  ok   kitty #1 created persistent Rex workspace (pane $PANE1) and split (pane $PANE2) with live output"

# ── Kill Kitty #1 completely! ──
kill "$KPID1" 2>/dev/null; wait "$KPID1" 2>/dev/null || true; KPID1=""
echo "  ok   kitty #1 exited completely while local rex-server stayed running"

# ── Kitty #2: reattach to the exact same persistent workspace ──
KPID2=$(launch_kitty "$RUN2" "$T/k2.log")
SOCK2=$(wait_sock "$RUN2") || fail "kitty #2 socket did not appear"
W2=$(kitty @ --to "$SOCK2" ls | python3 -c 'import json,sys; print(json.load(sys.stdin)[0]["tabs"][0]["windows"][0]["id"])')

WS2=$(KITTY_LISTEN_ON="$SOCK2" KITTY_WINDOW_ID="$W2" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN2" \
  "$HOME_DIR/bin/kirx" rex workspace persist-lab -S "unix://$REX_SOCK" --json) || fail "kitty #2 reattach failed"
N2=$(printf '%s' "$WS2" | python3 -c 'import json,sys; print(len(json.load(sys.stdin)["opened"]))')
[ "$N2" -eq 2 ] || fail "kitty #2 should have reattached both panes (got $N2: $WS2)"

# Verify PERSIST_MARKER_42 survived quitting kitty #1!
survived=0
for _ in $(seq 30); do
  all_txt=$(kitty @ --to "$SOCK2" ls | python3 -c 'import json,sys
for o in json.load(sys.stdin):
  for t in o["tabs"]:
    for w in t["windows"]:
      if (w.get("user_vars") or {}).get("kittymux_rex_block"): print(w["id"])' | while read -r wid; do
    kitty @ --to "$SOCK2" get-text --match "id:$wid" --extent screen 2>/dev/null
  done)
  if printf '%s' "$all_txt" | grep -q "PERSIST_MARKER_42"; then survived=1; break; fi
  sleep 0.2
done
[ "$survived" = 1 ] || fail "PERSIST_MARKER_42 did not survive quitting kitty #1"
kitty @ --to "$SOCK2" ls | python3 "$HOME_DIR/tests/check_rexattach.py" || fail "unexpected pane client"
echo "  ok   kitty #2 reattached both panes with PERSIST_MARKER_42 still live on screen"

# Verify idempotency: running workspace again reuses both panes, opens 0 duplicates
WS2_AGAIN=$(KITTY_LISTEN_ON="$SOCK2" KITTY_WINDOW_ID="$W2" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN2" \
  "$HOME_DIR/bin/kirx" rex workspace persist-lab -S "unix://$REX_SOCK" --json) || fail "idempotent workspace check failed"
read -r NO NR <<EOF
$(printf '%s' "$WS2_AGAIN" | python3 -c 'import json,sys; d=json.load(sys.stdin); print(len(d["opened"]), len(d["reused"]))')
EOF
[ "$NO" = 0 ] && [ "$NR" = 2 ] || fail "expected opened=0 reused=2 on second workspace call (got $NO / $NR)"
echo "  ok   re-opening the same workspace is idempotent (reused 2 panes, 0 duplicates)"

# Verify undoable close + undo-close resurrects the block
FIRST_REATTACHED=$(printf '%s' "$WS2" | python3 -c 'import json,sys; print(json.load(sys.stdin)["opened"][0])')
KITTY_LISTEN_ON="$SOCK2" KITTY_WINDOW_ID="$FIRST_REATTACHED" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN2" \
  "$HOME_DIR/bin/kirx" rex close -S "unix://$REX_SOCK" >/dev/null || fail "kirx rex close failed"
UNDO_OUT=$(KITTY_LISTEN_ON="$SOCK2" KITTY_WINDOW_ID="$W2" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN2" \
  "$HOME_DIR/bin/kirx" rex undo-close -S "unix://$REX_SOCK") || fail "kirx rex undo-close failed"
printf '%s' "$UNDO_OUT" | grep -q "reopened block:" || fail "unexpected undo-close output: $UNDO_OUT"
echo "  ok   kirx rex close + undo-close resurrected the closed Rex block ($UNDO_OUT)"

# Verify kirx rex mode on/off, kirx rex run (persistent command), kirx rex detach, and kirx rex restore
MODE_ON=$(KITTYMUX_STATE="$STATE" "$HOME_DIR/bin/kirx" rex mode on) || fail "kirx rex mode on failed"
printf '%s' "$MODE_ON" | grep -q "Keep tabs running: on" || fail "unexpected rex mode on output: $MODE_ON"
KITTYMUX_STATE="$STATE" "$HOME_DIR/bin/kirx" rex mode off >/dev/null || fail "kirx rex mode off failed"

RUN_PANE=$(KITTY_LISTEN_ON="$SOCK2" KITTY_WINDOW_ID="$W2" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN2" \
  "$HOME_DIR/bin/kirx" rex run --label runner -S "unix://$REX_SOCK" -- sh -c 'echo REX_RUN_99; exec sh') || fail "kirx rex run failed"
[ -n "$RUN_PANE" ] || fail "kirx rex run returned no kitty window id"
run_ok=0
for _ in $(seq 30); do
  if kitty @ --to "$SOCK2" get-text --match "id:$RUN_PANE" --extent screen 2>/dev/null | grep -q "REX_RUN_99"; then
    run_ok=1; break
  fi
  sleep 0.2
done
[ "$run_ok" = 1 ] || fail "REX_RUN_99 did not appear in rex run pane"
DET_OUT=$(KITTY_LISTEN_ON="$SOCK2" KITTY_WINDOW_ID="$RUN_PANE" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN2" \
  "$HOME_DIR/bin/kirx" rex detach) || fail "kirx rex detach failed"
printf '%s' "$DET_OUT" | grep -q "detached block:" || fail "unexpected detach output: $DET_OUT"
REST_OUT=$(KITTY_LISTEN_ON="$SOCK2" KITTY_WINDOW_ID="$W2" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$RUN2" \
  "$HOME_DIR/bin/kirx" rex restore -S "unix://$REX_SOCK" --json) || fail "kirx rex restore failed"
REST_OPENED=$(printf '%s' "$REST_OUT" | python3 -c 'import json,sys; print(json.load(sys.stdin)["opened"])')
[ "$REST_OPENED" -ge 1 ] || fail "expected rex restore to reopen detached block (got $REST_OUT)"
echo "  ok   kirx rex mode, rex run, rex detach, and rex restore all verified live"

OTHERS_AFTER=$(others)
[ "$OTHERS_BEFORE" = "$OTHERS_AFTER" ] || fail "another kitty changed ($OTHERS_BEFORE -> $OTHERS_AFTER)"
echo "  ok   no other kitty on this machine was touched"
echo "PASS: Level 3 local Rex persistence — workspace survives quitting Kitty, idempotent reattach, split, undo-close, mode, run, detach, restore"
