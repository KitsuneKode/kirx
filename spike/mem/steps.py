"""What each piece of the painter adds to a fresh kitty Python, in kB: kitty +runpy 'exec(open(...).read())'. KIRX_PAINT=rust for the other one."""
import os, sys, gc, time
ROOT = os.environ["ROOT"]; sys.path[:0] = [ROOT + "/python", ROOT + "/spike/paint"]
def mem():
    gc.collect(); d = {}
    for l in open("/proc/self/smaps_rollup"):
        k, _, v = l.partition(":")
        if v.strip().endswith("kB"): d[k] = int(v.split()[0])
    return d
last = [mem(), time.perf_counter()]
print(f"{'step':44}{'PD':>7}{'PSS':>7}{'RSS':>7}{'ms':>7}")
def step(name, f):
    t = time.perf_counter(); r = f(); ms = (time.perf_counter() - t) * 1000; m = mem()
    print(f"{name:44}" + "".join(f"{m[k] - last[0][k]:7}" for k in ("Private_Dirty", "Pss", "Rss")) + f"{ms:7.0f}"); last[0] = m; return r
first = last[0]
def imp(*names):
    for n in names: __import__(n)
step("kirX pure modules (theme, groups, logos, palette)", lambda: imp("kittymux_theme", "kittymux_groups", "kittymux_logos", "kittymux_palette"))
if os.environ.get("KIRX_PAINT") != "rust":
    step("import cairo", lambda: imp("cairo"))
    step("import gi", lambda: imp("gi"))
    def typelibs():
        import gi
        for n in ("Pango", "PangoCairo"): gi.require_version(n, "1.0")
        gi.require_version("Rsvg", "2.0")
        from gi.repository import Pango, PangoCairo, Rsvg
    step("Pango, PangoCairo, Rsvg bindings", typelibs)
import_ = step("import kittymux_paint, barpx, cardpx", lambda: imp("kittymux_paint", "kittymux_barpx", "kittymux_cardpx"))
import kittymux_paint as dp, kittymux_barpx as B, scene
p = scene.pal("dark"); res = dp.Resources()
surf = step("surface 399x878", lambda: dp.cairo.ImageSurface(dp.cairo.FORMAT_ARGB32, 399, 878))
pt = dp.Painter(dp.cairo.Context(surf), 1.33, p, res)
step("first Latin text (font match, font map)", lambda: pt.text(10, 20, "Redesign the pricing page", 13, p.text, family=B.UI))
step("two more weights", lambda: [pt.text(10, 40, "Redesign", 13, p.text, family=B.UI, weight=w) for w in (B.MEDIUM, B.SEMIBOLD)])
step("first SVG tile", lambda: pt.tile(10, 60, "claude"))
step("8 more tiles", lambda: [pt.tile(10, 60, n) for n in ("codex", "gemini", "docker", "neovim", "git", "bun", "python", "go")])
step("Japanese", lambda: pt.text(10, 80, "青空の下で", 13, p.text, family=B.UI))
step("Arabic", lambda: pt.text(10, 100, "مرحبا", 13, p.text, family=B.UI))
step("emoji", lambda: pt.text(10, 120, "🚀", 13, p.text, family=B.UI))
step("one whole sidebar 1.33x", lambda: scene.sidebar("dark", 1.33, resources=res))
step("20 more sidebars", lambda: [scene.sidebar("dark", 1.33, i, resources=res) and None for i in range(20)])
step("one card", lambda: scene.card("dark", 1.33, resources=res) and None)
step("300 more sidebars, new text each", lambda: [scene.sidebar("dark", 1.33, i + 50, resources=res) and None for i in range(300)])
step("caches dropped (Resources cleared)", lambda: [c.clear() for c in (res.layouts, res.fonts, res.icons, res.tiles)] and None)
import ctypes; step("malloc_trim", lambda: ctypes.CDLL(None).malloc_trim(0))
print(f"{'total over bare kitty Python':44}" + "".join(f"{last[0][k] - first[k]:7}" for k in ("Private_Dirty", "Pss", "Rss")))
sys.stdout.flush(); os._exit(0)
