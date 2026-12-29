"""Stage A. Run through probe_cards.sh in an isolated kitty, never as a live kitten."""
import ctypes as ct
import json
import os
import statistics
import struct
import sys
import threading
import time
import zlib
from pathlib import Path

from kittens.tui.handler import result_handler

W, H = 2560, 1440


def main(args):
    return ""


def scene(active, pal, resources, surf, count):
    import kittymux_barpx as bar
    from kittymux_groups import group, Row
    from kittymux_paint import Painter, cairo, rgb

    cr = cairo.Context(surf)
    p = Painter(cr, 1, pal, resources)
    cr.set_source_rgba(*rgb(pal.bar))
    # Cover gaps and the arcs' bounding boxes. Avoid filling the entire framebuffer twice.
    cols = count // 2
    step = 2232 // cols
    gaps = range(320, 2553, step)
    for x in gaps:
        cr.rectangle(x - 1, 0, 10, H)
    for y in (0, 716, 1432):
        cr.rectangle(320, y - 1, W - 320, 10)
        for x in gaps:
            cr.rectangle(x - 11, y - 11, 30, 30)
    cr.fill()
    names = ("Review changes", "Run tests", "Editor", "Build docs",
             "Dev server", "Shell", "Check imports", "Watch logs")
    rows = [Row(i + 1, name, "calm-otter" if i < 4 else "docs", active=i == active,
                mark="claude" if i == 0 else "", state="working" if i == 0 else "")
            for i, name in enumerate(names)]
    # Intercept only the sidebar encoder in this dedicated process.
    original = bar._png
    try:
        bar._png = lambda surface, opaque: surface
        sidebar = bar.render(group(rows), pal, 320, H, resources=resources).png
    finally:
        bar._png = original
    cr.set_source_surface(sidebar, 0, 0)
    cr.rectangle(0, 0, 320, H)
    cr.fill()
    programs = ("zsh", "nvim", "python", "bash", "node", "cargo", "fish", "git")
    width = step - 8
    for i, name in enumerate(programs[:count]):
        x, y = 328 + (i % cols) * step, 8 + (i // cols) * 716
        focus = i == active
        # Keep the large flat middle on cairo's rectangle fast path.
        cr.save()
        cr.rectangle(x, y, width, 11)
        cr.rectangle(x, y + 697, width, 11)
        cr.clip()
        p.fill_rrect(x, y, width, 708, 10, pal.bg if focus else pal.card)
        cr.restore()
        cr.set_source_rgba(*rgb(pal.bg if focus else pal.card))
        cr.rectangle(x, y + 11, width, 686)
        cr.fill()
        p.stroke_rrect(x, y, width, 708, 10, pal.muted if focus else pal.line, width=1)
        p.text(x + 12, y + 18, "❯  " + name, 13, pal.text, 1 if focus else .7)
        p.text(x + 104, y + 18, "~/code/calm-otter/src", 13, pal.muted)
        if focus:
            p.text(x + width - 128, y + 18, "◫    ⊟    ◱    ↗    ×", 13, pal.muted)
    surf.flush()
    return surf


def chunk(tag, data):
    return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data))


def encode(im, level):
    # Filter 0 throughout. Palette construction is deliberately outside the upload timing.
    indexed = im.mode == "P"
    header = struct.pack(">IIBBBBB", W, H, 8, 3 if indexed else 6, 0, 0, 0)
    palette = chunk(b"PLTE", bytes(im.getpalette())) if indexed else b""
    raw = im.tobytes()
    stride = W if indexed else W * 4
    rows = b"\0" + b"\0".join(raw[i:i + stride] for i in range(0, len(raw), stride))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + palette
            + chunk(b"IDAT", zlib.compress(rows, level)) + chunk(b"IEND", b""))


def summary(samples):
    return dict(min_ms=min(samples), median_ms=statistics.median(samples),
                p95_ms=statistics.quantiles(samples, n=20, method="inclusive")[18], samples_ms=samples)


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    from kitty.fast_data_types import add_timer, mark_os_window_dirty, viewport_for_window, wakeup_main_loop
    from PIL import Image

    root = Path(os.environ["KITTYMUX_STATE"])
    assert root == Path(args[1]) and threading.current_thread() is threading.main_thread()
    osw = boss.active_tab_manager.os_window_id
    assert viewport_for_window(osw)[2:4] == (W, H)
    sys.path.insert(0, args[2])
    import kittymux_pxbar
    import kittymux_theme
    from kittymux_paint import Resources, cairo
    from kittymux_themes import BUILTINS

    kittymux_pxbar.hook_exit(boss)
    pal = kittymux_theme.from_colors({k: int(v[1:], 16) for k, v in BUILTINS[0].colors.items()})
    count = int(os.environ["CARDS_COUNT"])
    assert count in (4, 8)
    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, W, H)
    resources = Resources()
    images = {}
    for i in range(4):
        surf = scene(i % 2, pal, resources, surface, count)
        if i >= 2:
            im = Image.frombytes("RGBA", (W, H), bytes(surf.get_data()), "raw", "BGRA")
            for pic in (im, im.convert("RGB").quantize(dither=Image.Dither.NONE)):
                for level in (0, 1):
                    images.setdefault(f"{pic.mode}-{level}", []).append(encode(pic, level))
        del surf

    native = ct.CDLL(args[3]).encode
    native.argtypes = [ct.c_void_p, ct.c_size_t, ct.c_size_t, ct.c_void_p, ct.c_size_t]
    native.restype = ct.c_size_t
    buf = ct.create_string_buffer(W * H * 2)
    control = os.environ.get("CARDS_CONTROL")
    timings = {}
    keys = [*images, "native"]
    calls = []
    for delay in (() if control else (50, 16, 1)):
        for i in range(24):
            for key in keys:
                calls.append((delay, key, len(calls) % 2, i >= 4))
            keys = keys[1:] + keys[:1]
    calls.append((50, "native", 0, False))  # leave the compiled output on screen
    calls = iter(calls)

    def tick(timer):
        # Yield between swaps so kitty can render. Delay is requested after each upload.
        call = next(calls, None)
        if call is None:
            report = {key: summary(samples) for key, samples in timings.items()}
            report["scene"] = dict(cards=count, width=W, height=H)
            for key, pair in images.items():
                report[key] = {"bytes": len(pair[0])}
            (root / "results.json").write_text(json.dumps(report, indent=2))
            return
        delay, key, active, record = call
        png = images[key][active] if key != "native" else None
        start = time.perf_counter_ns()
        surf = scene(active, pal, resources, surface, count)
        painted = time.perf_counter_ns()
        if png is None:
            src = ct.c_ubyte.from_buffer(surf.get_data())
            n = native(ct.byref(src), W, H, buf, len(buf))
            assert n
            png = buf[:n]
            del src
        encoded = time.perf_counter_ns()
        if not control:
            boss.set_background_image(kittymux_pxbar.PLACEHOLDER, (osw,), False, "clamped", png_data=png)
        end = time.perf_counter_ns()
        del surf
        if record:
            for name, ns in (("paint", painted - start), (key, end - encoded), (key + ("/total" if key == "native" else "/without-encode"), end - start)):
                timings.setdefault(f"{delay}ms/{name}", []).append(ns / 1e6)
            if key == "native":
                timings.setdefault(f"{delay}ms/encode", []).append((encoded - painted) / 1e6)
        mark_os_window_dirty(osw)
        wakeup_main_loop()
        add_timer(tick, delay / 1000, False)

    tick(None)
