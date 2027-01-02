#!/usr/bin/env bash
# kirX's own painter (native/paint) in a real kitty whose Python has no cairo, as the official builds: the sidebar is a picture; a reload
# takes a library that was built anew; one from another version is refused and the picture stays; and a kitty that starts with that one
# has the sidebar as text, with no error. So has one where cairo is asked for by name, until that is taken back. Control: SMOKE_PAINTER_CONTROL=1 leaves the library out and must FAIL.
# Its own Xvfb, kitty, socket and state dir; it ends by checking that no other kitty was touched. Needs kitty, cargo and cc; else SKIP.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
for dep in Xvfb kitty python3 cargo cc; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
cargo build --quiet --locked --release --manifest-path "$HOME_DIR/native/Cargo.toml" -p kirx-paint --target-dir "$HOME_DIR/native/target" || { echo "FAIL: the painter does not build"; exit 1; }
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-painter.XXXXXX"); CFG=$T/cfg; TREE=$T/tree; LIB=$TREE/native/target/release/libkirx_paint.so
export KITTY_CACHE_DIRECTORY=$T/cache
mkdir -p "$CFG" "$(dirname "$LIB")" "$T/work"
# a copy of the tree, so that its library can be swapped; symlinks would lead back to the real one
cp -r "$HOME_DIR/python" "$HOME_DIR/kittymux.conf" "$TREE/"; ln -s "$HOME_DIR/assets" "$HOME_DIR/bin" "$HOME_DIR/lib" "$TREE/"
[ "${SMOKE_PAINTER_CONTROL:-0}" = 1 ] || cp "$HOME_DIR/native/target/release/libkirx_paint.so" "$LIB"
echo 'unsigned kp_abi(void) { return 0; }' | cc -shared -fPIC -xc -o "$T/other-version.so" - || exit 1
XPID="" KPID=""
. "$HOME_DIR/tests/others.sh"; others_before
cleanup() { local rc=$?; if [ -n "$KPID" ]; then stop_test_kitty "$KPID" || rc=1; fi; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; others_same || rc=1; exit "$rc"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; cat "$T"/state*/tab_bar-error.log 2>/dev/null | tail -20; tail -5 "$T/k.log" 2>/dev/null; exit 1; }
bash "$HOME_DIR/tests/xvfb.sh" -screen 0 1000x700x24 3>"$T/display" >/dev/null 2>&1 & XPID=$!
for _ in $(seq 60); do [ -s "$T/display" ] && break; sleep 0.1; done
DISP=:$(tr -d '\n' <"$T/display"); [ "$DISP" != : ] || { echo "SKIP: Xvfb would not start"; exit 0; }

for f in "$TREE"/python/tab_bar.py "$TREE"/python/kittymux_*.py; do ln -s "$f" "$CFG/$(basename "$f")"; done
echo 'raise ImportError("no cairo in this kitty")' > "$CFG/cairo.py"           # the config directory is searched first
cp "$CFG/cairo.py" "$CFG/gi.py"
printf 'confirm_os_window_close 0\nallow_remote_control socket-only\ninclude %s/kittymux.conf\nwatcher %s/python/pane-state.py\ntab_bar_edge left\ntab_bar_min_tabs 1\ngeninclude %s/python/kittymux_layout.py\n' \
  "$TREE" "$TREE" "$TREE" > "$CFG/kitty.conf"
printf 'new_tab alpha\ncd %s\nlaunch sh\nnew_tab bravo\ncd %s\nlaunch sh\n' "$T/work" "$T/work" > "$T/session"
start() {   # start NAME: one kitty, its socket and state its own
  SOCK=$T/$1.sock STATE=$T/state-$1; mkdir -m 700 "$STATE"
  env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID -u KITTYMUX_PAINTER __GLX_VENDOR_LIBRARY_NAME=mesa \
    LIBGL_ALWAYS_SOFTWARE=1 DISPLAY="$DISP" KITTY_CONFIG_DIRECTORY="$CFG" KITTYMUX_STATE="$STATE" KITTYMUX_SOCKET_DIRS="$T" KITTYMUX_NOTIFY=0 KITTYMUX_PXBAR=on \
    kitty -o linux_display_server=x11 --class kmx-painter --listen-on "unix:$SOCK" --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
  for _ in $(seq 240); do [ -S "$SOCK" ] && return; sleep 0.1; done
  fail "kitty never opened its control socket"
}
see() {     # see PYTHON-TEST WHAT: until it is true of the probe's answer `p`, at most 12 s
  for _ in $(seq 40); do
    rm -f "$T/p.json"            # an answer from before proves nothing
    kitty @ --to "unix:$SOCK" kitten "$HOME_DIR/tests/probe_painter.py" "$T/p.json" >/dev/null 2>&1 && python3 -c "import json,sys; p=json.load(open('$T/p.json')); sys.exit(not ($1))" 2>/dev/null && { [ -z "$2" ] || echo "  ok   $2"; return; }
    sleep 0.3
  done
  fail "${2:-never true: $1}: $(cat "$T/p.json" 2>/dev/null)"
}
# twice, as `kirx upgrade` does; kitty runs the new sidebar code with the next redraw, which a title brings. Done when that title is on screen.
TURN=0
reload() {
  for _ in 1 2; do
    TURN=$((TURN + 1)); kitty @ --to "unix:$SOCK" load-config >/dev/null 2>&1 || fail "kitty did not reload"
    kitty @ --to "unix:$SOCK" set-tab-title --match index:0 "alpha $TURN" >/dev/null 2>&1 || fail "no new title"
    see "'alpha $TURN' in p['titles'] or not p['bands'] and 'alpha $TURN' in p['text']" ""
  done
}
library() { python3 -c "import json; print(json.load(open('$T/p.json'))['library'])"; }

start one
see "p['painter'] == 'rust' and p['bands'] >= 2 and not p['cairo'] and p['rust_mapped'] and not p['forbidden_maps']" "a kitty without cairo draws the sidebar with kirX's painter"
FIRST=$(library)
cp "$LIB" "$LIB.new" && mv "$LIB.new" "$LIB"; reload
see "p['painter'] == 'rust' and p['library'] not in (0, $FIRST) and p['bands'] >= 2" "a reload takes the library that was built anew"
SECOND=$(library)
cp "$T/other-version.so" "$LIB.new" && mv "$LIB.new" "$LIB"; reload
see "p['painter'] == 'rust' and p['library'] == $SECOND and p['bands'] >= 2" "a library from another version is refused, and the picture stays"
cp "$HOME_DIR/native/target/release/libkirx_paint.so" "$LIB.new" && mv "$LIB.new" "$LIB"; echo cairo > "$STATE/painter"; reload
see "not p['bands'] and all(t in p['text'] for t in ('alpha $TURN', 'bravo'))" "cairo asked for by name, in a kitty without it, is the sidebar as text"
rm "$STATE/painter"; reload
see "p['painter'] == 'rust' and p['bands'] >= 2" "and taken back, the picture"
[ -s "$STATE/tab_bar-error.log" ] && fail "the sidebar logged an error"
PID=$KPID KPID=""; stop_test_kitty "$PID" || exit 1
mv "$T/other-version.so" "$LIB"
start two
see "not p['painter'] and not p['bands'] and 'alpha' in p['text'] and 'bravo' in p['text']" "a kitty that starts with that library has its tabs as text"
[ -s "$STATE/tab_bar-error.log" ] && fail "the text sidebar logged an error"
echo "  ok   and no error"
echo "PASS: kirX's painter draws without cairo, is replaced by a reload, and gives way to text"
