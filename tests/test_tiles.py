"""Rounded 20 pt brand tiles, per-size/theme caching, multi-pane tile stacks, and state invariants."""
import os
import sys
import unittest
from unittest.mock import patch
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
try:
    import cairo
    import kittymux_barpx as B
    import kittymux_groups as G
    import kittymux_logos as L
    import kittymux_paint as DP
    import kittymux_theme as th
except (ImportError, ValueError):
    B = None

from test_barpx import decode_png


def dark_pal():
    return th.from_colors({
        "background": 0x0D1116,
        "foreground": 0xDCE0E5,
        "active_border_color": 0x4C9DF3,
        "color9": 0xF0645C,
    })


def light_pal():
    return th.from_colors({
        "background": 0xFFFFFF,
        "foreground": 0x1F2328,
        "active_border_color": 0x0969DA,
        "color9": 0xCF222E,
    })


def crop(rows, x0, y0, x1, y1):
    return [row[x0:x1] for row in rows[y0:y1]]


@unittest.skipIf(B is None, "cairo/pango/rsvg not available")
class TileRenderAndCacheTests(unittest.TestCase):
    def test_tile_constants_match_design(self):
        self.assertEqual(DP.TILE_SIZE, 20.0)
        self.assertEqual(DP.TILE_R, 5.5)
        self.assertEqual(DP.TILE_RIM, 0.5)
        self.assertEqual(DP.STACK_STEP, 7.0)
        self.assertEqual(DP.STACK_RING, 1.5)
        self.assertEqual(B.TILE, 20)
        self.assertEqual(B.STACK_MAX, 5)

    def test_tile_is_cached_once_per_size_and_theme(self):
        res = DP.Resources()
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 100)
        pt_dark = DP.Painter(cairo.Context(surf), 1.0, dark_pal(), res)
        t1 = pt_dark._tile_surface("claude", 20.0)
        t2 = pt_dark._tile_surface("claude", 20.0)
        self.assertIs(t1, t2)
        self.assertEqual((t1.get_width(), t1.get_height()), (20, 20))
        # Different theme -> separate cached surface
        pt_light = DP.Painter(cairo.Context(surf), 1.0, light_pal(), res)
        t_light = pt_light._tile_surface("claude", 20.0)
        self.assertIsNot(t1, t_light)
        # Different scale -> separate cached surface at scaled device size
        pt_hi = DP.Painter(cairo.Context(surf), 1.33, dark_pal(), res)
        t_hi = pt_hi._tile_surface("claude", 20.0)
        self.assertEqual((t_hi.get_width(), t_hi.get_height()), (27, 27))
        self.assertIsNot(t1, t_hi)

    def test_half_covered_tile_pixels_are_mixed_in_linear_light(self):
        # Paint a known device-pixel coverage into the SVG mask. A half-covered
        # black-on-white edge should be ~187 in sRGB, a light stroke stays bright.
        class HalfInk:
            def render_document(self, cr, vp):
                cr.set_source_rgba(0, 0, 0, .5)
                cr.paint()

        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 27, 27)
        with patch.object(DP.Rsvg.Handle, "new_from_file", return_value=HalfInk()):
            pt = DP.Painter(cairo.Context(surf), 4 / 3, light_pal())
            for name in ("codex", "claude"):
                tile = pt._tile_surface(name)
                spec = L.spec_for(name)
                self.assertEqual(tile.get_width(), 27)
                offset = 13 * tile.get_stride() + 13 * 4
                for i, value in enumerate(tile.get_data()[offset:offset + 3]):
                    bg = th._lin((spec.ground >> (8 * i)) & 255)
                    ink = th._lin((spec.mark >> (8 * i)) & 255)
                    self.assertAlmostEqual(th._lin(value), (bg + ink) / 2, delta=.007)

    def test_white_tile_softens_in_dark_theme_and_stays_white_in_light(self):
        res = DP.Resources()
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 40, 40)
        for pal, expected in ((dark_pal(), (0xF1, 0xF2, 0xF4)), (light_pal(), (0xFF, 0xFF, 0xFF))):
            pt = DP.Painter(cairo.Context(surf), 2.0, pal, res)
            tile = pt._tile_surface("codex", 20.0)
            tile.flush()
            # Sample inside the tile away from the centred mark and inset rim (e.g. near top-left interior)
            data, stride = tile.get_data(), tile.get_stride()
            x, y = 10, 4
            b, g, r, a = data[y * stride + x * 4 : y * stride + x * 4 + 4]
            self.assertEqual(a, 255)
            for got, want in zip((r, g, b), expected):
                self.assertLessEqual(abs(got - want), 2, (pal.bg, (r, g, b), expected))

    def test_brand_ground_colour_appears_in_drawn_sidebar(self):
        out = B.render(G.group([G.Row(1, "Task", "web", mark="claude")]), dark_pal(), width=240, height=140)
        _, _, px = decode_png(out.png)
        hb = next(h for h in out.hits if h.kind == "tab" and h.tab_id == 1)
        # Claude tile ground is #d97757 (217, 119, 87)
        region = [px[y][x][:3] for y in range(hb.y0, hb.y1) for x in range(B.PAD, B.PAD + B.TILE)]
        self.assertTrue(any(abs(r - 0xD9) <= 4 and abs(g - 0x77) <= 4 and abs(b - 0x57) <= 4 for r, g, b in region))

    def test_tile_pixels_never_carry_state_and_never_move(self):
        """Across idle, needs-you, working, done, error, muted: the 20x20 tile interior is pixel-identical."""
        pal = dark_pal()
        states = [
            {"state": "", "muted": False},
            {"state": "idle", "muted": False},
            {"state": "waiting", "muted": False},
            {"state": "working", "muted": False},
            {"state": "done", "muted": False},
            {"state": "error", "muted": False},
            {"state": "waiting", "muted": True},
        ]
        snaps = []
        for kw in states:
            out = B.render(G.group([G.Row(1, "Task", "web", mark="claude", **kw)]), pal, width=240, height=140)
            _, _, px = decode_png(out.png)
            hb = next(h for h in out.hits if h.kind == "tab" and h.tab_id == 1)
            cy = hb.y0 + B.ROW_PAD + B.LINE // 2
            # Interior 16x16 inside the 20x20 rounded tile (avoiding outer corners against row bg)
            snaps.append(crop(px, B.PAD + 2, cy - 8, B.PAD + B.TILE - 2, cy + 8))
        for i, snap in enumerate(snaps[1:], 1):
            self.assertEqual(snap, snaps[0], f"tile changed for state {states[i]}")

    def test_selected_row_keeps_tile_interior_unchanged_and_uses_selected_gap_ring(self):
        pal = dark_pal()
        row_off = G.Row(1, "Split", "web", mark="claude", stack=("neovim", ""), active=False)
        row_on = G.Row(1, "Split", "web", mark="claude", stack=("neovim", ""), active=True)
        out_off = B.render(G.group([row_off]), pal, width=260, height=140)
        out_on = B.render(G.group([row_on]), pal, width=260, height=140)
        _, _, px_off = decode_png(out_off.png)
        _, _, px_on = decode_png(out_on.png)
        hb_off = next(h for h in out_off.hits if h.kind == "tab")
        hb_on = next(h for h in out_on.hits if h.kind == "tab")
        cy = hb_off.y0 + B.ROW_PAD + B.LINE // 2
        sx, ssz, _sstep, _sring = B.stack_layout(3)
        ix0, ix1 = int(round(sx)) + 3, int(round(sx + ssz)) - 3
        # Front tile interior identical whether selected or not
        self.assertEqual(
            crop(px_off, ix0, cy - 6, ix1, cy + 6),
            crop(px_on, ix0, cy - 6, ix1, cy + 6),
        )
        # Gap ring immediately right of tile 0 matches each row's own background
        ring_x = int(round(sx + ssz))
        sel_bg = px_on[cy][B.INSET + 2][:3]
        bar_bg = px_off[cy][B.INSET + 2][:3]
        self.assertNotEqual(sel_bg, bar_bg)
        self.assertEqual(px_on[cy][ring_x][:3], sel_bg)
        self.assertEqual(px_off[cy][ring_x][:3], bar_bg)

    def test_stack_is_capped_and_preserves_room_for_title(self):
        self.assertEqual(B.stack_cap(260), B.STACK_MAX)
        self.assertLessEqual(B.stack_cap(160), 2)
        self.assertEqual(B.stack_cap(140), 1)
        # Row with 7 panes encodes at most STACK_MAX in column 0
        pal = dark_pal()
        row = G.Row(1, "Many panes", "web", mark="claude", stack=("codex", "neovim", "docker", "git", "python", ""))
        out = B.render(G.group([row]), pal, width=260, height=140)
        _, _, px = decode_png(out.png)
        hb = next(h for h in out.hits if h.kind == "tab")
        bar_g = px[2][0][1]
        row_g = px[(hb.y0 + hb.y1) // 2][0][1]
        self.assertEqual(abs(row_g - bar_g), B.MAP_STEP * B.STACK_MAX)

    def test_front_tile_renders_on_top_of_stacked_tiles(self):
        pal = dark_pal()
        # Claude (#d97757) in front, Docker (#1d63ed) behind
        row = G.Row(1, "Two", "web", mark="claude", stack=("docker",))
        out = B.render(G.group([row]), pal, width=260, height=140)
        _, _, px = decode_png(out.png)
        hb = next(h for h in out.hits if h.kind == "tab")
        cy = hb.y0 + B.ROW_PAD + B.LINE // 2
        sx, ssz, sstep, _sring = B.stack_layout(2)
        # Left tile interior is Claude orange-terracotta, right peek is Docker blue
        front_area = [px[y][x][:3] for y in range(cy - 7, cy + 7) for x in range(int(round(sx)) + 2, int(round(sx + ssz)) - 2)]
        back_peek = [px[y][x][:3] for y in range(cy - 6, cy + 6) for x in range(int(round(sx + ssz)) + 2, int(round(sx + ssz + sstep)) - 1)]
        self.assertTrue(any(abs(r - 0xD9) <= 4 and abs(g - 0x77) <= 4 and abs(b - 0x57) <= 4 for r, g, b in front_area))
        self.assertTrue(any(abs(r - 0x1D) <= 4 and abs(g - 0x63) <= 4 and abs(b - 0xED) <= 4 for r, g, b in back_peek))

    def test_the_selected_row_and_its_gaps_have_one_alpha_on_glass(self):
        # the ring replaces the sheet behind it: a second veil there would show as a brighter gap
        row = G.Row(1, "Two", "web", mark="claude", stack=("docker",), active=True)
        for width in (260, 82):
            out = B.render(G.group([row]), dark_pal(), width=width, height=140, alpha=.87)
            _, _, px = decode_png(out.png)
            hb = next(h for h in out.hits if h.kind == "tab")
            cy = hb.y0 + B.ROW_PAD + B.LINE // 2 if width > 130 else (hb.y0 + hb.y1) // 2
            x = width - 30 if width > 130 else width // 2 - 14
            self.assertAlmostEqual(px[cy][x][3], round(B.GLASS_VEIL * 255), delta=1)
            if width > 130:
                sx, ssz, _, _ = B.stack_layout(2)
                self.assertEqual(px[cy][int(round(sx + ssz))], px[cy][x])

    def test_a_rail_badge_leaves_the_centre_of_the_tile_alone(self):
        def tile(state):
            out = B.render(G.group([G.Row(1, "a", "web", mark="claude", state=state)]), dark_pal(), width=82, height=140, scale=2)
            _, _, px = decode_png(out.png)
            hb = next(h for h in out.hits if h.kind == "tab")
            cx, cy = 82, (hb.y0 + hb.y1) // 2
            # The corner badge is outside the 10 logical px logo centre.
            return [px[cy + y][cx + x] for y in range(-10, 10) for x in range(-10, 10)]
        plain = tile("")
        for state in ("waiting", "error", "done", "working"):
            self.assertTrue(tile(state) == plain, state)

    def test_a_tile_behind_another_is_a_plain_sheet(self):
        # A cut-off piece of the logo behind showed past the front tile. Codex and Neovim share a ground: only a mark can differ.
        def behind(name):
            row = G.Row(1, "Two", "web", mark="claude", stack=(name,))
            return B.render(G.group([row]), dark_pal(), width=260, height=140).png
        self.assertTrue(behind("codex") == behind("neovim"), "a logo shows behind the front tile")
        self.assertTrue(behind("codex") != behind("docker"), "the sheet lost its app's colour")

    def test_shader_masks_tiles_on_hover_and_press(self):
        shader = (Path(__file__).resolve().parent.parent / "assets" / "shaders" / "kittymux-pxbar.slang").read_text(encoding="utf-8")
        self.assertIn("TILE_R", shader)
        self.assertIn("STACK_STEP", shader)
        self.assertIn("STACK_RING", shader)
        self.assertNotIn("animation_step 1", shader)

    def test_tile_cache_is_bounded_and_drops_the_least_used(self):
        res = DP.Resources()
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 100)
        pt = DP.Painter(cairo.Context(surf), 1.0, dark_pal(), res)
        with patch.object(DP, "TILE_CACHE_LIMIT", 4):
            for key in ("claude", "codex", "docker", "neovim", "claude", "python"):
                pt._tile_surface(key, 20.0)
            self.assertEqual([k[0] for k in res.tiles], ["docker", "neovim", "claude", "python"])
        for size in range(10, 200):
            pt._tile_surface("claude", float(size))
        self.assertEqual(len(res.tiles), DP.TILE_CACHE_LIMIT)

    def test_tile_render_does_not_retain_rsvg_handles_in_icon_cache(self):
        res = DP.Resources()
        surf = cairo.ImageSurface(cairo.FORMAT_ARGB32, 100, 100)
        pt = DP.Painter(cairo.Context(surf), 1.0, dark_pal(), res)
        for key in ("claude", "codex", "docker", "neovim", "python", "amp"):
            pt._tile_surface(key, 20.0)
        self.assertEqual(len(res.tiles), 6)
        self.assertEqual(len(res.icons), 0, "pre-rendered tiles must not pin Rsvg handles in resources.icons")

    def test_a_cache_from_the_version_before_an_upgrade_is_replaced(self):
        import kittymux_pxbar as PX
        old = type("Resources", (), {"layouts": {}, "fonts": {}, "icons": {}})()
        with patch.object(PX._S, "resources", old):
            fresh = PX._resources()
            self.assertIsInstance(fresh, DP.Resources)
            self.assertIs(PX._resources(), fresh)


if __name__ == "__main__":
    unittest.main()
