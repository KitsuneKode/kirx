"""Lossless sidebar and metadata pixels consumed by the cards shader."""
import ctypes
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
try:
    from kittymux_atlas import plan
    import kittymux_barpx as B
    import kittymux_cards as cards
    import kittymux_groups as G
    import kittymux_paint as dp
    import kittymux_theme as th
except (ImportError, ValueError):
    cards = None
from pictures import read_png  # noqa: E402


@unittest.skipUnless(cards and cards.available(), "no painter, or no encoder")
class EncodedPicture(unittest.TestCase):
    def test_focus_reuses_ink_but_recomputes_controls_and_truncation(self):
        pal = th.from_colors(dict(background=0, foreground=0xffffff))
        r = dp.Resources()
        def draw(active, title="Shell", width=510, resources=r):
            panes = [(i, (250, i * 300, 250 + width, 295 + i * 300), i == active, title, "src", "") for i in range(2)]
            hits = {}
            scene = (1, plan(240, 600, 900, 1, 1, 2), panes, pal.bg, 1, 900, None)
            png = cards.encode(dp.Surface(240, 600), scene, pal, resources, 600, 1, hits)
            self.assertTrue(hits[active][2])
            self.assertFalse(hits[1-active][2])
            return png
        with patch.object(cards, "glyphs", wraps=cards.glyphs) as make:
            self.assertNotEqual(draw(0), draw(1))
            self.assertEqual(make.call_count, 1)
            draw(1, "Tests")
            self.assertEqual(make.call_count, 2)
        for focus in (0, 1, 0):
            args = focus, "Some long text", 310
            self.assertEqual(draw(*args), draw(*args, resources=dp.Resources()))
        r.clear()
        self.assertIsNone(r.header)

    def test_rust_writer_starts_small_even_for_a_large_surface(self):
        if dp.PAINTER != "rust":
            self.skipTest("Rust writer only")
        import io
        surface = dp.Surface(1024, 512)
        with patch.object(ctypes, "create_string_buffer", wraps=ctypes.create_string_buffer) as allocate:
            surface.write_to_png(io.BytesIO())
        self.assertLessEqual(max(call.args[0] for call in allocate.call_args_list), 256 << 10)

    def test_small_pictures_share_the_bounded_encoder_and_keep_a_fallback(self):
        import kittymux_cardpx as cp
        import kittymux_askpx as ask
        import kittymux_pages as pages
        pal = th.from_colors(dict(background=0, foreground=0xffffff))
        items = pages.tab(dict(title="Tab", id=1, muted=False))
        for draw in (lambda: cp.render(items, "", 0, 0, pal, 900, 700, 4/3, menu=True),
                     lambda: ask.render("Close tab?", "Still running", "Close", "Cancel", pal, 900, 4/3)):
            with patch.object(cards, "_png", wraps=cards._png) as pack:
                pic = draw()
                pack.assert_called_once()
                self.assertEqual(pack.call_args.args[1:], (pic.width, pic.height))
            with patch.object(cards, "encoder", return_value=None):
                other = draw()
            self.assertEqual(read_png(pic.png).get_data(), read_png(other.png).get_data())
            self.assertEqual(pic.hits, other.hits)

    def test_exact_atlas_and_antialiasing_after_png_decode(self):
        # Include all 256 alpha values and more than a palette's worth of colours.
        width, height = 320, 720
        side = dp.Surface(width, height)
        side.get_data()[width * 40:width * 40 + 2048] = bytes(
            v for a in (False, True) for n in range(256)
            for v in (0, n // 2, n, n if a else 255))
        side.mark_dirty()
        panes = [(1, (330, 10, 810, 710), True, "Shell", "", ""),
                 (2, (820, 10, 1270, 710), False, "Tests", "", "")]
        native = cards.encoder()

        def capture(src, w, h, dst, cap):
            self.original = ctypes.string_at(src, w * h * 4)
            return native(src, w, h, dst, cap)

        for bg, fg, opacity in [(0x0D1116, 0xDCE0E5, 1), (0xFFFFFF, 0x1F2328, 1), (0x0D1116, 0xDCE0E5, .85)]:
            with self.subTest(bg=bg, opacity=opacity), patch.object(cards, "encoder", return_value=capture):
                pal = th.from_colors({"background": bg, "foreground": fg})
                scene = (4 / 3, plan(width, height, 1280, 4/3, 4/3, 2), panes, bg, opacity, 1280, None)
                png = cards.encode(side, scene, pal, dp.Resources(), height, 4 / 3, {})
                image = read_png(png)
                decoded = bytes(image.get_data())
                for y in range(height):
                    row = slice(y * width * 4, (y + 1) * width * 4)
                    self.assertEqual(decoded[row], self.original[row], f"row {y}")

    def test_narrow_active_pane_has_an_index_even_without_buttons(self):
        pal = th.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        panes = [(1, (240, 0, 420, 300), False, "Shell", "", ""),
                 (2, (240, 300, 420, 600), True, "Shell", "", "")]
        side = dp.Surface(240, 600)
        hits = {}
        png = cards.encode(side, (1, plan(240, 600, 420, 1, 1, 2), panes, pal.bg, .85, 420, None), pal, dp.Resources(), 600, 1, hits)
        self.assertFalse(hits[2][2])
        image = read_png(png)
        # Blue carries the active index, green flags a header with no buttons.
        b, g, r, a = image.get_data()[36:40]
        self.assertEqual(round(th._lin(b) * 15), 2)
        self.assertEqual(round(th._lin(g) * 15), 1)

    def test_narrow_fields_wrap_without_overwriting_the_map(self):
        pal = th.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        w, h = 36, 1050
        a = plan(w, h, 1200, 1, 1, 8)
        side = dp.Surface(w, h)
        panes = [(i, (w, 95*i, 990, 95*i + 90), i == 0, "Review", "src", "") for i in range(8)]
        png = cards.encode(side, (1, a, panes, pal.bg, 1, 1200, None), pal, dp.Resources(), h, 1, {})
        im = read_png(png)
        for i, want in [(0, 2872), (39, 755), (40, a.title), (41, a.strip), (42, a.buttons)]:
            row, col = divmod(i, w - 4)
            off = row * im.get_stride() + 4 * (col + 4)
            actual = sum(round(th._lin(c) * 15) << (4 * j) for j, c in enumerate(im.get_data()[off:off + 3]))
            self.assertEqual(actual, want)

    def test_coverage_survives_an_odd_height_and_a_menu_over_the_right_margin(self):
        from kittymux_atlas import META, store_masks

        width, height = 99, 1001
        a = plan(width, height, 1600, 4/3, 1.375, 8)
        side = dp.Surface(width, height)
        titles = dp.Coverage(a.title, 8 * a.strip)
        buttons = dp.Coverage(a.buttons, a.strip)
        for mask in (titles, buttons):
            data = mask.get_data()
            data[:] = bytes(i % 256 for i in range(len(data)))
            mask.mark_dirty()
        store_masks(side, a, titles, buttons)
        data = side.get_data()
        half = (height - META) // 2
        source = bytes(titles.get_data()) + bytes(buttons.get_data())
        self.assertGreater(len(source), (a.margin - 2) * 6 * half)
        for i in range(0, len(source), 17):
            run, y = divmod(i, half)
            block, channel = divmod(run, 3)
            x = 2 + block // 2
            if x < a.margin:
                y += (block % 2) * half
            else:
                x = width - a.margin + block - 2 * (a.margin - 2)
                if 100 <= y < 314:  # a menu covers this part of the first copy
                    y += half
            off = ((y + META) * width + x) * 4
            self.assertEqual(data[off + 3], 255)
            self.assertLessEqual(abs(round(th._lin(data[off + 2 - channel]) * 255) - source[i]), 1)

    def test_a_crowded_glass_sidebar_keeps_the_scale_marker_and_the_row_marks(self):
        pal = th.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        logos = ("claude", "codex", "gemini", "nvim", "docker", "python")
        rows = [G.Row(i + 1, f"Task {i} quick brown fox", "web", active=i == 1, mark=m, stack=(logos[i - 1],)) for i, m in enumerate(logos)]
        scale, width, height = 1.25, 340, 700
        scene = (scale, plan(width, height, 1280, scale, scale, 1), [(1, (344, 2, 1270, 690), True, "Shell", "", "")], pal.bg, 0.85, 1280, None)

        def encode(surface, _opaque):
            return cards.encode(surface, scene, pal, dp.Resources(), height, scale, {})

        out = B.render(G.group(rows), pal, width / scale, height / scale, scale=scale, alpha=0.85, encode=encode)
        im = read_png(out.png)
        data, stride = im.get_data(), im.get_stride()

        def px(x, y):
            b, g, r, a = data[y * stride + x * 4:y * stride + x * 4 + 4]
            return r << 16 | g << 8 | b, a

        for row, tag in ((3, 10), (4, 5)):
            value, alpha = px(0, height - row)
            r, g, b = (round(th._lin(value >> shift & 255) * 15) for shift in (16, 8, 0))
            self.assertEqual((r, 16 * g + b, alpha), (tag, 36 * scale, 255))
        tabs = [h for h in out.hits if h.kind == "tab"]
        self.assertEqual(len(tabs), len(rows))
        for i, h in enumerate(tabs):
            self.assertEqual(px(0, h.y0 + 3), (B.marker(pal.bar, i, 1 if len(rows[i].stack) == 0 else 2), 255))
        fills = {px(width - 60, y)[1] for y in range(tabs[1].y0, tabs[1].y1)}
        self.assertEqual(fills, {round(B.GLASS_VEIL * 255)})


if __name__ == "__main__":
    unittest.main()
