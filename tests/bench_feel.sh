#!/usr/bin/env bash
# What a hand feels, on a hidden Hyprland with the graphics chip: from a key or the pointer to the first changed picture, and the cost of each frame.
#   flock -o /tmp/kirx-rigs.lock bash tests/bench_feel.sh [OUT_DIR] [165|200] [1|4]      one run, about a minute
# 165 is 2560x1440 at scale 1.33 (budget 6.0 ms a frame), 200 is scale 1 (5.0 ms). KMX_ONLY="typing tab-menu" times only those; KMX_TREE=/other/checkout
# times another tree, KMX_CARDS=off the workspace without pane cards; KMX_OPACITY, KMX_FONT as in look.sh. After it two controls for
# typing: kitty without any shader must be cheaper, and kitty held 20 ms a frame must go over budget, or the rig cannot see.
# In the numbers: the compositor taking the event, kitty reading it, kitty's main thread and drawing, the chip, Hyprland's own picture (gaps, rounding,
# blur, shadow), and the wait for the next refresh of a software clock. Not in them: a real keyboard or mouse and its USB wait, scan-out, the panel.
# A tool, not a check: it needs a chip and an idle machine, so CI never runs it. NVIDIA's chip is not measured (tests/hyprland.sh says why).
set -euo pipefail
cd "$(dirname "$0")/.."
out=${1:-feel} hz=${2:-165} panes=${3:-4}
mkdir -p "$out"; out=$(cd "$out" && pwd)
case $hz in 165) dpi=128 ;; 200) dpi=96 ;; *) echo "165 or 200"; exit 2 ;; esac
(cd native/cards-encode && cargo build --locked --release 2>/dev/null)
run() {
  KMX_SCREEN=hyprland KMX_STYLE=desk KMX_HZ=$hz KMX_SIZE=2560x1440 KMX_DPI=$dpi KMX_OPACITY=${KMX_OPACITY:-0.85} KMX_FONT=${KMX_FONT:-14.5} \
    KMX_FEEL=feel KMX_INPUTS=/tmp/inputs env "$@" bash tests/look.sh dark "$out" "desk-$panes" | tee "$out/log"
}
run A=1
if grep -q '^SKIP' "$out/log"; then exit 0; fi
echo "the controls: no shader at all, and kitty held 20 ms in every frame"
run KMX_CARDS=none KMX_ONLY=typing KMX_NAME=floor >/dev/null || true
run KMX_SLOW_MS=20 KMX_ONLY=typing KMX_NAME=control >/dev/null || true
python3 - "$out" "${KMX_NAME:-$panes-panes-${hz}hz}" <<'PY'
import json, sys
from pathlib import Path
typing = {}
for name in ("floor", "control", sys.argv[2]):
    a = json.loads(Path(sys.argv[1], f"{name}.json").read_text())["actions"].get("typing")
    if a:
        typing[name] = a
        print(f"  {name:28} typing {a['first']['median']:6.1f} ms to the changed picture, a frame {a['work']['median']:5.1f} ms, chip {a['chip']['median']:5.1f} ms, {a['over']:.0%} over budget, {a['work']['n']} frames")
if typing["control"]["over"] < .99 or typing["control"]["work"]["median"] < 20 or typing["floor"]["work"]["median"] >= typing["control"]["work"]["median"] - 15:
    sys.exit("FAIL: 20 ms more went unseen: none of these numbers can be believed")
print("  ok, the rig sees both")
PY
