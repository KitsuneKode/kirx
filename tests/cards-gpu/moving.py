"""The four numbers of every movement, 40 ms after its start, for gpu.c: `NAME left bottom right top` in pixels, as kitty gives them to the
shader. The window is the one prepare.py draws: 2560x1600, a sidebar of 320, four panes."""
from pathlib import Path
from types import SimpleNamespace
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "python"))
import kittymux_motion as M  # noqa: E402

START = -40 / 1024          # the probe's clock stands at 0


def lines():
    words = {M.FOCUS: (None, 31 << 5, 0), M.LAND: M.rect_words((325, 5, 1435, 795), 1), M.DROP: M.rect_words((900, 300, 1900, 1100), .8),
             M.HOVER: (0x7FFFF, 200 | M.LEFT << 16, 260),
             M.LIGHT: (0x3FFFF, 200 | 2 << 12 | M.PEAK << 16, 260)}
    for name in ("FOCUS", "LAND", "BAR", "DROP", "HOVER", "LIGHT"):
        kind = getattr(M, name)
        pane = SimpleNamespace(geometry=SimpleNamespace(top=51, spaces=SimpleNamespace(top=51, right=13, bottom=8)), show_title_bar=False)
        left, top, right, bottom = M.spaces(pane, SimpleNamespace(kind=kind, start=START, number=5, words=words.get(kind)))
        yield name, left, bottom, right, top


if __name__ == "__main__":
    for line in lines():
        print(*line)
