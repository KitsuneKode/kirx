#!/usr/bin/env python3
"""What a painter costs, one against the other: `flock -o /tmp/kirx-rigs.lock timeout 120 python3 tests/bench_paint.py [ROUNDS] [NAME=TREE ...]`.

Each sample is a fresh process, as the card is, and the arms take turns so that a busy moment hits all of them. Arms are this checkout with
cairo and with rust, and any other checkout given as NAME=TREE (main, say) or NAME=TREE:rust. Milliseconds, medians over the rounds.
  card, new process   from starting Python to the first card's PNG
  first ...           the first one a process draws, its fonts and marks still unread (the imports are not in it)
  warm ...            one more of it with one title changed, the median of 20
  memory              private and dirty after all of that, MB, and what the painter's import and drawing added"""
import json
import os
import statistics
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))


def private() -> float:
    with open("/proc/self/smaps_rollup", encoding="ascii") as f:
        return sum(int(line.split()[1]) for line in f if line.startswith("Private_Dirty")) / 1024


def sample() -> dict:
    """One process's life. The clock started when the parent started it."""
    born = float(os.environ["KIRX_BENCH_BORN"])
    first = sys.argv[2]
    import paint_scenes as scenes
    bare = private()
    kept = {}                                                # fonts, lines and marks, as kitty and the card keep them between redraws
    draws = {"card": lambda n: scenes.card("dark", 1.33, str(n) if n else "", resources=kept["card"]),
             "sidebar": lambda n: scenes.sidebar("dark", 1.33, n, resources=kept["sidebar"]), "headers": lambda n: scenes.Ink(1.33, n, kept["headers"])}
    for module in ("kittymux_barpx", "kittymux_cardpx", "kittymux_cards"):
        __import__(module)
    import kittymux_paint as dp
    if not hasattr(dp, "Coverage"):                          # a checkout from before the painters had a seam
        dp.Coverage, dp.Canvas = (lambda w, h: dp.cairo.ImageSurface(dp.cairo.FORMAT_A8, w, h)), dp.cairo.Context
    kept.update((name, dp.Resources()) for name in draws)
    out = {"imports": (time.monotonic() - born) * 1000}

    def timed(name, n):
        start = time.perf_counter()
        draws[name](n)
        return (time.perf_counter() - start) * 1000
    out[f"first {first}"] = timed(first, 0)
    out[f"{first}, new process"] = (time.monotonic() - born) * 1000
    if first == "card":
        out["memory, one card"] = private()
    for name in draws:
        timed(name, 0)
        # the card's query would empty its list: it is drawn again as it is, as on a key that only moves the pick
        out[f"warm {name}"] = statistics.median(timed(name, 0 if name == "card" else n) for n in range(1, 21))
    out["memory, all drawn"] = private()
    out["memory, added"] = out["memory, all drawn"] - bare
    out["painter"] = getattr(dp, "PAINTER", "cairo")
    return out


def main() -> None:
    rounds = int(next((a for a in sys.argv[1:] if a.isdigit()), 7))
    arms = {"cairo": (None, "cairo"), "rust": (None, "rust")} | {
        name: (tree, painter or "cairo") for name, _, rest in (a.partition("=") for a in sys.argv[1:] if "=" in a) for tree, _, painter in [rest.partition(":")]}
    got = {name: {} for name in arms}
    for i in range(rounds):
        names = list(arms)
        for name in names[i % len(names):] + names[:i % len(names)]:
            tree, painter = arms[name]
            for first in ("card", "sidebar", "headers"):
                env = {k: v for k, v in os.environ.items() if not k.startswith("KITTYMUX_")} | {"KITTYMUX_PAINTER": painter, "KITTYMUX_STATE": "/nonexistent"}
                if tree:
                    env["KIRX_TREE"] = tree
                env["KIRX_BENCH_BORN"] = str(time.monotonic())
                done = subprocess.run([sys.executable, __file__, "sample", first], env=env, capture_output=True, text=True, timeout=60)
                if done.returncode:
                    sys.exit(done.stderr[-2000:])
                one = json.loads(done.stdout)
                if one.pop("painter") != painter:
                    sys.exit(f"{painter} cannot be used here")
                for key, value in one.items():
                    got[name].setdefault(key, []).append(value)
    print(f"{'':24}" + "".join(f"{name:>20}" for name in arms) + f"   ({rounds} rounds, load {os.getloadavg()[0]:.0f})")
    for key in sorted(got["cairo"], key=lambda k: (k.split(",")[0].split()[0] != "first", "new process" not in k, k)):
        cells = []
        for name in arms:
            v = sorted(got[name][key])
            cells.append(f"{statistics.median(v):.1f} ({v[len(v) // 4]:.1f}–{v[-1 - len(v) // 4]:.1f})")
        print(f"{key:24}" + "".join(f"{c:>20}" for c in cells))


if __name__ == "__main__":
    sys.path.insert(0, HERE)
    print(json.dumps(sample())) if sys.argv[1:2] == ["sample"] else main()
