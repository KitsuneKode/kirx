"""Correlate main-thread samples, libpng, OpenGL and presentation by monotonic time."""
import json
import statistics
import sys
from collections import defaultdict
from pathlib import Path

from PIL import Image


def report(root):
    samples = json.loads((root/"samples.json").read_text())
    trace = []
    for line in (root/"trace").read_text().splitlines():
        t, kind, cost, extra = line.split()
        trace.append((int(t), kind, int(cost), int(extra)))
    groups = defaultdict(list)
    for s, following in zip(samples, samples[1:]):
        if s["rep"] < 0:
            continue
        events = [(kind, cost, extra) for t, kind, cost, extra in trace if s["encoded"] <= t <= s["end"]]
        (png, decode, copies), (upload, texture, width) = events
        assert (png, upload, width) == ("png", "upload", s["width"])
        swaps = [(t, cost, extra) for t, kind, cost, extra in trace
                 if kind == "swap" and s["end"] <= t < following["start"]]
        assert swaps, "frame coalesced"
        t, cost, quad = swaps[0]
        wall = s["end"] - s["encoded"]
        row = dict(paint=s["painted"]-s["start"], encode=s["encoded"]-s["painted"],
                   copy=copies, decode=decode-copies, texture=texture, other=wall-decode-texture,
                   setter=wall, redraw=s["end"]-s["start"], quad=quad,
                   through_swap=t+cost-s["start"])
        groups[s["delay"],s["count"],s["small"]].append(row)
    result = {}
    for (delay, count, small), rows in sorted(groups.items()):
        key = f"{delay}ms/{count}/{'atlas' if small else 'full'}"
        stats = result[key] = {}
        for name in rows[0]:
            values = [r[name]/1e6 for r in rows]
            stats[name] = [round(stat, 5) for stat in (statistics.median(values),
                           statistics.quantiles(values, n=20, method="inclusive")[18])]
        stats["n"] = len(rows)
        stats["over16"] = sum(r["redraw"] > 16e6 for r in rows)
        print(key, stats)
    (root/"summary.json").write_text(json.dumps(result, indent=2))
    first, last = map(int, (root/"idle").read_text().split())
    assert first == last, "render activity during 3s idle"
    for s in samples[-2:]:
        im = Image.open(root/f"{s['count']}.png").convert("RGB")
        assert im.size == (2560, 1440)
        surfaces, text = set(), []
        for l, t, r, b in s["rects"]:
            surfaces.add(im.getpixel((l+25, t+160)))
            text.append(im.crop((l, t+38, l+250, t+96)).getextrema()[0][1])
            header = im.crop((l+8, t+6, l+250, t+30))
            assert header.getextrema()[0][1] > 100, "missing header"
            assert im.getpixel((l, t+90)) != im.getpixel((l+12, t+90)), "missing border"
            assert im.getpixel((l-2, t+90)) != im.getpixel((l+12, t+90)), "missing gap"
        assert len(surfaces) == 1, "pane fills differ"
        assert text[0] > max(text[1:]) > 0, "inactive text did not dim"


if __name__ == "__main__":
    report(Path(sys.argv[1]))
