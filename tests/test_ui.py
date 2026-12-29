import os
import sys
import unicodedata
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_theme as T  # noqa: E402
import kittymux_ui as U  # noqa: E402

TOKYO = {"background": 0x1a1b26, "foreground": 0xc0caf5, "active_border_color": 0xbb9af7,
         "color9": 0xf7768e, "color10": 0x9ece6a, "color11": 0xe0af68, "color12": 0x7aa2f7}
LATTE = {"background": 0xeff1f5, "foreground": 0x4c4f69, "active_border_color": 0x1e66f5,
         "color9": 0xd20f39, "color10": 0x40a02b, "color11": 0xdf8e1d, "color12": 0x1e66f5}


def wide_cells(s: str) -> int:
    return sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in s)


def plain(line) -> str:
    return "".join(s.text for s in line)


def kits():
    for colors in (TOKYO, LATTE):
        yield U.Kit(T.from_colors(colors))
        yield U.Kit(T.from_colors(colors), cells=wide_cells)


class KitTests(unittest.TestCase):
    """The primitives the text-mode card uses: exact cell widths, contrast-checked ink, and spread layout."""

    def check(self, kit, line, width, what):
        self.assertEqual(U.line_cells(line, kit.cells), width, f"{what}: {plain(line)!r}")

    def test_single_line_primitives_fill_their_width_exactly(self):
        for kit in kits():
            for width in (1, 2, 3, 5, 8, 17, 30, 38, 60):
                for what, line in (
                        ("fit", kit.fit_line([U.S("hello world " * 5)], width, kit.p.bar)),
                        ("spread", kit.spread([U.S("left")], [U.S("right")], width, kit.p.bar)),
                        ("blank", kit.blank(width, kit.p.bar))):
                    self.check(kit, line, width, f"{what} @{width}")

    def test_zero_and_negative_widths_give_nothing_and_never_raise(self):
        for kit in kits():
            for width in (0, -1, -40):
                self.assertEqual(kit.fit_line([U.S("x")], width, kit.p.bar), [])
                self.assertEqual(kit.spread([U.S("a")], [U.S("b")], width, kit.p.bar), [])
                self.assertEqual(kit.blank(width, kit.p.bar), [])
                self.assertEqual(U.fit("hello", width, kit.cells), "")

    def test_spread_drops_right_side_when_they_meet(self):
        kit = U.Kit(T.from_colors(TOKYO))
        wide = plain(kit.spread([U.S("left")], [U.S("right")], 20, kit.p.bar))
        self.assertTrue(wide.startswith("left"))
        self.assertTrue(wide.endswith("right"))
        tight = plain(kit.spread([U.S("left")], [U.S("right")], 9, kit.p.bar))
        self.assertTrue(tight.startswith("left"))
        self.assertNotIn("right", tight)

    def test_ink_meets_requested_contrast(self):
        for colors in (TOKYO, LATTE):
            kit = U.Kit(T.from_colors(colors))
            for tone in ("calm", "work", "warm", "hot", "accent", "text", "muted"):
                fg = kit.ink(kit.tone(tone), kit.p.bar)
                self.assertGreaterEqual(T.contrast(fg, kit.p.bar), 4.5, (tone, colors["background"]))


if __name__ == "__main__":
    unittest.main()
