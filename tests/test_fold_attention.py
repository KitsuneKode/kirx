"""Folding a group must preserve the information needed to draw attention."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_groups as G
import kittymux_pxbar as px


class FoldAttention(unittest.TestCase):
    def test_fold_counts_only_unmuted_requests_and_failures(self):
        group = G.Group("web", "", tuple(G.Row(i, "task", "web", state=state, muted=i == 4)
                                         for i, state in enumerate(("waiting", "limited", "error", "working", "waiting"))))
        folded = group.fold()
        self.assertEqual((folded.rows, folded.hidden, folded.members), ((), 5, (0, 1, 2, 3, 4)))
        self.assertEqual((folded.needs, folded.failed), (2, 1))
        self.assertEqual(G.needs_you([group]), G.needs_you([folded]))
        self.assertEqual(G.needs_you([folded]), 2)

    def test_reload_discards_geometry_but_only_window_death_discards_preferences(self):
        from unittest.mock import patch
        with patch.object(px._S, "view", {}), patch.object(px._S, "windows", {}), patch.object(px._S, "folds", {}, create=True):
            px._S.view[8] = {"start": 8}
            px.fold_project(8, "web", True)
            px.clear(8)
            self.assertNotIn(8, px._S.view)
            self.assertEqual(px.folds(8, "project"), {"web"})
            self.assertFalse(px.folds(8, "activity"))
            px.prune({})
            self.assertFalse(px.folds(8, "project"))

    def test_a_request_and_a_failure_differ_without_their_colours(self):
        import dataclasses
        from tests.test_barpx import B, decode_png, pal
        if B is None:
            self.skipTest("needs the pixel renderer")
        one_ink = dataclasses.replace(pal(), accent=pal().alert)
        for width in (48, 72, 240):
            with self.subTest(width=width):
                seen = []
                for state in ("waiting", "error"):
                    group = G.Group("web", "", (G.Row(1, "test", "web", state=state),)).fold()
                    pic = B.render([group], one_ink, width=width, height=320)
                    hit = next(h for h in pic.hits if h.kind == "group")
                    _, _, px_ = decode_png(pic.png)
                    seen.append((px_[:B.HEADER_H], px_[hit.y0:hit.y1]))
                self.assertNotEqual(seen[0][0], seen[1][0], "the header")
                self.assertNotEqual(seen[0][1], seen[1][1], "the folded project")

    def test_attention_ink_in_header_and_fold_at_both_widths(self):
        from tests.test_barpx import B, decode_png, pal
        if B is None:
            self.skipTest("needs the pixel renderer")
        for width in (48, 72, 240):
            for state in ("waiting", "error", "working"):
                with self.subTest(width=width, state=state):
                    group = G.Group("web", "", (G.Row(1, "test", "web", state=state),)).fold()
                    pic = B.render([group], pal(), width=width, height=320, activity=True)
                    hit = next(h for h in pic.hits if h.kind == "group")
                    _, _, pixels = decode_png(pic.png)

                    def ink(color, first, last):
                        rgb = color >> 16, (color >> 8) & 255, color & 255
                        return any(sum(abs(a-b) for a, b in zip(p[:3], rgb)) < 70
                                   for line in pixels[first:last] for p in line[1:])

                    for color, wanted in ((pal().accent, state == "waiting"), (pal().alert, state == "error")):
                        self.assertEqual(ink(color, 0, B.HEADER_H), wanted)
                        self.assertEqual(ink(color, hit.y0, hit.y1), wanted)
