"""Words for an agent (kittymux_reply) and what an outside surface may do (kittymux_requests.offer): when it is offered, and that nothing is ever entered."""
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import threading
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
    "agy": f"  All tests pass.\n{RULE}\n>\n{RULE}\n  ? for shortcuts\n",
}
EXAMPLE = "Ask Codex to do anything"                   # an empty prompt shows it dim
UNKNOWN = {
    "devin": f"All tests pass.\n{RULE}\n❭ Ask Devin to build features, fix bugs, or work on your code\n{RULE}\nSWE-2 Max\n",
    "cursor-agent": "  All tests pass.\n\n  → Add a follow-up\n\n  Auto\n",
}


class Screen:
    """A kitty window as `place` uses it: its text with and without colours, the paste mode, and what was written to the program."""

    def __init__(self, text, ansi=None, paste=True):
        self.id, self.wrote, self.text, self.ansi = 7, [], text, text.replace(EXAMPLE, f"\x1b[2m{EXAMPLE}\x1b[22m") if ansi is None else ansi
        self.screen = types.SimpleNamespace(in_bracketed_paste_mode=paste, columns=80, as_text_non_visual=lambda cb, a, _wrap: cb(self.ansi if a else self.text))
        self.child = types.SimpleNamespace(child_fd=0)

    def write_to_child(self, data):
        self.wrote.append(data)


class ReplyTests(unittest.TestCase):
    def setUp(self):
        self.process, self.real = "100.5", R._process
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

    def test_a_menu_kirx_has_never_seen_below_an_old_prompt_takes_nothing(self):
        for agent, text in IDLE.items():
            for menu in ("  Choose a mode\n  Yes\n  No\n", "  Which layout?\n\n  1. Grid\n  2. List\n", " Choose a mode\n   Yes\n   No\n"):
                w = Screen(text)
                seen = R.offered(w, agent, text)
                w.text = w.ansi = text + menu
                self.assertEqual(R.offered(w, agent, w.text), "", w.text)
                self.assertIn("not at its normal prompt", R.place(w, agent, seen, "yes, go on"))
                self.assertEqual(w.wrote, [])

    def test_an_agent_whose_prompt_is_not_known_takes_nothing_and_says_so(self):
        for agent, text in UNKNOWN.items():
            w = Screen(text)
            self.assertEqual(R.offered(w, agent, text), "")
            self.assertEqual(R.place(w, agent, None, "go on"), f"kirX does not know {R.name(agent)}'s prompt")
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

    def test_a_rex_pane_whose_line_is_down_is_offered_nothing(self):
        text = IDLE["claude"]
        menu = MENU["claude"]
        with mock.patch.object(R, "_process", self.real), mock.patch.object(R.os, "tcgetpgrp", lambda _fd: os.getpid()):
            for state, there in (("", True), ("lost", False), ("", True)):
                w, asks = Screen(text), Screen(menu)
                w.user_vars = asks.user_vars = {"kittymux_rex_link": state}
                self.assertEqual(bool(R.offered(w, "claude", text)), there)
                self.assertEqual(bool(R.ids(asks, "claude", menu, "waiting")["menu_id"]), there)
                self.assertEqual(R.place(w, "claude", None, "now run the linter") == "", there)
                self.assertEqual(bool(w.wrote), there)

    @unittest.skipUnless(sys.platform.startswith("linux"), "tabs are kept on Linux only")
    def test_a_tab_kept_in_rex_is_known_by_its_agent_not_by_its_viewer(self):
        """The pane's own program stays the same while one agent ends and another starts in Rex."""
        import kittymux_kept as K
        w, me = Screen(IDLE["claude"]), K.sys.modules.get("kittymux_procs") or __import__("kittymux_procs")
        w.child._kirx_kept = {"pid": os.getpid(), "start": me.read(os.getpid()).start}
        with mock.patch.object(R.os, "tcgetpgrp", lambda _fd: 1), mock.patch.object(K, "_program", return_value=types.SimpleNamespace(fg=os.getpid())):
            self.assertEqual(self.real(w), f"{os.getpid()}.{me.read(os.getpid()).start}")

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

    def test_the_words_of_an_empty_prompt_are_a_draft_when_you_typed_them(self):
        """Only how it is drawn tells an example from your own words. Claude Code draws the first letter of its example under the cursor, not dim."""
        for agent, words in (("claude", 'Try "delete my branch"'), ("codex", EXAMPLE)):
            text = IDLE[agent].replace(" " + EXAMPLE, " ").replace("❯ ", "❯ " + words).replace("› ", "› " + words)
            for drawn, empty in ((words, False), (f"\x1b[2m{words}\x1b[22m", True), (f"\x1b[7m{words[0]}\x1b[27;2m{words[1:]}\x1b[22m", True), (None, False), (f"\x1b[90m{words}\x1b[39m", False)):
                with self.subTest(agent=agent, drawn=drawn):
                    w = Screen(text, "" if drawn is None else text.replace(words, drawn))           # None: kitty gave no colours
                    self.assertEqual(R.place(w, agent, R.offered(w, agent, text), "go on"), "" if empty else f"there is already text in {R.name(agent)}'s prompt")
                    self.assertEqual(len(w.wrote), int(empty))
        text = IDLE["claude"].replace("❯ ", "❯ x")
        self.assertIn("already text", R.place(Screen(text), "claude", None, "go on"))

    def test_without_bracketed_paste_nothing_is_typed(self):
        w = Screen(IDLE["claude"], paste=False)
        self.assertIn("paste safely", R.place(w, "claude", R.offered(w, "claude", w.text), "go on"))
        self.assertEqual(w.wrote, [])

    def test_a_lone_key_or_a_control_character_is_refused(self):
        for bad in ("", "y", "1", "12", " 2 ", "a\x1b[201~\rb", "go\ron", "go\non", "a\u202eb", "x" * (R.TEXT_MAX + 1), None, 5):
            self.assertIsNone(R.clean(bad), repr(bad))
        self.assertEqual(R.clean("  yes please "), "yes please")
        self.assertEqual(R.clean("one\n\ttwo", R.TASK_MAX), "one\n\ttwo")       # a task keeps its lines


MENU = {"claude": f"● On it.\n\n{RULE}\n Bash command\n\n   rm -rf build\n\n Do you want to proceed?\n ❯ 1. Yes\n   2. No, and tell Claude what to do differently (esc)\n",
        "codex": "• On it.\n\n  Would you like to run the following command?\n\n  $ rm -rf build\n\n› 1. Yes, proceed (y)\n  2. No, and tell Codex what to do differently (esc)\n\n  Press enter to confirm or esc to cancel\n"}


class CancelTests(unittest.TestCase):
    """Deny without a hook: one Escape, in the very menu you saw, and in nothing else."""

    def setUp(self):
        self.process, self.real = "100.5", R._process
        p = mock.patch.object(R, "_process", lambda window: self.process)
        p.start()
        self.addCleanup(p.stop)

    def see(self, w, agent):
        return R.ids(w, agent, w.text, "waiting")["menu_id"]

    def test_the_menu_you_saw_takes_one_escape_and_never_another_key(self):
        for agent, text in MENU.items():
            w = Screen(text)
            seen = self.see(w, agent)
            self.assertRegex(seen, r"^[0-9a-f]{16}$")
            self.assertEqual(self.see(w, agent), seen)                                   # a pass that finds it unchanged
            self.assertEqual(R.cancel(w, agent, seen), "")
            self.assertEqual(w.wrote, [b"\x1b"])
            self.assertIn("cancelled already", R.cancel(w, agent, seen))                 # a second card, a second Enter
            self.assertEqual((self.see(w, agent), w.wrote), ("", [b"\x1b"]))             # and nobody is offered it again, though it is still drawn

    def test_no_word_of_the_screen_stays_on_the_window(self):
        for agent, text in MENU.items():
            w = Screen(text)
            self.assertTrue(self.see(w, agent))
            kept = repr([v for k, v in vars(w).items() if k not in ("text", "ansi")])
            self.assertFalse([word for word in ("rm -rf", "build", "On it", "proceed") if word in kept], kept)

    def test_an_old_id_never_reaches_a_later_menu_with_the_same_words(self):
        for agent, text in MENU.items():
            for between in ("the menu went away", "more was said above it", "it scrolled", "another process", "the scanner saw it gone"):
                w = Screen(text)
                w.screen.historybuf = types.SimpleNamespace(count=3)
                seen = self.see(w, agent)
                if between == "the menu went away":
                    w.text = IDLE[agent]
                    self.assertIn("no longer", R.cancel(w, agent, seen))
                    w.text = text
                elif between == "more was said above it":
                    w.text = "● Ran it.\n" + text
                elif between == "it scrolled":
                    w.screen.historybuf.count += 1
                elif between == "another process":
                    self.process += "1"
                else:
                    R.ids(w, agent, text, "working")
                self.assertIn("another request", R.cancel(w, agent, seen), between)
                self.assertEqual(w.wrote, [])
                self.assertNotEqual(self.see(w, agent), seen)

    def test_a_counter_that_runs_above_the_menu_does_not_make_it_another_one(self):
        for agent, text in MENU.items():
            w = Screen("✻ 12 files · 1.2k tokens · 3s\n" + text)
            seen = self.see(w, agent)
            self.assertTrue(seen)
            for n in range(5):
                w.text = f"✻ {13 + n} files · {n}.9k tokens · 1m {n}s\n" + text
                self.assertEqual(self.see(w, agent), seen)
            self.assertEqual(R.cancel(w, agent, seen), "")
            w.text = "✻ 99 files · 9.9k tokens · 2m 1s\n" + text
            self.assertIn("cancelled already", R.cancel(w, agent, seen))
            self.assertEqual(w.wrote, [b"\x1b"])

    def test_another_request_no_menu_or_an_agent_not_checked_takes_nothing(self):
        for agent, text in MENU.items():
            for now, why in ((text.replace("rm -rf build", "rm -rf /srv"), "another request"), (IDLE[agent], "no longer"), (f"{text}✻ Baking… (12s · esc to interrupt)\n{IDLE[agent]}", "")):
                w = Screen(text)
                seen, w.text = self.see(w, agent), now
                self.assertIn(why, R.cancel(w, agent, seen))
                self.assertEqual(w.wrote, [], now)
            self.assertNotEqual(R.cancel(Screen(text), agent, ""), "")
        self.assertEqual(self.see(Screen(MENU["claude"]), "devin"), "")

    def test_only_the_menus_own_last_line_says_that_escape_cancels(self):
        for command in ("echo esc to cancel", "press esc", "2. No (esc)", "Press enter to confirm or esc to cancel"):
            for agent, end in (("claude", "   2. No\n"), ("codex", "   2. No\n"), ("claude", f"   2. Yes, and don't ask again for: {command}\n")):
                text = f" Bash command\n\n   {command}\n\n Do you want to proceed?\n ❯ 1. Yes\n{end}"
                self.assertEqual(self.see(Screen(text), agent), "", text)
        for end in ("\n Esc to cancel\n", "\n Esc to cancel · Tab to amend · ctrl+e to explain\n"):
            self.assertNotEqual(self.see(Screen(f" Do you want to proceed?\n ❯ 1. Yes\n   2. No\n{end}"), "claude"), "")

    def test_the_words_are_matched_to_the_inbox_event_by_their_fingerprint(self):
        import kittymux_inbox as I
        import kittymux_state as S
        ev = I.make_event("permission", "claude", 7, "screen", 1000.0, pid=4242, prompt=S.request_text(MENU["claude"]), prompt_cols=80)
        got = R.ids(Screen(MENU["claude"]), "claude", MENU["claude"], "waiting")
        self.assertEqual((got["reply_id"], got["menu_fp"]), ("", ev["prompt_fp"]))

    def test_the_card_keeps_its_deny_while_a_counter_runs_above_the_menu(self):
        import kittymux_inbox as I
        import kittymux_pages as PG
        import kittymux_state as S
        for agent, text in MENU.items():
            at = lambda n: f"• Reviewing approval request ({n}s)\n\n" + text          # noqa: E731
            w = Screen(at(1))
            ev = I.make_event("permission", agent, 7, "screen", 1000.0, pid=4242, prompt=S.request_text(at(1)), prompt_cols=80, body="\n".join(S.request_card(at(1))[0]))
            for n in (1, 2, 30):
                w.text = at(n)
                got = R.ids(w, agent, w.text, "waiting")
                offer = {"agent": agent, "request": None, "menu": got["menu_id"], "menu_fp": got["menu_fp"], "reply": "", "state": "waiting", "question": ""}
                self.assertIn("Deny", [it["title"] for it in PG.request(ev, 56, 99, offer) if it["action"]], (agent, n))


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
        req = dict(version=Q.VERSION, id=rid, secret="ab" * 32, key=self.KEY, agent="claude", tool="Bash", what="Run: make", cwd="/work", at=time.time() - 1, until=time.time() + 500, hook_pid=os.getpid())
        (self.state / "asks" / (self.KEY + ".json")).write_text(json.dumps({**req, **more}))

    def test_words_at_a_prompt_or_an_answer_to_a_held_request_never_both(self):
        self.assertEqual(Q.offer(self.state, self.KEY), {"agent": "claude", "request": None, "menu": "", "menu_fp": "", "reply": "a" * 16, "state": "idle", "question": ""})
        self.hold()
        got = Q.offer(self.state, self.KEY)
        self.assertEqual((got["request"]["id"], got["reply"]), ("b" * 16, ""))

    def test_a_menu_is_offered_by_its_one_time_id_and_a_held_request_comes_first(self):
        self.row(state="waiting", menu_id="c" * 16, menu_fp="e" * 16, question="Do you want to proceed?")
        got = Q.offer(self.state, self.KEY)
        self.assertEqual((got["menu"], got["menu_fp"], got["question"], got["request"]), ("c" * 16, "e" * 16, "Do you want to proceed?", None))
        self.hold()
        self.assertEqual(Q.offer(self.state, self.KEY)["menu"], "")

    def test_a_dead_expired_or_overlong_request_and_an_old_row_offer_nothing(self):
        gone = 2 ** 22 - 3
        for bad in ({"hook_pid": gone}, {"until": time.time() - 0.5}, {"until": time.time() + 9000}, {"key": "w4242.8"}, {"version": 2}, {"secret": ""}, {"secret": None}):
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
        (asks / (Q.LOOKING + pid)).unlink()
        os.mkfifo(asks / (Q.LOOKING + pid))                                             # opening one waits for a writer, and this runs on kitty's main thread
        runs = threading.Thread(target=Q.presence, args=(self.state, pid, windows), daemon=True)
        runs.start()
        runs.join(5)
        self.assertFalse(runs.is_alive(), "kitty would hang")
        self.assertEqual((asks / (Q.LOOKING + pid)).read_text(), "9")
        os.utime(asks / (Q.LOOKING + pid), (1, 1))
        self.assertFalse(Q._available(asks, pid, "7"))                                  # a kitty that stopped saying so
        Q.presence(self.state, pid, windows)
        self.assertTrue(Q._available(asks, pid, "7"))


if __name__ == "__main__":
    unittest.main()
