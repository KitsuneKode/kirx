#!/usr/bin/env bash
# kitty >= 0.49.2 features kittymux adopts, in a real kitty: `kittymux screenshot` writes a valid PNG only its owner can read, and (when
# kitty's shader compiler `slangc` is installed) `kittymux dim on` steps back the pane you are not in — the render changes, no config
# error — and changes nothing once one pane is left. KMX_SHOTS=<dir> keeps the pictures.
# Needs Xvfb, kitty >= 0.49.2, ImageMagick (compare/identify), python3 PIL; else SKIP (or FAIL in CI). Without slangc only the screenshot half runs.
set -u
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
missing() { if [ -n "${CI:-}" ]; then echo "FAIL: $1 not installed"; exit 1; else echo "SKIP: $1 not installed"; exit 0; fi; }
for dep in Xvfb kitty python3 compare identify; do command -v "$dep" >/dev/null 2>&1 || missing "$dep"; done
python3 -c 'import PIL.Image' 2>/dev/null || missing "python3-pil"
kitty --version | python3 -c 'import re,sys;v=tuple(map(int,re.search(r"(\d+)\.(\d+)\.(\d+)",sys.stdin.read()).groups()));sys.exit(0 if v>=(0,49,2) else 1)' \
    || { echo "SKIP: needs kitty >= 0.49.2"; exit 0; }
T=$(mktemp -d "${TMPDIR:-/tmp}/kmx-extras.XXXXXX"); CFG=$T/cfg STATE=$T/state SOCK=unix:$T/sock
export KITTY_CACHE_DIRECTORY=$T/cache    # not ~/.cache/kitty: a size remembered there (18860 px tall) broke the pixel bar
mkdir -p "$CFG" "$STATE" && chmod 700 "$STATE"
XPID="" KPID=""
cleanup() { [ -n "$KPID" ] && kill "$KPID" 2>/dev/null; [ -n "$XPID" ] && kill "$XPID" 2>/dev/null; rm -rf "$T"; }
trap cleanup EXIT
fail() { echo "FAIL: $*"; [ -f "$T/k.log" ] && tail -5 "$T/k.log"; exit 1; }
for n in $(seq 161 199); do [ -e "/tmp/.X$n-lock" ] || { DISP=:$n; break; }; done
Xvfb "$DISP" -screen 0 1200x800x24 >/dev/null 2>&1 & XPID=$!
sleep 1; kill -0 "$XPID" 2>/dev/null || { echo "SKIP: Xvfb would not start"; XPID=""; exit 0; }
ln -s "$HOME_DIR/python/kittymux_layout.py" "$CFG/"     # linked like an install: the shipped shaders are found next to the real file
printf 'allow_remote_control socket-only\ncursor_blink_interval 0\nenabled_layouts splits\nbackground #f0f0f0\nforeground #202020\ngeninclude %s/kittymux_layout.py\n' "$CFG" > "$CFG/kitty.conf"
printf 'layout splits\nlaunch sh -c "seq 1 30; exec sh"\nlaunch --location=vsplit sh -c "seq 100 130; exec sh"\n' > "$T/session"   # text to step back
export KITTYMUX_STATE=$STATE KITTYMUX_TARGET=$SOCK KITTY_CONFIG_DIRECTORY=$CFG KITTYMUX_NOTIFY=0
env -u WAYLAND_DISPLAY -u KITTY_WINDOW_ID -u KITTY_LISTEN_ON -u KITTY_PID -u KITTYMUX_TARGET -u KITTYMUX_TARGET_PID __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1 DISPLAY=$DISP \
  kitty -o linux_display_server=x11 --class kmx-extras --listen-on "$SOCK" --session "$T/session" >"$T/k.log" 2>&1 & KPID=$!
nwin() { kitty @ --to "$SOCK" ls 2>/dev/null | python3 -c 'import sys,json
try: print(sum(len(t["windows"]) for o in json.load(sys.stdin) for t in o["tabs"]))
except Exception: print(0)'; }
for _ in $(seq 240); do [ -S "$T/sock" ] && [ "$(nwin)" -ge 2 ] && break; sleep 0.25; done
[ -S "$T/sock" ] && [ "$(nwin)" -ge 2 ] || fail "kitty did not start with 2 panes"
# the bin/kittymux target check wants a socket named mykitty-<pid> or an explicit one owned by us: explicit is allowed
"$HOME_DIR/bin/kittymux" screenshot "$T/off.png" >/dev/null 2>&1 || fail "kittymux screenshot failed"
[ "$(stat -c %a "$T/off.png")" = 600 ] || fail "screenshot is not private (mode $(stat -c %a "$T/off.png"))"
identify "$T/off.png" >/dev/null 2>&1 || fail "screenshot is not a valid image"
if ! python3 -c 'import sys;sys.path.insert(0,sys.argv[1]);import kittymux_layout as L;sys.exit(0 if L.have_slangc() else 1)' "$HOME_DIR/python"; then
    "$HOME_DIR/bin/kittymux" dim on >/dev/null 2>&1 && fail "dim on should refuse without slangc"
    [ ! -e "$STATE/dim-inactive" ] || fail "dim on left its flag behind without slangc"
    echo "PASS (screenshot only): screenshots are private valid PNGs; dim refuses cleanly without slangc (dim render not checked here)"
    exit 0
fi
# what dim does is make the pane you are NOT in step back: its darkest text gets lighter (dark text on this light theme).
# Measured per half (the two panes), so a blinking cursor or the rim cannot pass for it. 32 -> ~94 when it works.
darkest_halves() {
    python3 - "$1" <<'PY'
import sys
from PIL import Image
im = Image.open(sys.argv[1]).convert("RGB")
w, h = im.size
for x0, x1 in ((0, w // 2), (w // 2, w)):
    r = im.crop((x0, 0, x1, h)).getchannel("R")
    print(r.getextrema()[0])
PY
}
read -r OFF_L OFF_R <<EOF
$(darkest_halves "$T/off.png" | tr '\n' ' ')
EOF
"$HOME_DIR/bin/kittymux" dim on >/dev/null 2>&1 || fail "kittymux dim on failed"
lift=0
for _ in $(seq 20); do
    "$HOME_DIR/bin/kittymux" screenshot "$T/on.png" >/dev/null 2>&1 || fail "second screenshot failed"
    read -r ON_L ON_R <<EOF
$(darkest_halves "$T/on.png" | tr '\n' ' ')
EOF
    d1=$((ON_L - OFF_L)); d2=$((ON_R - OFF_R))
    lift=$d1; [ "$d2" -gt "$lift" ] && lift=$d2
    [ "$lift" -ge 25 ] && break
    sleep 0.25
done
grep -qiE "custom shader|slangc|Failed to build|unknown (config|option)" "$T/k.log" && fail "kitty reported a problem after dim on"
[ -z "${KMX_SHOTS:-}" ] || cp "$T/off.png" "$T/on.png" "$KMX_SHOTS/" 2>/dev/null
[ "$lift" -ge 25 ] || fail "dim on did not step back the other pane (its darkest text moved by $lift levels)"
"$HOME_DIR/bin/kittymux" dim off >/dev/null 2>&1 || fail "kittymux dim off failed"
restored=0
for _ in $(seq 20); do
    "$HOME_DIR/bin/kittymux" screenshot "$T/off2.png" >/dev/null 2>&1 || fail "third screenshot failed"
    read -r O2_L O2_R <<EOF
$(darkest_halves "$T/off2.png" | tr '\n' ' ')
EOF
    if [ "$O2_L" = "$OFF_L" ] && [ "$O2_R" = "$OFF_R" ]; then restored=1; break; fi
    sleep 0.25
done
[ "$restored" = 1 ] || fail "dim off did not restore the panes (got ${O2_L:-?}/${O2_R:-?} vs ${OFF_L}/${OFF_R})"
# the control: one pane left, dim on must change nothing (kitty's inactive_text_alpha faded a lone pane; splitdim must not)
kitty @ --to "$SOCK" close-window --match recent:0 >/dev/null 2>&1 || fail "could not close the second pane"
for _ in $(seq 30); do [ "$(nwin)" = 1 ] && break; sleep 0.1; done
[ "$(nwin)" = 1 ] || fail "second pane did not close within 3s (nwin=$(nwin))"
diff_pixels() {
    python3 - "$1" "$2" <<'PY'
import sys
from PIL import Image, ImageChops
a, b = Image.open(sys.argv[1]).convert("RGB"), Image.open(sys.argv[2]).convert("RGB")
if a.size != b.size:
    print(999999); sys.exit(0)
d = ImageChops.difference(a, b)
# Ignore +/-1..2/255 FBO sRGB roundtrip noise under Mesa software GL; real dim moves ~62/255 and a rim moves ~18/255.
print(sum(1 for r, g, bl in d.getdata() if r > 2 or g > 2 or bl > 2))
PY
}
# wait for the lone pane's resize/redraw to settle (two consecutive identical frames) before capturing the baseline
settled=0
"$HOME_DIR/bin/kittymux" screenshot "$T/one-prev.png" >/dev/null 2>&1 || fail "one-pane screenshot failed"
for _ in $(seq 20); do
    sleep 0.25
    "$HOME_DIR/bin/kittymux" screenshot "$T/one-off.png" >/dev/null 2>&1 || fail "one-pane screenshot failed"
    diff_px=$(diff_pixels "$T/one-prev.png" "$T/one-off.png")
    if [ "${diff_px:-999999}" -lt 5 ]; then settled=1; break; fi
    mv -f "$T/one-off.png" "$T/one-prev.png"
done
[ "$settled" = 1 ] || fail "lone pane did not finish redrawing after close-window"
"$HOME_DIR/bin/kittymux" dim on >/dev/null 2>&1 || fail "one-pane dim on failed"
# wait for the post-reload render to settle, then verify the lone pane is untouched
"$HOME_DIR/bin/kittymux" screenshot "$T/one-on-prev.png" >/dev/null 2>&1 || fail "one-pane dim screenshot failed"
for _ in $(seq 12); do
    sleep 0.25
    "$HOME_DIR/bin/kittymux" screenshot "$T/one-on.png" >/dev/null 2>&1 || fail "one-pane dim screenshot failed"
    diff_px=$(diff_pixels "$T/one-on-prev.png" "$T/one-on.png")
    if [ "${diff_px:-999999}" -lt 5 ]; then break; fi
    mv -f "$T/one-on.png" "$T/one-on-prev.png"
done
alone=$(diff_pixels "$T/one-off.png" "$T/one-on.png")
[ "${alone:-999999}" -lt 20 ] || fail "dim on changed a pane that is alone in its tab ($alone pixels)"
"$HOME_DIR/bin/kittymux" dim off >/dev/null 2>&1
[ -z "${KMX_SHOTS:-}" ] || cp "$T/one-on.png" "$KMX_SHOTS/" 2>/dev/null
echo "PASS: dim on steps the other pane back ($lift levels lighter), dim off restores it, a lone pane is untouched ($alone px); screenshots are private valid PNGs"
