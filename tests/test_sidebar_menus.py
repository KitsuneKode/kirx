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
        boss.confirm, boss.close_tab_no_confirm = Mock(), Mock()
        boss.active_window = tabs[0][0]
        states = {"2": ("working", "codex"), "3": ("working", "claude"), "4": ("waiting", "claude")}
        with patch("kittymux_closeguard.window_states", return_value=states):
            actions.ask_tabs(boss, 1, (2, 3, 4))
            boss.confirm.assert_called_once()
            msg, answer = boss.confirm.call_args.args
            self.assertIn("2 tabs", msg)
            self.assertIn("2 agents", msg)
            boss.close_tab_no_confirm.assert_not_called()
            tabs[1].append(tabs[0][0])
            answer(True)
            boss.close_tab_no_confirm.assert_called_once_with(tabs[2])

    def test_down_split_uses_the_chosen_pane(self):
        boss = Boss([Tab(1, [1]), Tab(2, [2, 3])])
        self.assertTrue(actions.run(boss, "down", 2, target_window_id=3))
        self.assertEqual(boss.calls[-1], ("combine", "launch --location=hsplit --cwd=current", 3))
