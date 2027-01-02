#!/usr/bin/env python3
"""Draw every scene with both painters and compare them: `python3 tests/paint_compare.py [SHEET_DIR]`.

Three things are different on purpose, so Cairo is asked to do them the Rust painter's way while the pixels are compared: letters keep their
own widths (Pango rounds each to a whole pixel, which spaces words unevenly at 1.33x), and a line of text sits on a whole pixel (Cairo
blurs one that falls between two), and letters are smoothed in grey, as kitty's are (Cairo does it in colour where the system says so, as
Ubuntu does). Everything else has to agree:

  * the same picture size, hit areas and header strips,
  * at most FAR_SHARE of a picture's pixels further than FAR steps (of 255) apart in any channel,
  * no more than BLOT such pixels in any 8 x 8 square, so a small mark drawn wrong cannot hide in a big picture.

The same rule has to refuse three controls: text one pixel to the right, text one weight heavier, and a missing mark. With SHEET_DIR it
writes one picture per scene: Cairo as it ships, Rust, and what differs. When scenes fail it says which fonts this machine gave it, and
with KITTYMUX_PICTURES=DIR it keeps their pictures there, as they were compared."""
import functools
import itertools
import math
import os
import pickle
import subprocess
import sys
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))
FAR, FAR_SHARE, BLOT = 64, 0.0025, 24
CONTROLS = ("shifted", "heavier", "unmarked")


def draw(mode: str) -> dict:
    """Runs in a process of its own: a painter is chosen once, at import."""
    import paint_scenes as scenes
    import kittymux_paint as dp
    back, shown = dp._back, dp._back.show
    if mode == "even":
        import cairo
        from gi.repository import Pango, PangoCairo
        line, grey = back.line, cairo.FontOptions()
        grey.set_antialias(cairo.ANTIALIAS_GRAY)

        def even(*args):
            lo = line(*args)
            lo.get_context().set_round_glyph_positions(False)
            PangoCairo.context_set_font_options(lo.get_context(), grey)
            lo.get_context().set_language(Pango.Language.from_string("en-us"))     # under LANG=C Pango asks for fonts of no language
            lo.context_changed()
            return lo
        back.line = even

        def parts(lo):
            """(height, [(x, baseline, run, its letters)]) as Pango draws a line since 1.59. From 1.50 to 1.58 it took the baseline from the script
            a line starts in, so after "3   " Japanese stood lower than after "a " (fixed there as a bug: "Fix baseline to romn horizontally")."""
            text, runs, found = lo.get_text().encode(), lo.get_iter(), []
            while True:
                run = runs.get_run_readonly()
                if run:
                    area, base = runs.get_run_extents()[1], runs.get_run_baseline()
                    letters = text[run.item.offset:run.item.offset + run.item.length].decode(errors="ignore")
                    found.append((area.x, base - area.y, area.y + area.height - base, run, letters))
                if not runs.next_run():
                    break
            up, down = (max((f[i] for f in found), default=0) for i in (1, 2))
            return (up + down) / Pango.SCALE, [(x / Pango.SCALE, up / Pango.SCALE, run, letters) for x, _, _, run, letters in found]

        @functools.lru_cache(None)
        def nobody_has(lo, c):
            if c.isspace() or c.isascii():
                return False
            one = lo.copy()
            one.set_text(c, -1)
            return bool(one.get_unknown_glyphs_count())

        size = back.size

        class Sharp:
            """Pango's drawing, with the boxes of letters no font has on whole pixels. Between two, Cairo draws their edges pale; kirX never does."""
            def __getattr__(self, name):
                return getattr(PangoCairo, name)

            def show_layout(self, cr, lo):
                left, top = cr.get_current_point()
                text = lo.get_text()
                for x, base, run, letters in parts(lo)[1]:
                    x, y, rest = left + x, top + base, run.copy()
                    same = [(box, "".join(part)) for box, part in itertools.groupby(letters, lambda c: nobody_has(lo, c))]
                    for i, (box, part) in enumerate(same):
                        piece = rest.split(text, len(part.encode())) if i < len(same) - 1 else rest
                        cr.move_to(*(int(x + 0.5), int(y + 0.5)) if box else (x, y))
                        PangoCairo.show_glyph_item(cr, text, piece)
                        x += piece.glyphs.get_width() / Pango.SCALE

        def true_size(cr, lo):
            width, height = size(cr, lo)
            return width, math.ceil(parts(lo)[0] - 0.01) if lo.get_text() else height
        back.size = true_size
        back.PangoCairo = Sharp()
        back.show = lambda cr, lo, x, y, *rest, **kw: shown(cr, lo, x, int(y + 0.5), *rest, **kw)
    elif mode == "shifted":
        back.show = lambda cr, lo, x, *rest, **kw: shown(cr, lo, x + 1, *rest, **kw)
    elif mode == "heavier":
        line = back.line
        back.line = lambda cr, text, px, weight, *rest: line(cr, text, px, weight + 100, *rest)
    elif mode == "unmarked":
        dp.Painter.dot = lambda *args, **kw: None
    import kittymux_barpx
    import kittymux_cardpx
    import kittymux_cards
    raw = []

    def keep(surf, opaque=False):
        surf.flush()
        raw.append((surf.get_width(), surf.get_height(), 4, bytes(surf.get_data())))
        return b""
    kittymux_barpx._png = kittymux_barpx.picture_png = kittymux_cards.png = kittymux_cardpx.small_png = keep
    out = {"painter": dp.PAINTER}
    controls = mode in CONTROLS
    for name, scene in scenes.SCENES.items():
        for theme in ("dark",) if controls else scenes.THEMES:
            for scale in (1.33,) if controls else scenes.SCALES:
                picture = scene(theme, scale)
                out[f"{name} {theme} {scale}"] = (*raw.pop(), repr(picture.hits))
    for scale in scenes.SCALES:
        for i, mask in enumerate(scenes.Ink(scale).masks):
            mask.flush()
            out[f"header {('titles', 'buttons')[i]} {scale}"] = (mask.get_width(), mask.get_height(), 1, bytes(mask.get_data()), "")
    return out


def child(mode: str, painter: str):
    with tempfile.TemporaryDirectory() as state:
        env = {k: v for k, v in os.environ.items() if not k.startswith("KITTYMUX_")} | {"KITTYMUX_PAINTER": painter, "KITTYMUX_STATE": state}
        code = f"import sys, pickle; sys.path.insert(0, {HERE!r}); import paint_compare as c; sys.stdout.buffer.write(pickle.dumps(c.draw({mode!r})))"
        done = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, timeout=100)
    if done.returncode:
        sys.exit(f"FAIL: drawing with {painter} ({mode})\n{done.stderr.decode()[-2000:]}")
    out = pickle.loads(done.stdout)
    if out.pop("painter") != painter:
        sys.exit(f"SKIP: this Python cannot draw with {painter}")
    return out


def judge(a, b):
    """(what is wrong, share of far pixels, the worst square) for two drawings of one scene."""
    import numpy as np
    if a[:3] != b[:3]:
        return f"sizes differ: {a[:3]} and {b[:3]}", 1, 64
    if a[4] != b[4]:
        return "hit areas differ", 1, 64
    w, h, channels, _, _ = a
    x, y = (np.frombuffer(v[3], np.uint8).reshape(h, -1)[:, :w * channels].reshape(h, w, channels).astype(int) for v in (a, b))
    far = np.abs(x - y).max(2) > FAR
    share = float(far.mean())
    tall, wide = min(8, h), min(8, w)                          # every place a square can be, not a grid that could cut a mark in four
    sums = np.pad(far.astype(int), ((1, 0), (1, 0))).cumsum(0).cumsum(1)
    blot = int((sums[tall:, wide:] - sums[:-tall, wide:] - sums[tall:, :-wide] + sums[:-tall, :-wide]).max())
    wrong = f"{share:.2%} of the pixels are far apart" if share > FAR_SHARE else f"{blot} far pixels in one 8 x 8 square" if blot > BLOT else ""
    return wrong, share, blot


def sheet(where: str, shipped: dict, rust: dict) -> None:
    import numpy as np
    from PIL import Image
    os.makedirs(where, exist_ok=True)
    for name, a in shipped.items():
        both = []
        for w, h, channels, data, _ in (a, rust[name]):
            px = np.frombuffer(data, np.uint8).reshape(h, -1)[:, :w * channels].reshape(h, w, channels)
            both.append(px[:, :, [2, 1, 0]] if channels == 4 else np.repeat(px, 3, 2))
        h, w = (max(px.shape[i] for px in both) for i in (0, 1))      # a menu is as wide as its words, and Pango's are not as wide
        x, y = (np.pad(px, ((0, h - px.shape[0]), (0, w - px.shape[1]), (0, 0))) for px in both)
        Image.fromarray(np.concatenate([x, y, 255 - np.abs(x.astype(int) - y).astype(np.uint8)], 1)).save(f"{where}/{name.replace(' ', '-')}.png")


def fonts() -> str:
    """What decides how text looks on this machine: two machines with the same packages can still have other rules."""
    import cairo
    import gi
    gi.require_version("Pango", "1.0")
    from gi.repository import Pango
    import paint_scenes  # noqa: F401  (finds kirX's modules)
    import kittymux_barpx
    import kittymux_paint as dp
    asked = [kittymux_barpx.UI, dp.UI_FONT, dp.MONO_FONT, "emoji", *(f"{size}:pixelsize={px}" for size in ("sans-serif", "monospace") for px in (6, 13)),
             *(f"sans-serif:lang={lang}" for lang in ("ja", "ko", "hi", "th", "ar", "he"))]
    form = "%{file} hinting=%{hinting} hintstyle=%{hintstyle} autohint=%{autohint} antialias=%{antialias} rgba=%{rgba}"
    lines = [f"Pango {Pango.version_string()}, Cairo {cairo.cairo_version_string()}, LANG={os.environ.get('LANG')}"]
    for name in dict.fromkeys(asked):
        try:
            found = subprocess.run(["fc-match", "-f", form, name], capture_output=True, text=True, timeout=10).stdout
        except OSError as e:
            found = str(e)
        lines.append(f"{name}: {found}")
    return "\n".join(lines)


def main() -> int:
    from concurrent.futures import ThreadPoolExecutor
    jobs = [("even", "cairo"), ("", "rust")] + ([("", "cairo")] if sys.argv[1:] else []) + [(c, "rust") for c in CONTROLS]
    with ThreadPoolExecutor(3) as pool:
        drawn = dict(zip(jobs, pool.map(lambda job: child(*job), jobs)))
    cairo, rust = drawn["even", "cairo"], drawn["", "rust"]
    bad, kept = 0, {}
    for name, a in cairo.items():
        wrong, share, blot = judge(a, rust[name])
        bad += bool(wrong)
        if wrong:
            kept[name] = a
        print(f"{'FAIL' if wrong else 'ok  '} {name:28} far {share:.3%}  worst square {blot:2}  {wrong}")
    for control in CONTROLS:
        caught = [name for name, b in drawn[control, "rust"].items() if judge(cairo[name], b)[0]]
        bad += not caught
        print(f"{'ok  ' if caught else 'FAIL'} control, {control}: {'refused in ' + ', '.join(caught[:4]) if caught else 'not noticed'}")
    if sys.argv[1:]:
        sheet(sys.argv[1], drawn["", "cairo"], rust)
        print(f"pictures in {sys.argv[1]}")
    if kept:
        print(fonts())
        if os.environ.get("KITTYMUX_PICTURES"):
            sheet(os.environ["KITTYMUX_PICTURES"], kept, rust)
    print("FAIL" if bad else f"PASS: both painters agree on {len(cairo)} pictures, and {len(CONTROLS)} wrong ones were refused")
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
