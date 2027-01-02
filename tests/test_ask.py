"""The close question: its words, where kitty's questions go, and what keys and clicks do to the card (no kitty needed)."""
import json
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import MagicMock, patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_ask as Q  # noqa: E402
import kittymux_askpx as A  # noqa: E402
import kittymux_small as S  # noqa: E402
import kittymux_theme as T  # noqa: E402
import kittymux_warm as W  # noqa: E402

DARK = T.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})


class Words(unittest.TestCase):
    def test_a_program_is_named_like_a_person_would(self):
        for cmd, name in ((["/usr/bin/nvim", "/srv/notes.md"], "nvim"), (["-zsh"], "zsh"), (["claude", "--resume", "x"], "Claude Code"),
                          (["node", "/srv/app/node_modules/.bin/vite", "--host"], "vite"), (["python3", "-m", "http.server"], "python3"),
                          (["sudo", "/usr/bin/htop"], "htop"), (["/usr/bin/kitten", "ssh", "box"], "ssh"), ([], "a program"),
                          (["/usr/bin/kitten", "run-shell", "--shell", "zsh"], "shell"), (["kitten", "+kitten", "ssh", "box"], "ssh")):
            with self.subTest(cmd=cmd):
                self.assertEqual(Q.program(cmd), name)

    def test_no_name_is_a_path_or_has_an_escape_code(self):
        for cmd in (["/usr/bin/kitty"], ["/usr/bin/kitty", "+runpy", "from x import y", "/srv/a.py"], ["/tmp/\x1b[31mred"]):
            self.assertNotRegex(Q.program(cmd), r"[/\x00-\x1f]")

    def test_what_stops(self):
        for panes, noun, tabs, said in (
                ([("zsh", "prompt")], "pane", 1, ("Close zsh?", "Nothing else is running.")),
                ([("nvim", "run")], "tab", 1, ("Close nvim?", "nvim is still running.\nIt will be lost.")),
                ([("nvim", "run"), ("zsh", "prompt")], "tab", 1, ("Close this tab?", "nvim is still running.\nIt will be lost.")),
                ([("nvim", "run"), ("vite", "run")], "tab", 1, ("Close this tab?", "nvim and vite are still running.\nThey will be lost.")),
                ([("nvim", "run"), ("vite", "run"), ("vite", "run"), ("top", "run")], "tab", 1, ("Close this tab?", "nvim, vite and 2 more are still running.\nThey will be lost.")),
                ([("node", "run"), ("node", "run")], "tab", 1, ("Close this tab?", "node and 1 more are still running.\nThey will be lost.")),
                ([("nvim", "run"), ("zsh", "prompt")], "window", 2, ("Close this window?", "nvim is still running.\nIt will be lost.")),
                ([("nvim", "run")], "kitty", 1, ("Quit kitty?", "nvim is still running.\nIt will be lost.")),
                ([("zsh", "prompt"), ("zsh", "shell")], "tab", 1, ("Close this tab?", "2 panes, nothing running.")),
                ([("this pane", "rex")], "tab", 1, ("Close this pane?", "It keeps running.")),
                ([("this pane", "rex"), ("nvim", "run")], "tab", 1, ("Close this tab?", "nvim is still running.\nIt will be lost.\nThe rest keeps running.")),
                ([("Codex", "resume")], "pane", 1, ("Close Codex?", "Codex is still running.\nIts conversation can be resumed.")),
                ([("Codex", "resume"), ("vite", "run"), ("zsh", "kept")], "window", 1,
                 ("Close this window?", "Codex and vite are still running.\nvite will be lost.\nCodex can be resumed.\nThe rest keeps running.")),
                ([("Codex", "kept"), ("zsh", "kept")], "kitty", 1, ("Quit kitty?", "Everything keeps running."))):
            with self.subTest(panes=panes):
                self.assertEqual(Q.words(panes, noun, tabs), said)


class Win:
    overlay_parent, at_prompt = None, False

    def __init__(self, wid, cmd, **kw):
        self.id, self.child, self.user_vars = wid, cmd, {}
        self.__dict__.update(kw)


class Tab(list):
    def tab_manager_ref(self):
        return None  # no undo storage in this fixture

    id = 7

    @property
    def active_window(self):
        return self[-1]


class Boss:
    def __init__(self):
        self.tab = Tab([Win(1, ["zsh"], at_prompt=True), Win(2, ["/usr/bin/nvim"])])
        self.window_id_map = {w.id: w for w in self.tab}
        self.active_window = self.tab[1]
        self.os_window_map = {1: [self.tab, self.tab]}
        self.answers, self.asked = [], []

    def tab_for_id(self, ident):
        return self.tab if ident == 7 else None

    def handle_close_tab_confirmation(self, ok, ident):
        self.answers.append((ok, ident))

    def handle_quit_confirmation(self, ok):
        self.answers.append(ok)

    def confirm(self, msg, callback, *args, **kw):
        self.asked.append((msg, kw))
        return "kitty's"


class Route(unittest.TestCase):
    def setUp(self):
        self.boss = Boss()
        self.confirm = Q.wrap_confirm(Boss.confirm)
        self.enterContext(patch("kittymux_cards.foreground", lambda child: (child, "")))

    def ask(self, msg, callback, *args, card="card", **kw):
        with patch.object(Q, "question", return_value=card) as shown:
            return self.confirm(self.boss, msg, callback, *args, **kw), shown

    def test_kittys_own_tab_question_becomes_the_card_and_keeps_kittys_answer(self):
        got, shown = self.ask("Are you sure", self.boss.handle_close_tab_confirmation, 7, window=self.boss.tab[1], title="Close tab?")
        self.assertEqual((got, self.boss.asked), ("card", []))
        _boss, origin, title, line, yes, answer, chosen = shown.call_args.args
        self.assertEqual((origin, title, line, yes, chosen), (self.boss.tab[1], "Close this tab?", "nvim is still running.\nIt will be lost.", "Close", "no"))
        answer(True), answer(False), answer(None)
        self.assertEqual(self.boss.answers, [(True, 7), (False, 7), (False, 7)])

    def test_quitting_names_every_tab_and_its_button(self):
        _got, shown = self.ask("Quit?", self.boss.handle_quit_confirmation)
        self.assertEqual(shown.call_args.args[2:5], ("Quit kitty?", "nvim and 1 more are still running in 2 tabs.\nThey will be lost.", "Quit"))

    def test_two_windows_that_close_in_one_moment_both_close(self):
        """All of it lives in Rex, so there is nothing to ask. The second one took the place of the first, which stayed open."""
        closed = []

        def handle_close_os_window_confirmation(ok, ident):
            closed.append((ok, ident))
            if ident == 7:
                raise RuntimeError("that one is gone already")
        handle_close_os_window_confirmation.__name__ = Q.WHOLE[0]
        with patch.object(Q, "_nothing_lost", return_value=True), patch.dict(sys.modules, {"kittymux_timers": MagicMock()}), patch("sys.stderr"):
            for ident in (7, 8):
                self.ask("Close?", handle_close_os_window_confirmation, ident)
            self.assertEqual(closed, [])
            Q._go_on()
            Q._go_on()
        self.assertEqual(closed, [(True, 7), (True, 8)])

    def test_an_agent_that_gave_one_answer_has_no_conversation_to_resume(self):
        import kittymux_scan as KS
        _journal, resume = KS._journal_mod()
        known = resume.load_agents(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "assets", "resume-agents.json"))
        with patch.object(KS, "_journal_agents", return_value=known):
            for cmd, good in ((["devin"], True), (["devin", "-p", "filler"], False), (["devin", "--print=filler"], False), (["codex"], True), (["codex", "exec", "x"], False)):
                with self.subTest(cmd=cmd):
                    child = types.SimpleNamespace(foreground_processes=[{"pid": 0, "cmdline": cmd}])
                    self.assertEqual(Q.resumable(types.SimpleNamespace(child=child)), good)

    def test_a_question_of_ours_keeps_its_default(self):
        said = Q.Ask("End shell everywhere? It stops.", title="End shell everywhere?", line="This stops zsh.", yes="End")
        _got, shown = self.ask(said, lambda ok: None, confirm_on_accept=False)
        self.assertEqual(shown.call_args.args[2:5] + shown.call_args.args[6:], ("End shell everywhere?", "This stops zsh.", "End", "no"))

    def test_kitty_asks_when_it_is_not_about_closing_or_the_card_cannot_show(self):
        got, shown = self.ask("Paste this?", lambda ok: None, title="Paste")
        self.assertEqual(got, "kitty's")
        shown.assert_not_called()
        for card in ({"return_value": None}, {"side_effect": RuntimeError("broken")}):
            self.boss.asked.clear()
            with patch.object(Q, "question", **card), patch("sys.stderr"):
                got = self.confirm(self.boss, Q.Ask("Close it?", "t", "l"), lambda ok: None, window=self.boss.tab[0], confirm_on_accept=False)
            msg, kw = self.boss.asked[0]
            self.assertEqual((got, msg, type(msg), kw["confirm_on_accept"], kw["window"]), ("kitty's", "Close it?", str, False, self.boss.tab[0]))


class Busy(unittest.TestCase):
    """An agent that is busy: the reason is on the card, and the close key pressed again is a yes."""

    def ask(self, states, ids, card="card"):
        boss, done = Boss(), []
        with patch.object(Q, "question", return_value=card) as shown, patch("kittymux_cards.foreground", lambda child: (child, "")):
            shows = Q.busy(boss, boss.tab, boss.tab[1], 7, states, ids, "ctrl+shift+q", lambda: done.append(1))
        return shows, shown.call_args.args, done

    def test_busy_job_says_when_it_will_end(self):
        boss = Boss()
        boss.tab.tab_manager_ref = lambda: types.SimpleNamespace(tabs=[boss.tab, Tab()])
        boss.tab[1].tabref = lambda: boss.tab
        with patch.object(Q, "question") as shown, patch("kittymux_cards.foreground", lambda child: (child, "")):
            for seconds, expected in ((30, "30 seconds"), (60, "1 minute"), (300, "5 minutes"), (0, "")):
                with patch("kittymux_undo.seconds", return_value=seconds):
                    Q.busy(boss, boss.tab, boss.tab[1], 7, {"2": ("running", "nvim")}, [2], "", lambda: None)
                line = shown.call_args.args[3]
                self.assertEqual(line, "nvim is still running.\n" + (f"Ends after {expected} unless undone." if expected else "It will be lost."))

    def test_it_says_why(self):
        for state, line in (("working", "Claude Code is working."), ("waiting", "Claude Code needs you."), ("limited", "Claude Code hit a limit."),
                            ("finished", "Claude Code finished, and you have not looked.")):
            shows, args, _done = self.ask({"2": (state, "Claude Code")}, [2])
            self.assertEqual(args[6], "no")
            self.assertEqual((shows, *args[2:4], *args[-2:]), (True, "Close this tab?", line + "\nIt will be lost.", "ctrl+shift+q", 7))
        for states, line in (({"1": ("working", "Codex"), "2": ("waiting", "Claude Code")}, "Codex is working, and 1 more.\nThey will be lost."),
                             ({"1": ("running", "nvim"), "2": ("running", "ssh")}, "nvim and ssh are still running.\nThey will be lost."),
                             ({"1": ("running", "nvim"), "2": ("ended", "make")}, "nvim is still running, and 1 more.\nIt will be lost."),
                             ({"1": ("nothing", "")}, "Nothing is running."), ({"1": ("nothing", ""), "2": ("nothing", "")}, "2 panes, nothing running.")):
            _s, args, _d = self.ask(states, [int(k) for k in states])
            self.assertEqual(args[3], line)

    def test_only_a_yes_closes_and_without_a_card_the_row_asks(self):
        _shows, args, done = self.ask({"2": ("working", "claude")}, [2])
        args[5](None), args[5](False)
        self.assertEqual(done, [])
        args[5](True)
        self.assertEqual(done, [1])
        self.assertFalse(self.ask({"2": ("working", "claude")}, [2], card=None)[0])


class AskClose(unittest.TestCase):
    """The entry point every way of closing a tab shares."""

    def setUp(self):
        self.boss, self.busy, self.shown = Boss(), {}, []
        self.boss.close_tab = lambda tab: self.boss.answers.append(("kitty", tab.id))
        self.boss.close_tab_no_confirm = lambda tab: self.boss.answers.append(("closed", tab.id))
        self.boss.close_windows_with_confirmation_msg = lambda wins, active: ("", 1)
        self.boss.confirm = lambda msg, callback, *args, **kw: Q.wrap_confirm(Boss.confirm)(self.boss, msg, callback, *args, **kw)
        self.limit, self.mode = (-1, False), "auto"
        options = types.SimpleNamespace(get_options=lambda: types.SimpleNamespace(confirm_os_window_close=self.limit))
        self.enterContext(patch.dict(sys.modules, {"kitty": types.ModuleType("kitty"), "kitty.fast_data_types": options}))
        self.enterContext(patch("kittymux_cards.foreground", lambda child: (child, "")))
        self.enterContext(patch("kittymux_closerule.mode", lambda: self.mode))
        self.enterContext(patch("kittymux_closerule.check", lambda wins, mode: (self.busy, [int(k) for k in self.busy])))
        self.enterContext(patch.object(Q, "question", self.question))

    def question(self, boss, origin, title, line, yes, answer, chosen, again="", tab=0, whole=False):
        self.shown.append((title, line, tab, Q._RT.where and (Q._RT.where[0], Q._RT.where[1]())))
        self.answer = answer
        return "card"

    def test_a_quiet_tab_closes_and_kitty_asks_only_by_a_rule_somebody_set(self):
        for mode, limit, who in (("auto", (-1, False), "closed"), ("auto", (0, False), "closed"), ("auto", (2, False), "kitty"),
                                 ("auto", (3, False), "closed"), ("auto", (-1, True), "kitty"), ("never", (-1, False), "kitty")):
            with self.subTest(mode=mode, limit=limit):
                self.mode, self.limit, self.boss.answers = mode, limit, []
                Q.ask_close(self.boss, [7, 404], (1, 2, 3, 4))
                self.assertEqual((self.boss.answers, self.shown), ([(who, 7)], []))
        self.boss.answers = []
        Q.ask_close(self.boss, [404])
        self.assertEqual(self.boss.answers, [])

    def test_a_busy_agent_asks_at_what_was_clicked_and_closes_on_a_yes(self):
        self.busy = {"2": ("working", "Claude Code")}
        Q.ask_close(self.boss, [7], (1, 2, 3, 4))
        self.assertEqual(self.shown, [("Close this tab?", "Claude Code is working.\nIt will be lost.", 7, ("row", (1, 2, 3, 4)))])
        self.answer(False)
        self.assertEqual(self.boss.answers, [])
        self.answer(True)
        self.assertEqual(self.boss.answers, [("closed", 7)])
        self.assertIsNone(Q._RT.where)

    def test_always_asks_about_a_quiet_tab_too(self):
        Q.ask_close(self.boss, [7], always=True)
        self.assertEqual(self.shown, [("Close this tab?", "nvim is still running.\nIt will be lost.", 7, None)])
        self.assertEqual(self.boss.answers, [])

    def test_several_tabs_get_one_question(self):
        other = Tab([Win(3, ["/bin/vite"])])
        other.id = 8
        self.boss.tab_for_id = {7: self.boss.tab, 8: other}.get
        self.busy = {"2": ("working", "Claude Code"), "3": ("waiting", "Codex")}
        Q.ask_close(self.boss, [7, 8], lambda: (1, 2, 3, 4))
        self.assertEqual(self.shown, [("Close 2 tabs?", "Claude Code is working, and 1 more.\nThey will be lost.", 0, ("row", (1, 2, 3, 4)))])
        self.answer(None)
        self.assertEqual(self.boss.answers, [])
        self.answer(True)
        self.assertEqual(self.boss.answers, [("closed", 7), ("closed", 8)])

    def test_a_failure_never_traps_a_close(self):
        with patch.object(Q, "_one", side_effect=RuntimeError("broken")), patch("sys.stderr"):
            Q.ask_close(self.boss, [7])
        self.assertEqual(self.boss.answers, [("kitty", 7)])


class Place(unittest.TestCase):
    """The card belongs to what was clicked."""

    def test_under_the_row_or_the_button_and_above_at_the_bottom(self):
        row, button = (0, 200, 240, 232), (1100, 15, 1122, 37)
        self.assertEqual(S.beside("row", row, 296, 108, 800, 4), (0, 236))
        self.assertEqual(S.beside("row", (0, 740, 240, 772), 296, 108, 800, 4), (0, 628))
        self.assertEqual(S.beside("button", button, 296, 108, 800, 4), (826, 41))

    def test_a_key_asks_over_the_pane(self):
        x, y = S.beside("pane", (700, 100, 1200, 700), 296, 108, 800, 4)
        self.assertEqual((x + 148, y + 54), (950, 370))

    def test_what_was_clicked_counts_only_inside_and_only_when_it_is_drawn(self):
        with Q.near("row", lambda: (0, 0, 9, 9)):
            self.assertEqual(Q._RT.where[0], "row")
        self.assertIsNone(Q._RT.where)
        with Q.near("row", lambda: None):
            self.assertIsNone(Q._RT.where)


K = types.SimpleNamespace(GLFW_REPEAT=2, GLFW_MOD_SHIFT=1, GLFW_MOD_ALT=2, GLFW_MOD_CONTROL=4, GLFW_MOD_SUPER=8, GLFW_FKEY_ENTER=57345, GLFW_FKEY_KP_ENTER=57414,
                          GLFW_FKEY_ESCAPE=57344, GLFW_FKEY_LEFT=57350, GLFW_FKEY_RIGHT=57351, GLFW_FKEY_UP=57352, GLFW_FKEY_DOWN=57353, GLFW_FKEY_TAB=57346,
                          GLFW_MOUSE_BUTTON_LEFT=0, GLFW_MOUSE_BUTTON_RIGHT=1, GLFW_PRESS=1, GLFW_RELEASE=0, is_modifier_key=lambda k: k == 57441,
                          update_window_visibility=lambda *_: None, redirect_mouse_handling=lambda on: None)


class Card(unittest.TestCase):
    """The card's keys and pointer, without kitty's window."""

    def setUp(self):
        kitty = types.ModuleType("kitty")
        kitty.fast_data_types = K
        self.enterContext(patch.dict(sys.modules, {"kitty": kitty, "kitty.fast_data_types": K}))
        self.answers = []

    def card(self, chosen="yes", again=""):
        made = []
        with patch.object(S, "open_over", lambda boss, origin, kind, make: made.append(make)), patch.object(S, "palette", lambda: DARK):
            Q.question(None, None, "Close nvim?", "This stops nvim.", "Close", self.answers.append, chosen, again)
        card = made[0].__new__(made[0])
        card.boss = types.SimpleNamespace(mappings=types.SimpleNamespace(), mouse_handler=None, current_visual_select=None, mark_window_for_close=MagicMock(),
                                          visual_window_select_mouse_handler=None)
        card.overlay = types.SimpleNamespace(destroyed=False, os_window_id=1, tab_id=1, id=9)
        card.hot = card.pressed = card.keys = None
        card.over, card.place, card.draws = False, (100, 50), 0
        picture = card.render((1000, 800), 1.0)
        card.size, card.hits = [picture.width, picture.height, 50], picture.hits
        card.draw = lambda: setattr(card, "draws", card.draws + 1)
        card.focus(card.overlay, True)
        return card

    def press(self, card, key, mods=0, other=0, action=1):
        ev = types.SimpleNamespace(key=key, mods=mods, action=action, alternate_key=other)
        self.assertTrue(card.boss.mappings.dispatch_possible_special_key(ev), "the key went on to the pane")

    def point(self, card, x, y, button, action):
        card.mouse(types.SimpleNamespace(x=x, y=y, button=button, action=action))

    def centre(self, card, name):
        x0, y0, x1, y1 = next(hit[:4] for hit in card.hits if hit[4] == name)
        return 100 + (x0 + x1) // 2, 50 + (y0 + y1) // 2

    def test_enter_is_the_default_and_y_n_escape_are_themselves(self):
        for chosen, key, mods, answer in (("yes", K.GLFW_FKEY_ENTER, 0, True), ("no", K.GLFW_FKEY_ENTER, 0, False), ("no", ord("y"), 0, True),
                                          ("yes", ord("n"), 0, False), ("yes", K.GLFW_FKEY_ESCAPE, 0, False), ("yes", ord("c"), 4, False)):
            with self.subTest(chosen=chosen, key=key):
                self.answers.clear()
                card = self.card(chosen)
                self.press(card, key, mods)
                self.assertEqual(self.answers, [answer])
                card.boss.mark_window_for_close.assert_called_once_with(card.overlay)
                self.assertFalse(vars(card.boss.mappings), "the keyboard was kept")
                card.finish()
                self.assertEqual(self.answers, [answer], "answered twice")

    def test_another_layout_still_has_its_y_key(self):
        self.press(self.card("no"), 0x43D, other=ord("y"))
        self.assertEqual(self.answers, [True])

    def test_the_close_key_again_is_a_yes_but_holding_it_is_not(self):
        card = self.card(again="ctrl+shift+q")
        for key, mods, action in ((ord("q"), 5, 2), (ord("q"), 4, 1), (ord("w"), 5, 1)):         # held, without shift, another key
            self.press(card, key, mods, action=action)
        self.assertEqual(self.answers, [])
        self.press(card, ord("q"), 5)
        self.assertEqual(self.answers, [True])

    def test_a_held_key_answers_nothing(self):
        for key in (K.GLFW_FKEY_ENTER, K.GLFW_FKEY_ESCAPE, ord(" "), ord("y")):           # the Enter that chose Close in the menu, still down
            self.press(self.card(), key, action=K.GLFW_REPEAT)
        self.assertEqual(self.answers, [])

    def test_arrows_move_the_default_and_other_keys_do_nothing(self):
        card = self.card("no")
        self.press(card, ord("x"))
        self.press(card, ord("y"), mods=2)
        self.assertEqual((self.answers, card.draws), ([], 0))
        self.press(card, K.GLFW_FKEY_RIGHT)
        self.press(card, K.GLFW_FKEY_ENTER)
        self.assertEqual(self.answers, [True])

    def test_clicks(self):
        for target, answer in (("yes", True), ("no", False)):
            self.answers.clear()
            card = self.card()
            at = self.centre(card, target)
            self.point(card, *at, 0, 1)
            self.assertEqual(self.answers, [], "it answered on the press")
            self.point(card, *at, 0, 0)
            self.assertEqual(self.answers, [answer])

    def test_a_click_outside_cancels_and_sliding_off_a_button_does_nothing(self):
        card = self.card()
        self.point(card, *self.centre(card, "yes"), 0, 1)
        self.point(card, 2, 2, 0, 0)
        self.point(card, *self.centre(card, "yes"), 2, 1)
        self.point(card, *self.centre(card, "yes"), 2, 0)
        self.assertEqual(self.answers, [])
        self.point(card, 2, 2, 0, 1)
        self.point(card, 2, 2, 0, 0)
        self.assertEqual(self.answers, [None])

    def right_click(self, card, x, y):
        """A press and a release, through whoever has the pointer at that moment, as kitty does."""
        bar = card.boss.handle_tab_bar_mouse = MagicMock()
        for action in (1, 0):
            if card.boss.mouse_handler is not None:
                card.boss.mouse_handler(types.SimpleNamespace(x=x, y=y, button=1, action=action, modifiers=0, in_tab_bar=x < 50))
        return [c.args for c in bar.call_args_list]

    def test_a_right_click_never_answers_a_question(self):
        for target in ("yes", "no", None):
            card = self.card()
            self.assertEqual(self.right_click(card, *(self.centre(card, target) if target else (2, 2))), [])
            self.assertEqual(self.answers, [])
            card.boss.mark_window_for_close.assert_not_called()
            self.press(card, ord("y"))
            self.assertEqual(self.answers.pop(), True, "the question is still the one to answer")

    def menu(self):
        """A tab's menu, as far as the pointer is concerned."""
        card = self.card()
        card.kind, card.choose, card.leave = "tab", MagicMock(), MagicMock()
        return card

    def test_a_right_click_on_another_row_takes_the_menu_there(self):
        card = self.menu()
        self.assertEqual(self.right_click(card, 2, 300), [(1, 2, 300, 1, 0, 1)], "the sidebar gets the press; kitty gives it the release")
        card.boss.mark_window_for_close.assert_called_once_with(card.overlay)
        self.assertIsNone(card.boss.mouse_handler)
        card.choose.assert_not_called()

    def test_a_right_click_over_a_pane_only_puts_the_menu_away(self):
        card = self.menu()
        self.assertEqual(self.right_click(card, 900, 700), [])
        card.boss.mark_window_for_close.assert_called_once_with(card.overlay)
        card.choose.assert_not_called()

    def test_a_right_click_on_the_menu_itself_does_nothing(self):
        card = self.menu()
        for at in (self.centre(card, "yes"), (103, 53)):
            self.assertEqual(self.right_click(card, *at), [])
        card.boss.mark_window_for_close.assert_not_called()
        card.choose.assert_not_called()

    def test_the_tab_going_away_is_no_answer_and_gives_the_keys_back(self):
        card = self.card()
        card.finish()
        self.assertEqual((self.answers, vars(card.boss.mappings)), ([None], {}))

    def test_losing_focus_gives_the_keys_back_but_never_another_cards(self):
        card = self.card()
        other = card.boss.mappings.dispatch_possible_special_key = object()
        card.focus(card.overlay, False)
        self.assertIs(card.boss.mappings.dispatch_possible_special_key, other)


class Picture(unittest.TestCase):
    def test_the_buttons_fit_the_card_at_every_size(self):
        for room in (90, 150, 200, 420, 3000):
            for scale in (1.0, 1.33, 2.0):
                with self.subTest(room=room, scale=scale):
                    card = A.render("Close a-program-with-a-long-name?", "This stops it and 12 more in 9 tabs.", "Close", "Cancel", DARK, room, scale)
                    self.assertEqual(card.png[:4], b"\x89PNG")
                    self.assertLessEqual(card.width, max(room, 1) + 1)
                    self.assertEqual([h[4] for h in card.hits], ["no", "yes"])
                    self.assertTrue(all(0 <= x0 < x1 <= card.width and y1 < card.height for x0, _y0, x1, y1, _n in card.hits), card.hits)
                    no, yes = card.hits
                    self.assertTrue(no[2] < yes[0] or no[3] < yes[1], f"the buttons overlap: {card.hits}")


class Warm(unittest.TestCase):
    """What kitty gives a waiting card. The program itself: test_warm."""

    def test_the_first_listing_comes_along_and_the_next_one_is_asked(self):
        ui = types.SimpleNamespace(remote_control=lambda cmd, **how: ("asked", cmd))
        W._answered(ui, "[1]")
        self.assertEqual(ui.remote_control(["get-colors"]), ("asked", ["get-colors"]))
        got = ui.remote_control(["ls"], capture_output=True, text=True, timeout=6)
        self.assertEqual((got.returncode, got.stdout), (0, "[1]"))
        self.assertEqual(ui.remote_control(["ls"]), ("asked", ["ls"]))

    def test_the_listing_leaves_the_environment_out(self):
        boss = types.SimpleNamespace(list_os_windows=lambda: iter([{"tabs": [{"windows": [{"id": 1, "env": {"KEY": "x"}}]}]}]))
        self.assertEqual(json.loads(W.listing(boss)), [{"tabs": [{"windows": [{"id": 1}]}]}])
        with patch.object(W, "_log"):
            self.assertIsNone(W.listing(None))

    def test_the_cards_file_is_compiled_once_until_it_changes(self):
        runner = types.ModuleType("kittens.runner")
        kittens = types.ModuleType("kittens")
        kittens.runner = runner
        W._RT.code = None
        with patch.dict(sys.modules, {"kittens": kittens, "kittens.runner": runner}), W._compiled():
            one = runner.compile("a = 1", "kit.py", "exec")
            self.assertIs(runner.compile("a = 1", "kit.py", "exec"), one)
            self.assertIsNot(runner.compile("a = 2", "kit.py", "exec"), one)
        self.assertFalse(hasattr(runner, "compile"))

    def test_the_stamp_sees_any_python_file_change(self):
        with tempfile.TemporaryDirectory() as d, patch.object(W, "HERE", d):
            before = W.stamp()
            with open(os.path.join(d, "kittymux_new.py"), "w") as f:
                f.write("x")
            self.assertNotEqual(W.stamp(), before)


if __name__ == "__main__":
    unittest.main()
