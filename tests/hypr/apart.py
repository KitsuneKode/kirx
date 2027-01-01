"""Lay two folders of pictures side by side: apart.py A B OUT. OUT gets a picture of every difference; the exit status says whether it is too much."""
import json
from pathlib import Path
import sys

from PIL import Image, ImageChops

a, b, out = map(Path, sys.argv[1:])
out.mkdir(exist_ok=True)
bad = []
for name in sorted(p.name for p in a.glob("*.png")):
    one, two = (Image.open(d / name).convert("RGB") for d in (a, b))
    if one.size != two.size:
        bad.append(f"{name}: {one.size} and {two.size}")
        continue
    bands = ImageChops.difference(one, two).split()
    worst = ImageChops.lighter(ImageChops.lighter(bands[0], bands[1]), bands[2])
    bins = worst.histogram()
    total = one.width * one.height
    some, plain = (1 - bins[0] / total), sum(bins[33:]) / total
    box = worst.point(lambda v: 255 if v > 32 else 0).getbbox()
    print(f"{name:24} any difference {some:7.3%}   plain (over 32 of 255) {plain:7.3%}   largest {max(i for i, n in enumerate(bins) if n):3}   within {box}")
    worst.point(lambda v: min(255, v * 4)).save(out / name)
    if plain > .002:
        bad.append(f"{name}: {plain:.1%} of it differs plainly")
for name in sorted(p.name for p in a.glob("*geometry.json")):
    one, two = (json.loads((d / name).read_text()) for d in (a, b))
    for key in ("cells", "cards", "size", "cell"):
        same = list(one[key].values()) == list(two[key].values()) if isinstance(one[key], dict) else one[key] == two[key]
        print(f"{name}: {key} {'the same' if same else f'{one[key]} on one, {two[key]} on the other'}")
        if not same:
            bad.append(f"{key} differ")
if bad:
    sys.exit("FAIL: " + "; ".join(bad))
