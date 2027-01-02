"""Do two checkouts draw the same pixels? compare.py REFERENCE CHANGED GPU DEVICE [OUT]

Both draw the same windows with their own picture and their own shader, on a real GPU and off screen: dark, light and glass; one to nine
panes, in grids and in uneven splits; the full sidebar and the rail; scale 1 to 4; and what the pointer and the focus do. Prints the scenes
that differ by more than one step of 255 anywhere. (two passes round once more than one). Run by hand (probe_cards_gpu.sh builds GPU).
OUT keeps the first pair that differs as raw RGBA. CARDS_COMPARE_ONLY="dark light/1.33" takes a part.
CARDS_COMPARE_CONTROL=1 changes one pixel of one window in CHANGED: that run must name the scene and fail."""
from concurrent.futures import ThreadPoolExecutor
import io
import os
from pathlib import Path
import random
import shutil
import subprocess
import sys
import tempfile

THEMES = {"dark": (0x0D1116, 0xDCE0E5, 1), "light": (0xFFFFFF, 0x1F2328, 1), "glass": (0x0D1116, 0xDCE0E5, .85),
          "slate": (0x3B3F4C, 0xE6E9EF, 1)}        # its sidebar looks like an entry of the row map, also when there are no cards
# Panes as fractions of the space beside the sidebar.
LAYOUTS = {"1": [(0, 0, 1, 1)], "2": [(0, 0, .5, 1), (.5, 0, 1, 1)], "L": [(0, 0, .4, .6), (.4, 0, 1, 1), (0, .6, .4, 1)],
           "4": [(x / 2, y / 2, x / 2 + .5, y / 2 + .5) for y in range(2) for x in range(2)],
           "4-columns": [(x / 4, 0, x / 4 + .25, 1) for x in range(4)],
           "8": [(x / 4, y / 2, x / 4 + .25, y / 2 + .5) for y in range(2) for x in range(4)],
           "8-columns": [(x / 8, 0, x / 8 + .125, 1) for x in range(8)],
           "9": [(x / 3, y / 3, x / 3 + 1 / 3, y / 3 + 1 / 3) for y in range(3) for x in range(3)]}       # too many: no cards


def split(box, n, rng):
    if n == 1:
        return [box]
    first, at = rng.randint(1, n - 1), rng.uniform(.3, .7)
    x0, y0, x1, y1 = box
    if rng.random() < .5:
        x = x0 + (x1 - x0) * at
        a, b = (x0, y0, x, y1), (x, y0, x1, y1)
    else:
        y = y0 + (y1 - y0) * at
        a, b = (x0, y0, x1, y), (x0, y, x1, y1)
    return split(a, first, rng) + split(b, n - first, rng)


def uneven(seed=20270102):
    """One to eight panes split at random places, the focused one anywhere. The same for both checkouts."""
    rng = random.Random(seed)
    layouts = {f"uneven-{n}": split((0, 0, 1, 1), n, rng) for n in range(1, 9)}
    for parts in layouts.values():
        rng.shuffle(parts)
    return layouts


# The window's scale, the sidebar's own, the window, the full sidebar, the rail, the layouts. At "4" the header ink takes 48 px a side.
SIZES = {"1": (1, 1, 1920, 1080, 260, 82, LAYOUTS), "1.33": (4 / 3, 4 / 3, 2560, 1440, 340, 99, LAYOUTS), "short": (1, 1, 1000, 200, 200, 82, LAYOUTS),
         "1.25": (1.25, 1.25, 1501, 907, 251, 91, uneven()), "4": (4, 6, 3840, 2160, 1000, 440, {k: LAYOUTS[k] for k in ("1", "4")})}


def build(tree, out, theme, size):
    """One line per scene, in the order both checkouts share, for gpu.c."""
    sys.path.insert(0, str(tree / "python"))
    import numpy as np
    from PIL import Image
    import kittymux_atlas as atlas
    import kittymux_barpx as bar
    import kittymux_cards as cards
    import kittymux_groups as groups
    import kittymux_paint as paint
    import kittymux_theme as colours

    bg, fg, opacity = THEMES[theme]
    pal = colours.from_colors({"background": bg, "foreground": fg})
    lin = np.array([v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4 for v in (n / 255 for n in range(256))])

    def stored(rgb, alpha):
        v = rgb * alpha
        return np.uint8(np.round(255 * np.where(v <= .0031308, 12.92 * v, 1.055 * np.maximum(v, 0) ** (1 / 2.4) - .055)))

    def flat(colour, alpha):
        rgb = np.array([lin[colour >> n & 255] for n in (16, 8, 0)])
        return (*stored(rgb, alpha), round(255 * alpha))

    scale, drawn, w, h, full, rail, layouts = SIZES[size]
    for side in (full, rail):
        for layout, parts in layouts.items():
            name = f"{theme} scale-{size} bar-{side} panes-{layout}"
            packing = atlas.plan(side, h, w, scale, drawn, len(parts))
            cells = [tuple(round(side + (w - side) * v) if i % 2 == 0 else round(h * v) for i, v in enumerate(p)) for p in parts]
            rects = [cards.card(c, (side, 0, w, h), scale) for c in cells]
            panes = [(i + 1, r, i == 0, "Claude Code", "~/code/web", "claude") for i, r in enumerate(rects)]
            scene = scale, packing, panes, bg, opacity, w, None
            rows = [groups.Row(i, f"Task {i}", "web" if i < 4 else "api", active=i == 1, mark="codex") for i in range(1, 9)]
            pic = bar.render(groups.group(rows), pal, side / drawn, h / drawn, scale=drawn, alpha=opacity,
                             encode=packing and (lambda s, _: cards.encode(s, scene, pal, paint.Resources(), h, drawn, {})))
            px = np.empty((h, w, 4), np.uint8)
            px[:] = flat(bg, opacity)
            image = np.asarray(Image.open(io.BytesIO(pic.png)).convert("RGBA"))
            a = image[..., 3:] / 255
            under = np.array([lin[bg >> n & 255] for n in (16, 8, 0)]) * opacity
            over = lin[image[..., :3]] * a + under * (1 - a)
            px[:image.shape[0], :side, :3] = stored(over, 1)
            px[:image.shape[0], :side, 3] = np.round(255 * (a + opacity * (1 - a)))[..., 0]
            boxes = []
            for x0, y0, x1, y1 in rects:
                l, t, r, b = x0 + round(10 * scale), y0 + round(38 * scale), x1 - round(10 * scale), y1 - round(6 * scale)
                boxes.append((l, t, r, b))
                for n, y in enumerate(range(t + 2, b - 12, 20)):        # text in several colours, soft edges, no gaps at the ends
                    for x in range(l, r, 9):
                        ink = (fg, 0x4C9DF3, 0xF0645C, 0x7F8790, bg)[(x // 90 + n) % 5]
                        px[y:y + 11, x:min(r, x + 5)] = flat(ink, 1)
                        px[y + 11, x:min(r, x + 5)] = flat(ink, .5 if opacity < 1 else 1)
            file = out / f"{len(list(out.glob('*.raw')))}.raw"
            file.write_bytes(px[::-1].tobytes())

            def scene_line(what, box, pointer=(.6, .5), down=False, tag=(0, 0, 0, 0), hidden=0, source=file):
                l, t, r, b = box
                x, y = pointer
                lines = ["src_rect_0 0 1 1 0", "dest_rect_0 -1 1 1 -1",
                         "background_0 %r %r %r 1" % tuple(float(lin[bg >> n & 255]) for n in (16, 8, 0)),
                         "foreground_0 %r %r %r 1" % tuple(float(lin[fg >> n & 255]) for n in (16, 8, 0)),
                         f"central_area_0 {side / w!r} 0 {1 - side / w!r} 1",
                         f"active_window_geometry_0 {l / w!r} {1 - b / h!r} {(r - l) / w!r} {(b - t) / h!r}",
                         f"mouse_pos_0 {x!r} {1 - y!r} {x!r} {1 - y!r}", f"mouse_button_pressed_0 {int(down)} 0 0 0",
                         "active_window_padding_0 %r %r %r %r" % tuple(tag), f"mouse_pointer_hidden_0 {hidden} 0 0 0"]
                print(w, h, source, len(lines), "\n" + "\n".join(lines))
                with open(out / "names", "a") as f:
                    f.write(f"{name} {what}\n")

            def spaces(n):          # what kitty keeps free around the cells: left, bottom, right, top
                (l, t, r, b), (x0, y0, x1, y1) = boxes[n], cells[n]
                return (l - x0) / w, (y1 - b) / h, (x1 - r) / w, (t - y0) / h

            scene_line("plain", boxes[0], tag=spaces(0))
            scene_line("last-pane", boxes[-1], tag=spaces(-1))
            scene_line("no-padding", boxes[0])
            scene_line("no-focus", (0, h, 0, h))
            x1, y0 = rects[0][2], rects[0][1]
            button = (x1 - 23 * scale) / w, (y0 + 18 * scale) / h
            scene_line("button-hover", boxes[0], button)
            scene_line("button-press", boxes[0], button, True)
            for hit in [next(t for t in pic.hits if t.kind == "tab")]:
                scene_line("row-hover", boxes[0], (side * .45 / w, (hit.y0 + hit.y1) / 2 / h))
                wide = side / drawn                     # the cross: at the end of a row, on the rail at the tile's corner
                x = wide - 23 if side == full else min(wide - 20, wide / 2 + 2) + 10
                scene_line("row-close", boxes[0], (x * drawn / w, (hit.y0 + 14 * drawn) / h))
            tag = 1 / w, 4 / h, 3 / w, 2 / h
            for what, x, y, cw, ch in (("card", round(w * .35), round(h * .2), round(w * .3), round(h * .5)),
                                       ("menu", side - round(6 * scale), round(h * .1), round(220 * scale), round(h * .4))):
                over = px.copy()
                over[y:y + ch, x:x + cw] = flat(0x30363D, 1)
                above = out / f"{len(list(out.glob('*.raw')))}.raw"
                above.write_bytes(over[::-1].tobytes())
                scene_line(what, (x, y, x + cw, y + ch), ((x + 20) / w, (y + 20) / h), tag=tag, source=above)
            # A preview beside the sidebar: its place is in the tag, and the focused pane stays what it was (kittymux_above.Preview).
            scene_line("preview", boxes[0], tag=(2 + x / w, y / h, (x + cw) / w, (y + ch) / h), source=above)


def shaders(tree, out, theme):
    """With the theme in kitty.conf: the line around the focused pane is made of its colours."""
    code = ("import sys;from pathlib import Path;sys.path.insert(0,sys.argv[1]);"
            "from prepare import shaders;shaders(Path(sys.argv[2]))")
    conf = out / "conf"
    conf.mkdir()
    (conf / "kitty.conf").write_text("background #%06x\nforeground #%06x\n" % THEMES[theme][:2])
    env = {k: v for k, v in os.environ.items() if k not in ("DISPLAY", "WAYLAND_DISPLAY")}
    env.update(KITTY_CONFIG_DIRECTORY=str(conf), KITTY_CACHE_DIRECTORY=str(out / "cache"))
    subprocess.run(["kitty", "+runpy", code, str(Path(__file__).resolve().parent), str(tree)], cwd=out, env=env, check=True)


def gpu_env(**more):
    """gpu.c times or saves when these are set, and prints no hashes then."""
    return {**{k: v for k, v in os.environ.items() if k not in ("CARDS_GPU_TIME", "CARDS_GPU_OUT")}, **more}


def scenes_of(out):
    """The scenes of a list, each as the text gpu.c reads."""
    lines, found = iter((out / "list").read_text().splitlines()), []
    for head in lines:
        found.append("\n".join([head, *(next(lines) for _ in range(int(head.split()[3])))]) + "\n")
    return found


def steps(work, gpu, device, scene):
    """The largest difference of one scene, in steps of 255, and how many pixels are off by more than one."""
    import numpy as np
    shots = []
    for out, _ in work:
        shot = out / "shot"
        shot.mkdir(exist_ok=True)
        (out / "one").write_text(scenes_of(out)[scene])
        subprocess.run([gpu, device, "scenes", "one", "kittymux-pxbar-cards"], cwd=out, capture_output=True, check=True,
                       env=gpu_env(CARDS_GPU_OUT=str(shot)))
        shots.append(np.fromfile(shot / "0.raw", np.uint8).astype(np.int16))
    off = np.abs(shots[0] - shots[1])
    return int(off.max()), int((off.reshape(-1, 4).max(1) > 1).sum())


def differing(tmp, theme, size, reference, changed, gpu, device, keep):
    work = []
    for which, tree in (("a", reference), ("b", changed)):
        out = Path(tmp) / which
        (out / "cache").mkdir(parents=True)
        work.append((out, subprocess.Popen([sys.executable, __file__, "build", tree, out, theme, size], stdout=open(out / "list", "w"))))
        shaders(tree, out, theme)
    hashes, names = [], []
    for out, job in work:
        if job.wait():
            sys.exit(f"{theme}: no pictures from {out.name}")
        if out.name == "b" and os.environ.get("CARDS_COMPARE_CONTROL"):
            with open(out / "0.raw", "r+b") as f:            # one pixel of text in the focused pane of the first window
                w, h, full = SIZES[size][2:5]
                f.seek(4 * (h // 2 * w + (full + w) // 2))
                old = f.read(4)
                f.seek(-4, 1)
                f.write(bytes((old[0] ^ 0x80, *old[1:])))
        done = subprocess.run([gpu, device, "scenes", "list", "kittymux-pxbar-cards"], cwd=out, capture_output=True, text=True, env=gpu_env())
        if done.returncode:
            sys.exit(f"{done.stdout[-500:]} {done.stderr} {done.returncode}")
        hashes.append(done.stdout.splitlines())
        names.append((out / "names").read_text().splitlines())
    if names[0] != names[1] or not names[0] or len(hashes[0]) != len(names[0]) or len(hashes[1]) != len(names[0]):
        sys.exit(f"FAIL: the checkouts did not draw the same {theme} scenes: {set(names[0]) ^ set(names[1])}")
    hashes = [[line.split()[1] for line in h] for h in hashes]
    differ = [i for i, (a, b) in enumerate(zip(*hashes)) if a != b]
    far = {i: steps(work, gpu, device, i) for i in differ}
    close, differ = len([i for i in differ if far[i][1] == 0]), [i for i in differ if far[i][1]]
    print(f"{theme}, scale {size}: {len(names[0])} scenes, {len(set(hashes[0]))} different pictures, {close} off by one step, {len(differ)} differ",
          *(f"{names[0][i]}: {far[i][1]} pixels, up to {far[i][0]} steps" for i in differ[:12]), sep="\n  ", flush=True)
    if differ and keep:
        steps(work, gpu, device, differ[0])             # only the first scene that differs
        for (out, _), side in zip(work, "ab"):
            kept = Path(keep) / theme / size / side
            kept.mkdir(parents=True, exist_ok=True)
            shutil.copy(out / "shot/0.raw", kept / "0.raw")
            print(f"  {scenes_of(out)[differ[0]].split()[:2]} kept in {kept}")
    return len(differ)


def main(reference, changed, gpu, device, keep=None):
    def run(job):
        with tempfile.TemporaryDirectory() as tmp:          # up to 1 GB each: set TMPDIR to a disk
            return differing(tmp, *job, reference, changed, gpu, device, keep)

    only = os.environ.get("CARDS_COMPARE_ONLY", "").split()
    jobs = [(theme, size) for size in SIZES for theme in THEMES if not only or theme in only or f"{theme}/{size}" in only]
    with ThreadPoolExecutor(3) as pool:
        failed = sum(pool.map(run, jobs))
    print(f"{'FAIL' if failed else 'PASS'}: {failed} scenes differ")
    return 1 if failed else 0


if __name__ == "__main__":
    if sys.argv[1] == "build":
        build(Path(sys.argv[2]), Path(sys.argv[3]), *sys.argv[4:])
    else:
        sys.exit(main(*(str(Path(a).resolve()) if i != 3 else a for i, a in enumerate(sys.argv[1:]))))
