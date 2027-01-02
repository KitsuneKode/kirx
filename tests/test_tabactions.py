import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "python"))
import kittymux_quiet as Q  # noqa: E402
import kittymux_tabactions as A  # noqa: E402


class Win:
    def __init__(self, wid, focused_at=0.0):
        self.id = wid
        self.last_focused_at = focused_at


class Tab(list):
    def tab_manager_ref(self):
        return None  # no undo storage in this fixture

    def __init__(self, tid, wins):
        super().__init__(Win(w) for w in wins)
        self.id = tid
        self.os_window_id = 1
        self.active_window = self[0]


class Boss:
    def __init__(self, tabs, gone=()):
        self.tabs = {t.id: t for t in tabs}
        self.calls = []
        self.os_window_map = {}
        # kitty pops a closing window from window_id_map before the kitten's handle_result runs: the card's own window
        self.window_id_map = {w.id: w for t in tabs for w in t if w.id not in gone}

    def tab_for_id(self, tid):
        return self.tabs.get(tid)

    def set_active_tab(self, tab):
        self.calls.append(("activate", tab.id))

    def combine(self, action, window_for_dispatch=None):
        self.calls.append(("combine", action, window_for_dispatch.id))


class TabActionsTest(unittest.TestCase):
    """The right-click card's actions (2026-11-20: on the rail a right-click only peeked; mouse users had no rename, split,
    mute or close)."""

    def test_unknown_actions_do_nothing(self):
        boss = Boss([Tab(3, [30])])
        self.assertFalse(A.run(boss, "explode", 3))
        self.assertEqual(boss.calls, [])

    def test_rename_and_split_act_on_that_tab_not_the_focused_one(self):
        boss = Boss([Tab(1, [10]), Tab(2, [20, 21])])
        self.assertTrue(A.run(boss, "rename", 2))
        self.assertTrue(A.run(boss, "split", 2))
        self.assertEqual(boss.calls, [("activate", 2), ("combine", "set_tab_title", 20),
                                      ("activate", 2), ("combine", "launch --location=vsplit --cwd=current", 20)])

    def test_a_gone_tab_or_no_action_does_nothing(self):
        boss = Boss([Tab(1, [10])])
        self.assertFalse(A.run(boss, "split", 9))
        self.assertFalse(A.run(boss, "", 1))
        self.assertEqual(boss.calls, [])

    def test_close_uses_the_close_cross_rule(self):
        boss = Boss([Tab(4, [40])])
        with patch("kittymux_ask.ask_close") as close:
            self.assertTrue(A.run(boss, "close", 4))
        close.assert_called_once_with(boss, [4], again="right-click it and choose Close", menu=True)

    def test_mute_mutes_the_whole_tab_then_unmutes_it(self):
        boss = Boss([Tab(3, [30, 31])])
        with tempfile.TemporaryDirectory() as d:
            self.assertTrue(A.run(boss, "mute", 3, state_dir=d, kitty_pid=4242))
            self.assertEqual(Q.load_mutes(d, 4242), {"30", "31"})
            Q.set_muted(d, 4242, 31, False)                      # one muted, one not: the action mutes both
            A.run(boss, "mute", 3, state_dir=d, kitty_pid=4242)
            self.assertEqual(Q.load_mutes(d, 4242), {"30", "31"})
            A.run(boss, "mute", 3, state_dir=d, kitty_pid=4242)
            self.assertEqual(Q.load_mutes(d, 4242), set())
        self.assertEqual(boss.calls, [])                          # muting never moves focus


class CardOverItsOwnTabTest(unittest.TestCase):
    """Fable on #59: the card opens over the ACTIVE tab's active window, and kitty runs handle_result before it removes the card's
    window from the tab. On the tab you are on, the card's own (dying) window was counted and acted on."""

    def tab_with_card(self):
        tab = Tab(5, [50, 51, 99])
        tab[0].last_focused_at, tab[1].last_focused_at = 10.0, 20.0     # 51 was the pane you were in before the card
        tab.active_window = tab[2]                                       # 99: the card itself, closing
        return Boss([tab], gone={99}), tab

    def test_mute_counts_only_the_tabs_real_windows(self):
        boss, _ = self.tab_with_card()
        with tempfile.TemporaryDirectory() as d:
            A.run(boss, "mute", 5, state_dir=d, kitty_pid=4242)
            self.assertEqual(Q.load_mutes(d, 4242), {"50", "51"})
            A.run(boss, "mute", 5, state_dir=d, kitty_pid=4242)          # all muted: the second press unmutes
            self.assertEqual(Q.load_mutes(d, 4242), set())

    def test_the_window_kitty_names_wins_over_the_focus_guess(self):
        boss, _ = self.tab_with_card()
        A.run(boss, "split", 5, target_window_id=50)                  # the card was opened over 50, not the last-focused 51
        self.assertEqual([c for c in boss.calls if c[0] == "combine"], [("combine", "launch --location=vsplit --cwd=current", 50)])

    def test_split_and_rename_go_to_the_pane_you_were_in_not_the_card(self):
        boss, _ = self.tab_with_card()
        A.run(boss, "split", 5)
        A.run(boss, "rename", 5)
        self.assertEqual([c for c in boss.calls if c[0] == "combine"],
                         [("combine", "launch --location=vsplit --cwd=current", 51), ("combine", "set_tab_title", 51)])


class PaneMenuClose(unittest.TestCase):
    def test_close_keeps_the_clicked_pane_even_with_a_different_tab_active(self):
        from unittest.mock import Mock
        tab = Tab(2, [3, 4])
        boss = Boss([Tab(1, [1]), tab])
        boss.run_kitten_with_metadata = Mock()
        tab[1].tabref = lambda: tab
        args = ["--row-pane", "4", "--row-window", "1"]
        action = {"tab": 2, "do": "close"}
        A.run_menu(boss, action, args, 1)
        self.assertIs(boss.run_kitten_with_metadata.call_args.kwargs["window"], tab[1])
        self.assertEqual(boss.run_kitten_with_metadata.call_args.kwargs["args"][0], "window")
        tab.os_window_id = 2
        A.run_menu(boss, action, args, 1)
        del boss.window_id_map[4]
        A.run_menu(boss, action, args, 1)
        boss.run_kitten_with_metadata.assert_called_once()

    def test_a_tab_that_moved_to_another_os_window_is_left_alone(self):
        from unittest.mock import Mock
        here, moved, there = Tab(1, [1]), Tab(2, [2]), Tab(3, [3])
        boss = Boss([here, moved, there])
        boss.os_window_map = {1: [here, moved], 2: [there]}
        args = ["--row-window", "1"]
        with patch.object(A, "ask_tabs", Mock()) as ask:
            A.run_menu(boss, {"tab": 2, "do": "others"}, args, 1)
            ask.assert_called_once_with(boss, 1, [1], other=True)
            moved.os_window_id, there.os_window_id = 2, 2
            boss.os_window_map = {1: [here], 2: [there, moved]}
            A.run_menu(boss, {"tab": 2, "do": "others"}, args, 1)
            ask.assert_called_once()
        A.run_menu(boss, {"tab": 2, "do": "rename"}, args, 1)
        self.assertEqual(boss.calls, [])


if __name__ == "__main__":
    unittest.main()
