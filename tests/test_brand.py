"""New kirX brand mark assets replace the old mascot pictures while keeping the icon font glyph untouched."""
import hashlib
import json
import os
import unittest

from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BRAND = os.path.join(ROOT, "assets", "brand")
NOTIFY = os.path.join(ROOT, "assets", "notify")


class BrandMarkTests(unittest.TestCase):
    def test_brand_vectors_and_palette_exist(self):
        with open(os.path.join(BRAND, "colours.json"), encoding="utf-8") as f:
            cols = json.load(f)
        self.assertEqual(cols["damson"], "#501F48")
        self.assertEqual(cols["paper"], "#FFF6FA")
        for name in ("mark.svg", "mark-ink.svg", "mark-paper.svg", "icon.svg", "icon-square.svg", "lockup.svg"):
            self.assertTrue(os.path.isfile(os.path.join(BRAND, name)), name)

    def test_product_mascot_and_notify_pictures_use_new_damson_kirx_mark(self):
        # Center-top / edge interior of the rounded damson tile is #501F48 (80, 31, 72), never the old dusty-blue mascot
        for rel in (
            os.path.join("assets", "brand", "mascot.png"),
            os.path.join("assets", "brand", "mascot-256.png"),
            os.path.join("assets", "brand", "mascot-64.png"),
            os.path.join("assets", "notify", "kittymux.png"),
        ):
            path = os.path.join(ROOT, rel)
            self.assertTrue(os.path.isfile(path), rel)
            with Image.open(path) as img:
                rgba = img.convert("RGBA")
                w, h = rgba.size
                # Sample the damson field near top-center (inside the tile, above the paper mark)
                r, g, b, a = rgba.getpixel((w // 2, max(2, h // 10)))
                self.assertEqual(a, 255, rel)
                self.assertLessEqual(abs(r - 0x50) + abs(g - 0x1F) + abs(b - 0x48), 12, (rel, (r, g, b)))

    def test_icon_font_mascot_glyph_is_untouched(self):
        with open(os.path.join(ROOT, "assets", "icons", "kittymux.svg"), "rb") as f:
            self.assertEqual(hashlib.sha256(f.read()).hexdigest()[:16], "c5883d3b662c0a01")
        try:
            from fontTools.pens.recordingPen import DecomposingRecordingPen
            from fontTools.ttLib import TTFont
        except ImportError:
            self.skipTest("fontTools is not installed")
        font = TTFont(os.path.join(ROOT, "assets", "kittymux-icons.ttf"))
        glyphs = font.getGlyphSet()
        pen = DecomposingRecordingPen(glyphs)
        glyphs[font.getBestCmap()[0xE0F9]].draw(pen)
        self.assertEqual(hashlib.sha256(repr(pen.value).encode()).hexdigest()[:16], "65c0704b443662a7")


if __name__ == "__main__":
    unittest.main()
