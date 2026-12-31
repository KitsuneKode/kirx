import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_find as F


class Line(str):
    def last_char_has_wrapped_flag(self):
        return self.endswith("界")


def pane(*rows, alt=False, history=(), room=10_000):
    buf = SimpleNamespace(count=len(history), ynum=room, line=lambda i: Line(history[-1-i]))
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

    def test_jump_follows_a_line_through_a_full_scrollback(self):
        log = [f"line {i}" if i % 7 else "same" for i in range(60)]

        def at(n, rows=None):
            return pane(f"screen {n}", history=log[n:n + 20], room=20)
        page = F.Page(at(0))
        want = {n: pos for n, pos in enumerate(page.matches("same"))}
        for n in (0, 1, 7, 13):
            for i, pos in want.items():                                     # "same" is line 0, 7 and 14
                row = i * 7 - 20 - n
                with self.subTest(new=n, line=i * 7):
                    self.assertEqual(page.locate(at(n), pos), row if row >= -20 else None)
        self.assertIsNone(page.locate(at(30), want[2]))                     # all of it is gone, though "same" is there again
        self.assertIsNone(page.locate(pane("x", history=["same"], room=20), want[2]))        # cleared
        part = F.Page(at(0), rows=8)                                        # only the newest lines were read
        self.assertEqual(part.locate(at(4), next(part.matches("same"))), -6 - 4)

    def test_the_shift_of_equal_lines_is_found_in_one_pass(self):
        n = 40_000
        old = ["x"] * n + ["y"]
        self.assertEqual(F.shift(old, ["z"] + old[:-1]), 1)
        self.assertEqual(F.shift(["x"] * n, ["x"] * n), 0)
        self.assertIsNone(F.shift(["a"], ["b", "c"]))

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

    def test_palette_has_one_find_action_with_live_shortcut(self):
        import kittymux_palette as P
        keys = P.action_keys(fallback_tpl=os.path.join(os.path.dirname(__file__), "..", "kittymux-keys.conf.tpl"))
        rows = [it for it in P.actions() if it["action"]["id"] == "find"]
        self.assertEqual([it["icon"] for it in rows], ["search"])
        self.assertEqual(keys["find"], "ctrl+shift+slash")

    def test_clicks_use_the_painted_rectangles(self):
        bounds = (100, 20, 400, 200)
        hits = [(250, 24, 300, 52, "scope", 1), (105, 78, 395, 106, "result", 7)]
        self.assertEqual(F.click(bounds, hits, 251, 25), ("scope", 1))
        self.assertEqual(F.click(bounds, hits, 277, 105), ("result", 7))
        self.assertIsNone(F.click(bounds, hits, 277, 106))
        self.assertEqual(F.click(bounds, hits, 400, 55), ("close", 0))

    def test_strong_hit_uses_high_contrast_ink(self):
        import kittymux_theme as T
        for bg, fg, strong in ((0x0d1116, 0xdce0e5, 0xffd300), (0xffffff, 0x1f2328, 0xbe9900)):
            p = T.from_colors(dict(background=bg, foreground=fg))
            ink = F.match_ink(p, strong)
            self.assertGreaterEqual(T.contrast(ink, strong), 4.5)
            self.assertEqual(ink, min((bg, fg), key=T.luminance))

    def test_edit_strip_matches_a_fresh_frame_and_omits_the_switch(self):
        try:
            from PIL import Image
            import kittymux_findpx as px
        except (ImportError, ValueError) as e:
            self.skipTest(str(e))
        import io
        import kittymux_theme as theme
        for scale in (1, 1.25):
            for bg, fg in ((0x0d1116, 0xdce0e5), (0xffffff, 0x1f2328)):
                pal = theme.from_colors({"background": bg, "foreground": fg})
                def render(query, count, edit=False):
                    pic = px.render(pal, 640, 480, scale, query, 1, count, [], pal.accent, pal.track, edit_only=edit)
                    return pic, Image.open(io.BytesIO(pic.png)).convert("RGBA")
                original, image = render("long old text", "No match")
                strip, replacement = render("stats", "2 of 5", True)
                _, fresh = render("stats", "2 of 5")
                image.paste(replacement, strip.offset)
                self.assertEqual(image.tobytes(), fresh.tobytes())
                self.assertLess(len(strip.png), len(original.png))
                self.assertEqual([t[-1] for t in original.hits], [0, 1, 2])

    def test_all_tiles_and_match_text_are_visible(self):
        try:
            from PIL import Image
            import kittymux_findpx as px
        except (ImportError, ValueError) as e:
            self.skipTest(str(e))
        import io
        import kittymux_theme as theme
        for bg, fg, strong in ((0x0d1116, 0xdce0e5, 0xffd300), (0xffffff, 0x1f2328, 0xbe9900)):
            p = theme.from_colors({"background": bg, "foreground": fg})
            rows = [("Results", "claude", "", "", "", False), ("", "", "", "MMMM", "", True)]
            pic = px.render(p, 600, 400, 1, "M", 2, "1 of 1", rows, strong, p.track)
            img = Image.open(io.BytesIO(pic.png)).convert("RGB")
            self.assertTrue(any(r > 180 and r > g + 60 and g > b + 20
                                for _, (r, g, b) in img.crop((18, 46, 38, 66)).getcolors(400)))
            ink = F.match_ink(p, strong)
            self.assertGreaterEqual(theme.contrast(ink, strong), 4.5)
            # Thin strokes may never reach the full ink, so ask what a reader needs: letters that stand out, inside the highlight only.

            def letters(img):
                box = Image.new("1", img.size)
                box.putdata([c == tuple(strong.to_bytes(3, "big")) for c in img.getdata()])
                x0, y0, x1, y1 = box.getbbox()
                inside = img.crop((x0 + 3, y0 + 3, x1 - 3, y1 - 3)).getcolors(1 << 16)
                return max(theme.contrast(int.from_bytes(bytes(c), "big"), strong) for _, c in inside)
            self.assertGreaterEqual(letters(img), 4.5)
            faint = theme.blend(ink, strong, .2)
            with patch.object(px.F, "match_ink", return_value=faint):         # the control: letters nobody can read
                pic = px.render(p, 600, 400, 1, "M", 2, "1 of 1", rows, strong, p.track)
            self.assertLess(letters(Image.open(io.BytesIO(pic.png)).convert("RGB")), 4.5)

    def test_the_light_shadow_is_softer_than_the_border(self):
        # Six dark rings added up to a thick grey frame around the panel on a white ground.
        try:
            from PIL import Image
            import kittymux_findpx as px
        except (ImportError, ValueError) as e:
            self.skipTest(str(e))
        import io
        import kittymux_theme as theme
        p = theme.from_colors({"background": 0xffffff, "foreground": 0x1f2328})
        pic = px.render(p, 600, 400, 1, "M", 2, "1 of 1", [("", "", "", "M", "", True)], p.accent, p.track)
        img = Image.open(io.BytesIO(pic.png)).convert("L")
        shadow, border = (img.getpixel((x, pic.height // 2)) for x in (px.SHADOW - 1, px.SHADOW))
        self.assertGreater(shadow, border + 15)
        self.assertLess(shadow, 255)
