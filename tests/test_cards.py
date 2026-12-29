import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_cards as C
import kittymux_switches as S


class Cards(unittest.TestCase):
    def test_default(self):
        self.assertFalse(S.get("cards").default)

    def test_layout(self):
        for scale in (1, 4 / 3):
            p = lambda n: round(n * scale)
            a = C.card((0, 0, p(400), p(300)), (0, 0, p(800), p(300)), scale)
            b = C.card((p(400), 0, p(800), p(300)), (0, 0, p(800), p(300)), scale)
            self.assertEqual(a[:2], (p(8), p(8)))
            self.assertLessEqual(abs(b[0] - a[2] - p(8)), 1)
            drag, buttons = C.targets(a, scale, True, 40)
            self.assertEqual(len(buttons), 5)
            self.assertEqual(drag[2], buttons[0][1][0])
            self.assertEqual(drag[3] - drag[1], p(36))
            self.assertFalse(C.targets(a, scale, False, 40)[1])

    def test_narrow(self):
        self.assertFalse(C.targets((0, 0, 120, 200), 1, True, 90)[1])
        self.assertEqual(C.targets((0, 0, 120, 200), 1, True, 90)[0], (0, 0, 120, 36))

    def test_missing_library_is_inert(self):
        from tempfile import TemporaryDirectory
        from pathlib import Path
        from unittest.mock import patch
        import kittymux_layout as layout

        with TemporaryDirectory() as d, patch.object(C, "LIB", Path(d) / "missing.so"):
            self.assertFalse(C.available())
            before = layout.gated_conf((0, 51, 1), d, True)
            S.set_switch(d, "cards", True)
            self.assertEqual(before, layout.gated_conf((0, 51, 1), d, True))

    def test_padding_and_compensatory_pixels(self):
        from collections import namedtuple

        E = namedtuple("Edges", "left top right bottom", defaults=[0] * 4)
        G = namedtuple("Geometry", "left top right bottom xnum ynum spaces compensatory")
        g = G(17, 16, 481, 386, 58, 18, E(17, 16, 19, 14), E(2, 3, 4, 1))
        for pad, x, y in [((11, 8, 11, 8), 18, 46), ((31, 58, 32, 24), 39, 66)]:
            result = C.reshape(g, (0, 0, 500, 400), 1, pad, (8, 18))
            self.assertEqual((result.left, result.top), (x, y))
            self.assertEqual(result.bottom + result.spaces.bottom, 400)
            self.assertGreaterEqual(result.spaces.right, 8 + pad[2])
        self.assertIsNone(C.reshape(g, (0, 0, 500, 400), 1, (500, 0, 0, 0), (8, 18)))

    def test_foreground_does_not_walk_the_process_table(self):
        from types import SimpleNamespace
        from unittest.mock import patch, mock_open

        child = SimpleNamespace(child_fd=7, argv=["sh"], current_cwd="/", cwd="/")
        with (
            patch.object(os, "tcgetpgrp", return_value=42),
            patch.object(os, "readlink", return_value="/src"),
            patch("builtins.open", mock_open(read_data=b"nvim\0x.py\0")) as read,
        ):
            self.assertEqual(C.foreground(child), (["nvim", "x.py"], "/src"))
            read.assert_called_once_with("/proc/42/cmdline", "rb")
        with patch.object(os, "tcgetpgrp", side_effect=OSError):
            self.assertEqual(C.foreground(child), (["sh"], "/"))

    def test_borders_track_the_theme(self):
        import kittymux_theme as theme

        for bg, fg, accent, quiet, active in [
            (0x0D1117, 0xE6EDF3, 0x4C9DF3, 0x1D2229, 0x454C55),
            (0xFFFFFF, 0x1F2328, 0x0969DA, 0xDCDFE3, 0xA3A9B1),
            (0x777777, 0x797979, 0x757575, None, None),
            (0, 0xFFFFFF, 0xFFFFFF, None, None),
        ]:
            a, b = theme.pane_lines(bg, fg, accent)
            self.assertGreater(theme.contrast(a, bg), theme.contrast(b, bg))
            self.assertGreater(theme.contrast(b, bg), 1.08)
            if active:
                for actual, target in [(a, active), (b, quiet)]:
                    for shift in (0, 8, 16):
                        self.assertLessEqual(abs(((actual >> shift) & 255) - ((target >> shift) & 255)), 1)

    def test_task_titles_and_duplicates(self):
        self.assertEqual(C.agent_title("claude", "Claude Code", "web"), "Claude Code")
        self.assertEqual(C.agent_title("claude", "Claude: Add tests | web", "web"), "Add tests")
        self.assertEqual(C.agent_title("codex", "I'll review this now.", "web"), "Codex")
        panes = [(i, (), False, "Shell", "~/web", "") for i in (5, 9)]
        out = C.disambiguate(panes)
        self.assertNotEqual(out[0][3], out[1][3])
        self.assertEqual(C.disambiguate(panes[:1]), tuple(panes[:1]))
