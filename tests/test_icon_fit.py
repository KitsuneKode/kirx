"""Marks are sized by their visible ink, not by the padding inside their SVG: goose's mark fills 70 % of its square and Go's is a
sliver 38 % tall, so at 12 px they read as smaller than their neighbours. Also: the commands that run a tool get its mark."""
import glob
import os
import sys
import unittest

ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
sys.path.insert(0, os.path.join(ROOT, "python"))
import kittymux_agents as A  # noqa: E402

try:
    import kittymux_deckpx as D  # noqa: E402  (needs cairo, pango, rsvg)
except Exception:  # pragma: no cover
    D = None

ICONS = os.path.join(ROOT, "assets", "icons")


@unittest.skipIf(D is None, "cairo/pango/rsvg not installed")
class InkFit(unittest.TestCase):
    def test_a_padded_mark_grows_to_fill_its_square(self):
        k, cx, cy = D.ink_fit(D.ink_box(os.path.join(ICONS, "goose.svg")))
        self.assertGreater(k, 1.3)

    def test_a_wide_mark_reaches_past_the_box_a_little(self):
        k, _cx, _cy = D.ink_fit(D.ink_box(os.path.join(ICONS, "go.svg")))
        self.assertAlmostEqual(k, D.WIDE_REACH, places=1)

    def test_a_full_mark_is_left_alone_and_nothing_shrinks(self):
        for path in glob.glob(os.path.join(ICONS, "*.svg")):
            k, cx, cy = D.ink_fit(D.ink_box(path))
            self.assertTrue(1.0 <= k <= D.INK_GROW_MAX, path)
            self.assertTrue(0.2 < cx < 0.8 and 0.2 < cy < 0.8, path)
        self.assertEqual(D.ink_fit(D.ink_box(os.path.join(ICONS, "git.svg")))[0], 1.0)

    def test_the_fit_is_pure(self):
        self.assertEqual(D.ink_fit((0.0, 0.0, 1.0, 1.0)), (1.0, 0.5, 0.5))
        self.assertEqual(D.ink_fit((0.25, 0.25, 0.75, 0.75))[0], D.INK_GROW_MAX)


class ToolMarks(unittest.TestCase):
    def test_every_mark_names_a_tool_the_cell_bar_knows_and_a_file_that_exists(self):
        for name, mark in A.TOOL_MARKS.items():
            self.assertIn(name, A.TOOLS, name)
            self.assertTrue(os.path.exists(os.path.join(ICONS, mark + ".svg")), mark)

    def test_the_runners_of_a_tool_wear_its_mark(self):
        for cmd, mark in (("bunx", "bun"), ("uvx", "python"), ("pytest", "python"), ("pip", "python"),
                          ("kubectx", "kubernetes"), ("kubens", "kubernetes"), ("stern", "kubernetes"),
                          ("docker-compose", "docker")):
            self.assertEqual(A.TOOL_MARKS.get(cmd), mark, cmd)

    def test_a_usage_provider_named_like_an_agent_gets_that_agents_mark(self):
        self.assertEqual(A.brand_of("Codex"), "openai")        # the Usage card looked for codex.svg and drew no logo


if __name__ == "__main__":
    unittest.main()
