#!/usr/bin/env bash
# Regenerates every screenshot the documentation site shows, from the repository's own rigs on synthetic data (nothing of yours appears).
# Run it when the UI changes, then commit site/public/assets/shots.
#   bash tools/build-site-assets.sh
set -euo pipefail
HOME_DIR=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
OUT="$HOME_DIR/site/public/assets/shots"
export TMPDIR=${TMPDIR:-$HOME/.cache/kmx}        # a short path: a kitty socket path over ~107 characters silently fails
mkdir -p "$OUT" "$TMPDIR/site-shots"
WORK="$TMPDIR/site-shots"

# twice the size, so the pictures stay sharp on the page; each is cut out of the whole window
shoot() {
  KMX_SIZE=1800x1300 KMX_DPI=192 bash "$HOME_DIR/tests/look.sh" "$1" "$WORK" eight usage
  convert "$WORK/$1-eight.png" -crop 510x1130+0+0 +repage "$OUT/bar-$1.png"
  convert "$WORK/$1-usage.png" -crop 942x578+676+198 +repage "$OUT/usage-$1.png"
}
shoot dark & shoot light & bash "$HOME_DIR/tests/shot_panes.sh" dark "$WORK" & wait
cp "$WORK/panes-numbers-dark.png" "$OUT/"

python3 - "$OUT" <<'PY'
import json, os, struct, sys
out = sys.argv[1]
def size(path):
    with open(path, "rb") as f:
        head = f.read(24)
    return struct.unpack(">II", head[16:24])
files = {n: dict(zip(("width", "height"), size(os.path.join(out, n)))) for n in sorted(os.listdir(out)) if n.endswith(".png")}
json.dump(files, open(os.path.join(out, "manifest.json"), "w"), indent=2)
print(f"{len(files)} screenshots in {out}")
PY
