import json
import os
import sys
import types
import unittest
from unittest import mock
from unittest.mock import MagicMock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_modal as M  # noqa: E402


def win(wid, **kw):
    base = {"id": wid, "columns": 40, "lines": 20, "cmdline": ["zsh"], "user_vars": {}}
    base.update(kw)
    return base


class LargestPaneTests(unittest.TestCase):
    def test_picks_the_largest_non_overlay_pane_and_ignores_docks_and_overlays(self):
        windows = [
            win(1, columns=20, lines=10),
            win(2, columns=60, lines=30),
            win(3, columns=80, lines=40, user_vars={M.MODAL_VAR: "1"}),
            win(4, columns=99, lines=99, kind="dock"),
        ]
        self.assertEqual(M.largest_pane(windows), 2)

    def test_tie_break_prefers_the_origin_pane(self):
        windows = [win(1, columns=30, lines=20), win(2, columns=30, lines=20)]
        self.assertEqual(M.largest_pane(windows, origin_id=1), 1)
        self.assertEqual(M.largest_pane(windows, origin_id=2), 2)


class ExistingModalsTests(unittest.TestCase):
    def test_a_menu_on_its_way_out_is_not_open(self):
        """A right click on the next row closes the menu and opens that row's within one tick: kitty still has the old overlay."""
        for over, action in ((False, "toggle"), (True, "open")):
            menu = types.SimpleNamespace(id=2, user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: "tab"}, _kirx_small=types.SimpleNamespace(over=over))
            pane = types.SimpleNamespace(id=1, user_vars={}, overlay_parent=None)
            self.assertEqual(M.modal_plan([pane, menu], 1, "tab")["action"], action)

    def test_finds_modal_overlays_by_user_var_and_cmdline(self):
        windows = [
            win(1),
            win(2, user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: "palette"}),
            win(3, user_vars={M.MODAL_VAR: "1"}, cmdline=["kitten", "/x/palette-kit.py", "--page", "usage"]),
            win(4, is_overlay=True, cmdline=["nvim", "notes.md"]),
            win(5, cmdline=["python3", "report.py", "--usage"]),
        ]
        found = M.existing_modals(windows)
        self.assertEqual({m["id"] for m in found}, {2, 3})
        kinds = {m["id"]: m["kind"] for m in found}
        self.assertEqual(kinds[2], "palette")
        self.assertEqual(kinds[3], "usage")

class OriginTests(unittest.TestCase):
    def test_origin_window_id_reads_explicit_arg(self):
        self.assertEqual(M.origin_window_id(["--origin", "42", "x"], 7), 42)
        self.assertEqual(M.origin_window_id([], 9), 9)

    def test_origin_pane_skips_overlays_and_docks(self):
        windows = [win(1, is_focused=True), win(2, user_vars={M.MODAL_VAR: "1"}, is_focused=False)]
        self.assertEqual(M.origin_pane_id(windows, 2), 1)


class ModalPlanTests(unittest.TestCase):
    def test_toggle_closes_the_same_kind(self):
        windows = [win(1), win(2, user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: "palette"})]
        plan = M.modal_plan(windows, 1, "palette")
        self.assertEqual(plan["action"], "toggle")
        self.assertEqual(plan["close"], [2])

    def test_open_closes_a_different_modal_first(self):
        windows = [win(1), win(2, user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: "keys"})]
        plan = M.modal_plan(windows, 1, "palette")
        self.assertEqual(plan["action"], "open")
        self.assertEqual(plan["close"], [2])
        self.assertEqual(plan["origin"], 1)

    def test_usage_toggle_closes_usage_overlay(self):
        windows = [win(1), win(2, user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: "usage"})]
        plan = M.modal_plan(windows, 1, "usage")
        self.assertEqual(plan["action"], "toggle")
        self.assertEqual(plan["close"], [2])

    def test_the_page_is_recognized_from_the_command_line(self):
        w = win(3, user_vars={M.MODAL_VAR: "1"}, cmdline=["kitten", "/x/palette-kit.py", "--origin", "1", "--page", "usage"])
        self.assertEqual(M.modal_kind_of(w), "usage")

    def test_explicit_overlay_origin_falls_back_to_eligible_pane(self):
        windows = [win(1, is_focused=False), win(2, user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: "usage"})]
        plan = M.modal_plan(windows, 2, "palette")
        self.assertEqual(plan["action"], "open")
        self.assertEqual(plan["origin"], 1)
        self.assertEqual(plan["close"], [2])

    def test_opening_a_modal_never_closes_a_pane_that_only_mentions_one(self):
        """Codex on the trial branch: a pane running `vim palette-kit.py` was planned for closing when Usage opened."""
        windows = [win(1), win(2, cmdline=["vim", "palette-kit.py"]), win(3, cmdline=["kitten", "hints"], is_overlay=True)]
        plan = M.modal_plan(windows, 1, "usage")
        self.assertEqual(plan["action"], "open")
        self.assertEqual(plan["close"], [])                     # neither the plain pane nor another kitten's overlay


def _load_palette(name="palette-kit"):
    import importlib.util
    from unittest.mock import patch
    root = os.path.join(os.path.dirname(__file__), "..")
    path = os.path.join(root, "python", name + ".py")
    spec = importlib.util.spec_from_file_location(name.replace("-", "_") + "_test", path)
    mod = importlib.util.module_from_spec(spec)
    attrs = {
        "kittens.tui.handler": dict(Handler=type("Handler", (), {"atomic_update": staticmethod(lambda f: f)}),
                                    kitten_ui=lambda **kw: lambda fn: fn, result_handler=lambda **kw: lambda fn: fn),
        "kittens.tui.loop": dict(Loop=MagicMock(), MouseButton=types.SimpleNamespace(LEFT=1, WHEEL_UP=8, WHEEL_DOWN=16)),
        "kittens.tui.operations": dict(MouseTracking=types.SimpleNamespace(full=1), set_cursor_position=lambda *a: "", set_cursor_visible=lambda on: "", styled=lambda t, **kw: t),
        "kitty.fast_data_types": dict(wcswidth=len),
        "kitty.key_encoding": dict(EventType=types.SimpleNamespace(PRESS="press", REPEAT="repeat", RELEASE="release")),
        "kitty.rgb": dict(Color=MagicMock()),
        "kitty.typing_compat": dict(BossType=object),
    }
    modules = {k: types.ModuleType(k) for k in attrs}
    for name, values in attrs.items():
        modules[name].__dict__.update(values)
    with patch.dict(sys.modules, modules), patch.dict(os.environ, {"KITTYMUX_STATE": "/tmp", "KITTY_CONFIG_DIRECTORY": os.path.join(root, "python")}):
        spec.loader.exec_module(mod)
    return mod


class RequestFitTests(unittest.TestCase):
    """Allow and Deny are offered only for a request you can see all of, so the check uses the scale the card is drawn at."""

    def palette(self, pk, place, font_pt=14.5):
        p = pk.Palette("request", {"id": "1", "body": "run it", "pid": 1, "w": "1"})
        p.px, p.font_pt, p.pal = True, font_pt, None
        p.screen_size = types.SimpleNamespace(cols=80, rows=24, cell_width=11, cell_height=25, width=880, height=600)
        self.drawn = []
        p._draw_px = lambda page, keys, note: self.drawn.append(p._scale())
        p.flush = lambda: None
        pk._window_placement = lambda w: place[0]
        return p

    def test_the_fit_is_checked_at_the_scale_it_is_drawn_and_again_when_that_changes(self):
        try:
            import kittymux_cardpx as CP
        except (ImportError, ValueError):
            self.skipTest("no cairo")
        from unittest.mock import patch
        pk = _load_palette()
        place = [(0, 0, 1.0)]
        p = self.palette(pk, place)
        with patch.object(pk.PG, "request", return_value=[]) as req:
            p._rebuild()
            for scale in (1.0, 2.0):
                place[0] = (0, 0, scale)
                p.draw_screen()                                   # a plain redraw: nothing was typed or resized
                s = CP.scale_for(25, font_pt=14.5, display_scale=scale)
                self.assertEqual(self.drawn[-1], s)
                self.assertEqual(req.call_args.args[1:3], (CP.mono_columns(880 / s), CP.list_room(600 / s)))
            calls = req.call_count
            p.draw_screen()
            self.assertEqual(req.call_count, calls)               # nothing moved: nothing is wrapped again

    def test_a_card_the_painter_refuses_to_draw_is_text(self):
        try:
            import kittymux_cardpx as CP
        except (ImportError, ValueError):
            self.skipTest("no painter")
        from unittest.mock import patch
        import kittymux_theme as T
        pk = _load_palette()
        p = self.palette(pk, [(0, 0, 1.0)])
        del p._draw_px
        p.pal, cells = T.from_colors({"background": 0, "foreground": 0xFFFFFF}), []
        p._draw_cells = lambda *args: cells.append(args)
        with patch.object(pk.PG, "request", return_value=[]), patch.object(CP, "render", side_effect=CP.dp.Error("no")) as render:
            p._rebuild()
            p.draw_screen()
        self.assertEqual((p.px, len(cells), render.call_count), (False, 2, 1))

    def test_a_floating_card_the_painter_refuses_asks_kitty_to_show_it_as_text(self):
        """Kitty keeps the layer hidden until it knows the picture's size. Text has none, so an unseen card would hold the keyboard."""
        try:
            import kittymux_cardpx as CP
        except (ImportError, ValueError):
            self.skipTest("no painter")
        from base64 import b85decode
        from unittest.mock import patch
        import kittymux_theme as T
        for first in (True, False):                               # no painter at all, or one that refuses this picture
            with self.subTest(px=first):
                pk = _load_palette()
                p = self.palette(pk, [(0, 0, 1.0)])
                del p._draw_px
                p.px, p.viewport, p.pal = first, [880, 600, 1.0, 0, 0], T.from_colors({"background": 0, "foreground": 0xFFFFFF})
                wrote, cells, rooms = [], [], []
                p.write, p._draw_cells = wrote.append, lambda *args: cells.append(p.room)
                with patch.object(pk.PG, "request", side_effect=lambda *a, **kw: rooms.append(a[1:3]) or []), patch.object(CP, "render", side_effect=CP.dp.Error("no")):
                    p._rebuild()
                said = [json.loads(b85decode(w.split("|", 1)[1].removesuffix("\x1b\\"))) for w in wrote if "kitten-result" in w]
                self.assertEqual((said, p.viewport, p.px), (["text"], None, False))
                self.assertEqual(cells, [p._request_room()])      # wrapped for the cells it is drawn in, already the first time
                self.assertEqual(rooms[-1], p._request_room())

    def test_a_layer_whose_card_is_text_is_an_ordinary_overlay_again(self):
        from unittest.mock import patch
        import kittymux_above as above
        kitty = MagicMock()
        boss, origin, tab = MagicMock(mouse_handler=None, current_visual_select=None), MagicMock(destroyed=False, is_visible_in_layout=False), MagicMock()
        seen = []
        overlay = types.SimpleNamespace(
            id=2, os_window_id=1, tab_id=1, destroyed=False, is_focused=True, is_visible_in_layout=True, geometry="pane", show_title_bar=True, kitten_result="text",
            tabref=lambda: tab, set_title=lambda t: None, add_kitten_result_processor=lambda f: None, actions_on_focus_change=[], actions_on_removal=[],
            watchers=MagicMock(), set_visible_in_layout=lambda v: None, set_geometry=lambda g: seen.append((g, overlay.show_title_bar)), update_effective_padding=MagicMock())
        with patch.dict(sys.modules, {"kitty.fast_data_types": kitty}), patch.object(above, "viewport", return_value=(880, 600, 1.0, 0, 0)):
            layer = above.Layer(boss, origin, overlay, (880, 600, 1.0, 0, 0), None)
            self.assertEqual(boss.mouse_handler, layer.mouse)
            overlay.show_title_bar = True                         # as kitty's layout says for an ordinary pane
            layer.frame(overlay, "text")
            self.assertIsNone(overlay.kitten_result)
            self.assertFalse(overlay._kirx_above)
            self.assertIsNone(boss.mouse_handler)
            tab.relayout.assert_called_once()
            kitty.update_window_visibility.assert_called_with(1, 1, 2, True)
            kitty.reset_mock()
            overlay.set_geometry("moved")
            layer.focus(overlay, True)
            self.assertEqual((seen[-1], boss.mouse_handler), (("moved", True), None))
            kitty.set_window_render_data.assert_not_called()


class TextCardTests(unittest.TestCase):
    def test_what_your_enter_did_is_shown_whole_and_not_lost_beside_the_rows_help(self):
        import kittymux_theme as T
        import kittymux_ui as U
        pal = T.from_colors({"background": 0x1a1b26, "foreground": 0xc0caf5, "active_border_color": 0xbb9af7})
        pk = _load_palette()
        p, shown = pk.Palette("request", {"id": "1", "body": "run it", "pid": 1, "w": "1"}), []
        p.px, p.pal, p.kit, p.items = False, pal, U.Kit(pal, len), [dict(pk.P._item("Answer", "Go to its pane", action={"op": "jump"}), help="help " * 20)]
        p.shown, p.screen_size = p.items, types.SimpleNamespace(cols=100, rows=30)
        p.write, p._ansi = shown.append, lambda line: "".join(s.text for s in line)
        for note, there in (("Claude uses it at once. No restart.", True), ("", False)):
            shown.clear()
            p.note = note
            p._draw_cells(pk.PG.PAGES["request"], note or "Esc Close", "")
            self.assertEqual("No restart." in "".join(shown), there)
            self.assertEqual("help help" in "".join(shown), not there)


class FontSizeTests(unittest.TestCase):
    def test_last_font_size_wins_and_an_oversized_config_gives_none(self):
        import tempfile
        from unittest.mock import patch
        import kittymux_keymap as K
        pk = _load_palette()
        with tempfile.TemporaryDirectory() as d:
            for name, text in (("kitty.conf", "include a.conf\nfont_size 14.5\n"), ("a.conf", "font_size 9.0\n" + "# filler\n" * 50)):
                with open(os.path.join(d, name), "w", encoding="utf-8") as f:
                    f.write(text)
            self.assertEqual(pk._read_font_size(d), 14.5)
            with patch.object(K, "CONFIG_BYTES", 200):
                self.assertIsNone(pk._read_font_size(d))


class PaletteEscapeTests(unittest.TestCase):
    def test_escape_with_text_closes_immediately(self):
        mod = _load_palette()
        palette = mod.Palette("palette", "")
        palette.cur.type("web")
        palette.quit_loop = MagicMock()
        palette.on_key_event(types.SimpleNamespace(type="press", key="ESCAPE", mods=0, text=""))
        palette.quit_loop.assert_called_once()


class OtherKittiesTests(unittest.TestCase):
    def test_stuck_kitties_share_one_short_wait(self):
        import subprocess
        from unittest.mock import patch
        import kittymux_pick as pick
        import kittymux_sockets as sockets
        pk, clock, waits = _load_palette(), [100.0], []

        def stuck(*_a, timeout, **_k):
            waits.append(timeout)
            clock[0] += timeout
            raise subprocess.TimeoutExpired("kitty", timeout)

        socks = [f"unix:/run/mykitty-{n}" for n in (900001, 900002, 900003)]
        with patch.object(pk.time, "monotonic", lambda: clock[0]), patch.object(pk.subprocess, "run", stuck), \
                patch.object(sockets, "discover", return_value=socks), patch.object(pick, "rows", lambda _s, _r, _n, inputs, _c: inputs), \
                patch.object(pick, "collect", lambda _s, _n, sources, listing: [listing(x) for x in sources]):
            self.assertEqual(pk.read_rows([]), [[], [], []])
        self.assertEqual(waits, [pk.OTHERS_S])
        self.assertLessEqual(pk.OTHERS_S, 2)


class MarkerTests(unittest.TestCase):
    def test_the_overlay_marks_itself_with_two_user_variables(self):
        self.assertEqual(M.marker("usage"), "\x1b]1337;SetUserVar=kittymux_modal=MQ==\x07\x1b]1337;SetUserVar=kittymux_modal_kind=dXNhZ2U=\x07")

    def test_the_word_after_a_flag(self):
        self.assertEqual(M.word_after(["x", "--page", "keys"], "--page"), "keys")
        self.assertEqual(M.word_after(["x", "--page"], "--page"), "")
        self.assertEqual(M.word_after(None, "--page"), "")

    def test_a_live_overlay_is_usage_from_its_child_command_line(self):
        class W:
            id = 3
            overlay_parent = object()
            user_vars = {}
            child = types.SimpleNamespace(cmdline=["kitty", "+runpy", "palette-kit.py", "--origin", "1", "--page", "usage"])

        self.assertEqual(M.modal_kind_of(W()), "usage")

    def test_a_live_dock_is_not_a_pane_host(self):
        class Group:
            dock = object()

        class Listed:
            id = 9
            overlay_parent = None
            user_vars = {}
            screen = types.SimpleNamespace(columns=99, lines=99)

            def tabref(self):
                return self

            @property
            def windows(self):
                return self

            def group_for_window(self, window):
                return Group()

        self.assertTrue(M.is_dock(Listed()))
        self.assertEqual(M.largest_pane([Listed(), win(2, columns=10, lines=10)]), 2)
        self.assertIsNone(M.largest_pane([Listed()]))


class HandleResultTests(unittest.TestCase):
    def test_handle_result_passes_origin_to_act(self):
        mod = _load_palette()
        boss = MagicMock()
        mod.handle_result(["--origin", "55"], '{"op":"focus-tab","tab":3}', 99, boss)
        env = boss.run_background_process.call_args.kwargs.get("env") or boss.run_background_process.call_args[1].get("env")
        self.assertEqual(env["KITTY_WINDOW_ID"], "55")

    def test_handle_result_runs_splitright_and_newagent_in_kitty(self):
        mod = _load_palette()
        win = MagicMock(id=55, user_vars={})
        boss = MagicMock()
        boss.window_id_map = {55: win}
        mod.handle_result(["--origin", "55"], '{"op":"kitty","id":"splitright"}', 99, boss)
        boss.combine.assert_called_once_with("launch --location=vsplit --cwd=current", window_for_dispatch=win)
        boss.combine.reset_mock()
        mod.handle_result(["--origin", "55"], '{"op":"kitty","id":"newagent"}', 99, boss)
        cmd = boss.combine.call_args.args[0]
        self.assertIn("mux-agent-new", cmd)
        self.assertIs(boss.combine.call_args.kwargs["window_for_dispatch"], win)

    def test_auto_split_uses_kitty_geometry_and_keeps_rex_panes_persistent(self):
        mod = _load_palette()
        boss = MagicMock()
        pane = MagicMock(id=55, user_vars={})
        boss.window_id_map = {55: pane}
        def split():
            mod.handle_result(["--origin", "55"], '{"op":"kitty","id":"split"}', 99, boss)
        split()
        boss.combine.assert_called_once_with("launch --location=split --cwd=current", window_for_dispatch=pane)
        pane.user_vars = {"kittymux_rex_session": "s", "kittymux_rex_block": "b"}
        for width, height, direction in [(640, 360, "horizontal"), (360, 640, "vertical")]:
            pane.geometry = MagicMock(left=10, top=20, right=10 + width, bottom=20 + height)
            split()
            self.assertEqual(boss.run_background_process.call_args.args[0][1:], ["rex", "split", "--from-pane", "55", "--dir", direction])

    def test_split_right_in_a_rex_pane_splits_the_session_as_its_key_does(self):
        mod = _load_palette()
        boss = MagicMock()
        boss.window_id_map = {55: MagicMock(id=55, user_vars={"kittymux_rex_session": "s", "kittymux_rex_block": "b"})}
        mod.handle_result(["--origin", "55"], '{"op":"kitty","id":"splitright"}', 99, boss)
        boss.combine.assert_not_called()
        self.assertEqual(boss.run_background_process.call_args.args[0][1:], ["rex", "split", "--from-pane", "55", "--dir", "horizontal"])

    def test_px_hover_and_click_hit_28px_rows(self):
        mod = _load_palette()
        palette = mod.Palette("palette", "")
        palette.px = True
        palette.shown = [
            {"title": "First", "action": {"op": "focus-tab", "tab": 1}},
            {"title": "Second", "action": {"op": "focus-tab", "tab": 2}},
        ]
        # 28 px rows starting at y=72 inside card placed at (215, 114)
        palette.rect = (215, 114, 330, 220)
        palette.hits = ((72, 100, 0), (100, 128, 1))
        palette.draw_screen = palette.asyncio_loop = MagicMock()
        palette.quit_loop = MagicMock()
        palette.on_mouse_move(types.SimpleNamespace(pixel_x=260, pixel_y=114 + 114))
        self.assertEqual(palette.cur.index, 1)
        palette.on_click(types.SimpleNamespace(buttons=1, pixel_x=260, pixel_y=114 + 114))
        self.assertEqual(palette.result, '{"op": "focus-tab", "tab": 2}')
        palette.quit_loop.assert_called_once()


def _load_modal_kit():
    import importlib.util
    from unittest.mock import patch
    path = os.path.join(os.path.dirname(__file__), "..", "python", "modal-kit.py")
    spec = importlib.util.spec_from_file_location("modal_kit_test", path)
    mod = importlib.util.module_from_spec(spec)
    handler = types.ModuleType("kittens.tui.handler")
    handler.result_handler = lambda **kw: (lambda fn: fn)
    with patch.dict(sys.modules, {"kittens.tui.handler": handler}):
        spec.loader.exec_module(mod)
    return mod


class Pane:
    def __init__(self, wid, cols, lines, overlay_parent=None, user_vars=None):
        self.id = wid
        self.overlay_parent = overlay_parent
        self.user_vars = user_vars or {}
        self.screen = types.SimpleNamespace(columns=cols, lines=lines)
        self.tab = None

    def tabref(self):
        return self.tab


class ModalKitLaunchTests(unittest.TestCase):
    def test_opening_settings_waits_for_find_to_leave(self):
        mod = _load_modal_kit()
        mod._colors = lambda: "{}"
        pane = Pane(1, 80, 40)
        reader = Pane(2, 80, 40, overlay_parent=pane)
        reader._kirx_find = True
        reader.actions_on_removal = []
        pane.tab = reader.tab = [pane, reader]
        boss = MagicMock(listening_on="", active_tab=pane.tab, window_id_map={1: pane, 2: reader})
        mod.handle_result(["modal-kit.py", "settings"], "", 2, boss)
        boss.mark_window_for_close.assert_called_once_with(reader)
        boss.run_kitten_with_metadata.assert_not_called()
        boss.active_window = pane
        reader.actions_on_removal[0](reader)
        self.assertEqual(boss.run_kitten_with_metadata.call_args.kwargs, {"window": pane, "args": ("settings",)})

    def test_kitty_args_open_usage_on_the_largest_pane_with_origin(self):
        mod = _load_modal_kit()
        mod._colors = lambda: "{}"
        small, big = Pane(1, 20, 10), Pane(2, 80, 40)
        tab = [small, big]
        small.tab = big.tab = tab
        boss = MagicMock()
        boss.listening_on = ""
        boss.window_id_map = {1: small, 2: big}
        boss.active_window = small
        mod.handle_result(["/repo/python/modal-kit.py", "usage"], "", 1, boss)
        boss.run_kitten_with_metadata.assert_called_once()
        kit = boss.run_kitten_with_metadata.call_args.args[0]
        kw = boss.run_kitten_with_metadata.call_args.kwargs
        self.assertTrue(kit.endswith("palette-kit.py"), kit)
        self.assertEqual(kw["args"], ("--origin", "1", "--colors", "{}", "--page", "usage"))
        self.assertIs(kw["window"], big)
        boss.mark_window_for_close.assert_not_called()

    def test_another_shortcut_reuses_the_visible_reader_and_original_pane(self):
        mod = _load_modal_kit()
        origin = Pane(2, 20, 10)
        overlay = Pane(3, 20, 10, overlay_parent=origin, user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: "palette"})
        overlay._kirx_above = True
        overlay.write_to_child = MagicMock()
        overlay.tab = type("Tab", (list,), {"active_window": overlay})([Pane(1, 30, 10), origin, overlay])
        boss = MagicMock()
        boss.window_id_map = {w.id: w for w in overlay.tab}
        mod.handle_result(["modal-kit.py", "keys"], "", 3, boss)
        boss.mark_window_for_close.assert_not_called()
        boss.run_kitten_with_metadata.assert_not_called()
        self.assertIn('"keys"', overlay.write_to_child.call_args.args[0])

    def test_third_key_before_reader_removal_reopens_once_after_removal(self):
        mod = _load_modal_kit()
        mod._colors = lambda: "{}"
        pane = Pane(2, 30, 10)
        reader = Pane(3, 30, 10, overlay_parent=pane,
                      user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: "palette"})
        reader._kirx_above, reader.actions_on_removal = True, []

        class Tab(list):
            active_window = reader

        tab = Tab([pane, reader])
        pane.tab = reader.tab = tab
        boss = MagicMock()
        boss.active_tab = tab
        boss.window_id_map = {2: pane, 3: reader}
        for _ in range(2):
            mod.handle_result(["modal-kit.py", "palette"], "", reader.id, boss)
        boss.mark_window_for_close.assert_called_once_with(reader)
        boss.run_kitten_with_metadata.assert_not_called()
        tab.remove(reader)
        tab.active_window = pane
        for callback in reader.actions_on_removal:
            callback(reader)
        boss.run_kitten_with_metadata.assert_called_once()
        self.assertIs(boss.run_kitten_with_metadata.call_args.kwargs["window"], pane)
        self.assertEqual(boss.run_kitten_with_metadata.call_args.kwargs["args"], ("palette",))

    def _reader(self, kind, *others):
        """A floating card of `kind` over pane 2, the boss holding it, and its tab."""
        pane = Pane(2, 30, 10)
        reader = Pane(3, 30, 10, overlay_parent=pane, user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: kind})
        reader._kirx_above, reader.actions_on_removal, reader.write_to_child = True, [], MagicMock()

        class Tab(list):
            active_window = reader
            set_active_window = MagicMock()

        tab = Tab([*others, pane, reader])
        for w in tab:
            w.tab = tab
        boss = MagicMock()
        boss.window_id_map = {w.id: w for w in tab}
        return boss, reader, tab

    def test_the_same_page_twice_closes_it_even_before_the_reader_answers(self):
        mod = _load_modal_kit()
        boss, reader, _tab = self._reader("palette")
        mod.handle_result(["modal-kit.py", "usage"], "", 3, boss)
        reader.write_to_child.assert_called_once()
        mod.handle_result(["modal-kit.py", "usage"], "", 3, boss)  # the marker still says palette
        reader.write_to_child.assert_called_once()
        boss.mark_window_for_close.assert_called_once_with(reader)

    def test_going_back_before_the_reader_answers_asks_for_the_first_page_again(self):
        mod = _load_modal_kit()
        boss, reader, _tab = self._reader("palette")
        for page in ("usage", "palette"):
            mod.handle_result(["modal-kit.py", page], "", 3, boss)
        self.assertIn('"palette"', reader.write_to_child.call_args.args[0])
        boss.mark_window_for_close.assert_not_called()

    def test_the_inbox_shortcut_closes_the_activity_page(self):
        mod = _load_modal_kit()
        boss, reader, _tab = self._reader("activity")
        mod.handle_result(["modal-kit.py", "inbox"], "", 3, boss)
        boss.mark_window_for_close.assert_called_once_with(reader)

    def test_a_shortcut_from_another_pane_brings_the_card_into_focus(self):
        mod = _load_modal_kit()
        other = Pane(1, 30, 10)
        boss, reader, tab = self._reader("palette", other)
        mod.handle_result(["modal-kit.py", "usage"], "", 3, boss)
        tab.set_active_window.assert_not_called()
        tab.active_window, reader._kirx_page = other, None
        mod.handle_result(["modal-kit.py", "usage"], "", 1, boss)
        tab.set_active_window.assert_called_once_with(reader)

    def test_the_text_card_keeps_your_pane_when_the_page_changes(self):
        mod = _load_modal_kit()
        mod._colors = lambda: "{}"
        first, big, yours = Pane(1, 20, 10), Pane(2, 80, 40), Pane(4, 20, 10)
        card = Pane(3, 80, 40, overlay_parent=big, user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: "palette"})
        card.child = types.SimpleNamespace(cmdline=["kitty", "+runpy", "palette-kit.py", "--origin", "4", "--colors", "{}"])
        tab = [first, big, yours, card]
        for w in tab:
            w.tab = tab
        boss = MagicMock()
        boss.listening_on = ""
        boss.window_id_map = {w.id: w for w in tab}
        mod.handle_result(["modal-kit.py", "usage"], "", 3, boss)
        boss.mark_window_for_close.assert_called_once_with(card)
        self.assertEqual(boss.run_kitten_with_metadata.call_args.kwargs["args"][:2], ("--origin", "4"))

    def test_the_same_usage_modal_toggles_closed(self):
        mod = _load_modal_kit()
        origin = Pane(1, 20, 10)
        overlay = Pane(3, 80, 40, overlay_parent=origin, user_vars={M.MODAL_VAR: "1", M.MODAL_KIND_VAR: "usage"})
        tab = [origin, overlay]
        origin.tab = overlay.tab = tab
        boss = MagicMock()
        boss.listening_on = ""
        boss.window_id_map = {1: origin, 3: overlay}
        mod.handle_result(["/repo/python/modal-kit.py", "usage"], "", 1, boss)
        boss.run_kitten_with_metadata.assert_not_called()
        boss.mark_window_for_close.assert_called_once_with(overlay)


class PaletteResultCwdTests(unittest.TestCase):
    """Codex on the trial branch: New session from the palette opened in the background process's folder, not the pane's."""

    def test_the_action_runs_in_the_origin_panes_folder(self):
        import tempfile, types
        pk = _load_palette()
        calls = []
        with tempfile.TemporaryDirectory() as d:
            win = types.SimpleNamespace(child=types.SimpleNamespace(current_cwd=d, cwd="/"))
            boss = types.SimpleNamespace(window_id_map={5: win},
                                         run_background_process=lambda cmd, **kw: calls.append(kw))
            pk.handle_result(["palette-kit.py", "--origin", "5"], '{"op": "run", "id": "newsession"}', 5, boss)
        self.assertEqual(calls[0].get("cwd"), d)
        self.assertEqual(calls[0]["env"], {"KITTY_WINDOW_ID": "5"})


class DimmedTests(unittest.TestCase):
    """The pane's own text lies dim behind the card. It comes from a program, so nothing but its colours may reach the overlay."""

    def test_colours_stay_and_are_dimmed_again_after_each(self):
        self.assertEqual(M.dimmed("a \x1b[31mred\x1b[m b\n"), "\x1b[0;2ma \x1b[31m\x1b[2mred\x1b[m\x1b[2m b\x1b[0m")

    def test_links_titles_cursor_moves_and_controls_go(self):
        evil = "a\x1b]8;;http://x.test\x1b\\link\x1b]8;;\x1b\\\x1b]0;title\x07\x1b[2J\x1b[10;10H\x9b31m\x07\x1bPq#0\x1b\\z"
        out = M.dimmed(evil)
        self.assertEqual(out.count("\x1b"), 2)                    # the opening and the closing colour
        self.assertNotIn("http", out)
        self.assertNotIn("title", out)
        self.assertTrue("link" in out and out.endswith("z\x1b[0m"))

    def test_nothing_is_nothing(self):
        self.assertEqual(M.dimmed(""), "\x1b[0;2m\x1b[0m")



class AboveTests(unittest.TestCase):
    def test_center_on_window_even_with_narrow_origin(self):
        import kittymux_above as above
        self.assertEqual(above.position(1240, 800, 330, 500), (455, 110))
        self.assertEqual(above.position(1240, 800, 220, 150, (70, 90)), (70, 90))

    def test_keep_top_between_pages_and_clamp_to_device_margin(self):
        import kittymux_above as above
        self.assertEqual(above.position(1241, 800, 330, 100, top=110), (455, 110))
        self.assertEqual(above.position(1240, 800, 330, 750, margin=22), (455, 22))
        self.assertEqual(above.position(1240, 800, 330, 100, (1239, 799)), (902, 692))

    def test_one_local_listing_and_no_picker_process_match_pick_json(self):
        import json
        import subprocess
        import tempfile
        import time
        from pathlib import Path
        from unittest.mock import patch
        import kittymux_inbox as inbox
        import kittymux_journal as journal
        mod = _load_palette()
        with tempfile.TemporaryDirectory() as d, patch.dict(os.environ, {
                "HOME": d, "KITTYMUX_STATE": d, "KITTYMUX_SOCKET_DIRS": d, "KITTY_LISTEN_ON": "",
                "KITTYMUX_TARGET": "", "XDG_CONFIG_HOME": d, "PATH": d}):
            Path(d, "claude").touch(mode=0o700)
            now = time.time()
            for i, kind in enumerate(("done", "question", "permission")):
                inbox.add(d, inbox.make_event(kind, "claude", i+1, "hook", now - 150 - 180*i, pid=42,
                                              body="private text", private=True))
            records = {}
            for i in range(2):
                journal.observe(records, dict(agent="claude", cwd=d, argv=["claude", "private argument"],
                                              tab="Topic", kitty_pid=2**22 + 7, wid=i+1), now - 630 - i)
            journal.flush(d, records, now)
            expected = json.loads(subprocess.check_output([sys.executable, mod._ROOT / "bin/kittymux", "pick", "--json"]))
            self.assertEqual([r["kind"] for r in expected], ["event"]*3 + ["closed", "new", "new", "utility"])
            self.assertEqual([str(r["action"]["w"]) for r in expected[:3]], ["3", "2", "1"])
            self.assertNotIn("private", json.dumps(expected))
            with patch.object(mod, "_STATE_DIR", d), patch.object(mod, "_rc", return_value="[]") as rc, patch.object(mod, "_cli") as cli:
                *_, rows, _away = mod.read_palette()
            rc.assert_called_once_with("ls", timeout=6)
            cli.assert_not_called()
            self.assertEqual(rows, expected)

    def test_failed_local_listing_cannot_leave_the_palette_hidden(self):
        import subprocess
        from unittest.mock import patch
        mod = _load_palette()
        with patch.object(mod, "_rc", side_effect=subprocess.TimeoutExpired("ls", 6)), patch.object(mod, "read_rows", return_value=[]) as rows:
            self.assertEqual(mod.read_palette()[:6], ([], [], [], False, [], []))
            rows.assert_called_once_with([])

    def test_news_counts_as_seen_only_once_it_is_on_screen(self):
        from unittest.mock import patch
        import kittymux_away as away
        mod = _load_palette()
        ui = mod.Palette("palette")
        ui.px, ui._measure, ui._draw_px, ui.flush = True, MagicMock(), MagicMock(), MagicMock()
        ui._bg = lambda fn, apply: apply(fn())
        with patch.object(mod.kittymux_inbox, "mark_away_seen") as mark:
            ui.draw_screen()                                      # still reading: nothing is drawn
            mark.assert_not_called()
            news = mod.P._item(away.GROUP, "Finished run", "", ("", "text"), "", "", {"op": "jump", "pid": 1, "w": "1"})
            ui.data["palette"] = ([], [], [], False, [], [], away.AwaySummary([news], ["e1"], set()))
            ui.cur.query = "zzzznoresult"                         # typed while the list was being read: the news is filtered out
            ui._relist()
            ui.draw_screen()
            mark.assert_not_called()
            ui.cur.query = ""
            ui._relist()
            ui.draw_screen()
            ui.draw_screen()
        mark.assert_called_once()
        self.assertEqual(mark.call_args.kwargs["ids"], ["e1"])

    def test_a_broken_inbox_cannot_hide_the_palette(self):
        from unittest.mock import patch
        import kittymux_away as away
        mod = _load_palette()
        with patch.object(mod, "_rc", return_value="[]"), patch.object(mod, "read_rows", return_value=[]), \
                patch.object(away, "for_palette", side_effect=ValueError):
            self.assertIsNone(mod.read_palette()[-1])

    def test_each_kitty_supplies_only_its_own_agent_details(self):
        import json
        import tempfile
        import time
        from pathlib import Path
        from unittest.mock import patch
        import kittymux_inbox as inbox
        import kittymux_sockets as sockets
        mod = _load_palette()

        def listing(title):
            pane = dict(id=7, title=title, foreground_processes=[dict(cmdline=["claude", "private argument"])])
            return [dict(id=1, tabs=[dict(id=1, title=title, windows=[pane])])]

        with tempfile.TemporaryDirectory() as d, patch.object(mod, "_STATE_DIR", d):
            for pid in (42, 43):
                Path(d, f"scan-{pid}.json").write_text(json.dumps({"7": {"agent": "claude", "state": "waiting"}}))
                inbox.add(d, inbox.make_event("question", "claude", 7, "hook", time.time()-pid, pid=pid))
            sources = ["unix:/sample/mykitty-42", "unix:/sample/mykitty-43"]
            with patch.object(sockets, "discover", return_value=sources), patch.object(os, "getppid", return_value=42), \
                    patch.object(mod.subprocess, "run", return_value=types.SimpleNamespace(returncode=0, stdout=json.dumps(listing("Remote task")))) as run:
                rows = mod.read_rows(listing("Local task"))
            run.assert_called_once()
            self.assertEqual(run.call_args.args[0], ["kitty", "@", "--to", sources[1], "ls"])
            self.assertIn("Remote task", rows[0]["text"])
            self.assertIn("Local task", rows[1]["text"])
            self.assertNotIn("private argument", json.dumps(rows))

    def test_the_palette_waits_for_the_whole_list_even_on_a_slow_read(self):
        from unittest.mock import patch
        mod = _load_palette()
        for view in ([], [800, 640, 1, 0, 0]):
            ui = mod.Palette("palette")
            ui.viewport, ui.px = view, True
            ui.asyncio_loop, ui.write, ui._bg = MagicMock(), MagicMock(), MagicMock()
            ui._measure = MagicMock()
            ui._draw_px, ui.flush = MagicMock(), MagicMock()
            with patch.object(mod.R, "Feed"):
                ui._open("palette")
            if ui.asyncio_loop.call_later.called:
                ui.asyncio_loop.call_later.call_args.args[1]()
            ui._draw_px.assert_not_called()
            self.assertFalse(ui.shown)
            ui._bg.assert_called_once()
            ui._bg.call_args.args[1](([], [], [], False, [], [], None))
            ui._draw_px.assert_called_once()

    def test_a_slow_list_shows_the_card_after_a_moment_instead_of_nothing(self):
        mod = _load_palette()
        ui = mod.Palette("keys")
        ui.viewport, ui.fixed_top = [800, 640, 1, 0, 0], None
        ui.asyncio_loop, ui.pal, ui.px = MagicMock(), None, True
        ui._measure, ui._draw_px, ui.flush = MagicMock(), MagicMock(), MagicMock()
        ui._await_rows()
        delay, show = ui.asyncio_loop.call_later.call_args.args
        ui.draw_screen()
        ui._draw_px.assert_not_called()
        show()
        self.assertEqual(delay, mod.READY_S)
        ui._draw_px.assert_called_once()
        ui.asyncio_loop.call_later.return_value = MagicMock()
        ui._await_rows()                                          # another page: waits again, and the first timer is spent
        show()
        ui._draw_px.assert_called_once()

    def test_page_change_retires_old_row_targets_before_results_arrive(self):
        mod = _load_palette()
        ui = mod.Palette("keys")
        ui.viewport, ui.px = [800, 640, 1, 0, 0], True
        ui.rect, ui.hits, ui.clear = (0, 0, 330, 400), ((80, 108, 2),), (280, 320)
        ui.asyncio_loop, ui.write, ui._read, ui._measure = (MagicMock() for _ in range(4))
        ui._open("keys")
        self.assertIsNone(ui._target(types.SimpleNamespace(pixel_x=30, pixel_y=90)))
        self.assertIsNone(ui._target(types.SimpleNamespace(pixel_x=300, pixel_y=20)))
        self.assertEqual(ui._target(types.SimpleNamespace(pixel_x=500, pixel_y=100)), "outside")

    def test_ready_page_does_not_wake_up_to_redraw_the_same_image(self):
        mod = _load_palette()
        ui = mod.Palette("keys")
        ui.viewport, ui.px = [800, 640, 1, 0, 0], True
        ui.asyncio_loop, ui._measure, ui._draw_px, ui.flush = (MagicMock() for _ in range(4))
        ui._await_rows()
        timer = ui.asyncio_loop.call_later.return_value
        ui.data["keys"] = []
        ui.draw_screen()
        timer.cancel.assert_called_once()
        ui.asyncio_loop.call_later.call_args.args[1]()
        ui._draw_px.assert_called_once()

    def test_press_drag_off_then_release_does_not_choose(self):
        mod = _load_palette()
        ui = mod.Palette("tab")
        ui.viewport = [800, 640, 1, 0, 0]
        ui.px, ui.rect, ui.hits = True, (0, 0, 208, 156), ((8, 36, 0), (36, 64, 1))
        ui.shown = [{"action": {"op": "focus-tab", "tab": i}} for i in (1, 2)]
        ui.draw_screen = ui.asyncio_loop = MagicMock()
        ui.on_click = MagicMock()
        def mouse(kind, y):
            ui.on_mouse_event(types.SimpleNamespace(type=types.SimpleNamespace(name=kind), buttons=1, pixel_x=60, pixel_y=y))
        mouse("PRESS", 35)
        mouse("MOVE", 37)
        mouse("RELEASE", 37)
        ui.on_click.assert_not_called()
        mouse("PRESS", 37)
        mouse("RELEASE", 38)
        ui.on_click.assert_called_once()

    def hovering(self, page="palette"):
        mod = _load_palette()
        ui = mod.Palette(page)
        ui.viewport, ui.px, ui.rect = [800, 640, 1, 0, 0], True, (0, 0, 208, 600)
        ui.hits = tuple((28 * i, 28 * i + 28, i) for i in range(20))
        ui.shown = [{"action": {"op": "focus-tab", "tab": i}} for i in range(20)]
        ui.cur.count, queue, drawn = 20, [], []
        ui.asyncio_loop = types.SimpleNamespace(call_soon=lambda fn: queue.append(fn) or fn)
        ui._tui_loop = types.SimpleNamespace(total_pending_bytes_to_write=0)
        ui.draw_screen = lambda: drawn.append(ui.cur.index)
        move = lambda i: ui.on_mouse_event(types.SimpleNamespace(  # noqa: E731
            type=types.SimpleNamespace(name="MOVE"), buttons=0, pixel_x=60, pixel_y=28 * i + 9))
        return ui, queue, drawn, move

    def test_a_sweep_over_the_rows_draws_the_last_one_once(self):
        ui, queue, drawn, move = self.hovering()
        for i in range(1, 20):
            move(i)
        self.assertEqual((len(queue), drawn), (1, []))
        queue.pop()()
        self.assertEqual(drawn, [19])
        for _ in range(5):                                        # a held arrow key is the same flood
            ui._move(-1)
        queue.pop()()
        self.assertEqual((drawn, queue), ([19, 14], []))

    def test_a_drawing_waits_for_the_last_picture_to_leave(self):
        ui, queue, drawn, move = self.hovering()
        ui._tui_loop.total_pending_bytes_to_write = 9000
        move(3)
        queue.pop()()
        self.assertEqual((drawn, queue), ([], []))                # and it does not spin while it waits
        move(4)
        ui._tui_loop.total_pending_bytes_to_write = 0
        queue.pop()()
        self.assertEqual(drawn, [4])
        ui._tui_loop.total_pending_bytes_to_write = 9000
        move(5)
        queue.pop()()
        ui._tui_loop.total_pending_bytes_to_write = 0
        ui.on_writing_finished()
        queue.pop()()
        self.assertEqual(drawn, [4, 5])
        ui.on_writing_finished()                                  # nothing new: a still card costs nothing
        self.assertEqual(queue, [])
        move(6)
        ui.alive = False
        queue.pop()()
        self.assertEqual(drawn, [4, 5])

    def test_an_escape_pressed_while_the_card_starts_closes_it(self):
        mod = _load_palette()
        move = "\x1b[<35;10;50M"
        for data, held, later, closes in (("\x1b", "\x1b", "\x1b", True), ("\x1b\x1b", "\x1b\x1b", "", True), ("\x1b" + move, "", "", True),
                                          (move, "", "", False), ("\x1b[200~a\x1b\x1bb\x1b[201~", "", "", False), (move + "\x1b", "\x1b", "\x1b[<35", False), ("\x1b[", "\x1b[", "\x1b[", False)):
            with self.subTest(data), unittest.mock.patch.object(mod.Handler, "__enter__", lambda ui: None, create=True):
                ui = mod.Palette("palette")
                ui.asyncio_loop, ui.quit_loop = MagicMock(), MagicMock()
                ui._tui_loop = types.SimpleNamespace(parse_input_from_terminal=lambda data, paste: held, read_buf="")
                ui.__enter__()
                self.assertEqual(ui._tui_loop.parse_input_from_terminal(data, False), held)
                ui._tui_loop.read_buf = later                     # what the loop holds 20 ms on
                for call in ui.asyncio_loop.call_later.call_args_list:
                    call.args[1]()
                self.assertEqual(ui.quit_loop.called, closes)

    def test_menu_leaves_the_left_mask_and_one_right_copy_clear(self):
        import kittymux_above as above
        place = lambda h, pointer, width=1240: above.menu_place(width, 600, 208, h, pointer, None, 250, 12)
        self.assertEqual(place(156, (70, 480)), (70, 432, 156))
        self.assertEqual(place(156, (1, 30)), (12, 30, 156))
        self.assertEqual(place(156, (100, 92)), (100, 92, 156))
        left, top, h = place(550, (70, 90))
        self.assertTrue(left >= 250 and h == 550 and top + h <= 600)
        self.assertLessEqual(place(550, (70, 90), width=300)[2], 298)
        self.assertEqual(place(550, (400, 20)), (400, 20, 550))

    def test_a_narrow_window_narrows_the_menu_to_keep_the_mask_clear(self):
        import kittymux_above as above
        import kittymux_cardpx as cards
        mod = _load_palette()
        ui = mod.Palette("tab")
        for window, inset in ((160, 8), (180, 12), (1240, 12)):
            ui.viewport = [window, 600, 1, 72, inset]
            room, _ = ui._pixel_room(1)
            w = int(min(cards.MENU_WIDTH, max(cards.MIN_CARD_W, room - 2 * cards.MARGIN), room))
            left = above.menu_place(window, 600, w, 156, (40, 100), None, 72, inset)[0]
            self.assertGreaterEqual(left, inset, window)
            self.assertLessEqual(left + w, window)
        self.assertEqual(w, cards.MENU_WIDTH)

    def test_the_reader_answering_ends_the_wait_for_that_page_only(self):
        import kittymux_above as above
        reader = types.SimpleNamespace(_kirx_page="usage")
        for value, left in (("palette", "usage"), ("usage", None)):
            above.Layer.page_open(None, None, reader, {"key": M.MODAL_KIND_VAR, "value": value})
            self.assertEqual(reader._kirx_page, left)

    def test_enter_waits_until_the_new_list_is_on_screen(self):
        mod = _load_palette()
        ui = mod.Palette("palette")
        ui.shown, ui.quit_loop = [{"action": {"op": "kitty", "id": "newagent"}}], MagicMock()
        enter = types.SimpleNamespace(type="press", key="ENTER", mods=0, text="")
        ui.ready_timer = MagicMock()
        ui.on_key_event(enter)
        ui.quit_loop.assert_not_called()
        ui.ready_timer = None
        ui.on_key_event(enter)
        ui.quit_loop.assert_called_once()

    def test_releasing_on_a_row_that_does_nothing_takes_the_pressed_look_off(self):
        mod = _load_palette()
        ui = mod.Palette("usage")
        ui.viewport, ui.px, ui.rect, ui.hits = [800, 640, 1, 0, 0], True, (0, 0, 208, 156), ((8, 36, 0),)
        ui.shown = [{"action": None}]
        seen = []
        ui.draw_screen = lambda: seen.append(ui.pressed)
        for kind in ("PRESS", "RELEASE"):
            ui.on_mouse_event(types.SimpleNamespace(type=types.SimpleNamespace(name=kind), buttons=1, pixel_x=60, pixel_y=20))
        self.assertEqual([bool(p) for p in seen], [True, False])

    def asking(self, viewport=True):
        """The request page with Allow on its fourth row, as its reader fills it; `held` is the record of the request that waits."""
        mod = _load_palette()
        ui = mod.Palette("request", {"pid": 4242, "w": "7", "agent": "claude", "kind": "permission", "body": "Allow Bash?"})
        ui.viewport, ui.px, ui.rect, ui.hits = [800, 640, 1, 0, 0] if viewport else None, True, (0, 0, 208, 156), tuple((28 * i, 28 * i + 28, i) for i in range(5))
        ui.draw_screen, ui._measure, ui._request_room, ui.quit_loop, picked = (lambda: None), (lambda: None), (lambda: (56, 99)), MagicMock(), []

        def show(**held):
            offer = {"agent": "claude", "request": {"id": "a" * 16, "what": "Run: make lint", "cwd": "/work", **held}, "menu": "", "reply": "", "state": "waiting"}
            ui.data["request"] = {"offer": offer, "plan": None, "since": 0.0, "asked": True}
            ui._rebuild()

        def mouse(kind, row=3):
            ui.on_mouse_event(types.SimpleNamespace(type=types.SimpleNamespace(name=kind), buttons=1, pixel_x=60, pixel_y=28 * row + 9, cell_x=60, cell_y=28 * row + 9))
        choose = mod.AC.choose                    # turning a page is no answer
        patch = mock.patch.object(mod.AC, "choose", lambda *a: choose(*a) if a[1].get("op") == "review" else picked.append(a[1]) or True)
        patch.start()
        self.addCleanup(patch.stop)
        show()
        self.assertEqual(ui.shown[3]["title"], "Allow")
        return ui, show, mouse, picked

    def test_a_press_holds_its_request_and_never_lands_on_another(self):
        for viewport in (True, False):
            for row in (2, 3, 4):                                 # its pane, Allow, Deny
                for other in ({"id": "b" * 16, "what": "Run: make test"}, {"what": "Run: rm -rf /srv"}, {"cwd": "/srv"}):
                    ui, show, mouse, picked = self.asking(viewport)
                    mouse("PRESS", row)
                    show(**other)
                    mouse("RELEASE", row)
                    self.assertEqual((picked, ui.quit_loop.called), ([], False), (viewport, row, other))
                ui, show, mouse, picked = self.asking(viewport)
                mouse("PRESS", row)
                show()                                            # read again, and still the same
                mouse("RELEASE", row)
                self.assertEqual(len(picked), 1)

    def test_a_key_held_down_picks_once(self):
        ui, show, _mouse, picked = self.asking()
        ui.cur.index, ui.moved = 3, True
        ui.on_key_event(types.SimpleNamespace(type="press", key="ENTER", mods=0, text=""))
        show(id="b" * 16, what="Run: make test")
        ui.cur.index = 3
        for _ in range(3):
            ui.on_key_event(types.SimpleNamespace(type="repeat", key="ENTER", mods=0, text=""))
        self.assertEqual([a["request"]["id"] for a in picked], ["a" * 16])

    def test_only_a_new_position_can_steer_the_pick(self):
        import kittymux_above as above
        self.assertIsNone(above.mouse_code(0, -1, -1, (30, 50), (30, 50)))
        self.assertEqual(above.mouse_code(0, -1, -1, (10, 50), (30, 50)), "\x1b[<35;10;50M")
        self.assertEqual(above.mouse_code(0, 0, 0, (30, 50), (30, 50)), "\x1b[<0;30;50m")


if __name__ == "__main__":
    unittest.main()
