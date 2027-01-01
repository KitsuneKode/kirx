"""The close question: its words, where kitty's questions go, and what keys and clicks do to the card (no kitty needed)."""
import json
import os
import pty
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
                ([("nvim", "run")], "tab", 1, ("Close nvim?", "This stops nvim.")),
                ([("nvim", "run"), ("zsh", "prompt")], "tab", 1, ("Close this tab?", "This stops nvim.")),
                ([("nvim", "run"), ("vite", "run")], "tab", 1, ("Close this tab?", "This stops nvim and vite.")),
                ([("nvim", "run"), ("vite", "run"), ("vite", "run"), ("top", "run")], "tab", 1, ("Close this tab?", "This stops nvim, vite and 2 more.")),
                ([("node", "run"), ("node", "run")], "tab", 1, ("Close this tab?", "This stops node and 1 more.")),
                ([("nvim", "run"), ("zsh", "prompt")], "window", 2, ("Close this window?", "This stops nvim in 2 tabs.")),
                ([("nvim", "run")], "kitty", 1, ("Quit kitty?", "This stops nvim.")),
                ([("zsh", "prompt"), ("zsh", "shell")], "tab", 1, ("Close this tab?", "2 panes, nothing running.")),
                ([("this pane", "rex")], "tab", 1, ("Close this pane?", "It keeps running in Rex.")),
                ([("this pane", "rex"), ("nvim", "run")], "tab", 1, ("Close this tab?", "This stops nvim. Rex keeps the rest."))):
            with self.subTest(panes=panes):
                self.assertEqual(Q.words(panes, noun, tabs), said)


class Win:
    overlay_parent, at_prompt = None, False

    def __init__(self, wid, cmd, **kw):
        self.id, self.child, self.user_vars = wid, cmd, {}
        self.__dict__.update(kw)


class Tab(list):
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
        self.assertEqual((origin, title, line, yes, chosen), (self.boss.tab[1], "Close this tab?", "This stops nvim.", "Close", "yes"))
        answer(True), answer(False), answer(None)
        self.assertEqual(self.boss.answers, [(True, 7), (False, 7), (False, 7)])

    def test_quitting_names_every_tab_and_its_button(self):
        _got, shown = self.ask("Quit?", self.boss.handle_quit_confirmation)
        self.assertEqual(shown.call_args.args[2:5], ("Quit kitty?", "This stops nvim and 1 more in 2 tabs.", "Quit"))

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


K = types.SimpleNamespace(GLFW_MOD_SHIFT=1, GLFW_MOD_ALT=2, GLFW_MOD_CONTROL=4, GLFW_MOD_SUPER=8, GLFW_FKEY_ENTER=57345, GLFW_FKEY_KP_ENTER=57414,
                          GLFW_FKEY_ESCAPE=57344, GLFW_FKEY_LEFT=57350, GLFW_FKEY_RIGHT=57351, GLFW_FKEY_UP=57352, GLFW_FKEY_DOWN=57353, GLFW_FKEY_TAB=57346,
                          GLFW_MOUSE_BUTTON_LEFT=0, GLFW_PRESS=1, GLFW_RELEASE=0, is_modifier_key=lambda k: k == 57441,
                          update_window_visibility=lambda *_: None, redirect_mouse_handling=lambda on: None)


class Card(unittest.TestCase):
    """The card's keys and pointer, without kitty's window."""

    def setUp(self):
        kitty = types.ModuleType("kitty")
        kitty.fast_data_types = K
        self.enterContext(patch.dict(sys.modules, {"kitty": kitty, "kitty.fast_data_types": K}))
        self.answers = []

    def card(self, chosen="yes"):
        made = []
        with patch.object(S, "open_over", lambda boss, origin, kind, make: made.append(make)), patch.object(S, "palette", lambda: DARK):
            Q.question(None, None, "Close nvim?", "This stops nvim.", "Close", self.answers.append, chosen)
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

    def press(self, card, key, mods=0, other=0):
        ev = types.SimpleNamespace(key=key, mods=mods, alternate_key=other)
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
        for room in (90, 200, 420, 3000):
            for scale in (1.0, 1.33, 2.0):
                with self.subTest(room=room, scale=scale):
                    card = A.render("Close a-program-with-a-long-name?", "This stops it and 12 more in 9 tabs.", "Close", "Cancel", DARK, room, scale)
                    self.assertEqual(card.png[:4], b"\x89PNG")
                    self.assertLessEqual(card.width, max(room, 1) + 1)
                    self.assertEqual([h[4] for h in card.hits], ["no", "yes"])
                    if room / scale >= 160:
                        self.assertTrue(all(0 <= x0 < x1 <= card.width and y1 < card.height for x0, _y0, x1, y1, _n in card.hits), card.hits)
                        self.assertLess(card.hits[0][2], card.hits[1][0], "the buttons overlap")


class Warm(unittest.TestCase):
    """The waiting program: used only when it is ready and is this very code."""

    def setUp(self):
        self.master, self.slave = pty.openpty()
        os.set_blocking(self.master, False)
        self.addCleanup(lambda: [os.close(fd) for fd in (self.slave,)])
        self.child = types.SimpleNamespace(child_fd=self.master, pid=0, terminal_ready_fd=-1)
        self.enterContext(patch.object(W, "_RT", types.SimpleNamespace(child=self.child, stamp=W.stamp(), timer=None)))

    def test_not_ready_waits_for_the_next_card(self):
        self.assertIsNone(W.take())
        self.assertIs(W._RT.child, self.child)
        os.write(self.slave, W.READY)
        self.assertIs(W.take(), self.child)
        self.assertIsNone(W._RT.child, "it would be used twice")
        os.close(self.child.terminal_ready_fd)
        os.close(self.master)

    def test_an_upgrade_or_another_word_ends_it(self):
        for changed in (False, True):
            with patch("os.kill") as kill, patch("os.close") as close:
                W._RT.child, W._RT.stamp = self.child, () if changed else W.stamp()
                os.write(self.slave, W.READY if changed else b"Traceback")
                self.assertIsNone(W.take())
                kill.assert_called_once()
                close.assert_called_once_with(self.master)
        os.close(self.master)

    def test_the_words_travel_whole(self):
        wrote = []
        overlay = types.SimpleNamespace(id=31, write_to_child=wrote.append)
        W.send(overlay, {"cmd": ["kitty", "+runpy", "code", "/cfg", "kit.py", "--origin", "4"], "cwd": "/srv", "env": {"A": "é" * 3000}})
        data = wrote[0]
        self.assertEqual(int(data[:W.LENGTH]), len(data) - W.LENGTH)
        words = json.loads(data[W.LENGTH:])
        self.assertEqual((words["argv"], words["cwd"], words["env"]["KITTY_WINDOW_ID"]), (["/cfg", "kit.py", "--origin", "4"], "/srv", "31"))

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
