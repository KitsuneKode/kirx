"""Compare reverse-video first cells and the moving pane border in every GLX swap."""

import json
import struct
import sys
from pathlib import Path
from PIL import Image

root = Path(sys.argv[1])
# Get the text baseline, inset and polarity from the settled top-right pane.
# At 128 DPI the old fixed scanline crossed the header, and on a light theme
# the reverse-video spaces are dark. Keep measuring both x positions afresh.
state = json.loads((root / "cards-4.json").read_text())[0]
wid = max(state["cells"], key=lambda k: (state["cells"][k][0], -state["cells"][k][1]))
left, top, *_ = state["cards"][wid][0]
text, y, *_ = state["cells"][wid]
inset = text - left
scan = y + 4
assert scan < 80, "reverse-video spaces outside the captured strip"
reference = Image.open(root / "cards-4.png").convert("RGB")
ink = reference.getpixel((text, scan))[0]
bg = reference.getpixel((text - 2, scan))[0]
assert abs(ink - bg) > 50, "reverse-video marker missing"
sign = 1 if ink > bg else -1
# Kitty can swap the previous grid into a wider viewport while dragging.
# Its right pane can then begin left of the new viewport midpoint. Look
# after the first pane's marker for the full two-cell solid run instead.
marker_width = 2 * state["cell"][0]
start = min(g[0] for g in state["cells"].values()) + marker_width
rows = []
with (root / "resize.frames").open("rb") as f:
    while raw := f.read(4):
        (width,) = struct.unpack("i", raw)
        im = Image.frombytes("RGBA", (width, 80), f.read(width * 80 * 4)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        pixels = im.load()
        x = next((x for x in range(start, width - marker_width + 1)
                  if sign * (pixels[x, scan][0] - bg) > abs(ink - bg) / 2
                  and all(pixels[x+i, scan] == pixels[x, scan] for i in range(1, marker_width))), None)
        if x is None:
            rows.append((width, -1, -1))
            continue
        line = max(range(x - inset - 4, x - inset + 5), key=lambda i: sign * im.getpixel((i, scan))[0])
        rows.append((width, x, line))
print("resize swaps (width, text, border)", rows)
assert len({x for _, x, _ in rows if x > 0}) >= 2, "resize not observed"
(root / "resize.txt").write_text(repr(rows))
# Text and border travel in the same frame: never one ahead of the other, and never a frame without the text.
wrong = [row for row in rows if row[1] < 0 or row[1] - row[2] != inset]
print("disagreeing frames", len(wrong), "of", len(rows))
assert not wrong, wrong
