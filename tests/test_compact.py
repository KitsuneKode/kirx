"""Compact geometry and the preview's event contract without a compositor."""
import os
from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_barwidth as width
import kittymux_peek as peek
import kittymux_pxbar as px
import kittymux_timers as timers


class Sizing(unittest.TestCase):
    def test_uses_whole_cells_including_margins_and_rounds_down_at_cap(self):
        for scale in (1, 4 / 3, 1.5, 2):
            for cell in range(5, 21):
                for margin in (0, 4, 8):
                    actual = width.rail_cells(cell, scale, margin) * cell + margin
                    self.assertLessEqual(actual, 56 * scale)
                    self.assertLess(actual - cell, 48 * scale)
                    if actual < 48 * scale:
                        self.assertGreater(actual + cell, 56 * scale)

    def test_rounding_follows_a_font_or_display_change(self):
        self.assertEqual([width.rail_cells(c, s) for c, s in ((8, 1), (11, 1), (11, 4/3), (10, 4/3))],
                         [6, 5, 6, 7])


    def test_windows_with_different_cells_share_one_count_and_none_gets_too_narrow(self):
        for a in range(5, 31):
            self.assertEqual(width.shared_cells([(a, 1, 0)]), width.rail_cells(a, 1))              # alone it is what it was
            self.assertEqual(width.shared_cells([(a, 1, 0)] * 2), width.rail_cells(a, 1))
            for b in range(5, 31):
                for scale in (1, 4 / 3, 2):
                    n = width.shared_cells([(a, 1, 0), (b, scale, 4)])
                    self.assertEqual(n, width.shared_cells([(b, scale, 4), (a, 1, 0)]))
                    self.assertGreaterEqual(n * a, 37, (a, b))
                    self.assertGreaterEqual(n * b + 4, 37 * scale, (a, b))
        self.assertEqual([width.shared_cells([(9, 1, 0), (b, 1, 0)]) for b in (9, 11, 12, 20)], [6, 5, 5, 5])

    def test_a_skipped_rig_is_no_pass_because_of_an_old_result(self):
        import shutil
        import subprocess
        import tempfile
        rig = os.path.join(os.path.dirname(os.path.abspath(__file__)), "smoke_compact.sh")
        with tempfile.TemporaryDirectory() as tmp:
            tools = os.path.join(tmp, "bin")
            os.mkdir(tools)
            for name, text in (("kitty", "echo 'kitty 0.51.1'"), ("cargo", "exit 0")):
                with open(os.path.join(tools, name), "w") as f:
                    f.write(f"#!/bin/sh\n{text}\n")
                os.chmod(f.name, 0o700)
            for name in ("bash", "dirname", "rm"):
                os.symlink(shutil.which(name), os.path.join(tools, name))
            open(os.path.join(tmp, "compact.ok"), "w").close()
            got = subprocess.run(["bash", rig, tmp], env={"PATH": tools}, capture_output=True, text=True)
            self.assertIn("SKIP: Xvfb", got.stdout)
            self.assertNotEqual(got.returncode, 0)


class Pointer(unittest.TestCase):
    def setUp(self):
        self.state = NS(osw=1, layer=None, timer=None, row=0, pressed=False, ratio=(2, 2), width=96)
        self.fast = NS(get_boss=lambda: NS(tab_for_id=lambda _id: ()), remove_timer=Mock(), GLFW_PRESS=1, GLFW_RELEASE=0)
        rows = [NS(kind="tab", tab_id=i + 1, y0=80*i, y1=80*i+80) for i in range(2)]
        self.enterContext(patch.dict(sys.modules, {"kitty.fast_data_types": self.fast}))
        self.enterContext(patch.object(px._S, "windows", {1: dict(right=96, hits=rows, sig=((), None, 96, 360, 2))}))
        self.enterContext(patch.object(peek._RT, "windows", {1: self.state}))
        self.arm = self.enterContext(patch.object(timers, "add", side_effect=[7, 8]))
        self.show = self.enterContext(patch.object(peek, "show"))

    def move(self, x, y):
        peek.event(self.state, "CursorPos", (x, y))

    def test_only_entering_the_search_button_hints_at_a_card(self):
        px._S.windows[1]["hits"].append(NS(kind="act", project="search", y0=160, y1=200))
        with patch("kittymux_warm.hint") as hint:
            self.move(22, 84)
            self.move(22, 86)
            hint.assert_called_once()
            self.move(60, 84)
            self.move(22, 84)
            self.assertEqual(hint.call_count, 2)

    def test_moving_within_one_row_does_not_restart_dwell(self):
        self.move(22, 15)
        self.move(25, 19)
        self.arm.assert_called_once_with(peek.__name__, "ready", .35, False)
        self.move(25, 45)
        self.fast.remove_timer.assert_called_once_with(7)
        peek.ready(7)
        self.show.assert_not_called()
        peek.ready(8)
        self.show.assert_called_once_with(self.state)
        self.assertIsNone(self.state.timer)

    def test_open_card_changes_rows_with_short_coalesced_timer(self):
        self.state.layer = layer = Mock()
        self.state.row = 1
        self.move(24, 60)
        layer.finish.assert_called_once()
        self.assertEqual(self.state.row, 2)
        self.show.assert_not_called()
        self.arm.assert_called_once_with(peek.__name__, "ready", peek.SWITCH_DELAY, False)
        peek.ready(7)
        self.show.assert_called_once_with(self.state)

    def test_a_new_picture_closes_a_card_only_when_its_own_row_moved(self):
        picture, moved = px._S.windows[1], NS(kind="tab", tab_id=1, y0=80, y1=160)
        for label, change, shows, closes in (
            ("another tab changed", dict(rows={1: "a", 2: "new"}), 0, 0),
            ("its own text changed", dict(rows={1: "b"}), 1, 0),
            ("its row moved", dict(hits=[moved]), 0, 1),
            ("its tab is gone", dict(hits=picture["hits"][1:]), 0, 1),
            ("another theme or size", dict(sig=((), "light", 96, 360, 2)), 0, 1),
        ):
            with self.subTest(label):
                px._S.windows[1] = dict(picture, rows={1: "a", 2: "a"})
                self.state.layer, self.state.row, self.state.timer = layer, _, _ = Mock(), 1, None
                self.state.place, self.state.text, self.state.titles = peek.place(self.state), "a", []
                self.arm.reset_mock(side_effect=True)
                px._S.windows[1].update(change)
                peek.settle(self.state)
                self.assertEqual((self.arm.call_count, layer.finish.call_count), (shows, closes))
                self.assertEqual(bool(self.state.row), not closes)

    def test_a_new_name_of_any_pane_on_the_open_card_is_drawn(self):
        lead, other = NS(title="Fix login", overlay_parent=None), NS(title="\u2802 Run checks", overlay_parent=None)
        self.fast.get_boss = lambda: NS(tab_for_id=lambda _id: [lead, other])
        px._S.windows[1]["rows"] = {1: "a"}
        self.state.layer, self.state.row = layer, _ = Mock(), 1
        self.state.place, self.state.text, self.state.titles = peek.place(self.state), "a", ["Fix login", "Run checks"]
        other.title = "\u2810 Run checks"                # only its spinner moved
        peek.settle(self.state)
        self.arm.assert_not_called()
        other.title = "\u2810 Write the docs"            # a pane behind the first: the row in the bar says nothing about it
        peek.settle(self.state)
        self.assertEqual((self.arm.call_count, layer.finish.call_count), (1, 0))

    def test_fast_sweep_over_20_rows_leaves_at_most_one_preview_and_all_dismissals_clear_it(self):
        rows = [NS(kind="tab", tab_id=i + 1, y0=40 * i, y1=40 * (i + 1)) for i in range(20)]
        self.state.ratio = (1, 1)
        self.state.width = 48
        px._S.windows[1] = dict(right=48, hits=rows, sig=((), None, 48, 900, 1.0))
        tids = iter(range(100, 200))
        self.arm.side_effect = lambda *a, **k: next(tids)
        # Sweep fast over 20 rows while a preview is already open
        first_layer = Mock()
        self.state.layer = first_layer
        self.state.row = 1
        for i in range(1, 20):
            self.move(24, 40 * i + 20)
        first_layer.finish.assert_called_once()
        self.show.assert_not_called()
        self.assertEqual(self.state.row, 20)
        self.assertIsNotNone(self.state.timer)
        # Stopping lets exactly one preview open
        peek.ready(self.state.timer)
        self.show.assert_called_once_with(self.state)
        # Every dismissal event clears any open preview or pending timer
        for label, act in (
            ("leave", lambda: peek.event(self.state, "CursorEnter", (0,))),
            ("outside", lambda: self.move(60, 20)),
            ("click", lambda: peek.event(self.state, "MouseButton", (0, 1, 0))),
            ("scroll", lambda: peek.event(self.state, "Scroll", (0,))),
            ("focus", lambda: peek.event(self.state, "WindowFocus", (0,))),
            ("tab-close", lambda: peek.cancel()),
        ):
            with self.subTest(event=label):
                layer = Mock()
                self.state.layer = layer
                self.state.row = 3
                self.state.timer = 999
                self.state.focused = True
                self.state.pressed = 0
                act()
                layer.finish.assert_called_once()
                self.assertIsNone(self.state.layer)
                self.assertIsNone(self.state.timer)
                self.assertEqual(self.state.row, 0)
        # While unfocused, moving the pointer never arms a preview
        peek.event(self.state, "WindowFocus", (0,))
        armed_before = self.arm.call_count
        self.move(24, 20)
        self.assertEqual(self.arm.call_count, armed_before)
        self.assertEqual(self.state.row, 0)
        # Regaining focus allows hover again
        peek.event(self.state, "WindowFocus", (1,))
        self.move(24, 20)
        self.assertEqual(self.arm.call_count, armed_before + 1)

    def test_drag_never_opens_a_card_and_leaving_cancels_a_pending_one(self):
        self.move(24, 10)
        self.move(49, 10)
        self.fast.remove_timer.assert_called_once_with(7)
        peek.event(self.state, "MouseButton", (0, 1, 0))
        self.move(24, 60)
        peek.event(self.state, "MouseButton", (0, 0, 0))
        peek.ready(7)
        self.assertEqual(self.arm.call_count, 1)
        self.show.assert_not_called()

    def test_drop_spans_are_absolute_even_on_a_fresh_tab_bar(self):
        bar = NS(is_vertical=True, os_window_id=1, window_geometry=NS(top=9))
        self.assertEqual(px.drop_spans(bar, 95, 0, []), (95, [(1, 0, 80), (2, 80, 160)]))

    def test_the_cross_covers_the_corner_and_leaves_the_middle_of_the_row(self):
        with patch.object(px, "cross_shown", return_value=True):
            for x in range(52, 92):
                for y in range(40):
                    self.assertEqual(px.close_hit(1, x, y), (1, 1, 0))
            for x, y in [(48, 12), (52, 40), (92, 20)]:
                self.assertEqual(px.close_hit(1, x, y), 0)


class ToggleSinglePass(unittest.TestCase):
    def test_apply_width_to_compact_sets_options_once_and_relayouts_each_tab_once(self):
        import kittymux_layout as L
        opts = NS(tab_title_max_length=20, tab_bar_min_tabs=2, tab_bar_edge=1,
                  tab_bar_style="custom", tab_separator=" ")
        calls = {"set_options": 0, "relayout": 0, "update": 0}
        tab1 = NS(id=1, relayout=lambda: calls.__setitem__("relayout", calls["relayout"] + 1))
        tab2 = NS(id=2, relayout=lambda: calls.__setitem__("relayout", calls["relayout"] + 1))
        bar_rect = NS(width=224)

        def set_opts(o, *a):
            calls["set_options"] += 1
            opts.tab_title_max_length = o.tab_title_max_length
            if o.tab_bar_style == "separator":
                bar_rect.width = (len(o.tab_separator) + 2) * 8
            else:
                bar_rect.width = (o.tab_title_max_length + 8) * 8

        draw_data = NS(max_tab_title_length=20, _replace=lambda **kw: NS(max_tab_title_length=kw["max_tab_title_length"]))

        class FakeTM:
            os_window_id = 1
            tab_bar = NS(draw_data=draw_data)
            active_tab = tab1
            _kirx_owner = None
            def __iter__(self): return iter((tab1, tab2))
            def layout_tab_bar(self): width.fit_rail(self)
            def update_tab_bar_data(self): calls["update"] += 1

        tm = FakeTM()
        boss = NS(args=NS(debug_rendering=False, debug_font_fallback=False), all_tab_managers=[tm])
        fdt = NS(
            LEFT_EDGE=1,
            get_boss=lambda: boss,
            get_options=lambda: opts,
            set_options=set_opts,
            pt_to_px=lambda pt, osw: 96,
            viewport_for_window=lambda osw: (NS(left=bar_rect.width), bar_rect, 1240, 800, 8, 16),
            mark_os_window_dirty=Mock(),
            wakeup_main_loop=Mock(),
        )
        consts = NS(is_wayland=lambda: False, version=(0, 51, 1))
        with patch.dict(sys.modules, {"kitty.fast_data_types": fdt, "kitty.constants": consts}), \
                patch("kittymux_kitty.supported", return_value=True), \
                patch("kittymux_switches.enabled", return_value=True):
            width.apply_width(boss, L.COMPACT_WIDTH, final=True, minimum=1)
        self.assertEqual(calls["set_options"], 1)
        self.assertEqual(calls["update"], 1)
        self.assertEqual(calls["relayout"], 2)
        self.assertEqual(bar_rect.width, 48)
        self.assertEqual(opts.tab_bar_style, "custom")


class RailVisualContract(unittest.TestCase):
    def test_four_states_have_distinct_monochrome_shapes_at_48px(self):
        try:
            import kittymux_barpx as B
            import kittymux_groups as G
            import kittymux_atlas as atlas
            from test_barpx import decode_png, pal
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        p = pal()
        silhouettes = {}
        for state in ("waiting", "working", "done", "error"):
            pic = B.render(G.group([G.Row(1, "Task", "web", state=state, mark="claude")]), p, width=48, height=200, scale=1.0)
            w, _, px = decode_png(pic.png)
            hb = next(h for h in pic.hits if h.kind == "tab")
            bar = px[2][w // 2][:3]
            # Extract binary mask (ignore colour completely!) in the top-right badge region of the row
            mask = []
            margin = atlas.margin(48, 1.0)
            for y in range(hb.y0, hb.y0 + 18):
                row_bits = []
                for x in range(24, w - margin):
                    r, g, b = px[y][x][:3]
                    # badge ink is neither bar background nor Claude tile ground (#d97757)
                    d_bar = abs(r - bar[0]) + abs(g - bar[1]) + abs(b - bar[2])
                    d_tile = abs(r - 0xD9) + abs(g - 0x77) + abs(b - 0x57)
                    row_bits.append(1 if d_bar > 35 and d_tile > 35 else 0)
                mask.append(tuple(row_bits))
            total = sum(sum(r) for r in mask)
            self.assertGreater(total, 6, f"{state} badge missing in monochrome mask")
            silhouettes[state] = mask
        # Every pair of states must differ clearly by silhouette (at least 10 differing pixels in monochrome)
        names = list(silhouettes)
        for i, a in enumerate(names):
            for b in names[i + 1:]:
                diff = sum(
                    silhouettes[a][y][x] != silhouettes[b][y][x]
                    for y in range(len(silhouettes[a]))
                    for x in range(len(silhouettes[a][0]))
                )
                self.assertGreaterEqual(diff, 10, f"{a} and {b} look the same without colour (diff={diff} px)")

    def test_finished_is_the_same_green_tick_in_both_widths(self):
        try:
            import kittymux_barpx as B
            import kittymux_groups as G
            from test_barpx import decode_png, pal
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        p = pal()
        green = tuple(p.ok >> shift & 255 for shift in (16, 8, 0))

        def ticks(width, state):
            pic = B.render(G.group([G.Row(1, "Task", "web", state=state)]), p, width=width, height=300)
            band = next(h for h in pic.hits if h.kind == "tab")
            _, _, px_ = decode_png(pic.png)
            at = [(x, y) for y in range(band.y0, band.y1) for x in range(1, width) if px_[y][x][:3] == green]
            return {(x - at[0][0], y - at[0][1]) for x, y in at}
        for width in (48, 240):
            self.assertTrue(ticks(width, "done"), width)
            for state in ("idle", "unread", "working"):
                self.assertFalse(ticks(width, state), (width, state))

    def test_a_mark_can_be_asked_for_in_black(self):
        try:
            import kittymux_barpx as B
            import kittymux_groups as G
            import kittymux_paint as paint
            from test_barpx import pal
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        for state in ("waiting", "working", "done", "unread", "error"):
            im = paint.Surface(40, 40)
            self.assertTrue(B.state_mark(paint.Painter(paint.Canvas(im), 2, pal(), None), 10, 10, G.Row(0, "", "", state=state), pal(), 0x000000))
            im.flush()
            data = bytes(im.get_data())
            pixels = {data[i:i + 4] for i in range(0, len(data), 4) if data[i + 3]}
            self.assertTrue(pixels, state)
            self.assertEqual({p[:3] for p in pixels}, {b"\0\0\0"}, state)

    def test_failed_is_a_stroke_over_a_dot_on_whole_pixels(self):
        try:
            import kittymux_barpx as B
            import kittymux_paint as paint
            from test_barpx import pal
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        p = pal()
        for scale in (1.0, 1.33, 4 / 3, 1.375, 2.0):
            for cx in (20, 20.4):
                im = paint.Coverage(60, 60)
                B.alert(paint.Painter(paint.Canvas(im), scale, p, None), cx, 12, p.alert)
                im.flush()
                rows = [bytes(im.get_data())[y * im.get_stride():][:60] for y in range(60)]
                lit = [[x for x, v in enumerate(r) if v] for r in rows]
                wide = round(2 * scale)
                runs = "".join("x" if r else " " for r in lit).split()
                with self.subTest(scale=scale, cx=cx):
                    self.assertEqual([len(r) for r in runs], [round(5 * scale), wide])
                    self.assertEqual({len(r) for r in lit if r}, {wide})              # no soft column beside it
                    self.assertTrue(any(set(r) <= {0, 255} and any(r) for r in rows))

    def test_the_marks_beside_the_list_button_are_whole_and_clear_of_what_cards_paint_over(self):
        try:
            import kittymux_atlas as atlas
            import kittymux_barpx as B
            import kittymux_groups as G
            from test_barpx import decode_png, pal
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        p = pal()
        for scale in (1.0, 1.33, 4 / 3, 2.0):
            W = round(48 * scale)
            shots = []
            for states in ((), ("waiting", "error")):
                # the list is off the top, so the header's corner holds nothing but the marks
                pic = B.render(G.group([G.Row(i, "Task", "web", state=s) for i, s in enumerate(states or ("idle", "idle"), 1)]), p,
                               width=W / scale, height=300, scale=scale)
                shots.append(decode_png(pic.png))
            (w, _, quiet), (_, _, loud) = shots
            new = [(x, y) for y in range(round(B.HEADER_H * scale)) for x in range(w - 2) if quiet[y][x] != loud[y][x]]
            with self.subTest(scale=scale):
                self.assertTrue(new)
                self.assertLessEqual(max(x for x, _ in new), w - atlas.margin(w, scale))
                dot = [(x, y) for x, y in new if y < B.HEADER_H * scale / 2]                # needs you: as wide as it is high
                wide, high = (max(v) - min(v) + 1 for v in zip(*dot))
                self.assertGreaterEqual(wide, 2 * B.NEEDS_R * scale - 1)

    def test_a_preview_the_painter_refuses_is_no_preview(self):
        try:
            import kittymux_groups as G
            import kittymux_paint as paint
            from test_barpx import pal
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        pane = NS(id=7, title="Task", overlay_parent=None)
        tab, origin = [pane], NS(overlay_parent=None)
        boss = NS(os_window_map={1: NS(active_tab=NS(active_window=origin))}, tab_for_id=lambda _id: tab, current_visual_select=None)
        fast = NS(get_boss=lambda: boss, viewport_for_window=lambda _osw: (NS(left=64), None, 1280, 800, 10, 20))
        state = NS(osw=1, row=3, focused=True, pressed=0, layer=None, text=None)
        picture = {"sig": ((), pal(), 64, 800, 1.33), "hits": [NS(tab_id=3, y0=80, y1=133)]}
        made = Mock()
        with patch.dict(sys.modules, {"kitty": NS(fast_data_types=fast), "kitty.fast_data_types": fast}), \
                patch.dict(px._S.windows, {1: picture}), patch.object(px, "_panes", lambda t: t), \
                patch.object(px, "row", lambda *_: G.Row(3, "Task", "web", state="done")), patch.object(px, "_resources", lambda: None), \
                patch.object(peek, "pane_info", lambda w: ("Shell", w.title)), patch("kittymux_above.Preview", made):
            with patch.object(peek.time, "monotonic", lambda: 100.0):
                with patch.object(peek, "render", side_effect=paint.Error("no room")):
                    peek.show(state)
                self.assertIsNone(state.layer)
                made.assert_not_called()
                peek.show(state)                    # the next one may well be drawn
        self.assertIs(state.layer, made.return_value)
        self.assertTrue(made.call_args[0][1].startswith(b"\x89PNG"))

    def test_icons_centred_to_the_pixel_at_scales_1_133_and_2(self):
        try:
            import kittymux_barpx as B
            import kittymux_groups as G
            from test_barpx import decode_png, pal
        except (ImportError, ValueError):
            self.skipTest("cairo/pango/rsvg not installed")
        p = pal()
        for scale in (1.0, 1.33, 4 / 3, 1.375, 2.0):
            W = round(48 * scale)
            W += W % 2  # standard even device widths (48, 64, 66, 96)
            width = W / scale
            rows = [G.Row(i, f"t{i}", "web", mark="") for i in range(1, 6)]
            pic = B.render(G.group(rows, collapse_after=99), p, width=width, height=400, scale=scale)
            w, _, px = decode_png(pic.png)
            bar = px[2][w // 2][:3]
            for hb in pic.hits:
                if hb.kind == "tab":
                    ys = [y for y in range(hb.y0, hb.y1) if any(px[y][x][:3] != bar for x in range(2, w - 2))]
                    xs = [x for y in ys for x in range(2, w - 2) if px[y][x][:3] != bar]
                    left, right = min(xs), w - 1 - max(xs)
                    top, bottom = min(ys) - hb.y0, hb.y1 - 1 - max(ys)
                    self.assertEqual(left, right, f"scale={scale} W={w} tab={hb.tab_id} tile off-centre horizontally: L={left} R={right}")
                    self.assertLessEqual(abs(top - bottom), 1, f"scale={scale} tab={hb.tab_id} tile off-centre vertically: T={top} B={bottom}")


class ClosingOnTheRail(unittest.TestCase):
    """The rows are the ones in the picture, and a press and a release both have to be on the same one."""

    def setUp(self):
        import kittymux_barsize as BS
        self.bs = BS
        self.rows(1, 2, 3)
        bar = NS(is_vertical=True, os_window_id=1, cell_width=9, cell_height=20, window_geometry=NS(left=0, top=0, right=48, bottom=400),
                 tab_id_at=lambda x, y: BS.pxbar_tab_at(bar, x, y))
        self.tm = NS(os_window_id=1, tab_bar=bar, tab_for_id=lambda tid: [])
        fast = NS(GLFW_MOUSE_BUTTON_LEFT=0, GLFW_MOUSE_BUTTON_RIGHT=1, GLFW_MOUSE_BUTTON_MIDDLE=2, GLFW_PRESS=1, GLFW_RELEASE=0,
                  get_boss=lambda: "boss", get_click_interval=lambda: .5, get_tab_being_dragged=lambda: (0, False),
                  redirect_mouse_handling=Mock())
        self.enterContext(patch.dict(sys.modules, {"kitty.fast_data_types": fast}))
        self.enterContext(patch.object(px, "cross_shown", return_value=True))
        self.enterContext(patch.object(BS, "_in_divider", return_value=True))       # the grab zone reaches under the cross
        self.enterContext(patch.dict(vars(BS._S), last_cross=(0, 0, 0, 0, 0)))
        self.ask = self.enterContext(patch("kittymux_ask.ask_close"))

    def rows(self, *ids):
        hits = [NS(kind="tab", tab_id=t, y0=44 + 40 * i, y1=84 + 40 * i, x0=0, x1=0, project="") for i, t in enumerate(ids)]
        if px._S.windows.get(1, {}).get("test"):
            px._S.windows[1]["hits"] = hits
        else:
            self.enterContext(patch.object(px._S, "windows", {1: dict(test=True, right=48, hits=hits, sig=((), None, 48, 400, 1.0))}))

    def closed(self):
        ids = [c.args[1][0] for c in self.ask.call_args_list]
        self.ask.reset_mock()
        return ids

    def test_cross_and_middle_click_close_the_row_under_the_pointer(self):
        for click in (lambda y, a: self.bs._handle(self.tm, 36, y, 0, a), lambda y, a: self.bs._tap_before(self.tm, 24, y, 2, a)):
            with self.subTest(click=click):
                self.assertTrue(click(93, 1))
                self.assertEqual(self.closed(), [])
                click(93, 0)
                self.assertEqual(self.closed(), [2])

    def test_a_row_that_moves_up_during_the_click_is_not_closed(self):
        for x, button, handler in ((36, 0, self.bs._handle), (24, 2, self.bs._tap_before)):
            self.rows(1, 2, 3)
            handler(self.tm, x, 93, button, 1)
            self.rows(1, 3)                       # 2 ended by itself: 3 is under the pointer now
            handler(self.tm, x, 93, button, 0)
            self.assertEqual(self.closed(), [])
