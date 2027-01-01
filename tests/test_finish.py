"""Design contracts for the shared row inks and corner masks."""
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_theme as T

try:
    import kittymux_paint as paint
except (ImportError, ValueError):
    paint = None


class RowInk(unittest.TestCase):
    def test_hierarchy_and_contrast(self):
        for bg, fg, green in ((0x0d1116, 0xdce0e5, 0x56d364), (0xffffff, 0x1f2328, 0x1a7f37)):
            p = T.from_colors(dict(background=bg, foreground=fg, color10=green))
            for ground, opacity in ((p.bar, 1), (T.raised(p), 1), (bg, .85)):
                surface = T.blend(ground, 0 if bg == 0xffffff else 0xffffff, opacity)
                ink = T.row_ink(p, ground, opacity)
                def ratio(color):
                    return T.contrast(color, surface)

                steps = [ink.active, ink.current, ink.other, ink.quiet, ink.detail]
                self.assertTrue(all(ratio(a) > ratio(b) for a, b in zip(steps, steps[1:])))
                self.assertGreaterEqual(ratio(ink.quiet), 4.5)
                self.assertGreater(ratio(ink.machine), ratio(ink.project))
                for color in (ink.detail, ink.project, ink.machine, ink.waiting, ink.failed, ink.finished,
                              ink.finished_other, ink.working, ink.working_other):
                    self.assertGreaterEqual(ratio(color), 3)
                self.assertGreater(ratio(ink.finished), ratio(ink.finished_other))
                self.assertGreater(ratio(ink.working), ratio(ink.working_other))
                self.assertEqual(ink.title(active=True, current=True, muted=True), ink.quiet)
                for state in ("waiting", "limited", "error"):
                    self.assertEqual(ink.mark(state, True), ink.mark(state, False))

    def test_low_contrast_theme_and_muted_marks(self):
        for surface in (0, 0x777777, 0xffffff):
            p = T.from_colors(dict(background=surface, foreground=surface))
            ink = T.row_ink(p, surface)
            for title in (ink.active, ink.current, ink.other, ink.quiet):
                self.assertGreaterEqual(T.contrast(title, surface), 4.5)
            for state in ("waiting", "limited", "working", "error", "unread", "done"):
                self.assertIsNone(ink.mark(state, current=True, muted=True))
                self.assertGreaterEqual(T.contrast(ink.mark(state, current=False), surface), 3)


class Corners(unittest.TestCase):
    def test_shader_twins_share_the_same_distance_function(self):
        shaders = ROOT / 'assets' / 'shaders'

        def corner(name):
            source = (shaders / f'kittymux-{name}.slang').read_text()
            start = source.index('float smooth_rect(')
            return source[start:source.index('\n}', start)]

        self.assertEqual(corner('pxbar'), corner('cards'))
        self.assertIn('1.55 * radius', corner('pxbar'))
        self.assertEqual(corner('pxbar'), corner('panefocus'))

    @unittest.skipUnless(paint, "needs cairo and Pango")
    def test_corner_matches_shader_and_small_radii_stay_round(self):
        for scale in (1, 4 / 3, 1.375, 2):
            for radius, side in ((5, 22), (10, 20), (10, 32), (16, 90), (5.5, 20)):
                size = side * scale
                reach = radius * scale
                power = 2
                if radius >= 5.5 and radius * 2 < side:
                    reach = min(size / 2, reach * 1.55)
                    power = 4
                cr = paint.cairo.Context(paint.cairo.ImageSurface(paint.cairo.FORMAT_A8, 1, 1))
                cr.set_tolerance(.01)
                paint.rrect(cr, 0, 0, size, size, radius * scale, scale=scale)
                for _, coords in cr.copy_path_flat():
                    if len(coords) == 2:
                        x, y = (max(0, reach - min(v, size - v)) for v in coords)
                        self.assertAlmostEqual((x ** power + y ** power) ** (1 / power), reach, delta=.05)
                self.assertFalse(cr.in_fill(.1, .1))
                self.assertTrue(cr.in_fill(size / 2, size / 2))
