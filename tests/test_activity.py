import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_activity as A  # noqa: E402
import kittymux_palette as P  # noqa: E402
import kittymux_theme as T  # noqa: E402
import kittymux_ui as U  # noqa: E402

NOW = 10_000.0
WINDOWS = [
    {"pid": 100, "w": 1, "agent": "claude", "state": "working", "tab": "api", "cwd": "/home/u/code/api", "session": "misty-sierra"},
    {"pid": 100, "w": 2, "agent": "codex", "state": "waiting", "tab": "web", "cwd": "/home/u/code/web", "session": "misty-sierra"},
    {"pid": 200, "w": 5, "agent": "claude", "state": "idle", "tab": "notes", "cwd": "/home/u/notes", "session": ""},
    {"pid": 200, "w": 6, "agent": "devin", "state": "idle", "tab": "docs", "cwd": "/home/u/docs", "session": "tidal-bay"},
]
EVENTS = [
    {"id": "0a1b-1", "pid": 100, "w": 2, "severity": "needs-you", "t": NOW - 300},
    {"id": "0a1b-2", "pid": 200, "w": "5", "severity": "finished", "t": NOW - 120},       # the inbox keeps the window number as text
]


class ActivityItemsTest(unittest.TestCase):
    def test_by_priority_needs_you_first_then_working_done_idle(self):
        its = A.items(WINDOWS, EVENTS, NOW)
        self.assertEqual([(it["group"], it["title"]) for it in its],
                         [("Needs you", "web"), ("Working", "api"), ("Finished", "notes"), ("Idle", "docs")])

    def test_waiting_and_done_say_how_long(self):
        its = {it["title"]: it for it in A.items(WINDOWS, EVENTS, NOW)}
        self.assertEqual(its["web"]["right"], "5m")                       # the group already says that it waits
        self.assertEqual(its["notes"]["right"], "2m")
        self.assertEqual(its["api"]["right"], "")
        self.assertEqual(its["docs"]["right"], "")

    def test_an_agent_that_waited_through_a_restart_still_says_what_it_asks(self):
        # nothing is announced twice, so no event is left: the scanner's own words and time stand in
        its = A.items([dict(WINDOWS[1], asks="Run the migration?", since=NOW - 120)], [], NOW)
        self.assertEqual((its[0]["detail"], its[0]["right"]), ("Run the migration?", "2m"))
        self.assertNotIn("event", its[0])

    def test_every_item_jumps_and_acks_its_event(self):
        its = {it["title"]: it for it in A.items(WINDOWS, EVENTS, NOW)}
        self.assertEqual(its["web"]["action"], {"op": "jump", "pid": 100, "w": 2, "ack": "0a1b-1"})
        self.assertEqual(its["api"]["action"], {"op": "jump", "pid": 100, "w": 1})
        for it in its.values():                      # `kittymux act` takes every one of them
            self.assertIsNotNone(P.validate_action(it["action"]))

    def test_untrusted_text_is_cleaned_and_bad_rows_skipped(self):
        bad = [{"pid": True, "w": 1}, {"pid": 1, "w": -3}, "x",
               {"pid": 300, "w": 9, "agent": "claude", "state": "nonsense", "tab": "evil\x1b[31mtab\x07", "cwd": "/x"}]
        its = A.items(bad, [{"pid": "1"}], NOW)
        self.assertEqual(len(its), 1)
        self.assertNotIn("\x1b", its[0]["title"])
        self.assertEqual(its[0]["group"], "Idle")

    def test_rows_draw_with_the_agent_mark_and_a_toned_state(self):
        kit = U.Kit(T.from_colors({"background": 0x1a1b26, "foreground": 0xc0caf5, "active_border_color": 0xbb9af7,
                                   "color9": 0xf7768e, "color10": 0x9ece6a, "color11": 0xe0af68, "color12": 0x7aa2f7}))
        its = A.items(WINDOWS, EVENTS, NOW)
        v = P.view(its, "", 1, 0, 60, 20, kit, gap=True)
        widths = {sum(U.line_cells([s]) for s in line) for line in v.lines}
        self.assertEqual(widths, {60})
        web = P._row(kit, its[0], False, 60)
        self.assertIn("5m", "".join(s.text for s in web))

    def test_the_row_says_what_is_asked_and_else_where_the_agent_works(self):
        asks = [dict(EVENTS[0], body="Run the migration?\nsecond line")]
        its = {it["title"]: it for it in A.items(WINDOWS, asks, NOW)}
        self.assertEqual(its["web"]["detail"], "Run the migration?")
        self.assertEqual(its["api"]["detail"], "api")
        self.assertIs(its["web"]["event"], asks[0])

    def test_an_event_whose_pane_is_gone_is_still_listed(self):
        its = A.items([], [dict(EVENTS[0], tab="web", body="Run it?", agent="codex")], NOW)
        self.assertEqual([(it["group"], it["title"], it["detail"]) for it in its], [("Needs you", "web", "Run it?")])

    def test_the_longest_wait_comes_first(self):
        wins = [dict(WINDOWS[1], w=w, tab=f"t{w}") for w in (1, 2, 3)]
        evs = [dict(EVENTS[0], w=w, t=NOW - age, id=f"0a1b-{w}") for w, age in ((1, 10), (2, 900), (3, 60))]
        self.assertEqual([it["title"] for it in A.items(wins, evs, NOW)], ["t2", "t3", "t1"])


class PaletteActionsTest(unittest.TestCase):
    def test_new_actions_are_runnable(self):
        for key in ("activity", "back", "forward", "reopenpane"):
            self.assertEqual(P.validate_action({"op": "run", "id": key}), {"op": "run", "id": key})
        self.assertEqual(P.ACTIONS["back"][2], ["focus", "back"])
        tpl = os.path.join(os.path.dirname(__file__), "..", "kittymux-keys.conf.tpl")
        keys = P.action_keys(None, fallback_tpl=tpl)
        self.assertEqual(P.chord_glyphs(keys["back"]), "⌃⌥⇧,")
        self.assertEqual(P.chord_label(keys["back"]), "Ctrl Alt Shift ,")


if __name__ == "__main__":
    unittest.main()


class SidebarRequest(unittest.TestCase):
    def test_only_the_same_pane_and_current_kind_can_supply_an_answer(self):
        entry = dict(state="waiting", agent="claude", reason="May I?")
        event = dict(pid=10, w="2", kind="permission", status="unread", agent="claude", body="Run tests?")
        for change in (dict(pid=20), dict(w="3"), dict(kind="done"), dict(status="read"), dict(agent="codex")):
            got = A.pane_request(10, "2", entry, [event, dict(event, **change)], False)
            self.assertIs(got, event)
        self.assertEqual(A.pane_request(10, "2", entry, [], False)["body"], "May I?")
        self.assertFalse(A.pane_request(10, "2", entry, [event], True)["body"])
