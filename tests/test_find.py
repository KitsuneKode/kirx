import os
import sys
import unittest
from types import SimpleNamespace

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_find as F


class Line(str):
    def last_char_has_wrapped_flag(self):
        return self.endswith("界")


def pane(*rows, alt=False, history=()):
    buf = SimpleNamespace(count=len(history), line=lambda i: Line(history[-1-i]))
    screen = SimpleNamespace(lines=len(rows), columns=80, scrolled_by=0, historybuf=buf,
                             line=lambda i: Line(rows[i]), is_main_linebuf=lambda: not alt)
    return SimpleNamespace(screen=screen, id=1, tab_id=2)


class Find(unittest.TestCase):
    def test_literal_smart_case_and_counts(self):
        page = F.Page(pane("A.[* a.[* A1", "Αα"))
        self.assertEqual(list(page.matches("a.[*")), [0, 5])
        self.assertEqual(list(page.matches("A.[*")), [0])
        self.assertEqual(len(list(page.matches("α"))), 2)
        self.assertEqual(list(page.matches("")), [])
        self.assertEqual(list(page.matches(".*")), [])

    def test_soft_wrap_across_history_boundary_but_not_newlines(self):
        page = F.Page(pane("e\u0301nd", "next", history=["old", "a界"]))
        pos, = page.matches("界e\u0301")
        self.assertEqual(page.row(pos), -1)
        self.assertEqual(page.row(pos + 2), 0)
        self.assertEqual(list(page.matches("ndnext")), [])
        self.assertEqual(page.snippet(pos, 20), ("a", "界e\u0301nd"))

    def test_alt_ignores_history_and_limits_are_explicit(self):
        self.assertFalse(list(F.Page(pane("editor", alt=True, history=["shell"])).matches("shell")))
        page = F.Page(pane("x" * 300))
        hits, more = F.search([page], "x")
        self.assertEqual((len(hits), more), (200, True))
        self.assertEqual(F.search([page], "y"), ([], False))
        small = F.Page(pane("last", history=["first", "second"]), rows=2)
        self.assertTrue(small.partial)
        self.assertEqual(small.row(next(small.matches("second"))), -1)

    def test_one_noisy_pane_cannot_hide_the_other_tabs(self):
        first = F.Page(pane("x" * 300))
        other = F.Page(pane("xx"))
        hits, more = F.search([first, other], "x")
        self.assertTrue(more)
        self.assertEqual(len(hits), 200)
        self.assertEqual(hits[-2:], [(other, 0), (other, 1)])
        self.assertEqual(hits[0], (first, 0))
        self.assertEqual(hits[-3], (first, 197))

    def test_jump_checks_the_live_line(self):
        win = pane("last", history=["first", "second"])
        page = F.Page(win)
        pos, = page.matches("first")
        self.assertEqual(page.locate(win, pos), -2)
        self.assertEqual(page.locate(pane("new", history=["first", "second", "last"]), pos), -3)
        self.assertIsNone(page.locate(pane("other"), pos))
        self.assertIsNone(page.locate(pane("first", alt=True), pos))

    def test_find_replaces_kitty_search_and_leaves_function_keys_alone(self):
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        keys = (root / "kittymux-keys.conf.tpl").read_text()
        self.assertIn("map ctrl+shift+slash kitten @KITTYMUX_HOME@/python/find-kit.py", keys)
        self.assertIn("cmdline:find-input.py ctrl+shift+slash close_window", keys)
        self.assertNotIn("map f3 ", keys)
        self.assertNotIn("kirX-Find", (root / "python/find-input.py").read_text())

    def test_drawn_field_and_grouped_results_fit(self):
        try:
            import kittymux_findpx as P
        except ImportError as e:
            if e.name and e.name.startswith("kittymux"):
                raise
            self.skipTest(str(e))
        import kittymux_theme as T
        for scale in (1, 1.375):
            for width in (290, 720):
                p = T.from_colors({})
                for scope in (0, 1, 2):
                    picture = P.render(p, width, 360, scale, "界" * 128, scope, "200 of 200+",
                                       [("Tests", "claude", "run ", "stats", " again", True)], p.accent, p.track)
                    self.assertLessEqual(picture.width, width)
                    self.assertLessEqual(picture.height, 360)
                    self.assertTrue(picture.png.startswith(b"\x89PNG"))
