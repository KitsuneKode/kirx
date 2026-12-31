"""Compare reverse-video first cells and the moving pane border in every GLX swap."""

import struct
import sys
from pathlib import Path
from PIL import Image

root = Path(sys.argv[1])
rows = []
with (root / "resize.frames").open("rb") as f:
    while raw := f.read(4):
        (width,) = struct.unpack("i", raw)
        im = Image.frombytes("RGBA", (width, 80), f.read(width * 80 * 4)).transpose(Image.Transpose.FLIP_TOP_BOTTOM)
        # Right pane's first two reverse-video spaces start 10px after its left edge.
        xs = [
            x for x in range(400, width) if x + 5 < width and all(im.getpixel((x + i, 50))[0] > 130 for i in range(6))
        ]
        if not xs:
            rows.append((width, -1, -1))
            continue
        x = xs[0]
        line = max(range(x - 14, x - 5), key=lambda i: im.getpixel((i, 40))[0])
        rows.append((width, x, line))
print("resize swaps (width, text, border)", rows)
assert len({x for _, x, _ in rows if x > 0}) >= 2, "resize not observed"
(root / "resize.txt").write_text(repr(rows))
# Text and border travel in the same frame: never one ahead of the other, and never a frame without the text.
wrong = [row for row in rows if row[1] < 0 or row[1] - row[2] != 10]
print("disagreeing frames", len(wrong), "of", len(rows))
assert not wrong, wrong
