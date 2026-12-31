"""The indexed picture the cards shader reads. Its 256 colours are taken first come first served."""
import io
import os
import sys
import unittest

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
