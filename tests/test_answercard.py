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
import kittymux_requests as Q  # noqa: E402

EV = {"id": "e1", "pid": 4242, "w": "7", "agent": "claude", "tab": "web", "kind": "permission", "status": "unread", "body": "Allow Bash?"}
HELD = {"id": "b" * 16, "agent": "claude", "tool": "Bash", "what": "Run: make deploy", "cwd": "/work/web", "until": 0}
PLAN = {"agent": "claude", "path": "/h/.claude/settings.json", "file": "/h/.claude/settings.json", "exists": True, "starts": "Claude uses it at once. No restart.",
        "state": "off", "why": "", "declined": False, "was": "5" * 64}


def offer(**more):
    return {"agent": "claude", "request": None, "menu": "", "menu_fp": "", "reply": "", "state": "waiting", "question": "", **more}


def picks(items):
    return [it["title"] for it in items if it["action"]]


class PageTests(unittest.TestCase):
    def test_a_held_request_is_shown_whole_with_its_folder_then_go_allow_deny(self):
        items = PG.request(EV, 56, 99, offer(request=HELD))
        self.assertEqual([it["title"] for it in items], ["Run: make deploy", "in /work/web", "Go to its pane", "Allow", "Deny"])
        self.assertEqual(items[3]["action"], {"op": "answer", "how": "allow", "request": HELD})

    def test_a_request_that_does_not_fit_has_no_allow(self):
        self.assertEqual(picks(PG.request(EV, 56, 4, offer(request=HELD))), ["Go to its pane"])

    def test_a_screen_event_has_deny_only_while_its_very_request_is_on_screen_and_never_allow(self):
        ev = {**EV, "prompt_fp": "c" * 16, "prompt_cols": 80}
        for change, more, rows in (({}, {"menu": "9" * 16, "menu_fp": "c" * 16}, ["Go to its pane", "Deny"]), ({}, {"menu": "9" * 16, "menu_fp": "d" * 16}, ["Go to its pane"]), ({}, {}, ["Go to its pane"]),
                                   ({"prompt_changed": True}, {"menu": "9" * 16, "menu_fp": "c" * 16}, ["Go to its pane"]), ({"body": ""}, {"menu": "9" * 16, "menu_fp": "c" * 16}, ["Go to its pane"])):
            self.assertEqual(picks(PG.request({**ev, **change}, 56, 99, offer(**more))), rows)
        items = PG.request(ev, 56, 99, offer(menu="9" * 16, menu_fp="c" * 16), PLAN)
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

    def test_an_agent_whose_prompt_is_not_known_is_answered_in_its_pane_and_the_card_says_so(self):
        items = PG.request({**EV, "kind": "done", "agent": "devin"}, 56, 99, offer(agent="devin", state="idle"))
        self.assertEqual(picks(items), ["Go to its pane"])
        self.assertIn("does not know Devin's prompt", next(it for it in items if it["action"])["help"])

    def test_an_agent_on_another_machine_opens_there_and_is_never_answered_from_here(self):
        ev = {**EV, "kind": "question", "w": "block:a", "rex": {"server": "ssh://studio", "session": "session:a"}}
        self.assertIsNone(AC.answer.event_key(ev))               # so no request, menu or prompt of a pane here is looked up for it
        item, = (it for it in PG.request(ev, 56, 99, offer()) if it["action"])
        self.assertEqual(item["action"], {"op": "rex-event", "id": EV["id"]})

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
        self.visit, self.enter, self.landing = object(), False, None
        self.cur, self.room, self.went, self.copied = types.SimpleNamespace(query=""), (56, 99), [], []
        self.cmd = types.SimpleNamespace(write_to_clipboard=self.copied.append)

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
        for p in (mock.patch.object(Q.time, "time", lambda: 1e9 + 1), mock.patch.object(Q, "nobody", lambda: self.why)):
            p.start()
            self.addCleanup(p.stop)
        self.why = ""
        self.held = self.hold("b" * 16)

    def hold(self, rid, **more):
        req = dict(version=Q.VERSION, id=rid, secret="ab" * 32, key="w4242.7", agent="claude", tool="Bash", what="Run: make", cwd="/work", at=1e9, until=1e9 + 500, hook_pid=os.getpid())
        req.update(more)
        Path(self.state, "asks/w4242.7.json").write_text(json.dumps(req))
        return req

    def test_allow_goes_to_the_very_words_on_the_card_and_to_nothing_else(self):
        card, answer = Card(), Path(self.state, "asks/w4242.7.answer")
        card.data["request"] = {"offer": offer(request=self.held), "since": 0.0}
        pick = next(it["action"] for it in PG.request(EV, 56, 99, offer(request=self.held)) if it["title"] == "Allow")
        for other in ({"rid": "c" * 16}, {"what": "Run: rm -rf /srv"}, {"cwd": "/srv"}, {"tool": "Edit"}, {"agent": "codex"}, {"until": 1e9 + 400}, {"secret": "cd" * 32}):
            self.hold(**{"rid": "b" * 16, **other})                      # the record changed between the draw and the key, under the same id too
            AC.choose(card, pick, self.state)
            self.assertEqual(card.said.pop(), "Not sent. The request changed or ended.", other)
            self.assertFalse(answer.exists())
        self.hold("b" * 16)
        self.why = "an agent started this"
        AC.choose(card, pick, self.state)
        self.assertEqual((card.said.pop(), answer.exists()), ("Not sent: an agent started this", False))
        self.why = ""
        AC.choose(card, pick, self.state)
        self.assertEqual(answer.read_bytes(), Q.seal(self.held, "allow"))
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

    def page(self, offers, arg=EV):
        """A card on the request page whose `offers` come one a read; every timer waits in `later`."""
        card, later = Card(arg=arg), []
        card.data, card._rebuild, card.reads = {}, lambda: None, []
        card.asyncio_loop = types.SimpleNamespace(call_later=lambda _s, again: later.append(again))
        for p in (mock.patch.object(AC.requests, "offer", lambda *_a: (card.reads.append(1), offers.pop(0) if len(offers) > 1 else offers[0])[1]),
                  mock.patch.object(AC, "_cli", lambda *_a, **_kw: (0, json.dumps({**PLAN, "state": "on"}), ""))):
            p.start()
            self.addCleanup(p.stop)
        return card, later

    def test_a_page_left_and_opened_again_is_read_once_at_a_time(self):
        card, later = self.page([offer(reply="a" * 16, state="idle")], {**EV, "kind": "done"})
        AC.read(card, "/state")
        for _ in range(3):                                                # Reply and back, before the next read
            card.visit = object()
            AC.read(card, "/state")
        reads = len(card.reads)
        for again in later[:]:
            later.remove(again)
            again()
        self.assertEqual((len(card.reads) - reads, len(later)), (1, 1))

    def test_an_agent_back_at_its_prompt_is_offered_a_reply_after_a_hook_was_read(self):
        card, later = self.page([offer(menu="c" * 16), offer(reply="a" * 16, state="idle"), offer(menu="d" * 16)])
        AC.read(card, "/state")
        self.assertIn("asked in the pane", next(it for it in AC.items(card) if it["action"])["help"])
        later.pop()()
        self.assertEqual(picks(AC.items(card)), ["Go to its pane", "Reply"])
        later.pop()()
        self.assertIn("asked in the pane", next(it for it in AC.items(card) if it["action"])["help"])

    def test_what_ends_after_you_left_its_page_moves_no_other_page(self):
        for page, act in (("answers", lambda card: AC.choose(card, {"op": "hook", "do": "--no"}, self.state)), ("request", lambda card: AC.choose(card, {"op": "answer", "how": "deny", "id": "c" * 16}, self.state)),
                          ("reply", AC.send)):
            for code in (0, 3):
                card, waits = Card(page), []
                card._bg = lambda fn, apply, waits=waits: waits.append((fn, apply))
                card.data["request"] = {"offer": offer(menu="c" * 16, reply="a" * 16), "plan": PLAN, "since": 0.0}
                card.cur.query = "go on with it"
                act(card)
                card.page, card.visit = "activity", object()              # Backspace, twice
                with mock.patch.object(AC, "_cli", lambda *_a, **_kw: (code, "{}", "kirx answer: nothing was typed: x.")):
                    (fn, apply), = waits
                    apply(fn())
                self.assertEqual((card.went, card.result, card.busy, len(card.said)), ([], "", False, 1), (page, code))

    def test_enter_held_down_is_let_go_before_the_agents_pane_is_in_front(self):
        for act, code in ((AC.send, 0), (lambda card: AC.choose(card, {"op": "answer", "how": "deny", "id": "c" * 16}, self.state), 3)):      # words in its prompt; a menu that must be looked at
            for held in (False, True):
                card = Card("reply" if code == 0 else "request")
                card.data["request"], card.cur.query, card.enter = {"offer": offer(menu="c" * 16, reply="a" * 16), "since": 0.0}, "go on with it", held
                with mock.patch.object(AC, "_cli", lambda *_a, **_kw: (code, "", "")):
                    act(card)
                self.assertEqual(card.went, [] if held else ["closed"])
                AC.let_go(card)
                self.assertEqual((card.went, json.loads(card.result)["op"]), (["closed"], "jump"))

    def test_a_pasted_tab_is_a_space_and_what_cannot_be_typed_is_said(self):
        card = Card("reply")
        self.assertEqual(AC.typed(card, "please\tcontinue"), "please continue")
        self.assertEqual((AC.typed(card, "two\nlines"), len(card.said)), ("", 1))
        self.assertIn("one line", card.said[0])

    def test_a_request_that_only_just_appeared_takes_no_answer(self):
        card = Card()
        card.data["request"] = {"offer": offer(request=HELD), "since": time.monotonic()}
        for action in ({"op": "answer", "how": "allow", "request": self.held}, {"op": "jump", "pid": 4242, "w": "7"}, {"op": "answers"}, {"op": "reply"}):       # no row: the Enter was for what stood there before
            self.assertTrue(AC.choose(card, action, self.state))
        self.assertEqual((os.path.exists(self.state + "/asks/w4242.7.answer"), card.went), (False, []))

    def test_settings_that_cannot_be_changed_safely_show_the_lines_to_add(self):
        card = Card("answers")
        card.data["request"], card._rebuild = {"offer": offer(), "plan": PLAN}, lambda: None
        now = {**PLAN, "state": "blocked", "why": "files there cannot be swapped", "lines": '{\n  "hooks": {}\n}'}
        with mock.patch.object(AC, "_cli", lambda *_a, **_kw: (5, json.dumps(now), "")):
            AC.choose(card, next(it["action"] for it in AC.items(card) if it["title"] == "Add the hook"), self.state)
        shown = AC.items(card)
        self.assertEqual((picks(shown), card.went, card.said), ([], [], ["Nothing was changed."]))
        self.assertEqual((shown[-1]["title"], card.copied), ('{"hooks": {}}', [now["lines"]]))
        self.assertIn(PLAN["file"], "".join(it["title"] for it in shown))

    def test_deny_without_a_hook_names_the_request_on_the_card(self):
        card, calls = Card(), []
        os.unlink(self.state + "/asks/w4242.7.json")
        card.data["request"] = {"offer": offer(menu="c" * 16), "since": 0.0}
        for code in (0, 3):
            with mock.patch.object(AC, "_cli", lambda _card, *args, **kw: (calls.append(args), (code, "", ""))[1]):
                AC.choose(card, {"op": "answer", "how": "deny", "id": "c" * 16}, self.state)
            self.assertEqual((calls[-1], card.said), (("answer", "w4242.7", "deny", "--request-id", "c" * 16, "--stay"), ["Cancelled with Escape in Claude's menu."]))
        self.assertEqual((json.loads(card.result)["op"], card.went[-1]), ("jump", "closed"))      # not sure it is the same menu: its pane opens, and nothing else is said

    def test_a_settings_file_that_changed_is_shown_again_before_it_is_touched(self):
        card, calls, now = Card("answers"), [], {**PLAN, "file": "/h/other.json", "was": "6" * 64}
        card.data["request"], card.data["opened"], card._rebuild = {"offer": offer(), "plan": PLAN}, -9.0, lambda: None
        answers = [(4, json.dumps(now), ""), (0, "{}", "")]
        add = lambda: next(it["action"] for it in AC.items(card) if it["title"] == "Add the hook")          # noqa: E731
        with mock.patch.object(AC, "_cli", lambda _card, *args, **kw: (calls.append(args), answers.pop(0))[1]):
            AC.choose(card, add(), self.state)
            self.assertEqual((card.went, card.data["request"]["plan"]), ([], now))
            self.assertIn("/h/other.json", "".join(it["title"] for it in AC.items(card)))
            AC.choose(card, add(), self.state)
            self.assertEqual(len(calls), 1)                              # the page is new: the key that is still down is not a yes to it
            card.data["opened"] -= 5
            AC.choose(card, add(), self.state)
        self.assertEqual([c[-3:] for c in calls], [("--seen", "5" * 64, PLAN["file"]), ("--seen", "6" * 64, "/h/other.json")])

    def test_the_hook_is_added_only_by_its_own_row(self):
        card, calls = Card(), []
        card.data["request"] = {"offer": offer(), "plan": PLAN}
        with mock.patch.object(AC, "_cli", lambda _card, *args, **kw: (calls.append(args), (0, "{}", ""))[1]):
            AC.choose(card, {"op": "answers"}, self.state)
            self.assertEqual((calls, card.went), ([], ["answers"]))
            card.page = "answers"
            AC.choose(card, {"op": "hook", "do": "--install", "file": "/f", "was": "5"}, self.state)
            self.assertEqual(calls, [])                                  # an Enter held down is not a yes
            card.data["opened"] -= 5
            AC.choose(card, {"op": "hook", "do": "--install", "file": "/f", "was": "5"}, self.state)
        self.assertEqual(calls, [("hooks", "--for", "w4242.7", "--install", "--json", "--seen", "5", "/f")])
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
                self.assertEqual((card.said[-1], card.went, card.cur.query), ("Nothing was typed: the conversation moved on since you saw it. Your words are copied.", [], "go on with the plan"))
        self.assertEqual(json.loads(card.result), {"op": "jump", "pid": 4242, "w": "7", "ack": "e1"})
        self.assertEqual((card.went, card.copied), (["closed"], ["go on with the plan"]))


if __name__ == "__main__":
    unittest.main()
