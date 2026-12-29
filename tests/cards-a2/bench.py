"""Only for the disposable Xvfb process started by probe_cards_a2.sh."""
import ctypes as ct
import json
import os
import sys
from pathlib import Path
from time import monotonic_ns as clock

from kittens.tui.handler import result_handler

W, H = 2560, 1440


def main(args):
    return ""


def bounds(g, bar):
    s = g.spaces
    l, t, r, b = g.left-s.left, g.top-s.top, g.right+s.right, g.bottom+s.bottom
    return (l + (8 if l == bar else 4), t + (8 if t == 0 else 4),
            r - (8 if r == W else 4), b - (8 if b == H else 4))


def paint(surface, pal, resources, rects, focus, bar_width, small):
    import kittymux_barpx as bar
    from kittymux_groups import Row, group
    from kittymux_paint import Painter, cairo, rgb

    cr = cairo.Context(surface)
    p = Painter(cr, 1, pal, resources)
    names = ("Review changes", "Run tests", "Editor", "Build docs",
             "Dev server", "Shell", "Check imports", "Watch logs")
    rows = [Row(i+1, name, "calm-otter" if i < 4 else "docs", active=i == focus,
                mark="claude" if i == 0 else "", state="working" if i == 0 else "")
            for i, name in enumerate(names)]
    original = bar._png
    try:
        bar._png = lambda surface, opaque: surface
        side = bar.render(group(rows), pal, bar_width, H, resources=resources).png
    finally:
        bar._png = original
    cr.set_source_surface(side, 0, 0)
    cr.rectangle(0, 0, bar_width, H)
    cr.fill()
    if small:
        cr.set_source_rgba(*rgb(pal.bg))
        cr.rectangle(0, 1000, bar_width, 350)
        cr.fill()
    else:
        # Fill only the gaps and rounded ends, matching the A1 fast path.
        cr.set_source_rgba(*rgb(pal.bar))
        for l, t, r, b in rects:
            cr.rectangle(l-8, t-8, r-l+16, 20)
            cr.rectangle(l-8, b-12, r-l+16, 20)
            cr.rectangle(l-8, t, 9, b-t)
            cr.rectangle(r-1, t, 9, b-t)
        cr.fill()
    programs = ("zsh", "nvim", "python", "bash", "node", "cargo", "fish", "git")
    for i, (l, t, r, b) in enumerate(rects):
        if not small:
            cr.save()
            cr.rectangle(l, t, r-l, 11)
            cr.rectangle(l, b-11, r-l, 11)
            cr.clip()
            p.fill_rrect(l, t, r-l, b-t, 10, pal.bg)
            cr.restore()
            cr.set_source_rgba(*rgb(pal.bg))
            cr.rectangle(l, t+11, r-l, b-t-22)
            cr.fill()
            p.stroke_rrect(l, t, r-l, b-t, 10, pal.muted if i == focus else pal.line, width=1)
        x, y = (12, 1018+i*36) if small else (l+12, t+18)
        w = p.text(x, y, "❯  "+programs[i], 13, pal.text)
        p.text(x+w+6, y, "~/code/calm-otter/src", 13, pal.muted)
        if i == focus:
            x, y = (12, 1318) if small else (r-128, t+18)
            p.text(x, y, "◫    ⊟    ◱    ↗    ×", 13, pal.muted)
    # One RGB pixel per 12-bit coordinate, four bits per channel.
    srgb = [0] + [1.055*(n/15)**(1/2.4)-0.055 for n in range(1,16)]
    if small:
        def tile(x, y, right, bottom, index):
            cr.set_source_rgb(*([srgb[index]]*3))
            cr.rectangle(x, y+700, right-x, bottom-y)
            cr.fill()
        tile(0, 0, 320, 180, 0)
        for i, (l,t,r,b) in enumerate(rects):
            tile(l//8, t//8, (r+7)//8, (b+7)//8, i+1)
            tile((l+18)//8, (t+43)//8, (r-11)//8, (b-11)//8, 9 if i == focus else 10)
    fields = [len(rects), *(v for rect in rects for v in rect)] if small else [0]
    for i, value in enumerate(fields):
        cr.set_source_rgb(*(srgb[(value >> shift) & 15] for shift in (8, 4, 0)))
        cr.rectangle(i+4, 900, 1, 1)
        cr.fill()
    surface.flush()


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    from kitty.fast_data_types import add_timer, mark_os_window_dirty, viewport_for_window, wakeup_main_loop
    root = Path(os.environ["KITTYMUX_STATE"])
    assert root == Path(args[1])
    sys.path.insert(0, args[2])
    import kittymux_pxbar as px
    from kittymux_paint import Resources, cairo
    from kittymux_theme import from_colors
    from kittymux_themes import BUILTINS

    px.hook_exit(boss)
    pal = from_colors({k: int(v[1:], 16) for k, v in BUILTINS[0].colors.items()})
    tm = boss.active_tab_manager
    osw = tm.os_window_id
    central, _, vw, vh, *_ = viewport_for_window(osw)
    bar = central.left
    assert (vw, vh) == (W, H) and bar >= 300, (vw, vh, bar)
    native = ct.CDLL(args[3]).encode
    native.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_size_t, ct.c_void_p, ct.c_size_t]
    native.restype = ct.c_size_t
    buf = ct.create_string_buffer(W*H*2)
    resources = Resources()
    surfaces = {w: cairo.ImageSurface(cairo.FORMAT_ARGB32, w, H) for w in (bar, W)}
    calls = []
    cases = [(4, False), (8, True), (8, False), (4, True)]
    for rep in range(-1, int(os.environ["A2_REPS"])):
        for j in range(5 if rep >= 0 else 1):
            for delay in ((16, 50, 500) if rep >= 0 else (100,)):
                for count, small in cases:
                    calls.append((rep, delay, count, small, j % 2))
                cases = cases[1:] + cases[:1]
    calls.extend([(-2, 200, n, True, 0) for n in (4, 8)])
    calls = iter(calls)
    samples = []

    def tick(timer):
        item = next(calls, None)
        if item is None:
            (root/"samples.json").write_text(json.dumps(samples))
            return
        rep, delay, count, small, focus = item

        def update(timer):
            tm.set_active_tab_idx(int(count == 8))
            tab = tm.active_tab
            windows = list(tab)
            assert len(windows) == count
            tab.set_active_window(windows[focus])
            width = bar if small else W
            surface = surfaces[width]
            start = clock()
            rects = [bounds(w.geometry, bar) for w in windows]
            paint(surface, pal, resources, rects, focus, bar, small)
            painted = clock()
            src = ct.c_ubyte.from_buffer(surface.get_data())
            n = native(ct.byref(src), width, H, buf, len(buf))
            assert n
            png = buf[:n]
            encoded = clock()
            boss.set_background_image(px.PLACEHOLDER, (osw,), False, "clamped", png_data=png)
            end = clock()
            samples.append(dict(rep=rep, delay=delay, count=count, small=small, rects=rects,
                                start=start, painted=painted, encoded=encoded, end=end, width=width))
            mark_os_window_dirty(osw)
            wakeup_main_loop()
            if rep == -2:
                (root/f"shot{count}").touch()
                add_timer(tick, 1.5, False)
            else:
                tick(None)
        add_timer(update, delay/1000, False)
    tick(None)
