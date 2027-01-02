"""Ask before closing: what each of the three answers asks about (no kitty needed)."""
import os
import sys
import tempfile
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_closerule as R  # noqa: E402
import kittymux_scan as scan  # noqa: E402
import kittymux_switches as S  # noqa: E402


class Tab(list):
    def __init__(self, hidden=False):
        super().__init__()
        self.manager = types.SimpleNamespace(active_tab=None if hidden else self)

    def tab_manager_ref(self):
        return self.manager


def pane(tab, cmd=("zsh",), prompt=False, **kw):
    w = types.SimpleNamespace(id=len(tab) + 1, child=list(cmd), at_prompt=prompt, overlay_parent=None, user_vars={}, is_focused=False, tabref=lambda: tab)
    w.__dict__.update(kw)
    tab.append(w)
    return w


class CheckTests(unittest.TestCase):
    def setUp(self):
        self.agents, self.records = {}, {}
        for target in (patch("kittymux_closeguard.window_states", lambda wins, closing=False: {str(w.id): self.agents.get(w.id, ("", "")) for w in wins}),
                       patch("kittymux_cards.foreground", lambda child: (child, "")),
                       patch.object(scan, "_panes", lambda: self.records), patch.object(scan._RT, "unread", set(), create=True)):
            self.enterContext(target)

    def check(self, tab, setting="auto"):
        states, ids = R.check(tab, setting)
        return [states[str(i)] for i in ids]

    def test_a_program_asks_and_says_its_name(self):
        for cmd, name in ((["nvim", "/srv/notes.md"], "nvim"), (["ssh", "box"], "ssh"), (["node", "/srv/app/node_modules/.bin/vite"], "vite")):
            tab = Tab()
            pane(tab, cmd)
            self.assertEqual(self.check(tab), [("running", name)])

    def test_ideas_never_asks_and_is_called_by_its_name(self):
        import kittymux_ask
        import kittymux_board
        ideas = ["kitty", "+runpy", kittymux_board.START, "/srv/kirx/python", "ideas"]
        tab = Tab()
        w = pane(tab, ideas, user_vars={"kittymux_ideas_project": "api"})
        self.assertEqual(self.check(tab), [])
        self.assertEqual(kittymux_ask.words(kittymux_ask.describe(tab, w), "pane"), ("Close Ideas?", "Nothing else is running."))
        self.assertEqual(self.check(tab, "always"), [("nothing", "")], "always is every pane")
        pane(tab, ["nvim"])
        self.assertEqual(self.check(tab), [("running", "nvim")])
        tab[0].child = ["nvim"]                                  # another program in that pane is not Ideas
        self.assertEqual(self.check(tab), [("running", "nvim")] * 2)

    def test_an_idle_shell_never_asks(self):
        tab = Tab()
        pane(tab, prompt=True)
        pane(tab, ["-bash"])                                    # a shell without kitty's integration: at its prompt, as far as anyone can tell
        pane(tab, ["/usr/bin/kitten", "__hold_till_enter__"])    # the program is over
        self.assertEqual(self.check(tab), [])

    def test_a_shell_with_a_command_to_run_asks(self):
        for cmd in (["bash", "-c", "sleep 600; echo done"], ["/bin/zsh", "-lc", "make"], ["bash", "--norc", "-ic", "make"], ["sudo", "sh", "-c", "make"],
                    ["fish", "--command=make"], ["nu", "--commands", "make"], ["pwsh", "-Command", "make"]):
            with self.subTest(cmd=cmd):
                tab = Tab()
                pane(tab, cmd)
                (state, _name), = self.check(tab)
                self.assertEqual(state, "running")
        for cmd in (["bash"], ["-bash"], ["zsh", "-l"], ["bash", "--norc", "--noprofile", "-i"], ["pwsh", "-ExecutionPolicy", "Bypass"], ["fish", "--login"]):
            with self.subTest(cmd=cmd):
                tab = Tab()
                pane(tab, cmd)
                self.assertEqual(self.check(tab), [])

    def test_an_agent_asks_while_busy_or_when_it_finished_unseen(self):
        tab = Tab()
        w = pane(tab, ["claude"])
        for state, unread, said in (("working", False, "working"), ("waiting", False, "waiting"), ("limited", False, "limited"),
                                    ("done", True, "finished"), ("done", False, ""), ("idle", False, ""),
                                    ("error", True, "failed"), ("error", False, "")):
            with self.subTest(state=state, unread=unread):
                self.agents, scan._RT.unread = {1: (state, "claude")}, {"1"} if unread else set()
                self.assertEqual(self.check(tab), [(said, "Claude Code")] if said else [])
        self.agents, scan._RT.unread, w.is_focused = {1: ("done", "claude")}, {"1"}, True
        self.assertEqual(self.check(tab), [], "you are looking at it")

    def test_a_command_that_ended_in_a_hidden_tab_asks_until_you_look(self):
        entry = {"cmd": "make -j8 all", "running": False, "ts_cmd": 20.0, "ts_focus": 10.0}
        for hidden, change, said in ((True, {}, [("ended", "make")]), (False, {}, []), (True, {"ts_focus": 30.0}, []),
                                     (True, {"ts_focus": None}, []), (True, {"running": True}, []), (True, {"cmd": "make \"half"}, [("ended", "make")])):
            with self.subTest(hidden=hidden, change=change):
                tab = Tab(hidden)
                pane(tab, prompt=True)
                self.records = {"1": {**entry, **change}}
                self.assertEqual(self.check(tab), said)

    def test_the_most_urgent_comes_first(self):
        tab = Tab()
        pane(tab, ["nvim"])
        pane(tab, ["codex"])
        self.agents = {2: ("waiting", "codex")}
        self.assertEqual(self.check(tab), [("waiting", "Codex"), ("running", "nvim")])

    def test_what_closing_does_not_end_does_not_ask(self):
        tab = Tab()
        pane(tab, ["less"], overlay_parent=object())
        pane(tab, ["rex", "attach"], user_vars={"kittymux_rex_session": "s", "kittymux_rex_block": "b"})
        self.assertEqual(self.check(tab), [])

    def test_always_and_never(self):
        tab = Tab()
        pane(tab, prompt=True)
        self.assertEqual(self.check(tab, "always"), [("nothing", "")])
        pane(tab, ["nvim"])
        self.assertEqual(self.check(tab, "always"), [("running", "nvim")])
        self.agents = {2: ("working", "claude")}
        self.assertEqual(self.check(tab, "never"), [])


class SettingTests(unittest.TestCase):
    def test_who_turned_the_old_switch_off_keeps_never(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(S.choice("closeguard", d, {}), ("auto", "default", ""))
            open(os.path.join(d, "closeguard-off"), "w").close()
            self.assertEqual(S.choice("closeguard", d, {}), ("never", "flag", "closeguard-off"))
            self.assertEqual(S.choice("closeguard", d, {"KITTYMUX_CLOSEGUARD": "always"})[:2], ("always", "env"))
            self.assertFalse(S.enabled("closeguard", d, {}))
        for raw, value in (("0", "never"), ("off", "never"), ("1", "auto"), ("never", "never"), ("nonsense", "auto")):
            self.assertEqual(S.choice("closeguard", "/nonexistent", {"KITTYMUX_CLOSEGUARD": raw})[0], value)

    def test_picking_it_goes_round_and_leaves_one_file_at_most(self):
        with tempfile.TemporaryDirectory() as d:
            seen = []
            for _ in range(4):
                value = S.next_choice("closeguard", d, {})
                S.set_choice(d, "closeguard", value)
                seen.append((value, os.listdir(d)))
            self.assertEqual(seen, [("always", ["closeguard-always"]), ("never", ["closeguard-off"]), ("auto", []), ("always", ["closeguard-always"])])
            S.set_switch(d, "closeguard", True)
            self.assertEqual(S.choice("closeguard", d, {})[0], "always", "on already")
            self.assertEqual(S.reset(d, ["closeguard"]), ["closeguard"])
            self.assertEqual(os.listdir(d), [])
            with self.assertRaisesRegex(ValueError, "auto, always, never"):
                S.set_choice(d, "closeguard", "sometimes")
            with self.assertRaisesRegex(ValueError, "on or off"):
                S.set_choice(d, "trail", "always")


if __name__ == "__main__":
    unittest.main()
