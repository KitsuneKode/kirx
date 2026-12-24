import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_theme as T  # noqa: E402

GRUVBOX = {
    "background": 0x272727, "foreground": 0xebdbb2,
    "active_border_color": 0xd3869b,
    "color9": 0xfb4833, "color10": 0xb8ba25, "color11": 0xfabc2e,
    "color12": 0x83a597, "color14": 0x8ec07b,
}


class BlendTests(unittest.TestCase):
    def test_endpoints(self):
        self.assertEqual(T.blend(0xffffff, 0x000000, 0), 0x000000)
        self.assertEqual(T.blend(0xffffff, 0x000000, 1), 0xffffff)

    def test_midpoint(self):
        self.assertEqual(T.blend(0xffffff, 0x000000, 0.5), 0x808080)

    def test_clamped(self):
        self.assertEqual(T.blend(0x102030, 0x000000, 5), 0x102030)


class ContrastTests(unittest.TestCase):
    def test_extremes(self):
        self.assertAlmostEqual(T.contrast(0xffffff, 0x000000), 21.0, places=2)

    def test_ensure_raises_low_contrast(self):
        out = T.ensure_contrast(0x3c3836, 0x272727, 3.0)
        self.assertGreaterEqual(T.contrast(out, 0x272727), 3.0)

    def test_ensure_leaves_sufficient_alone(self):
        self.assertEqual(T.ensure_contrast(0xffffff, 0x000000, 3.0), 0xffffff)

    def test_ensure_on_light_theme_darkens(self):
        out = T.ensure_contrast(0xdddddd, 0xffffff, 3.0)
        self.assertGreaterEqual(T.contrast(out, 0xffffff), 3.0)
        self.assertLess(T.luminance(out), T.luminance(0xdddddd))

    def test_ensure_turns_the_other_way_when_the_usual_way_cannot_get_there(self):
        """A solid accent block (a mid-tone tab colour): nothing lighter than the background reaches 4.5:1, something darker does."""
        bg = 0x7AA2F7
        out = T.ensure_contrast(0xC0CAF5, bg, 4.5)
        self.assertGreaterEqual(T.contrast(out, bg), 4.5)
        self.assertLess(T.luminance(out), T.luminance(bg))
        # and when neither direction can reach it, the better of the two comes back rather than a worse one
        worst = T.ensure_contrast(0x808080, 0x808080, 21.0)
        self.assertGreaterEqual(T.contrast(worst, 0x808080), T.contrast(0xFFFFFF, 0x808080))


class DimTests(unittest.TestCase):
    def test_dim_scales_channels(self):
        self.assertEqual(T.dim(0x10a37f), (int(0x10 * .55) << 16) | (int(0xa3 * .55) << 8) | int(0x7f * .55))

    def test_dim_stays_untagged_rgb(self):
        self.assertLessEqual(T.dim(0xffffff), 0xffffff)


class ParseTests(unittest.TestCase):
    def test_parse(self):
        got = T.parse_kitty_colors("background #272727\nforeground #ebdbb2\ncursor none\nbad line here\n")
        self.assertEqual(got, {"background": 0x272727, "foreground": 0xebdbb2})


class PaletteTests(unittest.TestCase):
    def setUp(self):
        os.environ.pop("KITTYMUX_ACCENT", None)

    def test_gruvbox(self):
        p = T.from_colors(GRUVBOX)
        self.assertEqual(p.accent, 0xd3869b)
        self.assertNotEqual(p.surface, p.bg)
        self.assertNotEqual(p.surface_hi, p.surface)
        # elevation steps: bar < pane, and on the bar hover < active row, separator visible
        lum = T.luminance
        self.assertLess(lum(p.bar), lum(p.bg))
        self.assertLess(lum(p.bar), lum(p.surface))
        self.assertLess(lum(p.surface), lum(p.surface_hi))
        self.assertLess(lum(p.bar), lum(p.line))
        for name in ("working", "waiting", "done", "alert", "info", "accent"):
            self.assertGreaterEqual(T.contrast(getattr(p, name), p.bg), 3.0, name)

    def test_stock_green_border_is_not_the_accent(self):
        # Kanagawa-like: the theme never set a border, so kitty still reports its default #00ff00.
        colors = {"background": 0x1F1F28, "foreground": 0xDCD7BA, "active_border_color": 0x00FF00,
                  "color4": 0x7E9CD8, "color12": 0x7E9CD8}
        self.assertEqual(T.from_colors(colors).accent, T.ensure_contrast(0x7E9CD8, 0x1F1F28, 3.0))
        self.assertNotEqual(T.from_colors(colors).accent, 0x00FF00)

    def test_accent_env_override(self):
        os.environ["KITTYMUX_ACCENT"] = "#89b4fa"
        try:
            self.assertEqual(T.from_colors(GRUVBOX).accent, 0x89b4fa)
        finally:
            os.environ.pop("KITTYMUX_ACCENT")

    def test_missing_keys_do_not_raise(self):
        p = T.from_colors({})
        self.assertIsInstance(p.accent, int)

    def test_light_theme_readable(self):
        p = T.from_colors({"background": 0xfbf1c7, "foreground": 0x3c3836,
                           "color9": 0x9d0006, "color10": 0x79740e, "color11": 0xb57614})
        self.assertGreaterEqual(T.contrast(p.muted, p.bg), 2.0)
        self.assertGreaterEqual(T.contrast(p.waiting, p.bg), 3.0)


TOKYO = {"background": 0x1a1b26, "foreground": 0xc0caf5, "active_border_color": 0xbb9af7,
         "color9": 0xf7768e, "color10": 0x9ece6a, "color11": 0xe0af68, "color12": 0x7aa2f7}
LATTE = {"background": 0xeff1f5, "foreground": 0x4c4f69, "active_border_color": 0x1e66f5,
         "color9": 0xd20f39, "color10": 0x40a02b, "color11": 0xdf8e1d, "color12": 0x1e66f5}


class SurfaceTokenTests(unittest.TestCase):
    """The card layers the panel views draw on: always derived from the live colours, never a fixed palette."""

    def test_dark_layers_step_up_from_the_bar(self):
        p = T.from_colors(TOKYO)
        lum = [T.luminance(c) for c in (p.bar, p.card, p.card_hi, p.track)]
        self.assertEqual(lum, sorted(lum))
        self.assertEqual(len(set(lum)), 4)

    def test_light_cards_lift_above_the_bar_and_the_track_sits_below_it(self):
        p = T.from_colors(LATTE)
        self.assertGreater(T.luminance(p.card), T.luminance(p.bar))
        self.assertLess(T.luminance(p.track), T.luminance(p.bar))
        self.assertNotEqual(p.card_hi, p.card)

    def test_text_is_readable_on_a_card_in_both_themes(self):
        for colors in (TOKYO, LATTE):
            p = T.from_colors(colors)
            self.assertGreaterEqual(T.contrast(p.text, p.card), 4.5)
            self.assertGreaterEqual(T.contrast(p.on_accent, p.accent), 4.5, colors)

    def test_tokens_follow_the_theme(self):
        a, b = T.from_colors(TOKYO), T.from_colors(LATTE)
        self.assertNotEqual((a.card, a.track, a.on_accent), (b.card, b.track, b.on_accent))

    def test_empty_colours_still_give_every_token(self):
        p = T.from_colors({})
        for name in ("card", "card_hi", "track", "on_accent"):
            self.assertIsInstance(getattr(p, name), int)


class FzfTests(unittest.TestCase):
    def test_args_use_palette(self):
        p = T.from_colors(GRUVBOX)
        args = T.fzf_args(p)
        self.assertTrue(all(a.startswith("--color=") for a in args))
        self.assertIn("--color=bg:#272727", args)
        self.assertIn("--color=hl:#d3869b", args)
        self.assertIn("--color=bg+:" + "#%06x" % p.surface_hi, args)

    def test_cli_reads_get_colors(self):
        import subprocess
        text = "background #272727\nforeground #ebdbb2\ncolor11 #fabc2e\n"
        out = subprocess.run([sys.executable, os.path.join(os.path.dirname(T.__file__), "kittymux_theme.py"), "--fzf"],
                             input=text, capture_output=True, text=True)
        self.assertEqual(out.returncode, 0)
        self.assertIn("--color=bg:#272727", out.stdout.splitlines())

    def test_cli_usage_error(self):
        import subprocess
        out = subprocess.run([sys.executable, os.path.join(os.path.dirname(T.__file__), "kittymux_theme.py")],
                             capture_output=True, text=True)
        self.assertEqual(out.returncode, 2)


class SeparatorShadeTests(unittest.TestCase):
    def lum(self, c):
        return (0.2126 * ((c >> 16) & 255) + 0.7152 * ((c >> 8) & 255) + 0.0722 * (c & 255))

    def test_shade_scale_goes_darker_towards_950(self):
        base = 0x808080
        tones = [self.lum(T.shade(base, n)) for n in (300, 500, 600, 700, 800, 900, 950)]
        self.assertEqual(tones, sorted(tones, reverse=True))
        self.assertEqual(T.shade(base, 500), base)
        self.assertLess(self.lum(T.shade(base, 950)), 0.15 * self.lum(base))

    def test_palette_has_a_700_line_and_a_darker_950_line_for_dark_and_light_themes(self):
        for colors in ({"background": 0x282828, "foreground": 0xEBDBB2}, {"background": 0xFAFAFA, "foreground": 0x202020},
                       {"background": 0x000000, "foreground": 0xFFFFFF}):
            p = T.from_colors(colors)
            self.assertNotEqual(p.sep_700, 0)
            self.assertLess(self.lum(p.sep_950), self.lum(p.sep_700), colors)       # 950 is always the darker of the pair
            self.assertNotEqual(p.sep_700, p.sep_950)

    def test_dark_theme_pair_straddles_the_pane_background(self):
        p = T.from_colors({"background": 0x282828, "foreground": 0xEBDBB2})
        self.assertGreater(self.lum(p.sep_700), self.lum(p.bg))                     # the inner line is visible against the panes
        self.assertLess(self.lum(p.sep_950), self.lum(p.bg))                        # the outer line is a shadow edge


class TextTierTests(unittest.TestCase):
    """The third text tier (faint) must stay readable: Kanagawa's 40 % mix measured 2.97:1 on its own background, so the
    owner's branch names were hard to read (2026-11-13). Tiers rise toward the theme's OWN foreground (its hue is kept)."""
    THEMES = {"kanagawa": (0xDCD7BA, 0x1F1F28), "light": (0x4C4F69, 0xEFF1F5), "gruvbox": (0xEBDBB2, 0x282828), "low-fg": (0x9A9A9A, 0x1E1E1E)}

    def test_faint_and_muted_meet_their_floors_in_every_theme(self):
        for name, (fg, bg) in self.THEMES.items():
            p = T.from_colors({"foreground": fg, "background": bg})
            self.assertGreaterEqual(T.contrast(p.faint, bg), T.FAINT_MIN - 0.01, name)
            self.assertGreaterEqual(T.contrast(p.muted, bg), T.MUTED_MIN - 0.01, name)
            self.assertGreater(T.contrast(p.muted, bg), T.contrast(p.faint, bg), name)       # three steps, still in order
            self.assertGreater(T.contrast(p.text, bg), T.contrast(p.muted, bg), name)

    def test_a_tier_is_a_mix_of_the_themes_own_colours(self):
        fg, bg = self.THEMES["kanagawa"]
        p = T.from_colors({"foreground": fg, "background": bg})
        self.assertIn(p.faint, {T.blend(fg, bg, w / 100) for w in range(0, 101)})


if __name__ == "__main__":
    unittest.main()
