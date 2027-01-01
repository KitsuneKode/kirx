#!/usr/bin/env bash
# times.sh OUT: run under lane 1. Alternating painters: three cold processes each through the scene, then the fork experiment three times each.
cd "$(dirname "$0")/../.."; O=$1; mkdir -p "$O"; export ROOT=$PWD; uptime > "$O/load.txt"
for i in 1 2 3; do for p in cairo rust; do
  KIRX_PAINT=$p timeout 40 python3 spike/paint/scene.py "$O/px" > "$O/scene-$p-$i.json"
  KIRX_PAINT=$p timeout 40 kitty +runpy "import runpy; runpy.run_path('$PWD/spike/mem/shared.py')" > "$O/shared-$p-$i.json"; done; done; uptime >> "$O/load.txt"
