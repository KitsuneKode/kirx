"""The card's pages for one agent (kittymux_pages.request / answers / reply) and what a pick does (kittymux_answercard)."""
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
import kittymux_answercard as AC  # noqa: E402
import kittymux_pages as PG  # noqa: E402

EV = {"id": "e1", "pid": 4242, "w": "7", "agent": "claude", "tab": "web", "kind": "permission", "status": "unread", "body": "Allow Bash?"}
HELD = {"id": "b" * 16, "agent": "claude", "tool": "Bash", "what": "Run: make deploy", "cwd": "/work/web", "until": 0}
PLAN = {"agent": "claude", "path": "/h/.claude/settings.json", "file": "/h/.claude/settings.json", "exists": True, "starts": "Claude uses it at once. No restart.",
        "state": "off", "why": "", "declined": False}


def offer(**more):
    return {"agent": "claude", "request": None, "menu": "", "reply": "", "state": "waiting", "question": "", **more}


def picks(items):
    return [it["title"] for it in items if it["action"]]


class PageTests(unittest.TestCase):
    def test_a_held_request_is_shown_whole_with_its_folder_then_go_allow_deny(self):
        items = PG.request(EV, 56, 99, offer(request=HELD))
        self.assertEqual([it["title"] for it in items], ["Run: make deploy", "in /work/web", "Go to its pane", "Allow", "Deny"])
        self.assertEqual(items[3]["action"], {"op": "answer", "how": "allow", "id": "b" * 16})

    def test_a_request_that_does_not_fit_has_no_allow(self):
        self.assertEqual(picks(PG.request(EV, 56, 4, offer(request=HELD))), ["Go to its pane"])

    def test_a_screen_event_has_deny_only_while_its_very_request_is_on_screen_and_never_allow(self):
        ev = {**EV, "prompt_fp": "c" * 16, "prompt_cols": 80}
        for change, more, rows in (({}, {"menu": "c" * 16}, ["Go to its pane", "Deny"]), ({}, {"menu": "d" * 16}, ["Go to its pane"]), ({}, {}, ["Go to its pane"]),
                                   ({"prompt_changed": True}, {"menu": "c" * 16}, ["Go to its pane"]), ({"body": ""}, {"menu": "c" * 16}, ["Go to its pane"])):
            self.assertEqual(picks(PG.request({**ev, **change}, 56, 99, offer(**more))), rows)
        items = PG.request(ev, 56, 99, offer(menu="c" * 16), PLAN)
        self.assertEqual(picks(items), ["Go to its pane", "Deny", "Allow and deny from here"])
        self.assertIn("Escape", items[2]["help"])

    def test_a_screen_event_never_has_allow_and_says_why(self):
        for plan, more, why in ((None, [], ""), (PLAN, ["Allow and deny from here"], "only its pane can allow"), ({**PLAN, "declined": True}, [], ""),
                                ({**PLAN, "state": "on"}, [], "asked in the pane"), ({**PLAN, "state": "blocked", "why": "x"}, [], "No permission hook: x")):
            items = PG.request(EV, 56, 99, offer(), plan)
            self.assertEqual(picks(items), ["Go to its pane", *more])
            self.assertIn(why, next(it for it in items if it["action"])["help"])

    def test_a_reply_is_offered_at_the_prompt_only(self):
        self.assertEqual(picks(PG.request({**EV, "kind": "done"}, 56, 99, offer(reply="a" * 16, state="idle"))), ["Go to its pane", "Reply"])

    def test_the_hook_page_names_the_file_the_backup_and_the_start(self):
        text = "".join(it["title"] for it in PG.answers(PLAN))
        for words in ("/h/.claude/settings.json", "backup", "No restart", "Add the hook", "Not now"):
            self.assertIn(words, text)


class EntryTests(unittest.TestCase):
    def test_tab_opens_an_agent_with_or_without_something_unread(self):
        import kittymux_activity as A
        windows = [{"pid": 4242, "w": 7, "agent": "claude", "state": "idle", "tab": "web", "cwd": "/work/web"}]
        quiet, = A.items(windows, [], 1000.0)
        self.assertEqual({k: AC.about(quiet)[k] for k in ("pid", "w", "agent", "tab")}, {"pid": 4242, "w": 7, "agent": "claude", "tab": "web"})
        ev = {**EV, "kind": "done", "t": 900.0}
        unread, = A.items(windows, [ev], 1000.0)
        self.assertEqual(AC.about(unread), ev)

    def test_doctor_mentions_it_in_one_line_until_it_is_on_or_declined(self):
        from kirx_cli import doctor, hooks
        home = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, home, True)
        os.mkdir(home + "/state")
        said = []
        report = types.SimpleNamespace(ok=said.append, warning=lambda text, fix: said.append(text))
        with mock.patch.dict(os.environ, {"HOME": home, "KITTYMUX_STATE": home + "/state", "CLAUDE_CONFIG_DIR": "", "CODEX_HOME": ""}), \
                mock.patch.object(doctor.shutil, "which", lambda name: name if name in ("claude", "codex") else None), mock.patch("builtins.print"):
            doctor._check_hooks(report)
            self.assertEqual([t for t in said if "from the card" in t], ["optional: allow and deny from the card is off for Claude, Codex (turn it on from a request in the card, or: kirx hooks --ask --install)"])
            hooks.decline(home + "/.claude/settings.json")
            hooks._install_ask("codex", home + "/.codex/hooks.json")
            said.clear()
            doctor._check_hooks(report)
            self.assertEqual([t for t in said if "from the card" in t], [])


class Card:
    """The palette kitten as these pages use it; `_bg` runs at once."""

    def __init__(self, page="request", arg=EV):
        self.page, self.arg, self.data, self.alive, self.busy, self.result, self.said, self.root = page, arg, {"about": "w4242.7"}, True, False, "", [], Path("/nowhere")
        self.cur, self.room, self.went = types.SimpleNamespace(query=""), (56, 99), []

    def _bg(self, fn, apply):
        apply(fn())

    def _say(self, text):
        self.said.append(text)

    def _push(self, page, arg):
        self.went.append(page)

    def _pop(self):
        self.went.append("back")

    def quit_loop(self):
        self.went.append("closed")


class ChooseTests(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.state, True)
        os.mkdir(self.state + "/asks", 0o700)
        self.hold("b" * 16)

    def hold(self, rid):
        req = dict(version=2, id=rid, key="w4242.7", agent="claude", tool="Bash", what="Run: make", cwd="/work", at=time.time() - 1, until=time.time() + 500, hook_pid=os.getpid())
        Path(self.state, "asks/w4242.7.json").write_text(json.dumps(req))

    def test_allow_goes_to_the_request_on_the_card_and_to_no_later_one(self):
        card, pick = Card(), {"op": "answer", "how": "allow", "id": "b" * 16}
        card.data["request"] = {"offer": offer(request=HELD), "since": 0.0}
        self.hold("c" * 16)                                              # replaced between the draw and the key
        AC.choose(card, pick, self.state)
        self.assertEqual(card.said, ["Not sent. The request changed or ended."])
        self.assertFalse(os.path.exists(self.state + "/asks/w4242.7.answer"))
        self.hold("b" * 16)
        AC.choose(card, pick, self.state)
        self.assertEqual(Path(self.state, "asks/w4242.7.answer").read_text(), "allow " + "b" * 16 + "\n")
        self.assertEqual(card.said[-1], "Allowed. Sent to Claude's permission hook.")

    def test_the_hook_is_offered_for_a_request_that_appears_while_the_page_is_open(self):
        quiet = {**EV, "kind": "done"}                                    # the inbox has not heard of it yet; the screen has
        card, offers, asked = Card(arg=quiet), [offer(state="working"), offer(menu="c" * 16), offer(menu="c" * 16)], []
        card.data, card._rebuild, later = {}, lambda: None, []
        card.asyncio_loop = types.SimpleNamespace(call_later=lambda _s, again: later.append(again))

        def cli(_card, *args, **_kw):
            asked.append(args)
            return 0, json.dumps(PLAN), ""
        with mock.patch.object(AC.requests, "offer", lambda *_a: offers.pop(0)), mock.patch.object(AC, "_cli", cli):
            AC.read(card, "/state")
            self.assertEqual((asked, picks(AC.items(card))), ([], ["Go to its pane"]))
            later.pop()()
            later.pop()()
        self.assertEqual(asked, [("hooks", "--for", "w4242.7", "--json")])            # once
        self.assertEqual(picks(AC.items(card)), ["Go to its pane", "Allow and deny from here"])

    def test_a_request_that_only_just_appeared_takes_no_answer(self):
        card = Card()
        card.data["request"] = {"offer": offer(request=HELD), "since": time.monotonic()}
        self.assertTrue(AC.choose(card, {"op": "answer", "how": "allow", "id": "b" * 16}, self.state))
        self.assertFalse(os.path.exists(self.state + "/asks/w4242.7.answer"))

    def test_deny_without_a_hook_names_the_request_on_the_card(self):
        card, calls = Card(), []
        os.unlink(self.state + "/asks/w4242.7.json")
        card.data["request"] = {"offer": offer(menu="c" * 16), "since": 0.0}
        for code, said in ((3, "Not sent. The request changed or ended."), (0, "Cancelled with Escape in Claude's menu.")):
            with mock.patch.object(AC, "_cli", lambda _card, *args, **kw: (calls.append(args), (code, "", ""))[1]):
                AC.choose(card, {"op": "answer", "how": "deny", "id": "c" * 16}, self.state)
            self.assertEqual((calls[-1], card.said[-1]), (("answer", "w4242.7", "deny", "--request-id", "c" * 16), said))

    def test_the_hook_is_added_only_by_its_own_row(self):
        card, calls = Card(), []
        card.data["request"] = {"offer": offer(), "plan": PLAN}
        with mock.patch.object(AC, "_cli", lambda _card, *args, **kw: (calls.append(args), (0, "{}", ""))[1]):
            AC.choose(card, {"op": "answers"}, self.state)
            self.assertEqual((calls, card.went), ([], ["answers"]))
            card.page = "answers"
            AC.choose(card, {"op": "hook", "do": "--install"}, self.state)
            self.assertEqual(calls, [])                                  # an Enter held down is not a yes
            card.data["opened"] -= 5
            AC.choose(card, {"op": "hook", "do": "--install"}, self.state)
        self.assertEqual(calls, [("hooks", "--for", "w4242.7", "--install", "--json")])
        self.assertEqual(card.said, [PLAN["starts"]])

    def test_a_reply_goes_by_stdin_and_closes_onto_the_pane_or_stays_with_the_reason(self):
        card, calls = Card("reply"), []
        card.data["request"] = {"offer": offer(reply="a" * 16, state="idle")}
        card.cur.query = "1"
        AC.send(card)
        self.assertIn("2 to", card.said[-1])
        card.cur.query = "go on with the plan"
        for code, err in ((3, "kirx answer: nothing was typed: the conversation moved on since you saw it.\n"), (0, "")):
            with mock.patch.object(AC, "_cli", lambda _card, *args, **kw: (calls.append((args, kw)), (code, "", err))[1]):
                AC.send(card)
            self.assertNotIn("go on with the plan", calls[-1][0])
            self.assertEqual(calls[-1][1]["text"], "go on with the plan")
            if code:
                self.assertEqual((card.said[-1], card.went, card.cur.query), ("nothing was typed: the conversation moved on since you saw it.", [], "go on with the plan"))
        self.assertEqual(json.loads(card.result), {"op": "jump", "pid": 4242, "w": "7", "ack": "e1"})
        self.assertEqual(card.went, ["closed"])


if __name__ == "__main__":
    unittest.main()
