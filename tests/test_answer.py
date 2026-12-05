"""`kittymux answer`: answer an agent's prompt from outside its pane (the rice notch's Allow / Deny), only while that exact
prompt is still on screen. kittymux_answer.plan is the whole decision; nothing is typed unless it returns keys."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import kittymux_answer as A  # noqa: E402
import kittymux_inbox as I   # noqa: E402
import kittymux_state as S   # noqa: E402
import test_state as T       # noqa: E402  (real screens, captured)

ROW = {"agent": "claude", "state": "waiting", "question": "Do you want to proceed?"}


class PlanTests(unittest.TestCase):
    def plan(self, how, screen, row=ROW, expect=None, text=""):
        return A.plan(how, row, screen, expect=expect, text=text)

    def test_allow_and_deny_on_claudes_permission_menu(self):
        self.assertEqual(self.plan("allow", T.CLAUDE_PERMISSION), ("1", ""))
        self.assertEqual(self.plan("deny", T.CLAUDE_PERMISSION), ("\x1b", ""))

    def test_codex_confirms_with_enter(self):
        row = {"agent": "codex", "state": "waiting", "question": "Would you like to run the following command?"}
        self.assertEqual(self.plan("allow", T.CODEX_APPROVAL, row), ("\r", ""))
        self.assertEqual(self.plan("deny", T.CODEX_APPROVAL, row), ("\x1b", ""))

    def test_the_prompt_must_still_be_on_screen(self):
        keys, why = self.plan("allow", T.CLAUDE_WORKING)
        self.assertIsNone(keys)
        self.assertIn("no longer", why)

    def test_a_changed_question_is_refused(self):
        keys, why = self.plan("allow", T.CLAUDE_PERMISSION, expect="Delete the database?")
        self.assertIsNone(keys)
        self.assertIn("changed", why)
        self.assertEqual(self.plan("allow", T.CLAUDE_PERMISSION, expect="  Do you want to   proceed? ")[0], "1")   # spacing differs only

    def test_an_agent_whose_prompt_is_not_verified_is_refused(self):
        row = {"agent": "opencode", "state": "waiting", "question": "Should the new file be called alpha.txt or beta.txt?"}
        keys, why = self.plan("allow", T.OPENCODE_QUESTION, row)
        self.assertIsNone(keys)
        self.assertIn("not verified", why)

    def test_a_plain_question_takes_a_text_answer(self):
        row = {"agent": "claude", "state": "waiting", "question": "Should I also update the docs?"}
        self.assertEqual(self.plan("text", "Done.\n\n> \n", row, expect="Should I also update the docs?", text="yes, please"),
                         ("yes, please\r", ""))

    def test_text_is_refused_while_a_menu_is_on_screen_or_nothing_is_asked(self):
        self.assertIsNone(self.plan("text", T.CLAUDE_PERMISSION, text="yes")[0])          # a menu takes allow/deny, not typing
        idle = {"agent": "claude", "state": "done", "question": None}
        self.assertIsNone(self.plan("text", "Done.\n> \n", idle, text="yes")[0])

    def test_text_is_one_plain_line(self):
        row = {"agent": "claude", "state": "waiting", "question": "Which branch?"}
        self.assertEqual(self.plan("text", "> \n", row, text="main\nrm -rf /\x1b[0m")[0], "main rm -rf /[0m\r")
        self.assertIsNone(self.plan("text", "> \n", row, text="   ")[0])

    def test_unknown_requests_are_refused(self):
        self.assertIsNone(self.plan("approve-all", T.CLAUDE_PERMISSION)[0])


class InboxEligibilityTests(unittest.TestCase):
    def _ev(self, **kw):
        base = {"id": "e1", "kind": "permission", "status": "unread", "agent": "claude", "source": "agent", "sources": ["screen"],
                "pid": 4242, "w": 7, "title": "Do you want to proceed?", "prompt_fp": I.prompt_fp("Do you want to proceed?")}
        base.update(kw)
        return base

    def test_event_key_validates_positive_pid_and_window(self):
        self.assertEqual(A.event_key(self._ev()), "w4242.7")
        self.assertEqual(A.event_key(self._ev(pid="99", w="3")), "w99.3")
        for bad in ({"pid": 0, "w": 1}, {"pid": -1, "w": 1}, {"pid": True, "w": 1}, {"pid": 1, "w": "x"}, {}, None):
            self.assertIsNone(A.event_key(bad))

    def test_can_allow_deny_requires_unread_verified_agent_permission(self):
        self.assertTrue(A.can_allow_deny(self._ev(agent="claude")))
        self.assertTrue(A.can_allow_deny(self._ev(agent="codex")))
        self.assertFalse(A.can_allow_deny(self._ev(status="read")))
        self.assertFalse(A.can_allow_deny(self._ev(kind="question")))
        self.assertFalse(A.can_allow_deny(self._ev(kind="error")))
        self.assertFalse(A.can_allow_deny(self._ev(source="tool")))
        self.assertFalse(A.can_allow_deny(self._ev(agent="opencode")))
        self.assertFalse(A.can_allow_deny(self._ev(pid=None)))
        self.assertFalse(A.can_allow_deny(self._ev(prompt_fp=None)))         # not bound to a prompt the scanner read

    def test_event_expect_is_the_prompt_the_event_was_made_for(self):
        fp = I.prompt_fp("Do you want to proceed?")
        self.assertEqual(A.event_expect(self._ev(prompt_fp=fp)), fp)
        self.assertIsNone(A.event_expect(self._ev(prompt_fp=None)))
        self.assertIsNone(A.event_expect(self._ev(prompt_fp="not a fingerprint")))


class BoundAnswerTests(unittest.TestCase):
    """CodeRabbit on #51: an inline Allow / Deny answers only the prompt its event was made for. The scanner fingerprints the
    prompt it read off the screen when it made the event (whatever reported it first: screen, hook or the agent), and the
    answer is refused unless the live screen shows the same prompt; an event with no fingerprint offers no Allow / Deny."""

    def event(self, screen, sources, private=False):
        question = S.classify_screen(screen)[1]          # what the scanner reads (kittymux_scan.scan_window)
        ev = I.make_event("permission", "claude", 7, sources[0], 1000.0, pid=4242, title="claude needs permission",
                          body="", private=private, prompt=question)
        ev["sources"] = list(sources)
        return ev

    def answer(self, ev, live_screen):
        self.assertTrue(A.can_allow_deny(ev))
        return A.plan("allow", ROW, live_screen, prompt_id=A.event_expect(ev))

    def test_a_screen_sourced_event_whose_prompt_is_unchanged_is_answered(self):
        self.assertEqual(self.answer(self.event(T.CLAUDE_PERMISSION, ["screen"]), T.CLAUDE_PERMISSION), ("1", ""))

    def test_a_hook_sourced_event_whose_live_prompt_changed_is_refused(self):
        ev = self.event(T.CLAUDE_PERMISSION, ["hook"])
        other = T.CLAUDE_PERMISSION.replace("Do you want to", "Do you really want to")
        self.assertNotEqual(S.classify_screen(other)[1], S.classify_screen(T.CLAUDE_PERMISSION)[1])
        keys, why = self.answer(ev, other)
        self.assertIsNone(keys)
        self.assertIn("prompt changed", why)
        self.assertEqual(self.answer(ev, T.CLAUDE_PERMISSION), ("1", ""))      # the one it was made for still goes

    def test_the_binding_holds_in_private_mode(self):
        ev = self.event(T.CLAUDE_PERMISSION, ["screen"], private=True)
        self.assertEqual(ev["body"], "")
        self.assertNotIn("proceed", str(ev).lower())                            # a fingerprint, not the words
        self.assertEqual(self.answer(ev, T.CLAUDE_PERMISSION), ("1", ""))

    def test_an_event_without_a_fingerprint_offers_no_allow_deny(self):
        ev = I.make_event("permission", "claude", 7, "agent", 1000.0, pid=4242, title="claude needs permission")
        self.assertFalse(A.can_allow_deny(ev))

    def test_allow_deny_without_a_pin_types_nothing(self):
        keys, why = A.plan("allow", ROW, T.CLAUDE_PERMISSION, prompt_id="")
        self.assertIsNone(keys)

    def test_a_merged_report_carries_the_scanner_s_fingerprint(self):
        agent_first = I.make_event("permission", "claude", 7, "agent", 1000.0, pid=4242, title="claude needs permission")
        scanner = self.event(T.CLAUDE_PERMISSION, ["screen"])
        folded = I.fold([agent_first, {**scanner, "t": 1001.0, "id": "later"}])
        self.assertEqual(len(folded), 1)
        self.assertEqual(folded[0].get("prompt_fp"), scanner["prompt_fp"])


if __name__ == "__main__":
    unittest.main()
