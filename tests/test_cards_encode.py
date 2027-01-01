"""Lossless sidebar and metadata pixels consumed by the cards shader."""
import ctypes
import io
import os
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
try:
    import kittymux_barpx as B
    import kittymux_cards as cards
    import kittymux_groups as G
    import kittymux_paint as dp
    import kittymux_theme as th
except (ImportError, ValueError):
    cards = None


@unittest.skipUnless(cards and cards.available(), "cairo or the encoder is missing")
class EncodedPicture(unittest.TestCase):
    def test_exact_atlas_and_antialiasing_after_png_decode(self):
        # Include all 256 alpha values and more than a palette's worth of colours.
        width, height, start = 320, 720, 360
        side = dp.cairo.ImageSurface(dp.cairo.FORMAT_ARGB32, width, start)
        side.get_data()[width * 4:width * 4 + 2048] = bytes(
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
                scene = (4 / 3, start, panes, bg, opacity, 90)
                png = cards.encode(side, scene, pal, dp.Resources(), height, 4 / 3, {})
                image = dp.cairo.ImageSurface.create_from_png(io.BytesIO(png))
                decoded = bytes(image.get_data())
                for y in range(height):
                    row = slice(y * width * 4, (y + 1) * width * 4)
                    self.assertEqual(decoded[row], self.original[row], f"row {y}")

    def test_narrow_active_pane_has_an_index_even_without_buttons(self):
        pal = th.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        panes = [(1, (240, 0, 420, 300), False, "Shell", "", ""),
                 (2, (240, 300, 420, 600), True, "Shell", "", "")]
        side = dp.cairo.ImageSurface(dp.cairo.FORMAT_ARGB32, 240, 600)
        hits = {}
        png = cards.encode(side, (1, 460, panes, pal.bg, .85, 0), pal, dp.Resources(), 600, 1, hits)
        self.assertFalse(hits[2][2])
        image = dp.cairo.ImageSurface.create_from_png(io.BytesIO(png))
        # Blue carries the active index, green flags a header with no buttons.
        b, g, r, a = image.get_data()[36:40]
        self.assertEqual(round(th._lin(b) * 15), 2)
        self.assertEqual(round(th._lin(g) * 15), 1)

    def test_new_outlines_do_not_requantize_wide_headers_or_sidebar(self):
        from unittest.mock import patch
        pal = th.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        side = dp.cairo.ImageSurface(dp.cairo.FORMAT_ARGB32, 260, 400)
        cr = dp.cairo.Context(side)
        for x in range(260):
            cr.set_source_rgb(x / 260, x / 260, x / 260)
            cr.rectangle(x, 10, 1, 200)
            cr.fill()
        panes = [(1, (260, 0, 850, 400), True, "Review", "src", "claude")]
        def pixels():
            png = cards.encode(side, (1, 300, panes, pal.bg, 1, 0), pal, dp.Resources(), 400, 1, {})
            im = dp.cairo.ImageSurface.create_from_png(io.BytesIO(png))
            return bytes(im.get_data()[im.get_stride():])
        baseline = pixels()
        with patch.object(th, "pane_lines", return_value=(0x202121, 0x444545)):
            self.assertTrue(baseline == pixels())

    def test_narrow_fields_wrap_without_overwriting_the_map(self):
        from kittymux_atlas import plan
        pal = th.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        w, h = 36, 900
        a = plan(w, h, 1200, 1, 1, 8)
        side = dp.cairo.ImageSurface(dp.cairo.FORMAT_ARGB32, w, h)
        panes = [(i, (w, 95*i, 990, 95*i + 90), i == 0, "Review", "src", "") for i in range(8)]
        png = cards.encode(side, (1, a.start, panes, pal.bg, 1, 0, a), pal, dp.Resources(), h, 1, {})
        im = dp.cairo.ImageSurface.create_from_png(io.BytesIO(png))
        for i, want in [(0, 2871), (39, 755), (40, a.segments), (41, a.strip), (42, a.end)]:
            row, col = divmod(i, w - 4)
            off = row * im.get_stride() + 4 * (col + 4)
            actual = sum(round(th._lin(c) * 15) << (4 * j) for j, c in enumerate(im.get_data()[off:off + 3]))
            self.assertEqual(actual, want)

    def test_a_crowded_glass_sidebar_keeps_the_scale_run_and_the_row_marks(self):
        pal = th.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        logos = ("claude", "codex", "gemini", "nvim", "docker", "python")
        rows = [G.Row(i + 1, f"Task {i} quick brown fox", "web", active=i == 1, mark=m, stack=(logos[i - 1],)) for i, m in enumerate(logos)]
        scale, width, height, start = 1.25, 340, 700, 600
        scene = (scale, start, (), pal.bg, 0.85, 0)

        def encode(surface, _opaque):
            return cards.encode(surface, scene, pal, dp.Resources(), height, scale, {})

        out = B.render(G.group(rows), pal, width / scale, start / scale, scale=scale, alpha=0.85, encode=encode)
        im = dp.cairo.ImageSurface.create_from_png(io.BytesIO(out.png))
        data, stride = im.get_data(), im.get_stride()

        def px(x, y):
            b, g, r, a = data[y * stride + x * 4:y * stride + x * 4 + 4]
            return r << 16 | g << 8 | b, a

        run = round(B.SCALE_RUN * scale)
        self.assertEqual({px(0, y) for y in range(height - 2 - run, height - 2)}, {(B.scale_marker(pal.bar), 255)})
        self.assertNotEqual(px(0, height - 3 - run)[0], B.scale_marker(pal.bar))
        tabs = [h for h in out.hits if h.kind == "tab"]
        self.assertEqual(len(tabs), len(rows))
        for i, h in enumerate(tabs):
            self.assertEqual(px(0, h.y0 + 3), (B.marker(pal.bar, i, 1 if len(rows[i].stack) == 0 else 2), 255))
        fills = {px(width - 60, y)[1] for y in range(tabs[1].y0, tabs[1].y1)}
        self.assertEqual(fills, {round(B.GLASS_VEIL * 255)})


if __name__ == "__main__":
    unittest.main()
