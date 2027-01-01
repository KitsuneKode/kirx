"""Compare matching terminal foreground pixels from two live kitty panes."""
import json
from pathlib import Path
import sys

from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from kittymux_theme import contrast


def sample(image, x, y):
    r, g, b = image.getpixel((x, y))
    return (r << 16) | (g << 8) | b


def check_ink(theme, label, bg, original, result):
    before, after = contrast(original, bg), contrast(result, bg)
    print(f"{theme} {label}: {before:.3f} -> {after:.3f}")
    assert min(3, before) <= after <= before, (theme, label, before, after)
    if before < 3:
        assert original == result, "faint ink changed"
    if label == "normal":
        assert after < before, "inactive pane was not dimmed"


def check(root, theme):
    base = root / f"{theme}-cards-2"
    state, = json.loads(base.with_suffix(".json").read_text())
    assert len(state["cards"]) == 2 and not state["errors"]
    image = Image.open(base.with_suffix(".png")).convert("RGB")
    cw, ch = state["cell"]
    cells = sorted(state["cells"], key=lambda k: int(k) != state["active"])
    assert int(cells[0]) == state["active"] and all(len(state["cards"][k][2]) == 6 for k in cells)

    def colours(key):
        x, y, *_ = state["cells"][key]
        return [sample(image, x + (2*i)*cw + cw//2, y + ch//2) for i in range(6)]

    focused, inactive = map(colours, cells)
    bg = focused.pop()
    assert inactive.pop() == bg
    assert len(set(focused)) == 5 and bg not in focused, "missing foreground samples"
    assert contrast(focused[0], bg) > contrast(focused[1], bg) > 1
    for label, original, result in zip(("normal", "dim", "blue", "dim blue", "red"), focused, inactive):
        check_ink(theme, label, bg, original, result)


if __name__ == "__main__":
    for scheme in ("dark", "light"):
        check(Path(sys.argv[1]), scheme)
