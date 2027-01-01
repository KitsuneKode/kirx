"""The quick lookup in the sidebar picture. It went missing once at most window sizes, and a frame of four panes took 18 ms on a
laptop's graphics chip instead of 5. This walks the map as assets/shaders/kittymux-cards.slang does. No GPU, no cairo."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_atlas as atlas
from kittymux_cards import card

# Width, height, scale and sidebar width in device pixels: full and rail, at the sizes people use and the smallest with cards.
WINDOWS = [(2560, 1600, 4 / 3, 320), (2560, 1600, 4 / 3, 99), (2560, 1440, 1, 260), (2560, 1440, 1, 82), (2560, 1440, 1, 48),
           (2560, 1440, 4 / 3, 340), (2560, 1440, 4 / 3, 99), (2560, 1440, 4 / 3, 64), (1920, 1080, 1, 260), (1920, 1080, 1, 82),
           (1920, 1200, 1.25, 300), (2880, 1800, 2, 400), (3840, 2160, 1.5, 420), (3840, 2160, 2, 164), (5120, 1440, 1, 260),
           (1000, 200, 1, 200), (900, 203, 1, 82), (1280, 350, 2, 164), (1400, 1001, 1.1, 90)]


def grid(cols, rows):
    return [(x / cols, y / rows, (x + 1) / cols, (y + 1) / rows) for y in range(rows) for x in range(cols)]


LAYOUTS = {1: [grid(1, 1)], 2: [grid(2, 1), grid(1, 2)], 3: [[(0, 0, .4, .6), (.4, 0, 1, 1), (0, .6, .4, 1)], grid(3, 1)],
           4: [grid(2, 2), grid(4, 1), [(0, 0, .5, 1), (.5, 0, 1, .2), (.5, .2, 1, .5), (.5, .5, 1, 1)]],
           5: [[(.5, 0, 1, .5), (0, 0, .3, 1), (.3, 0, .5, .5), (.3, .5, .8, 1), (.8, .5, 1, 1)], grid(5, 1)], 6: [grid(3, 2)],
           8: [grid(4, 2), grid(8, 1)]}


class Surface:
    def __init__(self, width, height):
        self.width, self.height, self.data = width, height, bytearray(b"\x5a" * (4 * width * height))

    def get_width(self):
        return self.width

    def get_height(self):
        return self.height

    def get_stride(self):
        return 4 * self.width

    def get_data(self):
        return self.data

    def flush(self):
        pass

    mark_dirty = flush


class Lookup:
    """What `inside` and `paneAt` in the shader answer."""

    def __init__(self, surface, viewport):
        self.s, self.viewport = surface, viewport

    def entry(self, y, k):
        rows = (self.s.height >> 3) - 1
        at = 4 * self.s.width * (5 + min(y >> 3, rows - 1) + k * rows) + 4
        b, g, r, a = self.s.data[at:at + 4]
        assert a == 255
        level = {atlas._SRGB[17 * n]: n for n in range(16)}
        return level[r] << 8 | level[g] << 4 | level[b]

    def cuts(self, y):
        for k in (0, 1, 2, 4, 5, 6, 7):
            v = self.entry(y, k)
            yield v
            if v < 2048:
                return

    def text(self, x, y):
        far = atlas.clear_of(self.s.height)
        return all(0 < v % 2048 < 1024 and abs(x + .5 - v % 1024 * self.viewport / 1024) >= far for v in self.cuts(y))

    def pane(self, x, y):
        panes = self.entry(y, 3)
        for v in self.cuts(y):
            if v == 0:
                return -1
            if x + .5 < v % 1024 * self.viewport / 1024:
                break
            panes &= panes - 1
        return (panes & -panes).bit_length() - 1 if panes else 8


class RowMapTests(unittest.TestCase):
    def each(self):
        for w, h, scale, side in WINDOWS:
            for count, layouts in LAYOUTS.items():
                for layout in layouts:
                    cells = [tuple(round(side + (w - side) * v) if i % 2 == 0 else round(h * v) for i, v in enumerate(p)) for p in layout]
                    panes = sorted(card(c, (side, 0, w, h), scale) for c in cells)
                    header = round(36 * scale)
                    if any(b - t < header + 6 * scale for _, t, _, b in panes):
                        continue
                    surface = Surface(side, h)
                    name = f"{w}x{h} scale {scale:.2f} sidebar {side} panes {layout}"
                    yield name, w, h, scale, side, panes, header, surface, atlas.store_rows(surface, w, panes, header)

    def test_every_window_and_layout_has_the_lookup(self):
        seen = 0
        for name, *_, lost in self.each():
            seen += 1
            with self.subTest(name):
                self.assertEqual(lost, 0, "the shader tries every pane for each pixel of these rows")
        self.assertGreater(seen, 150)

    def test_the_lookup_names_the_pane_and_never_calls_an_edge_text(self):
        for name, w, h, scale, side, panes, header, surface, _ in self.each():
            look = Lookup(surface, w)
            clear = 5 * scale + 1
            ys = {y for _, t, _, b in panes for e in (t, t + header, b, h) for y in (e - 9, e - 1, e, e + 7) if 0 <= y < h} | set(range(3, h, 97))
            xs = {x for l, _, r, _ in panes for e in (l, r) for x in (e - 1, e, e + 30) if side <= x < w} | set(range(side, w, 131))
            for y in ys:
                for x in xs:
                    owner = next((i for i, (l, t, r, b) in enumerate(panes) if l <= x < r and t <= y < b), None)
                    if owner is not None:
                        self.assertEqual(look.pane(x, y), owner, (name, x, y))
                    far = atlas.clear_of(h)
                    if min(x - side, w - 1 - x, y, h - 1 - y) > far and look.text(x, y):
                        self.assertIsNotNone(owner, (name, x, y))
                        l, t, r, b = panes[owner]
                        self.assertTrue(l + clear <= x < r - clear and t + header <= y < b - clear, (name, x, y))

    def test_one_read_settles_most_of_a_window(self):
        for name, w, h, scale, side, panes, header, surface, _ in self.each():
            if h < 1000 or len(panes) > 4:
                continue
            look = Lookup(surface, w)
            points = [(x, y) for y in range(0, h, 29) for x in range(side, w, 53)]
            far = atlas.clear_of(h)
            share = sum(min(x - side, w - 1 - x, y, h - 1 - y) > far and look.text(x, y) for x, y in points) / len(points)
            self.assertGreater(share, .6, name)

    def test_panes_too_close_for_the_map_are_reported_and_left_to_the_long_way(self):
        surface = Surface(260, 1080)
        self.assertEqual(atlas.store_rows(surface, 8000, [(260, 8, 4003, 1000), (4004, 8, 7990, 1000)], 36), 992)
        self.assertEqual(Lookup(surface, 8000).pane(300, 500), -1)
        self.assertFalse(Lookup(surface, 8000).text(1000, 500))

    def test_the_shader_reads_the_map_where_python_writes_it(self):
        shader = (ROOT / "assets/shaders/kittymux-cards.slang").read_text(encoding="utf-8")
        self.assertIn("int y = int(size.y) - 6 - band - k * ((int(size.y) >> 3) - 1);", shader)
        self.assertIn("return max(24, size.y / 52);", shader)
        self.assertEqual((atlas.META, atlas.clear_of(1040), atlas.clear_of(2080)), (4, 24, 40))

    def test_the_shortcut_between_the_header_ink_never_reaches_it(self):
        """The shader draws the middle of the sidebar without reading how wide the ink is. At scale 4 with large text it is 48 px,
        and a shortcut that began at 40 showed it as stripes."""
        self.assertEqual(atlas.margin(1000, 6), 48)
        for width in range(32, 2401, 3):
            for eighths in range(4, 121):
                drawn = eighths / 8
                ink, free = atlas.margin(width, drawn), max(int(4 * drawn), int((width - 42 * drawn) / 2))
                self.assertLessEqual(ink, atlas.margin_limit(width), (width, drawn))
                if drawn <= 10:                            # no size anyone has loses ink to the limit
                    self.assertEqual(ink, min(int(8 * drawn), free), (width, drawn))

    def test_the_shader_and_python_use_the_same_limit(self):
        shader = (ROOT / "assets/shaders/kittymux-cards.slang").read_text()
        self.assertIn("float marginLimit(float sidebar) { return max(40, sidebar * 4 / 29); }", shader)
        self.assertIn("rim.x < -ink && p.x > ink", shader)
        self.assertEqual([atlas.margin_limit(w) for w in (99, 290, 1160)], [40, 40, 160])


if __name__ == "__main__":
    unittest.main()
