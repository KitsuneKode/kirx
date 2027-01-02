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
                self.assertEqual(ink.machine, ink.detail)
                self.assertLess(ratio(ink.machine), ratio(ink.project))
                for color in (ink.detail, ink.project, ink.machine, ink.waiting, ink.failed, ink.finished,
                              ink.finished_other, ink.working, ink.working_other):
                    self.assertGreaterEqual(ratio(color), 3)
                self.assertGreater(ratio(ink.finished), ratio(ink.finished_other))
                self.assertGreater(ratio(ink.working), ratio(ink.working_other))
                self.assertEqual(ink.title(active=True, current=True, muted=True), ink.quiet)
                for state in ("waiting", "limited", "error"):
                    self.assertEqual(ink.mark(state, True), ink.mark(state, False))
                    self.assertEqual(ink.title(active=False, current=False, state=state), ink.current)
                    self.assertEqual(ink.title(active=False, current=False, state=state, muted=True), ink.quiet)

    def test_machine_is_still_quieter_on_glass(self):
        for bg, fg in ((0x0d1116, 0xdce0e5), (0xffffff, 0x1f2328)):
            p = T.from_colors(dict(background=bg, foreground=fg))
            ink = T.row_ink(p, bg, .72)
            ground = T.blend(bg, 0 if bg == 0xffffff else 0xffffff, .72)
            self.assertGreater(T.contrast(ink.project, ground), T.contrast(ink.machine, ground))

    def test_low_contrast_theme_and_muted_marks(self):
        for surface in (0, 0x777777, 0xffffff):
            p = T.from_colors(dict(background=surface, foreground=surface))
            ink = T.row_ink(p, surface)
            for title in (ink.active, ink.current, ink.other, ink.quiet):
                self.assertGreaterEqual(T.contrast(title, surface), 4.5)
            for state in ("waiting", "limited", "working", "error", "unread", "done"):
                self.assertIsNone(ink.mark(state, current=True, muted=True))
                self.assertGreaterEqual(T.contrast(ink.mark(state, current=False), surface), 3)


@unittest.skipUnless(paint, "needs cairo and Pango")
class RowRendering(unittest.TestCase):
    def test_titles_follow_location_except_when_they_need_you(self):
        import kittymux_barpx as bar
        import kittymux_groups as groups
        from unittest.mock import patch

        p = T.from_colors(dict(background=0x0d1116, foreground=0xdce0e5, color10=0x56d364))
        ink = T.row_ink(p, p.bar)
        projects = groups.group([groups.Row(1, "Active", "Web", active=True),
                                 groups.Row(2, "Peer", "Web"), groups.Row(3, "Other", "Infra", state="done")])
        remote = ("studio", "build")
        projects.append(groups.Group("rex:studio:build", "", (
            groups.Row(0, "Deploy", "Web", state="waiting", rex_session=remote),
            groups.Row(0, "Fix", "Web", state="error", rex_session=remote),
            groups.Row(0, "Logs", "Web", state="working", rex_session=remote),
        ), heading="Builds · Studio", heading_detail=" · Studio"))
        with patch.object(bar, "_faded", wraps=bar._faded) as draw, patch.object(paint.Painter, "dot") as dot, \
                patch.object(bar, "_stroke", wraps=bar._stroke) as stroke:
            bar.render(projects, p, 300, 530)
        colors = {args[3]: args[5] for args, _ in draw.call_args_list}
        self.assertEqual(colors["Active"], ink.active)
        for name in ("Deploy", "Fix", "Peer"):
            self.assertEqual(colors[name], ink.current)
        for name in ("Other", "Logs"):
            self.assertEqual(colors[name], ink.other)
        self.assertEqual(colors["Builds"], colors["Web"])
        self.assertEqual(colors[" · Studio"], ink.detail)
        self.assertIn(ink.finished_other, [args[1] for args, _ in stroke.call_args_list])
        self.assertIn(ink.working_other, [args[3] for args, _ in dot.call_args_list])

    def test_layout_metrics_follow_the_device_and_reuse_unchanged_text(self):
        if getattr(paint, "PAINTER", "cairo") != "cairo":
            self.skipTest("Cairo device-scale check")
        import cairo as c
        pal = T.from_colors({})
        res = paint.Resources()
        def painter(scale):
            surface = c.ImageSurface(c.FORMAT_ARGB32, 200, 60)
            surface.set_device_scale(scale, scale)
            return paint.Painter(c.Context(surface), 1, pal, res)
        initial = painter(1).measured("Review", 13)
        self.assertIs(initial, painter(1).measured("Review", 13))
        self.assertIsNot(initial, painter(2).measured("Review", 13))

    def test_menu_and_palette_titles_stay_at_full_strength(self):
        import kittymux_cardpx as card
        from unittest.mock import patch
        p = T.from_colors(dict(background=0x0d1116, foreground=0xdce0e5))
        items = [card.P._item("Tabs", name, "Web") for name in ("First", "Second")]
        for menu in (False, True):
            with patch.object(card.B, "_faded", wraps=card.B._faded) as draw:
                card.render(items, "", 0, 0, p, 900, 600, 1, menu=menu, palette=True)
            labels = [(a[3], a[5]) for a, _ in draw.call_args_list if a[3] in ("First", "Second")]
            self.assertEqual(labels, [("First", p.text), ("Second", p.text)])

    def test_text_pane_uses_same_title_and_path_roles(self):
        import kittymux_panetitle as pane
        p = T.from_colors(dict(background=0x0d1116, foreground=0xdce0e5, color10=0x56d364))
        ink = T.row_ink(p, p.bg)
        style = pane.colours(p.fg, p.bg, p, False, "done")
        self.assertEqual(style["name"][0], ink.current)
        self.assertEqual(style["where"][0], ink.detail)
        self.assertEqual(style["state"][0], ink.finished)


class Corners(unittest.TestCase):
    @unittest.skipUnless(paint, "needs painter")
    def test_small_brand_tiles_use_the_same_curve_as_large_tiles(self):
        from unittest.mock import patch
        pt = paint.Painter(paint.Canvas(paint.Surface(120, 60)), 1, T.from_colors({}))
        for size in (18, 20, 28):
            with patch.object(paint, "rrect", wraps=paint.rrect) as path:
                pt.tile_stack(0, 0, ("codex", "claude"), 0, size=size)
            for args, kwargs in path.call_args_list:
                self.assertGreaterEqual(args[5] + kwargs.get("inset", 0) + 1e-6, paint.TILE_R * kwargs["scale"])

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
        if getattr(paint, "PAINTER", "cairo") != "cairo":
            self.skipTest("Cairo path-flattening check")
        import cairo
        for scale in (1, 4 / 3, 1.375, 2):
            for radius, side in ((5, 22), (10, 20), (10, 32), (16, 90), (5.5, 20)):
                size = side * scale
                reach = radius * scale
                power = 2
                if radius >= 5.5 and radius * 2 < side:
                    reach = min(size / 2, reach * 1.55)
                    power = 4
                cr = cairo.Context(cairo.ImageSurface(cairo.FORMAT_A8, 1, 1))
                cr.set_tolerance(.01)
                paint.rrect(cr, 0, 0, size, size, radius * scale, scale=scale)
                for _, coords in cr.copy_path_flat():
                    if len(coords) == 2:
                        x, y = (max(0, reach - min(v, size - v)) for v in coords)
                        self.assertAlmostEqual((x ** power + y ** power) ** (1 / power), reach, delta=.05)
                self.assertFalse(cr.in_fill(.1, .1))
                self.assertTrue(cr.in_fill(size / 2, size / 2))
