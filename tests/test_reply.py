"""Words for an agent (kittymux_reply) and what an outside surface may do (kittymux_requests.offer): when it is offered, and that nothing is ever entered."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

import kmx_tmp  # noqa: F401

sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "python"))
import kittymux_reply as R  # noqa: E402
import kittymux_requests as Q  # noqa: E402

RULE = "─" * 30
IDLE = {
    "claude": f"● All tests pass.\n\n{RULE}\n❯ \n{RULE}\n  ⏵⏵ auto mode on (shift+tab to cycle)\n",
    "codex": "• All tests pass.\n\n› Ask Codex to do anything\n\n  gpt-5 · ~/code/web\n",
    "devin": f"All tests pass.\n{RULE}\n❭ Ask Devin to build features, fix bugs, or work on your code\n{RULE}\nSWE-2 Max\n",
    "cursor-agent": "  All tests pass.\n\n  → Add a follow-up\n\n  Auto\n",
    "agy": f"  All tests pass.\n{RULE}\n>\n{RULE}\n  ? for shortcuts\n",
}


class Screen:
    """A kitty window as `place` uses it: its text with and without colours, the paste mode, and what was written to the program."""

    def __init__(self, text, ansi=None, paste=True):
        self.id, self.wrote, self.text, self.ansi = 7, [], text, text if ansi is None else ansi
        self.screen = types.SimpleNamespace(in_bracketed_paste_mode=paste, as_text_non_visual=lambda cb, a, _wrap: cb(self.ansi if a else self.text))
        self.child = types.SimpleNamespace(child_fd=0)

    def write_to_child(self, data):
        self.wrote.append(data)


class ReplyTests(unittest.TestCase):
    def setUp(self):
        self.process = "100.5"
        p = mock.patch.object(R, "_process", lambda window: self.process)
        p.start()
        self.addCleanup(p.stop)

    def test_every_known_agent_at_its_empty_prompt_takes_words_and_no_enter(self):
        for agent, text in IDLE.items():
            with self.subTest(agent):
                w = Screen(text)
                seen = R.offered(w, agent, text)
                self.assertRegex(seen, r"^[0-9a-f]{16}$")
                self.assertEqual(R.place(w, agent, seen, "now run the linter"), "")
                self.assertEqual(w.wrote, [b"\x1b[200~now run the linter\x1b[201~"])
                self.assertNotIn(b"\r", w.wrote[0])

    def test_a_menu_a_question_or_work_takes_nothing(self):
        menu = " Bash command\n   rm -rf build\n Do you want to proceed?\n ❯ 1. Yes\n   2. No\n"
        trust = "Do you trust this folder?\n › 1. Yes, continue\n   2. No, quit\n"
        busy = f"✻ Baking… (12s · esc to interrupt)\n{RULE}\n❯ \n{RULE}\n"
        for agent, text in (("claude", menu), ("codex", trust), ("claude", busy), ("claude", "$ \n"), ("opencode", IDLE["claude"]), ("droid", "> \n"), ("claude", "")):
            with self.subTest(agent=agent, text=text[:20]):
                w = Screen(text)
                self.assertEqual(R.offered(w, agent, text), "")
                self.assertNotEqual(R.place(w, agent, "a" * 16, "yes please"), "")
                self.assertNotEqual(R.place(w, agent, None, "a whole task", R.TASK_MAX), "")
                self.assertEqual(w.wrote, [])

    def test_a_menu_that_opened_since_you_saw_the_prompt_takes_nothing(self):
        w = Screen(IDLE["claude"])
        seen = R.offered(w, "claude", w.text)
        w.text = w.ansi = IDLE["claude"] + " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n"
        self.assertIn("not at its normal prompt", R.place(w, "claude", seen, "go on"))
        self.assertEqual(w.wrote, [])

    def test_a_conversation_or_process_that_moved_on_takes_nothing(self):
        w = Screen(IDLE["claude"])
        seen = R.offered(w, "claude", w.text)
        w.text = w.ansi = w.text.replace("All tests pass.", "Shall I delete the branch?")
        self.assertIn("moved on", R.place(w, "claude", seen, "yes please"))
        w.text = w.ansi = IDLE["claude"]
        self.process = "100.9"                                           # the same pid, another start: another agent in that pane
        self.assertIn("moved on", R.place(w, "claude", seen, "yes please"))
        self.assertEqual(w.wrote, [])

    def test_a_draft_is_never_mixed_with_other_words_but_a_dim_suggestion_is_not_a_draft(self):
        draft = IDLE["claude"].replace("❯ ", "❯ check the")
        w = Screen(draft, draft)
        self.assertIn("already text", R.place(w, "claude", R.offered(w, "claude", draft), "go on"))
        self.assertEqual(w.wrote, [])
        w = Screen(draft, IDLE["claude"].replace("❯ ", "❯ \x1b[2mcheck the\x1b[22m"))
        self.assertEqual(R.place(w, "claude", R.offered(w, "claude", draft), "go on"), "")
        # a 256-colour number 2 is a colour, not dim
        w = Screen(draft, IDLE["claude"].replace("❯ ", "❯ \x1b[38;5;2mcheck the\x1b[39m"))
        self.assertIn("already text", R.place(w, "claude", R.offered(w, "claude", draft), "go on"))

    def test_without_bracketed_paste_nothing_is_typed(self):
        w = Screen(IDLE["claude"], paste=False)
        self.assertIn("paste safely", R.place(w, "claude", R.offered(w, "claude", w.text), "go on"))
        self.assertEqual(w.wrote, [])

    def test_a_lone_key_or_a_control_character_is_refused(self):
        for bad in ("", "y", "1", "12", " 2 ", "a\x1b[201~\rb", "go\ron", "go\non", "a\u202eb", "x" * (R.TEXT_MAX + 1), None, 5):
            self.assertIsNone(R.clean(bad), repr(bad))
        self.assertEqual(R.clean("  yes please "), "yes please")
        self.assertEqual(R.clean("one\n\ttwo", R.TASK_MAX), "one\n\ttwo")       # a task keeps its lines


MENU = {"claude": " Bash command\n\n   rm -rf build\n\n Do you want to proceed?\n ❯ 1. Yes\n   2. No, and tell Claude what to do differently (esc)\n",
        "codex": "  Would you like to run the following command?\n\n  $ rm -rf build\n\n› 1. Yes, proceed (y)\n  2. No (esc)\n\n  Press enter to confirm or esc to cancel\n"}


class CancelTests(unittest.TestCase):
    """Deny without a hook: Escape, in the menu that shows the request you saw, and in nothing else."""

    def test_the_request_you_saw_takes_one_escape_and_never_another_key(self):
        for agent, text in MENU.items():
            w = Screen(text)
            seen = R.menu_id(agent, text)
            self.assertRegex(seen, r"^[0-9a-f]{16}$")
            self.assertEqual(R.cancel(w, agent, seen), "")
            self.assertEqual(w.wrote, [b"\x1b"])

    def test_another_request_no_menu_or_an_agent_not_checked_takes_nothing(self):
        for agent, text in MENU.items():
            seen = R.menu_id(agent, text)
            for now, why in ((text.replace("rm -rf build", "rm -rf /srv"), "another request"), (IDLE[agent], "no longer"), (f"{text}✻ Baking… (12s · esc to interrupt)\n{IDLE[agent]}", "")):
                w = Screen(now)
                self.assertIn(why, R.cancel(w, agent, seen))
                self.assertEqual(w.wrote, [], now)
            self.assertNotEqual(R.cancel(Screen(text), agent, ""), "")
        self.assertEqual(R.menu_id("devin", MENU["claude"]), "")
        self.assertEqual(R.menu_id("claude", " Do you want to proceed?\n ❯ 1. Yes\n   2. No\n"), "")          # this menu does not say what Escape does

    def test_the_id_is_the_fingerprint_its_inbox_event_carries(self):
        import kittymux_inbox as I
        import kittymux_state as S
        ev = I.make_event("permission", "claude", 7, "screen", 1000.0, pid=4242, prompt=S.request_text(MENU["claude"]), prompt_cols=80)
        self.assertEqual(R.ids(Screen(MENU["claude"]), "claude", MENU["claude"], "waiting"), {"reply_id": "", "menu_id": ev["prompt_fp"]})


class OfferTests(unittest.TestCase):
    """The one rule the card, the CLI, MCP and notifications share."""
    KEY = "w4242.7"

    def setUp(self):
        self.state = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.state, True)
        self.row(state="idle", reply_id="a" * 16)

    def row(self, **more):
        (self.state / "agents.json").write_text(json.dumps({"agents": [{"key": self.KEY, "agent": "claude", "published_at": time.time(), **more}]}))

    def hold(self, rid="b" * 16, **more):
        (self.state / "asks").mkdir(mode=0o700, exist_ok=True)
        req = dict(version=2, id=rid, key=self.KEY, agent="claude", tool="Bash", what="Run: make", cwd="/work", at=time.time() - 1, until=time.time() + 500, hook_pid=os.getpid())
        (self.state / "asks" / (self.KEY + ".json")).write_text(json.dumps({**req, **more}))

    def test_words_at_a_prompt_or_an_answer_to_a_held_request_never_both(self):
        self.assertEqual(Q.offer(self.state, self.KEY), {"agent": "claude", "request": None, "menu": "", "reply": "a" * 16, "state": "idle", "question": ""})
        self.hold()
        got = Q.offer(self.state, self.KEY)
        self.assertEqual((got["request"]["id"], got["reply"]), ("b" * 16, ""))

    def test_a_menu_is_offered_by_its_fingerprint_and_a_held_request_comes_first(self):
        self.row(state="waiting", menu_id="c" * 16, question="Do you want to proceed?")
        got = Q.offer(self.state, self.KEY)
        self.assertEqual((got["menu"], got["question"], got["request"]), ("c" * 16, "Do you want to proceed?", None))
        self.hold()
        self.assertEqual(Q.offer(self.state, self.KEY)["menu"], "")

    def test_a_dead_expired_or_overlong_request_and_an_old_row_offer_nothing(self):
        gone = 2 ** 22 - 3
        for bad in ({"hook_pid": gone}, {"until": time.time() - 0.5}, {"until": time.time() + 9000}, {"key": "w4242.8"}, {"version": 1}):
            self.hold(**bad)
            self.assertIsNone(Q.offer(self.state, self.KEY)["request"], bad)
        self.row(state="idle", reply_id="a" * 16, published_at=time.time() - 60)
        self.assertEqual(Q.offer(self.state, self.KEY)["reply"], "")

    def test_presence_is_written_only_once_answers_are_on_and_says_which_pane_you_look_at(self):
        windows = [types.SimpleNamespace(id=7, is_focused=False), types.SimpleNamespace(id=9, is_focused=True)]
        pid = str(os.getpid())
        Q.presence(self.state, pid, windows)
        self.assertFalse((self.state / "asks").exists())
        asks = self.state / "asks"
        asks.mkdir(mode=0o700)
        (asks / f"{Q.LOOKING}{2 ** 22 - 3}").write_text("1")                            # a kitty that ended
        Q.presence(self.state, pid, windows)
        self.assertEqual(os.listdir(asks), [Q.LOOKING + pid])
        self.assertTrue(Q._available(asks, pid, "7"))
        self.assertFalse(Q._available(asks, pid, "9"))                                  # the pane in front of you asks there
        os.utime(asks / (Q.LOOKING + pid), (1, 1))
        self.assertFalse(Q._available(asks, pid, "7"))                                  # a kitty that stopped saying so
        Q.presence(self.state, pid, windows)
        self.assertTrue(Q._available(asks, pid, "7"))


if __name__ == "__main__":
    unittest.main()
