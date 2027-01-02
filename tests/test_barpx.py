import io
import struct
import sys
import unittest
from unittest.mock import patch
from dataclasses import replace
import zlib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
try:
    import kittymux_rail as rail
    import kittymux_barpx as B  # noqa: E402
    import kittymux_groups as G  # noqa: E402
    import kittymux_theme as th  # noqa: E402
except (ImportError, ValueError) as e:      # cairo / pango / rsvg missing: the renderer is optional
    B = None
    _why = str(e)

PAL = None


def pal():
    global PAL
    if PAL is None:
        c = {"background": 0x1F1F28, "foreground": 0xDCD7BA}
        for i, v in enumerate([0x16161D, 0xC34043, 0x76946A, 0xC0A36E, 0x7E9CD8, 0x957FB8, 0x6A9589, 0xC8C093,
                               0x727169, 0xE82424, 0x98BB6C, 0xE6C384, 0x7FB4CA, 0x938AA9, 0x7AA89F, 0xDCD7BA]):
            c[f"color{i}"] = v
        PAL = th.from_colors(c)
    return PAL


def decode_png(data: bytes):
    """(width, height, rows of (r, g, b, a)) for the 8-bit RGBA PNGs cairo writes; no PIL needed."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    pos, idat, w, h, bpp = 8, b"", 0, 0, 4
    while pos < len(data):
        n, kind = struct.unpack(">I4s", data[pos:pos + 8])
        body = data[pos + 8:pos + 8 + n]
        if kind == b"IHDR":
            w, h, depth, ctype = struct.unpack(">IIBB", body[:10])
            assert (depth, ctype) in ((8, 6), (8, 2)), (depth, ctype)
            bpp = 4 if ctype == 6 else 3
        elif kind == b"IDAT":
            idat += body
        pos += 12 + n
    raw, rows, prev, stride = zlib.decompress(idat), [], bytearray(w * bpp), w * bpp
    for y in range(h):
        f, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1:(y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b, c = prev[i], prev[i - bpp] if i >= bpp else 0
            if f == 1:
                line[i] = (line[i] + a) & 255
            elif f == 2:
                line[i] = (line[i] + b) & 255
            elif f == 3:
                line[i] = (line[i] + (a + b) // 2) & 255
            elif f == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 255
        rows.append([tuple(line[x * bpp:x * bpp + bpp]) + ((255,) if bpp == 3 else ()) for x in range(w)])
        prev = line
    return w, h, rows


def session():
    rows = [
        G.Row(1, "Review findings", "rice", branch="feat/x", state="waiting", mark="claude", tint=0xD97757,
              meta="Allow edit to Notifs.qml?", meta_tone="waiting"),
        G.Row(2, "Notch alerts", "rice", branch="feat/x", state="working", mark="claude", tint=0xD97757),
        G.Row(3, "notes.md", "rice", branch="feat/x", mark="neovim"),
        G.Row(4, "Bar redesign", "kittymux", state="working", active=True, mark="claude", tint=0xD97757),
        G.Row(5, "zsh", "home", path="~/Projects"),
    ]
    return G.group(rows)


@unittest.skipIf(B is None, "cairo/pango/rsvg not available")
class BarImageTest(unittest.TestCase):
    def setUp(self):
        self.out = B.render(session(), pal(), width=268, height=400)
        self.w, self.h, self.px = decode_png(self.out.png)

    def test_the_picture_has_the_size_asked_for(self):
        self.assertEqual((self.w, self.h), (268, 400))

    def test_one_hit_band_per_tab_in_order_without_overlap(self):
        tabs = [hb for hb in self.out.hits if hb.kind == "tab"]
        self.assertEqual([hb.tab_id for hb in tabs], [1, 2, 3, 4, 5])
        for a, b in zip(tabs, tabs[1:]):
            self.assertLessEqual(a.y1, b.y0)
        self.assertTrue(all(hb.y1 > hb.y0 for hb in tabs))

    def test_the_active_row_is_lighter_than_the_bar(self):
        hb = next(h for h in self.out.hits if h.kind == "tab" and h.tab_id == 4)
        y, x = (hb.y0 + hb.y1) // 2, self.w - 40
        self.assertGreater(sum(self.px[y][x][:3]), sum(self.px[2][self.w // 2][:3]))

    def test_a_needs_you_row_ends_in_a_dot_in_the_accent(self):
        hb = next(h for h in self.out.hits if h.kind == "tab" and h.tab_id == 1)
        band = [self.px[y][x] for y in range(hb.y0, hb.y1) for x in range(self.w - 60, self.w - 8)]
        w = pal().accent
        target = ((w >> 16) & 255, (w >> 8) & 255, w & 255)
        self.assertTrue(any(sum(abs(a - b) for a, b in zip(p[:3], target)) < 60 for p in band))

    def test_scale_two_doubles_the_pixels_and_the_bands(self):
        out2 = B.render(session(), pal(), width=268, height=400, scale=2)
        self.assertEqual(decode_png(out2.png)[:2], (536, 800))
        t1 = [h for h in self.out.hits if h.kind == "tab"]
        t2 = [h for h in out2.hits if h.kind == "tab"]
        self.assertEqual([h.y0 * 2 for h in t1], [h.y0 for h in t2])

    def test_the_rail_keeps_one_band_per_tab_and_its_row_map(self):
        out = B.render(session(), pal(), width=90, height=480)
        w, h, px = decode_png(out.png)
        tabs = [hb for hb in out.hits if hb.kind == "tab"]
        self.assertEqual([hb.tab_id for hb in tabs], [1, 2, 3, 4, 5])
        marks = [px[(hb.y0 + hb.y1) // 2][0][:3] for hb in tabs]
        self.assertTrue(all(a != b for a, b in zip(marks, marks[1:])))

    def test_rendering_the_same_model_twice_gives_the_same_bytes(self):
        again = B.render(session(), pal(), width=268, height=400)
        self.assertEqual(again.png, self.out.png)



@unittest.skipIf(B is None, "cairo/pango/rsvg not installed")
class DrawnTest(unittest.TestCase):
    """kittymux_groups.drawn leaves out what a picture does not show, so a change there draws nothing new. Every order and
    width must look the same with and without it."""
    def rows(self, **over):
        states = ("working", "waiting", "limited", "error", "done", "idle", "", "unread")
        return [G.Row(**{**dict(tab_id=i, title=f"Task {i}", project="web", state=s, active=i == 1, mark="claude", tint=0xD97757,
                                meta="Reading part 1", meta_tone="working", age="5m", path="src", progress=(1, 40), muted=i == 9), **over})
                for i, s in enumerate(states + ("waiting",), 1)]

    def test_the_picture_is_the_same_without_what_it_does_not_show(self):
        for activity in (False, True):
            groups = (G.by_activity if activity else G.group)(self.rows())
            for width in (300, 90):
                with self.subTest(activity=activity, width=width):
                    full, less = (B.render(g, pal(), width, 900, activity=activity)
                                  for g in (groups, G.drawn(groups, activity=activity, rail=width < B.RAIL_MAX)))
                    self.assertEqual(full, less)

    def test_a_step_or_an_age_is_news_only_where_it_shows(self):
        before, aged = self.rows(), self.rows(age="6m")
        step = list(before)
        step[0] = replace(step[0], meta="Reading part 2")
        # Age alone never wakes a project-order or rail redraw; only activity view redraws for age.
        for kw, same in (({}, True), (dict(rail=True), True), (dict(activity=True, rail=True), True), (dict(activity=True), False)):
            with self.subTest(kind="age", **kw):
                self.assertEqual(G.drawn(G.group(before), **kw) == G.drawn(G.group(aged), **kw), same)
        # Working step changes are drawn in both full orders, never on the rail.
        for kw, same in (({}, False), (dict(rail=True), True), (dict(activity=True, rail=True), True), (dict(activity=True), False)):
            with self.subTest(kind="step", **kw):
                self.assertEqual(G.drawn(G.group(before), **kw) == G.drawn(G.group(step), **kw), same)
        count = [replace(r, title=f"{r.title} 7%", path="lib", progress=(1, 7)) for r in before]
        for kw in ({}, dict(activity=True), dict(rail=True), dict(activity=True, rail=True)):       # the compact bar has no room for them
            self.assertEqual(G.drawn(G.group(before), **kw) == G.drawn(G.group(count), **kw), "rail" in kw, kw)
        asked = [replace(r, meta="Which plan?") if r.state == "waiting" and not r.muted else r for r in before]
        self.assertNotEqual(G.drawn(G.group(before)), G.drawn(G.group(asked)))       # a question is drawn in every full bar


@unittest.skipIf(B is None, "cairo/pango/rsvg not installed")
class ViewportTest(unittest.TestCase):
    """More tabs than fit: every drawn tab keeps its band, the rest are counted in a band you can click, and `start` scrolls."""
    @staticmethod
    def many(n=40):
        return G.group([G.Row(tab_id=i, title=f"tab {i}", project="dots") for i in range(1, n + 1)], collapse_after=99)

    def test_tabs_that_do_not_fit_are_counted_below(self):
        out = B.render(self.many(), pal(), width=268, height=400)
        tabs = [h for h in out.hits if h.kind == "tab"]
        self.assertEqual((out.start, out.shown, out.total), (0, len(tabs), 40))
        self.assertLess(out.shown, 40)
        self.assertEqual([h.tab_id for h in tabs], list(range(1, out.shown + 1)))
        self.assertEqual([h.kind for h in out.hits if h.kind in ("up", "down")], ["down"])
        down = next(h for h in out.hits if h.kind == "down")
        self.assertGreaterEqual(down.y0, tabs[-1].y1)

    def test_start_scrolls_the_tabs_and_shows_what_is_above(self):
        out = B.render(self.many(), pal(), width=268, height=400, start=30)
        tabs = [h.tab_id for h in out.hits if h.kind == "tab"]
        self.assertEqual(tabs[0], 31)
        self.assertEqual(out.start, 30)
        self.assertIn("up", [h.kind for h in out.hits])

    def test_everything_that_fits_has_no_more_bands(self):
        out = B.render(self.many(5), pal(), width=268, height=400)
        self.assertEqual((out.shown, out.total), (5, 5))
        self.assertFalse([h for h in out.hits if h.kind in ("up", "down")])

    def test_the_rail_scrolls_too(self):
        out = B.render(self.many(), pal(), width=90, height=400, start=10)
        tabs = [h.tab_id for h in out.hits if h.kind == "tab"]
        self.assertEqual(tabs[0], 11)
        self.assertEqual({h.kind for h in out.hits} & {"up", "down"}, {"up", "down"})

    def test_a_short_rail_always_shows_a_tab_on_every_page(self):
        for height in range(160, 300):
            for start in (0, 1, 2):
                out = B.render(self.many(3), pal(), width=90, height=height, start=start)
                self.assertTrue([h for h in out.hits if h.kind == "tab"], (height, start))
                if height < 200:
                    continue                                  # too low for one more button whatever is left out
                out = B.render(self.many(3), pal(), width=90, height=height, start=start, closed="tab")
                hits = sorted((h for h in out.hits if h.kind != "header"), key=lambda h: h.y0)
                self.assertTrue([h for h in hits if h.kind == "tab"], (height, start, "closed"))
                self.assertEqual(len([h for h in hits if h.project == "undo"]), 1)
                self.assertTrue(all(a.y1 <= b.y0 for a, b in zip(hits, hits[1:])), (height, start, hits))

    def test_column_zero_ends_in_a_scale_run_of_eight_device_px_per_unit(self):
        for scale in (1, 2):
            out = B.render(self.many(3), pal(), width=268, height=200, scale=scale)
            w, h, px = decode_png(out.png)
            col = [px[y][0][:3] for y in range(h)]
            run = col[h - 3]
            n = 0
            while col[h - 3 - n] == run:
                n += 1
            self.assertEqual(n, 8 * scale)
            self.assertNotEqual(run, col[h - 1])




@unittest.skipIf(B is None, "cairo/pango/rsvg not installed")
class ControlsTest(unittest.TestCase):
    """The header's three marks: hide, search, activity. Each is a control with its own x range; there is no footer."""
    def acts(self, out):
        return {h.project: h for h in out.hits if h.kind == "act"}

    def test_the_header_has_hide_search_and_activity_and_nothing_sits_below_the_tabs(self):
        out = B.render(session(), pal(), width=268, height=400)
        a = self.acts(out)
        self.assertEqual(set(a), {"collapse", "search", "activity"})
        self.assertLess(a["collapse"].x1, a["search"].x0)
        self.assertLessEqual(a["search"].x1, a["activity"].x0 + 4)
        self.assertTrue(all(h.y1 <= B.HEADER_H for h in a.values()))

    def test_a_dot_on_the_activity_mark_says_that_something_needs_you(self):
        def accents(rows):
            _, _, px = decode_png(B.render(G.group(rows), pal(), width=268, height=200).png)
            c = pal().accent
            t = ((c >> 16) & 255, (c >> 8) & 255, c & 255)
            return sum(1 for y in range(B.HEADER_H) for x in range(1, 268) if sum(abs(a - b) for a, b in zip(px[y][x][:3], t)) < 30)
        self.assertGreater(accents([G.Row(1, "a", "p", state="waiting")]), 0)
        self.assertEqual(accents([G.Row(1, "a", "p", state="working"), G.Row(2, "b", "p", state="done")]), 0)

    def test_the_rail_s_header_opens_the_bar_again(self):
        out = B.render(session(), pal(), width=90, height=480)
        acts = self.acts(out)
        self.assertEqual(set(acts), {"collapse", "search", "activity", "new"})
        top = acts.pop("collapse")
        self.assertEqual((top.x0, top.x1, top.y0, top.y1), (0, 90, 0, B.HEADER_H))
        wide = self.acts(B.render(session(), pal(), width=268, height=480))["collapse"]
        self.assertGreaterEqual(wide.x0, top.x0)                  # a second click in the same place hits it again
        self.assertLessEqual(wide.x1, top.x1)
        for h in acts.values():
            self.assertEqual((h.x0 + h.x1, h.x1 - h.x0, h.y1 - h.y0), (90, 28, 28))
        self.assertGreater(acts["search"].y0, 360)

    def test_attention_keeps_project_rows_in_place(self):
        def bands(state):
            rows = [G.Row(1, "Work", "web", state=state, meta="Run tests?"), G.Row(2, "Next", "web")]
            return B.render(G.group(rows), pal(), 260, 500).hits
        base = bands("idle")
        for state in ("working", "waiting", "limited", "error", "done"):
            self.assertEqual(bands(state), base, state)

    def test_waiting_question_gets_second_line_at_240px_cut_at_end(self):
        rows = [
            G.Row(1, "Review findings", "rice", branch="feat/x", state="waiting", mark="claude",
                  meta="Allow edit to Notifs.qml?", meta_tone="waiting"),
            G.Row(2, "Next tab", "rice", branch="feat/x", state="idle", mark="claude"),
        ]
        calls = []
        with patch.object(B, "_faded", wraps=B._faded) as draw:
            pic = B.render(G.group(rows), pal(), width=240, height=300)
            calls = [(a[1], a[2], a[3], a[6], kw) for a, kw in draw.call_args_list]
        title_call = next(c for c in calls if c[2] == "Review findings")
        q_call = next(c for c in calls if c[2] == "Allow edit to Notifs.qml?")
        self.assertGreater(q_call[1], title_call[1])          # second line below title
        self.assertEqual(q_call[0], title_call[0])            # aligned with title column
        self.assertGreaterEqual(q_call[3], 150)               # full row width, not squeezed beside title
        self.assertFalse(q_call[4].get("mid", False))         # never cut in the middle
        # Switching to idle must keep both row hit bands identical.
        idle = B.render(G.group([replace(rows[0], state="idle", meta=""), rows[1]]), pal(), width=240, height=300)
        self.assertEqual([h for h in pic.hits if h.kind == "tab"], [h for h in idle.hits if h.kind == "tab"])

    def test_folded_project_is_a_pageable_entry_and_not_a_tab(self):
        groups = [G.Group("quiet", "", (), hidden=12), *session()]
        picture = B.render(groups, pal(), 64, 360)
        fold = next(h for h in picture.hits if h.kind == "group")
        self.assertEqual((fold.project, fold.tab_id), ("quiet", 0))
        following = B.render(groups, pal(), 64, 360, start=1)
        self.assertEqual(next(h.tab_id for h in following.hits if h.kind == "tab"), 1)

    def test_rail_title_changes_leave_pixels_unchanged(self):
        def render(title):
            return B.render(G.group([G.Row(1, title, "web")]), pal(), 48, 510).png
        self.assertEqual(render("Review changes"), render("Fix lint"))

    def test_the_rail_uses_its_width(self):
        self.assertEqual(rail.TILE, 26)
        self.assertIn(rail.ROW, range(38, 41))
        out = B.render(session(), pal(), width=90, height=480)
        tabs = [hb for hb in out.hits if hb.kind == "tab"]
        self.assertTrue(all(hb.y1 - hb.y0 == rail.ROW for hb in tabs))

@unittest.skipIf(B is None, "cairo/pango/rsvg not installed")
class RailTest(unittest.TestCase):
    """Rail tiles, selected surfaces and corner badges."""
    W, H = 82, 400

    def render(self, rows, **kw):
        return B.render(G.group(rows, collapse_after=99), pal(), width=self.W, height=kw.pop("height", self.H), **kw)

    def box(self, out, tab_id):
        hb = next(h for h in out.hits if h.kind == "tab" and h.tab_id == tab_id)
        ty = hb.y0 + rail.PAD
        x0 = round(self.W / 2 - rail.TILE / 2)
        return x0, ty, x0 + rail.TILE, ty + rail.TILE

    def bar(self, px):
        return px[2][self.W // 2][:3]

    def test_only_the_active_row_has_a_tile(self):
        out = self.render([G.Row(1, "a", "p", active=True), G.Row(2, "b", "p", mark="claude", tint=0xD97757)])
        _, _, px = decode_png(out.png)
        bar = self.bar(px)
        for tab_id, filled in ((1, True), (2, False)):
            x0, y0, x1, y1 = self.box(out, tab_id)
            edge = px[(y0 + y1) // 2][x0 - 3][:3]
            self.assertEqual(edge != bar, filled, tab_id)

    def test_brand_tiles_keep_their_own_ground_regardless_of_row_tint(self):
        a = self.render([G.Row(1, "a", "p", mark="claude", tint=0xD97757)])
        b = self.render([G.Row(1, "a", "p", mark="claude", tint=None)])
        self.assertEqual(a.png, b.png)

    def test_state_badge_has_theme_ink_and_a_cutout(self):
        for state in ("waiting", "done", "error", "working"):
            row = G.Row(1, "a", "p", state=state, active=True, mark="claude")
            out = self.render([row])
            with patch.object(rail, "BADGE", 0):
                _, _, control = decode_png(self.render([row]).png)
            _, _, px = decode_png(out.png)
            x0, y0, x1, y1 = self.box(out, 1)
            surface = px[y0 + 10][x0 - 3][:3]
            # Inside the tile's rounded corner, between the mark and the edge of its cutout.
            self.assertEqual(px[y0 + 6][x1 - 3][:3], surface, state)
            self.assertNotEqual(control[y0 + 6][x1 - 3][:3], surface, state)
            dots = [px[y][x][:3] for y in range(y0 - 4, y0 + 10) for x in range(x1 - 10, x1 + 6)]
            tone = {"waiting": pal().waiting, "done": pal().ok, "error": pal().alert, "working": pal().muted}[state]
            t = ((tone >> 16) & 255, (tone >> 8) & 255, tone & 255)
            near = [p for p in dots if sum(abs(a - b) for a, b in zip(p, t)) < 40]
            self.assertTrue(near, state)

    def test_the_shell_prompt_grows_with_the_tile(self):
        # _prompt drew a fixed 20 px glyph whatever the tile
        out = self.render([G.Row(1, "a", "p", active=True)])
        _, _, px = decode_png(out.png)
        x0, y0, x1, y1 = self.box(out, 1)
        fill = px[(y0 + y1) // 2][x0 + 3][:3]
        ink = [x for y in range(y0 + 2, y1 - 2) for x in range(x0 + 2, x1 - 2) if sum(abs(a - b) for a, b in zip(px[y][x][:3], fill)) > 60]
        self.assertGreaterEqual(max(ink) - min(ink), round(.42 * rail.TILE))

    def test_the_rail_uses_the_desktop_face_first(self):
        self.assertTrue(B.UI.startswith("SF Pro Text,"))


@unittest.skipIf(B is None, "cairo/pango/rsvg not installed")
class EndMarksTest(unittest.TestCase):
    def png(self, **kw):
        return B.render(G.group([G.Row(tab_id=1, title="t", project="p", **kw)]), pal(), width=268, height=200).png

    def test_the_age_shows_only_in_the_activity_order(self):
        self.assertEqual(self.png(state="waiting", age="10m"), self.png(state="waiting"))
        g = [G.group([G.Row(tab_id=1, title="t", project="p", state="done", age=age)]) for age in ("3m", "")]
        a, b = (B.render(x, pal(), width=268, height=200, activity=True).png for x in g)
        self.assertNotEqual(a, b)

    def test_an_unread_row_has_a_mark(self):
        self.assertNotEqual(self.png(state="unread"), self.png(state=""))

    def test_a_muted_waiting_row_does_not_count_or_show_the_chip(self):
        g = G.group([G.Row(tab_id=1, title="t", project="p", state="waiting", muted=True)])
        self.assertEqual(G.needs_you(g), 0)
        self.assertNotEqual(self.png(state="waiting", muted=True), self.png(state="waiting"))


@unittest.skipIf(B is None, "cairo/pango/rsvg not available")
class RexBarTests(unittest.TestCase):
    def test_glass_ink_keeps_its_contrast_on_light_and_dark_backdrops(self):
        for background, foreground in ((0x0D1116, 0xDCE0E5), (0xFFFFFF, 0x1F2328)):
            theme = th.from_colors({"background": background, "foreground": foreground})
            ink = th.glass_ink(theme, 0.72)
            for backdrop in (0xFFFFFF, 0):
                surface = th.blend(background, backdrop, 0.72)
                self.assertGreaterEqual(th.contrast(ink.muted, surface), th.MUTED_MIN)
                self.assertGreaterEqual(th.contrast(ink.faint, surface), th.FAINT_MIN)

    def test_glass_background_has_no_second_layer_but_text_and_selection_remain(self):
        pic = B.render(G.group([G.Row(1, "Editor", "web", active=True)]), pal(), 240, 300, alpha=0.72)
        _, _, rows = decode_png(pic.png)
        self.assertEqual(rows[200][90][3], 0)
        hit = next(h for h in pic.hits if h.kind == "tab")
        self.assertGreater(rows[hit.y0 + 10][180][3], 0)
        self.assertTrue(any(px[3] > 235 for line in rows[hit.y0:hit.y1] for px in line[54:120]))

    def test_the_active_row_on_glass_lands_on_its_solid_colour_and_stays_thin(self):
        for bar, dark in ((0x090C10, True), (0xDFDFDF, False)):
            fill, a = B.row_fill(bar, dark, 0.8)
            self.assertLess(a, 0.5)
            for shift in (16, 8, 0):
                over, under, want = (th._lin(c >> shift & 255) for c in (fill, bar, B.surface_bg(bar, dark)))
                self.assertAlmostEqual(over * a + under * (1 - a), want, delta=0.002)
            self.assertEqual(B.row_fill(bar, dark, 1.0), (B.surface_bg(bar, dark), 1.0))

    def test_all_tile_stack_counts_share_one_title_column(self):
        from unittest.mock import patch
        rows = [
            G.Row(1, "Pane one", "web", mark="claude"),
            G.Row(2, "Pane two", "web", mark="claude", stack=("codex",)),
            G.Row(3, "Pane three", "web", mark="claude", stack=("codex", "gemini")),
            G.Row(4, "Pane four", "web", mark="claude", stack=("codex", "gemini", "neovim")),
            G.Row(5, "Pane five", "web", mark="claude", stack=("codex", "gemini", "neovim", "docker")),
        ]
        names = tuple(r.title for r in rows)
        light = th.from_colors({"background": 0xFFFFFF, "foreground": 0x1F2328, "active_border_color": 0x0969DA, "color9": 0xCF222E})
        for theme, p in (("dark", pal()), ("light", light)):
            for scale in (1.0, 4 / 3):
                with self.subTest(theme=theme, scale=scale):
                    with patch.object(B, "_faded", wraps=B._faded) as draw:
                        pic = B.render(G.group(rows), p, 240, 360, scale=scale)
                    xs = [args[1] for args, _kw in draw.call_args_list if args[3] in names]
                    self.assertEqual(xs, [B.TEXT_X] * len(rows))
                    # Verify rendered title ink starts on the same device x across all 5 stack counts,
                    # and stays clear of every tile stack.
                    _, _, px = decode_png(pic.png)
                    bg = px[2][2][:3]
                    x_start = int(round((B.TEXT_X - 4) * scale))
                    x_end = int(round((B.TEXT_X + 24) * scale))
                    first_ink = []
                    for hit in (h for h in pic.hits if h.kind == "tab"):
                        cy = hit.y0 + int(round((B.ROW_PAD + B.LINE / 2) * scale))
                        band = range(max(hit.y0, cy - int(round(6 * scale))), min(hit.y1, cy + int(round(6 * scale))))
                        col = next(x for x in range(x_start, x_end) if any(px[y][x][:3] != bg for y in band))
                        first_ink.append(col)
                    self.assertEqual(len(set(first_ink)), 1, (theme, scale, first_ink))
                    self.assertGreaterEqual(first_ink[0], int(round(B.TEXT_X * scale)) - 1)

    def test_rex_rows_share_bar_layout_without_becoming_kitty_tabs(self):
        from kittymux_rex import Host, Session, Window
        sid = "session:0a1b2c3d-0000-4000-8000-000000000001"
        row = Window("window", "Editor", "web", ("",), "waiting")
        groups = session() + G.rex_groups((Host("local", "laptop", (Session(sid, "calm-otter", 1, 1, "waiting", rows=(row,)),)),))
        self.assertEqual(G.step(groups, 5, 1), 1)
        self.assertEqual(G.needs_you(groups), 1)
        for width in (110, 268):
            pic = B.render(groups, pal(), width=width, height=540)
            hit = next(hit for hit in pic.hits if hit.kind == "rex-session")
            self.assertEqual(hit.rex_session, ("local", sid))
            _, _, rows = decode_png(pic.png)
            self.assertEqual(rows[hit.y0 + 2][0], rows[hit.y0 + 2][1])

    def test_an_offline_row_is_one_fainter_layer_at_every_width(self):
        import dataclasses
        row = G.Row(1, "Editor", "web", active=True, mark="codex", stack=("claude",))
        on = G.Group("web", "", (row,))
        for width in (60, 268):
            with self.subTest(width=width):
                live, off = (decode_png(B.render((g,), pal(), width, 200, alpha=0.85).png)[2]
                             for g in (on, dataclasses.replace(on, offline=True)))
                hit = next(h for h in B.render((on,), pal(), width, 200).hits if h.kind == "tab")
                pairs = {(a[3], b[3]) for x, y in zip(live[hit.y0:hit.y1], off[hit.y0:hit.y1])
                         for a, b in zip(x[2:], y[2:]) if a[3]}
                self.assertTrue(pairs)
                self.assertTrue(all(abs(b - a * B.OFFLINE_ALPHA) <= 2 for a, b in pairs), sorted(pairs)[:9])


    def test_a_long_title_ends_at_the_same_place_from_9_to_100_percent(self):
        # Each digit more pushed the end of the title 7 px to the left.
        ends = []
        for percent in (9, 10, 99, 100):
            row = G.Row(1, "Move the release notes to the new page", "web", mark="claude", progress=("normal", percent))
            with patch.object(B, "_faded", wraps=B._faded) as faded:
                B.render((G.Group("web", "", (row,)),), pal(), 268, 200)
            ends += [call.args[6] for call in faded.call_args_list if call.args[3] == row.title]
        self.assertEqual(len(ends), 4)
        self.assertEqual(len(set(ends)), 1, ends)


@unittest.skipIf(B is None, "cairo or pango missing")
class PngTests(unittest.TestCase):
    def test_our_own_writer_gives_the_same_pixels_as_cairos(self):
        rows = tuple(G.Row(i, f"task {i}", "web", state=s, active=i == 1, mark="claude") for i, s in enumerate(["working", "asking", "", "error"]))
        pic = B.render((G.Group("web", "main", rows),), pal(), 240, 300)
        import cairo
        surf = cairo.ImageSurface.create_from_png(io.BytesIO(pic.png))
        self.assertEqual(decode_png(pic.png), decode_png(B._png(surf)))
        self.assertNotEqual(pic.png, B._png(surf))              # and it was ours that wrote it


if __name__ == "__main__":
    unittest.main()


@unittest.skipIf(B is None, "needs the pixel renderer")
class ActivityRows(unittest.TestCase):
    def test_messages_and_hits_belong_to_individual_panes(self):
        from dataclasses import replace
        rows = [G.Row(1, "長い名前", "web", state="waiting", meta="Can I run the tests? " * 8, pane=4),
                G.Row(1, "work", "web", state="working", meta="Reading", pane=5),
                G.Row(2, "done", "web", state="done", pane=6)]
        cache = {}
        def draw():
            return B.render(G.by_activity(rows), pal(), width=200, height=560, activity=True, row_cache=cache)
        first = draw()
        self.assertEqual([h.pane for h in first.hits if h.kind == "tab"], [4, 5, 6])
        self.assertEqual([h.project for h in first.hits if h.kind == "act"][-1], "read-done")
        rows[1] = replace(rows[1], meta="Writing")
        with patch.object(B, "_draw_row", wraps=B._draw_row) as paint:
            second = draw()
            self.assertEqual(paint.call_count, 1)
        self.assertEqual(first.hits, second.hits)
        self.assertNotEqual(first.png, second.png)
        self.assertEqual(second.png, B.render(G.by_activity(rows), pal(), width=200, height=560, activity=True).png)


@unittest.skipIf(B is None, "needs the pixel renderer")
class ActivityDetail(unittest.TestCase):
    def test_wait_kind_needs_room_and_does_not_cost_a_question_line(self):
        from unittest.mock import Mock
        pt = Mock()
        pt.text_w.side_effect = lambda text, *args, **kw: len(text) * 6
        row = G.Row(1, "test", "app", state="waiting", meta="May I run the tests once more in the other directory?", wait_kind="permission")
        self.assertEqual(len(B._lines(pt, row, True, 110)), 2)
        wide = B._lines(pt, row, True, 185)
        self.assertEqual(len(wide), 3)
        self.assertEqual(wide[0], "Waiting for permission")

    def test_idle_and_plain_rows_in_other_tabs_take_one_line(self):
        rows = [G.Row(1, "app", "web", state="idle", pane=1, age="now"), G.Row(2, "other", "web", state="unread")]
        pic = B.render(G.by_activity(rows), pal(), width=240, height=360, activity=True)
        self.assertEqual([h.y1 - h.y0 for h in pic.hits if h.kind == "tab"], [32, 32])

    def test_project_plain_rows_are_one_line_and_agent_rows_stay_two_lines(self):
        plain = [G.Row(1, "sh", "web", mark="", state=""), G.Row(2, "nvim", "api", mark="neovim", state="unread")]
        agent_states = ("", "idle", "working", "waiting", "limited", "done", "error")
        agents = [G.Row(10 + i, f"Agent {i}", "web", mark="claude", state=s) for i, s in enumerate(agent_states)]
        pic = B.render(G.group(plain + agents), pal(), width=240, height=640)
        heights = {h.tab_id: h.y1 - h.y0 for h in pic.hits if h.kind == "tab"}
        self.assertEqual([heights[1], heights[2]], [32, 32])
        self.assertEqual([heights[10 + i] for i in range(len(agent_states))], [B.PROJECT_ROW_H] * len(agent_states))

    def test_project_second_line_priority_never_repeats_finished(self):
        self.assertEqual(B._project_sub(G.Row(1, "t", "web", mark="claude", state="waiting", meta="Run it?"), ""), ("Run it?", True))
        self.assertEqual(B._project_sub(G.Row(1, "t", "web", mark="claude", state="error", meta="Timed out"), ""), ("Timed out", False))
        self.assertEqual(B._project_sub(G.Row(1, "t", "web", mark="claude", state="working", meta="Editing Pricing.svelte"), ""), ("Editing Pricing.svelte", False))
        self.assertEqual(B._project_sub(G.Row(1, "t", "web", mark="claude", state="done", meta="Wrote 3 entries", age="4m"), ""), ("Wrote 3 entries", False))
        self.assertEqual(B._project_sub(G.Row(1, "t", "web", mark="claude", state="done", meta="", age="4m"), ""), ("4 min ago", False))
        self.assertEqual(B._project_sub(G.Row(1, "t", "web", mark="claude", state="done", branch="feat/ui", path="sub"), "main"), ("feat/ui", False))
        self.assertEqual(B._project_sub(G.Row(1, "t", "web", mark="claude", state="done", path="sub"), "main"), ("sub", False))
        self.assertEqual(B._project_sub(G.Row(1, "t", "web", mark="claude", state="done"), "main"), ("", False))
        self.assertEqual(B._project_sub(G.Row(1, "t", "web", mark="claude", state="working"), "main"), ("Working", False))

    def test_project_and_activity_views_share_one_title_column(self):
        rows = [
            G.Row(1, "Work task", "web", mark="claude", state="working", meta="Editing", pane=1),
            G.Row(2, "Wait task", "api", mark="codex", state="waiting", meta="Run tests?", pane=2),
            G.Row(3, "Split task", "web", mark="claude", stack=("codex", "gemini"), state="done", pane=3),
            G.Row(4, "Plain shell", "web", mark="", state=""),
        ]
        names = {r.title for r in rows}
        for activity, groups in ((False, G.group(rows)), (True, G.by_activity(rows))):
            with patch.object(B, "_faded", wraps=B._faded) as draw:
                B.render(groups, pal(), width=240, height=560, activity=activity)
            xs = [args[1] for args, _kw in draw.call_args_list if args[3] in names]
            self.assertEqual(xs, [B.TEXT_X] * len(rows), activity)
