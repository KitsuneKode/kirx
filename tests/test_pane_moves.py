"""Pane handles and destinations use the geometry the user sees."""
import os
import sys
import unittest
from types import SimpleNamespace as NS

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_cards as cards
import kittymux_float as floats


class Moves(unittest.TestCase):
    def test_nested_split_returns_next_to_sibling(self):
        class Pair:
            horizontal = False
            one, two = 4, 7

            def find_window_in_tree(self, gid):
                return [(self, self.one == gid)]

        windows = NS(group_for_window=lambda w: w, group_for_id=lambda gid: NS(windows=[NS(id=gid+10)]))
        tab = NS(windows=windows, current_layout=NS(pairs_root=Pair()))
        self.assertEqual(floats.neighbour(tab, NS(id=7)), (14, "bottom"))
        self.assertEqual(floats.neighbour(tab, NS(id=4)), (17, "top"))
        Pair.horizontal = True
        self.assertEqual(floats.neighbour(tab, NS(id=4)), (17, "left"))
        self.assertEqual(floats.neighbour(tab, NS(id=7)), (14, "right"))

    def test_float_controls_even_with_long_program(self):
        for scale in (1, 4/3):
            _, actions = cards.targets((0, 0, 270, 320), scale, True, 800, cards.FLOAT_ACTIONS)
            self.assertEqual(tuple(dict(actions)), ("back", "minimise", "zoom", "close"))

    def test_sidebar_drop_never_uses_attention_ink(self):
        from unittest.mock import Mock
        from kittymux_panedrag import paint
        pt = Mock(s=1)
        pal = NS(text=1, muted=2, accent=3)
        for dest in (("before", 0), ("before", 6), ("tab", 6)):
            paint(pt, [NS(kind="tab", y0=50, y1=90, tab_id=6)], pal, 240, 400, dest)
            self.assertEqual(pt.fill_rrect.call_args.args[5], pal.text)

    def test_preview_matches_visible_rows(self):
        from kittymux_panedrag import sidebar_target
        bands = [NS(kind="tab", y0=50, y1=90, tab_id=6), NS(kind="tab", y0=90, y1=130, tab_id=2)]
        self.assertEqual(sidebar_target(bands, 60), ("tab", 6))
        self.assertEqual(sidebar_target(bands, 89), ("before", 2))
        self.assertEqual(sidebar_target(bands, 90), ("before", 2))
        self.assertEqual(sidebar_target(bands, 160), ("before", 0))

    def test_waiting_child_keeps_its_group_open_and_does_not_steal_tab_steps(self):
        from unittest.mock import patch
        import kittymux_groups as groups
        import kittymux_closeguard as guard

        home = NS(id=3, os_window_id=1)
        child = NS(id=9, title="pending")
        home.windows = NS(_kirx_filtered=True)
        child._kirx_min, child.tabref = "split", lambda: home
        class Manager(list):
            os_window_id = 1
        tm = Manager([home])
        boss = NS(window_id_map={9: child}, os_window_map={1: tm})
        rows = [groups.Row(i, "Shell", "web") for i in range(1, 10)]
        with patch.object(guard, "window_states", return_value={"9": ("waiting", "claude")}):
            result = floats.with_minimised(boss, tm, rows)
        for activity in (False, True):
            grouped = groups.sidebar(result, (), {}, activity=activity)
            self.assertEqual(groups.needs_you(grouped), 1)
            self.assertEqual(grouped[0].rows[3].restore, 9)
            self.assertEqual(groups.step(grouped, 3, 1), 4)
        self.assertTrue(groups.sidebar(rows, (), {})[0].hidden)

    def test_gone_home_returns_to_origin_manager_not_another_window(self):
        current = NS(id=3)
        boss = NS(os_window_map={1: NS(active_tab=NS(id=1)), 2: NS(active_tab=current)}, tab_for_id=lambda _: None)
        w = NS(user_vars={floats.HOME_VAR: "4"}, _kirx_main=2)
        self.assertIs(floats._destination(boss, w), current)

    def test_palette_and_menu(self):
        import kittymux_palette as palette
        import kittymux_pages as pages
        floating = [{"window": 3, "title": "Build"}]
        entries = palette.build([], [], floats=floating, origin=3)
        self.assertTrue(any(it["title"] == "Put back floating pane" for it in entries))
        for query in ("minimize pane", "maximize", "put back"):
            self.assertTrue(palette.filter_items(entries, query), query)
        items = pages.tab(dict(id=7, title="Build", muted=False, floating=True, hidden=floating))
        self.assertIn("Put back", [i["title"] for i in items])
        self.assertIn({"op": "float-show", "window": 3}, [i["action"] for i in items])

    def test_only_drag_escape_is_consumed(self):
        from unittest.mock import Mock, patch
        import kittymux_panedrag as drag

        boss, key = NS(_kirx_drag=Mock()), NS(key=5)
        original = Mock(return_value=False)
        with patch.dict(sys.modules, {"kitty.fast_data_types": NS(GLFW_FKEY_ESCAPE=5)}):
            self.assertTrue(drag.keys(original)(boss, key))
            boss._kirx_drag.cancel.assert_called_once()
            original.assert_not_called()
            boss._kirx_drag = None
            self.assertFalse(drag.keys(original)(boss, key))
            original.assert_called_once_with(boss, key)

    def test_overlay_belongs_to_its_real_base_or_action_is_refused(self):
        import kittymux_modal as modal
        victim = NS(id=1, is_active=False)
        base = NS(id=2, is_active=False)
        overlay = NS(id=3, overlay_parent=base, is_active=True)
        self.assertEqual(modal.origin_pane_id([victim, base, overlay], 3), 2)
        self.assertIsNone(modal.origin_pane_id([victim, overlay], 3))
        self.assertIsNone(modal.origin_pane_id([victim], 99))

    def test_action_with_vanished_target_never_uses_another_pane(self):
        import kittymux_tabactions as actions
        from tests.test_tabactions import Boss, Tab
        boss = Boss([Tab(4, [7])])
        for key in actions.PANE:
            self.assertFalse(actions.run(boss, key, 4, target_window_id=8))
        self.assertFalse(boss.calls)

    def test_minimised_panes_are_discoverable_in_the_original_tab(self):
        data = [{"id": 1, "wm_class": "kitty", "tabs": [{"id": 2, "windows": [
            {"id": 3, "title": "visible"}, {"id": 4, "title": "hidden", "kirx_minimised": "split"}
        ]}]}]
        row, = floats.floats_from_ls(data)
        self.assertEqual((row["window"], row["home"], row["minimized"]), (4, 2, True))

    def test_window_close_requires_the_same_members_to_still_be_present(self):
        from unittest.mock import Mock
        import kittymux_minimise as panes

        main = NS(id=1)
        child = NS(id=2, _kirx_min="split")
        tm = NS(active_window=main, confirm_close_window_id=0)
        tab = [main, child]
        boss = NS(confirm=Mock(return_value=NS(id=3)), window_id_map={})
        answer = Mock()
        self.assertTrue(panes.question(boss, tm, [tab], "tab", answer))
        callback = boss.confirm.call_args.args[1]
        callback(False)
        answer.assert_called_with(False)
        tab.append(NS(id=4))
        callback(True)
        answer.assert_called_with(False)
        tab.pop()
        callback(True)
        answer.assert_called_with(True)

    def test_layout_view_does_not_change_group_ownership_or_history(self):
        from unittest.mock import Mock
        import kittymux_minimise as panes

        child = NS(_kirx_min="split", set_visible_in_layout=Mock())
        class Group(NS):
            def __iter__(self):
                return iter(self.windows)

        left, right = Group(windows=[child], docks=[]), Group(windows=[NS()])
        windows = NS(groups=[left, right], active_main_group=right, _active_group_idx=1, _kirx_filtered=True)
        layout = panes.filtered(windows)
        self.assertEqual(layout.groups, [right])
        self.assertEqual(layout._active_group_idx, 0)
        self.assertEqual(windows.groups, [left, right])
        self.assertEqual(windows._active_group_idx, 1)
        child.set_visible_in_layout.assert_called_once_with(False)

    def test_missing_kitty_method_leaves_native_behaviour_alone(self):
        import kittymux_barsize as bars
        owner = NS()
        self.assertFalse(bars._hook(owner, "absent", lambda _: self.fail()))
        self.assertFalse(hasattr(owner, "absent"))

    def test_waiting_child_gets_the_only_text_slot(self):
        from unittest.mock import patch
        import kittymux_minimise as panes
        import kittymux_closeguard as guard

        class Tab(list):
            windows = NS(_kirx_filtered=True)

        tab = Tab([NS(id=i, title=str(i), _kirx_min="split") for i in (4, 5, 6)])
        tm = NS(tab_for_id=lambda _: tab)
        states = {"4": ("idle", ""), "5": ("working", "codex"), "6": ("waiting", "claude")}
        with patch.object(guard, "window_states", return_value=states):
            panes.text_rows(tm, 1, 1, NS(cursor=NS()), 2, 4, lambda *_: None, True)
        self.assertEqual(tm._kirx_text_hits, {3: 6})

    def test_workflow_cleanup_waits_for_both_writers_before_removing_state(self):
        from pathlib import Path
        import subprocess
        import tempfile

        source = Path(__file__).with_name("smoke_workflows.sh").read_text()
        cleanup = source[source.index("cleanup()"):source.index("trap cleanup")]
        with tempfile.TemporaryDirectory() as tmp:
            command = '''
T=$1/rig
mkdir "$T"
XPID=""
writer() {
    trap 'sleep .08; touch "$1/finished-$BASHPID"; exit 0' TERM
    touch "$1/ready-$BASHPID"
    while :; do sleep .02; done
}
writer "$1" & APID=$!
writer "$1" & BPID=$!
until [[ -e $1/ready-$APID && -e $1/ready-$BPID ]]; do sleep .01; done
cleanup
[[ -e $1/finished-$APID && -e $1/finished-$BPID && ! -e $T ]]
'''
            self.assertEqual(subprocess.run(["bash", "-c", cleanup + command, "test", tmp], timeout=4).returncode, 0)

    def test_restore_unzooms_the_previous_owner_before_geometry(self):
        from unittest.mock import Mock
        import kittymux_minimise as panes
        seen = []
        old = NS(id=8, windows=[NS()])
        target = NS(id=9, windows=[NS(_kirx_min="split")])
        class Windows:
            groups = [old, target]
            active_main_group = target
            _active_group_idx = 1
            @property
            def active_group(self):
                return self.groups[self._active_group_idx]
        def action(name, args, windows):
            seen.append((name, args, windows.active_group.id))
        layout = NS(layout_state=lambda: {"maximized": [{"window_id": 8, "is_horizontal": True}]}, layout_action=action)
        tab = NS(windows=Windows(), current_layout=layout, relayout=lambda: seen.append("layout"))
        panes.focus(Mock())(tab)
        self.assertEqual(seen, [("maximize", ("horizontal",), 8), "layout"])
        self.assertIs(tab.windows.active_group, target)

    def test_after_native_confirmation_do_not_ask_again(self):
        from unittest.mock import Mock
        import kittymux_minimise as panes
        class Tab(list):
            def tab_manager_ref(self):
                return tm
        w = NS(id=1, _kirx_min="split", close_confirmed=True)
        tab = Tab([w])
        tm = NS(active_tab=tab, confirm_close_window_id=0, active_window=w)
        boss = NS(confirm=Mock(), window_id_map={1: w})
        close = Mock()
        panes.close_tab(close)(boss, tab)
        boss.confirm.assert_not_called()
        close.assert_called_once_with(boss, tab)

    def test_explicit_focus_preserves_float_kind(self):
        from unittest.mock import patch
        import kittymux_minimise as panes
        w = NS(id=4, os_window_id=1, _kirx_min="float")
        boss = NS(window_id_map={4: w})
        def activate(boss, wid, **kwargs):
            w._kirx_min = None
            return 1
        def detach(boss, window):
            window.os_window_id = 2
            return True
        with patch.object(floats, "float_window", side_effect=detach) as move:
            self.assertEqual(panes.explicit_focus(activate)(boss, 4, switch_os_window_if_needed=True), 2)
            move.assert_called_once_with(boss, w)

    def test_recognise_card_readers_without_closing_unrelated_programs(self):
        import kittymux_minimise as panes
        import kittymux_modal as modal

        def reader(*cmd):
            return NS(child=NS(cmdline=list(cmd)), actions_on_close=[object()])

        for kind in modal.KINDS:
            card = reader("kitty", "+runpy", "from kittens.runner import main; main()", "/cfg",
                          "/cfg/palette-kit.py", "--page", kind)
            self.assertTrue(panes.is_reader(card), kind)
        for kind in ("yesno", "line"):
            self.assertTrue(panes.is_reader(reader("/usr/bin/kitten", "ask", "--type", kind)))
        for cmd in (("vim", "palette-kit.py"), ("sh", "-c", "kitten ask"), ("kitten", "icat")):
            self.assertFalse(panes.is_reader(reader(*cmd)))

    def test_minimise_waits_for_reader_removal_even_if_reader_is_first(self):
        from unittest.mock import Mock, patch
        import kittymux_minimise as panes
        main = NS(id=1, os_window_id=1)
        reader = NS(id=2, _kirx_above=True, actions_on_removal=[], os_window_id=1)
        group = NS(windows=[reader, main])
        class Tab(list):
            windows = NS(groups=[group, NS(windows=[NS()])], group_for_window=lambda _: group)
        tab = Tab(group.windows)
        reader.tabref = main.tabref = lambda: tab
        boss = NS(window_id_map={1: main, 2: reader}, os_window_map={}, mark_window_for_close=Mock())
        with patch.dict(sys.modules, {"kitty.constants": NS(version=(0, 51, 1))}), \
                patch.object(panes, "install", return_value=True), patch.object(panes, "minimise") as park:
            self.assertTrue(floats.minimise(boss, reader))
            boss.mark_window_for_close.assert_called_once_with(reader)
            park.assert_not_called()
            group.windows.remove(reader)
            tab.remove(reader)
            del boss.window_id_map[2]
            reader.actions_on_removal[-1](reader)
            park.assert_called_once_with(tab, main, "split")

    def test_close_others_keeps_hidden_group_and_its_docks(self):
        from unittest.mock import Mock
        import kittymux_minimise as panes
        active, other, overlay, dock = (NS(id=i) for i in range(4))
        base = NS(id=4, _kirx_min="split")
        group = NS(windows=[base, overlay], docks=[NS(windows=[dock])])
        windows = NS(groups=[group], _kirx_filtered=True, iter_tab_windows=lambda: iter([active, other, base, overlay, dock]))
        tab = NS(windows=windows, active_window=active, remove_window=Mock())
        stock = Mock()
        panes.close_others(stock)(tab)
        stock.assert_not_called()
        tab.remove_window.assert_called_once_with(other)
        windows._kirx_filtered = False
        panes.close_others(stock)(tab)
        stock.assert_called_once_with(tab)

    def test_maintenance_reveals_before_reload_or_removal_but_not_dry_run(self):
        from unittest.mock import patch
        from kirx_cli import upgrade, uninstall
        calls = []
        with patch.object(upgrade, "_sockets", return_value=["private"]), \
                patch.object(upgrade, "_run", side_effect=lambda cmd, timeout: calls.append(cmd[4]) or (0, "revealed")), \
                patch("kirx_cli.sockets._ls", return_value=[{"tabs": [{"windows": [{"kirx_minimised": "split"}]}]}]), \
                patch("kirx_cli.doctor.doctor", return_value=0), patch("kirx_cli.hooks.hooks"), \
                patch.object(uninstall, "plan_uninstall", return_value=dict(conf_lines=[], links=[], files=[], font=None)), \
                patch.object(uninstall, "apply_uninstall", side_effect=lambda *_: calls.append("unlink")), \
                patch("shutil.which", return_value=None), patch("time.sleep"), patch("builtins.print"):
            self.assertEqual(uninstall.uninstall([]), 0)
            self.assertEqual(calls, [])
            self.assertEqual(upgrade.upgrade(["--no-install"]), 0)
            self.assertEqual(calls, ["kitten", "load-config", "load-config"])
            calls.clear()
            self.assertEqual(uninstall.uninstall(["--yes"]), 0)
            self.assertEqual(calls, ["kitten", "unlink"])
            calls.clear()
            with patch.object(upgrade, "_run", return_value=(0, "")):
                self.assertEqual(upgrade.upgrade(["--no-install"]), 1)
                self.assertEqual(uninstall.uninstall(["--yes"]), 1)
            self.assertEqual(calls, [], "an old kitten ignored reveal but uninstall continued")
