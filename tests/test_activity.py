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
                         [("Needs you", "web"), ("Working", "api"), ("Done", "notes"), ("Idle", "docs")])

    def test_waiting_and_done_say_how_long(self):
        its = {it["title"]: it for it in A.items(WINDOWS, EVENTS, NOW)}
        self.assertEqual(its["web"]["right"], "waiting 5m")
        self.assertEqual(its["notes"]["right"], "done 2m")
        self.assertEqual(its["api"]["right"], "working")
        self.assertEqual(its["docs"]["right"], "")

    def test_every_item_jumps_and_acks_its_event(self):
        its = {it["title"]: it for it in A.items(WINDOWS, EVENTS, NOW)}
        self.assertEqual(its["web"]["action"], {"op": "jump", "pid": 100, "w": 2, "ack": "0a1b-1"})
        self.assertEqual(its["api"]["action"], {"op": "jump", "pid": 100, "w": 1})
        for it in its.values():                      # `kittymux act` takes every one of them
            self.assertIsNotNone(P.validate_action(it["action"]))

    def test_by_session_groups_named_sessions_then_the_rest(self):
        its = A.items(WINDOWS, EVENTS, NOW, by="session")
        self.assertEqual([(it["group"], it["title"]) for it in its],
                         [("misty-sierra", "web"), ("misty-sierra", "api"), ("tidal-bay", "docs"), (A.NO_SESSION, "notes")])
        self.assertEqual(its[0]["detail"], "web")    # the session is the header: not repeated on the row

    def test_by_priority_the_row_names_its_session(self):
        its = {it["title"]: it for it in A.items(WINDOWS, EVENTS, NOW)}
        self.assertEqual(its["web"]["detail"], "web · misty-sierra")
        self.assertEqual(its["notes"]["detail"], "notes")

    def test_untrusted_text_is_cleaned_and_bad_rows_skipped(self):
        bad = [{"pid": True, "w": 1}, {"pid": 1, "w": -3}, "x",
               {"pid": 300, "w": 9, "agent": "claude", "state": "nonsense", "tab": "evil\x1b[31mtab\x07", "cwd": "/x"}]
        its = A.items(bad, [{"pid": "1"}], NOW)
        self.assertEqual(len(its), 1)
        self.assertNotIn("\x1b", its[0]["title"])
        self.assertEqual(its[0]["group"], "Idle")

    def test_summary(self):
        self.assertEqual(A.summary(A.items(WINDOWS, EVENTS, NOW)), "1 need you · 1 working · 1 done")
        self.assertEqual(A.summary([]), "no agents running")

    def test_rows_draw_with_the_agent_mark_and_a_toned_state(self):
        kit = U.Kit(T.from_colors({"background": 0x1a1b26, "foreground": 0xc0caf5, "active_border_color": 0xbb9af7,
                                   "color9": 0xf7768e, "color10": 0x9ece6a, "color11": 0xe0af68, "color12": 0x7aa2f7}))
        its = A.items(WINDOWS, EVENTS, NOW)
        v = P.view(its, "", 1, 0, 60, 20, kit, gap=True)
        widths = {sum(U.line_cells([s]) for s in line) for line in v.lines}
        self.assertEqual(widths, {60})
        web = P._row(kit, its[0], False, 60)
        right = [s for s in web if "waiting" in s.text]
        self.assertTrue(right and right[0].fg == kit.ink(kit.p.waiting, kit.p.bar))


class PaletteActionsTest(unittest.TestCase):
    def test_new_actions_are_runnable(self):
        for key in ("activity", "back", "forward", "reopenpane"):
            self.assertEqual(P.validate_action({"op": "run", "id": key}), {"op": "run", "id": key})
        self.assertEqual(P.ACTIONS["back"][2], ["focus", "back"])
        self.assertEqual(P.chord_glyphs(P.ACTIONS["back"][1]), "⌃⌥⇧,")


if __name__ == "__main__":
    unittest.main()
