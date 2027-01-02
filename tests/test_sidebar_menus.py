import os
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_pages as pages
import kittymux_tabactions as actions
import kittymux_tabmenu as menu
from tests.test_tabactions import Boss, Tab


class SidebarMenus(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch("kittymux_closerule.mode", return_value="auto"))
        self.enterContext(patch("kittymux_scan._panes", return_value={}))

    def test_real_shortcuts_sections_and_conditional_rows(self):
        items = pages.tab(dict(id=3, title="Tab", muted=True, unread=True, folder=True, others=True, detach=True))
        self.assertEqual([r["title"] for r in items],
                         ["Rename…", "Split right", "Split down", "Open in its own window", "Mark as read",
                          "Unmute", "Copy folder path", "Close other tabs", "Close"])
        self.assertEqual([r["title"] for r in items if r.get("divider")], ["Mark as read", "Close other tabs"])
        self.assertEqual([r["title"] for r in items if r.get("danger")], ["Close other tabs", "Close"])
        self.assertEqual([items[i]["right"] for i in (0, 1, 2, -1)],
                         ["ctrl+alt+r", "ctrl+shift+enter", "ctrl+alt+enter", "ctrl+shift+q"])
        minimal = pages.tab(dict(id=3, title="Tab", muted=False))
        self.assertEqual([r["title"] for r in minimal], ["Rename…", "Split right", "Split down", "Mute", "Close"])
        self.assertEqual(menu.jump(items, 0, "s"), 1)
        self.assertEqual(menu.jump(items, 1, "s"), 2)
        self.assertEqual(menu.jump(items, 2, "s"), 1)

    def test_batch_asks_once_and_never_closes_new_panes_or_another_window(self):
        tabs = [Tab(1, [1]), Tab(2, [2, 3]), Tab(3, [4]), Tab(4, [5])]
        tabs[-1].os_window_id = 2
        boss = Boss(tabs)
        boss.confirm, boss.close_tab_no_confirm, boss.notification_manager = Mock(), Mock(), Mock()
        boss.active_window = tabs[0][0]
        states = {"2": ("working", "codex"), "3": ("working", "claude"), "4": ("waiting", "claude")}
        with patch("kittymux_closeguard.window_states", return_value=states):
            actions.ask_tabs(boss, 1, (2, 3, 4))
            boss.confirm.assert_called_once()
            msg, answer = boss.confirm.call_args.args
            self.assertIn("2 tabs", msg)
            self.assertEqual(msg.line, "1 agent needs you. 2 agents are working.")
            boss.close_tab_no_confirm.assert_not_called()
            tabs[1].append(tabs[0][0])
            answer(True)
            boss.close_tab_no_confirm.assert_called_once_with(tabs[2])
            boss.notification_manager.notify_with_command.assert_called_once()
            self.assertEqual(boss.notification_manager.create_notification_cmd().title, "Left 1 tab open. The layout changed.")

    def test_other_tabs_heading_and_label(self):
        tabs = [Tab(1, [1]), Tab(2, [2]), Tab(3, [3])]
        boss = Boss(tabs)
        boss.confirm = Mock()
        boss.active_window = tabs[0][0]
        with patch("kittymux_closerule.check", return_value=({"2": ("running", "nvim")}, [2])):
            actions.ask_tabs(boss, 1, [2, 3], other=True)
        self.assertEqual(boss.confirm.call_args.args[0].title, "Close 2 other tabs?")

    def test_individual_activity_row_keeps_its_pane_when_the_menu_outlives_the_hit(self):
        tab = Tab(3, [7, 8])
        boss = Boss([tab])
        tm = Mock(os_window_id=1)
        tm.__iter__ = Mock(return_value=iter([tab]))
        boss.os_window_map = {1: tm}
        origin = tab[0]
        origin.os_window_id = 1
        tab[1].tabref = lambda: tab
        boss.run_kitten_with_metadata = Mock()
        items = pages.tab(dict(id=3, title="Tab", muted=False))
        with patch.object(actions, "row_pane", return_value=8), patch.object(menu, "rows", return_value=items), \
                patch.object(menu, "_open") as opened:
            menu.open_menu(boss, origin, 3, (10, 50))
        self.assertEqual(items[-1]["title"], "Close pane")
        self.assertEqual(items[-1]["right"], actions.shortcuts()["close-pane"])
        choose = opened.call_args.args[-1]
        choose("close", None)
        self.assertIs(boss.run_kitten_with_metadata.call_args.kwargs["window"], tab[1])
        del boss.window_id_map[8]
        choose("close", None)
        boss.run_kitten_with_metadata.assert_called_once()

    def test_a_heading_menu_opened_over_a_leaving_card_acts_in_the_pane_below(self):
        import kittymux_pxbar as px
        import types
        tab = Tab(3, [7, 8])
        boss = Boss([tab])
        pane, card = tab
        card.overlay_parent, card._kirx_above = pane, True
        tab.active_window = card
        tm = types.SimpleNamespace(os_window_id=1, active_tab=tab)
        boss.call_remote_control = Mock()
        group = types.SimpleNamespace(project="web", heading=False, members=(3,), rows=(), hidden=0)
        with patch.object(px, "drawn_groups", return_value=[group]), patch.object(px, "by_activity", return_value=False), \
                patch.object(px, "fold_project"), patch.object(actions, "folder", return_value="/srv/web"), patch.object(menu, "_open") as opened:
            menu.open_bar(boss, tm, "web", (10, 50))
            del boss.window_id_map[8]                         # kitty is done with the card
            opened.call_args.args[-1]("here", None)
        self.assertIs(boss.call_remote_control.call_args.args[0], pane)

    def test_down_split_uses_the_chosen_pane(self):
        boss = Boss([Tab(1, [1]), Tab(2, [2, 3])])
        self.assertTrue(actions.run(boss, "down", 2, target_window_id=3))
        self.assertEqual(boss.calls[-1], ("combine", "launch --location=hsplit --cwd=current", 3))

    def test_a_single_other_tab_is_named_and_cancel_starts_selected(self):
        tab = Tab(3, [7])
        tab.name = "Review changes"
        boss = Boss([tab])
        boss.active_window = tab[0]
        boss.confirm = Mock()
        with patch("kittymux_closeguard.window_states", return_value={"7": ("working", "codex")}):
            actions.ask_tabs(boss, 1, [3], other=True)
        self.assertIn("Close Review changes?", boss.confirm.call_args.args[0])
        self.assertFalse(boss.confirm.call_args.kwargs["confirm_on_accept"])

    def test_narrow_group_menu_and_scaled_inset(self):
        import kittymux_above as above
        import kittymux_cardpx as cp
        import kittymux_theme as theme
        colors = theme.from_colors(dict(background=0, foreground=0xffffff))
        group = pages.menu_items("Project", 0, [[("New tab here", "here"), ("Fold", "fold")], [("Close all", "all")]])
        tab = pages.tab(dict(title="Tab", id=1, muted=False, folder=True, detach=True))
        for scale in (1, 1.375):
            a, b = [cp.render(rows, "", 0, 0, colors, 800, 600, scale, menu=True) for rows in (group, tab)]
            self.assertLess(a.width, b.width)
            x, y, h = above.menu_place(800, 600, a.width, a.height, (799, 599), None, 0, 0, scale=scale)
            self.assertGreaterEqual(min(800-x-a.width, 600-y-h), round(8*scale))

    def test_batch_names_needs_first_and_omits_zeroes(self):
        for states, expected in ((["waiting"], "1 agent needs you."),
                                 (["limited", "waiting", "working"], "2 agents need you. 1 agent is working."),
                                 (["working", "working"], "2 agents are working."),
                                 (["done"], "Codex finished, and you have not looked.\nIt will be lost.")):
            tab = Tab(2, range(1, len(states)+1))
            boss = Boss([tab])
            boss.active_window, boss.confirm = tab[0], Mock()
            with patch("kittymux_scan._RT.unread", {"1"}, create=True), \
                    patch("kittymux_closeguard.window_states", return_value={str(w.id): (s, "codex") for w, s in zip(tab, states)}):
                actions.ask_tabs(boss, 1, [2], other=True)
            self.assertEqual(boss.confirm.call_args.args[0].line, expected)

    def test_changed_tab_is_spared_and_explained_once(self):
        tabs = [Tab(1, [1]), Tab(2, [2])]
        boss = Boss(tabs)
        boss.active_window, boss.confirm, boss.close_tab_no_confirm = tabs[0][0], Mock(), Mock()
        states = {"1": ("working", "codex"), "2": ("waiting", "claude")}
        with patch("kittymux_scan._RT.unread", set(), create=True), \
                patch("kittymux_closeguard.window_states", return_value=states), \
                patch("kittymux_ask._notice", create=True) as notice:
            actions.ask_tabs(boss, 1, [1, 2], other=True)
            states["1"] = ("done", "codex")
            boss.confirm.call_args.args[1](True)
            boss.close_tab_no_confirm.assert_called_once_with(tabs[1])
            notice.assert_called_once_with(boss, "Left 1 tab open. Codex just finished.")

    def test_toggling_without_an_os_window_does_not_allocate_a_project_fold(self):
        import kittymux_pxbar as px
        with patch.object(px._S, "expanded", set()), patch.object(px._S, "folds", {}):
            px.toggle_group("web")
            self.assertNotIn(None, px._S.folds)

    def test_each_menu_close_honours_automatic_always_and_never(self):
        import kittymux_ask as ask
        import types
        opts = types.SimpleNamespace(get_options=lambda: types.SimpleNamespace(confirm_os_window_close=(0, False)))
        for mode in ("auto", "always", "never"):
            for batch in ("", "others", "all"):
                with self.subTest(mode=mode, batch=batch), patch("kittymux_closerule.mode", return_value=mode), \
                        patch("kittymux_closeguard.window_states", return_value={}), \
                        patch("kittymux_cards.foreground", return_value=(["zsh"], "")), \
                        patch.dict(sys.modules, {"kitty.fast_data_types": opts}), patch.object(ask, "question", return_value=True) as question:
                    tab = Tab(3, [1])
                    tab[0].child, tab[0].at_prompt = [], False
                    boss = Boss([tab])
                    boss.close_tab, boss.close_tab_no_confirm, boss.confirm = Mock(), Mock(), Mock()
                    boss.active_window = tab[0]
                    boss.close_windows_with_confirmation_msg = lambda *args: ("", 0)
                    ask.ask_close(boss, [3], menu=True, batch=batch)
                    if mode == "always":
                        self.assertTrue(question.called or boss.confirm.called)
                        boss.close_tab_no_confirm.assert_not_called()
                    else:
                        self.assertFalse(question.called or boss.confirm.called)
                        self.assertTrue(boss.close_tab.called or boss.close_tab_no_confirm.called)

    def test_even_a_quiet_agent_replaced_while_a_batch_asks_is_spared(self):
        tabs = [Tab(1, [1]), Tab(2, [2])]
        boss = Boss(tabs)
        boss.active_window, boss.confirm, boss.close_tab_no_confirm = tabs[0][0], Mock(), Mock()
        states = {"1": ("idle", "codex"), "2": ("working", "claude")}
        with patch("kittymux_scan._RT.unread", set(), create=True), \
                patch("kittymux_closeguard.window_states", return_value=states), patch("kittymux_ask._notice") as notice:
            actions.ask_tabs(boss, 1, [1, 2], other=True)
            states["1"] = ("idle", "claude")
            boss.confirm.call_args.args[1](True)
            boss.close_tab_no_confirm.assert_called_once_with(tabs[1])
            notice.assert_called_once_with(boss, "Left 1 tab open. What was running changed.")
