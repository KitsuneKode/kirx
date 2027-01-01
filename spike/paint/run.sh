#!/usr/bin/env bash
# run.sh OUT: both painters, one after the other, then the two beside each other
cd "$(dirname "$0")/../.."; O=${1:-/var/tmp/kirx-t/px}; export CARDS_ENCODE=${CARDS_ENCODE:-/var/tmp/kirx-t/mem-target/release/libcards_encode.so} KIRX_PAINT_LIB=${KIRX_PAINT_LIB:-/var/tmp/kirx-t/paint-target/release/libkirx_paint.so}
python3 spike/paint/scene.py "$O" > "$O-cairo.json" || cat "$O-cairo.json"; KIRX_PAINT=rust python3 spike/paint/scene.py "$O" > "$O-rust.json"
paste "$O-cairo.json" "$O-rust.json" | tr -d '\n\t' | sed 's/"painter"/\n&/g'; echo
