"""Tests for the 'Since you last looked' palette group (python/kittymux_away.py)."""
import kmx_tmp  # noqa: F401
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_activity as A  # noqa: E402
import kittymux_agentsnap as AS  # noqa: E402
import kittymux_away as AW  # noqa: E402
import kittymux_changes as CH  # noqa: E402
import kittymux_inbox as I  # noqa: E402
import kittymux_palette as P  # noqa: E402
import kittymux_quiet as Q  # noqa: E402
import kittymux_theme as T  # noqa: E402
import kittymux_ui as U  # noqa: E402

try:
    import kittymux_cardpx as CP  # noqa: E402
    from test_barpx import decode_png
except (ImportError, ValueError):
    CP = None

NOW = 1_790_000_000.0
PID = 4200
DARK = {"background": 0x0D1116, "foreground": 0xDCE0E5, "active_border_color": 0x4C9DF3,
        "color9": 0xFF7B72, "color10": 0x56D364, "color11": 0xE3B341, "color12": 0x6CB6FF}
LIGHT = {"background": 0xFFFFFF, "foreground": 0x1F2328, "active_border_color": 0x0969DA,
         "color9": 0xD1242F, "color10": 0x1A7F37, "color11": 0xBC6C00, "color12": 0x0969DA}


def _ev(kind="done", agent="claude", w="1", age=600.0, *, pid=PID, tab="work", title="", body="",
        status="unread", t0=None, ack_t=None, ack_auto=False, away_seen_t=None, reset_at=None,
        source="agent", ev_id=None):
    t = NOW - age
    e = I.make_event(kind, agent, w, "agent", t, pid=pid, tab=tab, title=title or f"{agent} {kind}",
                     body=body, reset_at=reset_at, origin=source)
    e.pop("op", None)
    e["t0"] = t if t0 is None else t0
    e["status"] = status
    if ev_id is not None:
        e["id"] = ev_id
    if ack_t is not None:
        e["ack_t"] = ack_t
    if ack_auto:
        e["ack_auto"] = True
    if away_seen_t is not None:
        e["away_seen_t"] = away_seen_t
    return e


def _agent(w=1, agent="claude", state="done", *, pid=PID, title="work", project="web",
           question=None, error=None, limit_reset=None, muted=False):
    return {"key": f"w{pid}.{w}", "kitty_pid": pid, "window_id": int(w), "agent": agent,
            "brand": agent, "source": "agent", "state": state, "since": NOW - 600,
            "title": title, "tab_title": title, "cwd": f"~/code/{project}", "project": project,
            "session": "", "question": question, "progress": None, "limit_reset": limit_reset,
            "error": error, "action": {"op": "jump", "pid": pid, "w": str(w)},
            "muted": muted, "account": "", "published_at": NOW}


def _tab(tid=1, w=1, title="work", project="web", state="", agent="claude", *, pid=PID, marks=None):
    return {"id": tid, "os": 1, "title": title, "cwd": f"/code/{project}", "project": project,
            "panes": 1, "state": state, "agent": agent, "marks": marks or [agent],
            "windows": [int(w)], "pid": pid, "current": False}


class EmptyAndSignalTests(unittest.TestCase):
    def test_empty_inbox_and_silence_alone_never_trigger_away(self):
        self.assertEqual(AW.build([], now=NOW).items, [])
        # Even if user last acked 2 hours ago, silence alone (no new events) is never "away"
        old_read = _ev("done", w="1", age=7200, status="read", ack_t=NOW - 7000)
        self.assertEqual(AW.build([old_read], live_windows={PID: {"1"}}, now=NOW).items, [])

    def test_recent_events_under_threshold_do_not_trigger_away(self):
        fresh = _ev("permission", agent="codex", w="1", age=120, tab="api", body="Run tests?")
        res = AW.build([fresh], agents=[_agent(1, "codex", "waiting", question="Run tests?")],
                       live_windows={PID: {"1"}}, now=NOW)
        self.assertEqual(res.items, [])

    def test_recent_user_ack_means_user_was_not_away(self):
        # Agent A finished 20m ago, but user acked Agent B 2m ago -> not away
        ev_a = _ev("done", w="1", age=1200, tab="web")
        ev_b = _ev("done", w="2", age=180, status="read", ack_t=NOW - 120)
        res = AW.build([ev_a, ev_b], live_windows={PID: {"1", "2"}}, now=NOW)
        self.assertEqual(res.items, [])

    def test_events_before_last_seen_are_not_claimed_as_while_away(self):
        # Event happened 40m ago, user acked another event 20m ago, nothing happened during the 20m away
        ev_old = _ev("done", w="1", age=2400, tab="web")
        ev_ack = _ev("done", w="2", age=1300, status="read", ack_t=NOW - 1200)
        res = AW.build([ev_old, ev_ack], live_windows={PID: {"1", "2"}}, now=NOW)
        self.assertEqual(res.items, [])

    def test_info_and_idle_notice_events_are_ignored(self):
        ev = _ev("info", w="1", age=900, body="Claude is waiting for your input")
        self.assertEqual(AW.build([ev], live_windows={PID: {"1"}}, now=NOW).items, [])


class OneAndOrderTests(unittest.TestCase):
    def test_one_finished_event_with_known_changes(self):
        ev = _ev("done", agent="claude", w="1", age=720, tab="Redesign pricing")
        changes = {PID: {"1": {"summary": {"files": 3, "add": 42, "del": 7}}}}
        res = AW.build([ev], agents=[_agent(1, "claude", "done", title="Redesign pricing")],
                       changes=changes, live_windows={PID: {"1"}}, now=NOW)
        self.assertEqual(len(res.items), 1)
        it = res.items[0]
        self.assertEqual(it["group"], AW.GROUP)
        self.assertEqual(it["title"], "Redesign pricing")
        self.assertEqual(it["detail"], "3 files +42 −7")
        self.assertEqual(it["right"], "Done · 12m")
        self.assertEqual(it["away_state"], "done")
        self.assertEqual(it["mark"][1], "ok")
        self.assertEqual(it["action"], {"op": "jump", "pid": PID, "w": "1", "ack": ev["id"]})
        self.assertIsNotNone(P.validate_action(it["action"]))

    def test_no_changes_and_unknown_changes(self):
        ev1 = _ev("done", agent="gemini", w="1", age=1860, tab="New region")
        ev2 = _ev("done", agent="codex", w="2", age=600, tab="Quick check")
        changes = {PID: {"1": {"summary": {"files": 0, "add": 0, "del": 0}}}}
        res = AW.build([ev1, ev2], changes=changes, live_windows={PID: {"1", "2"}}, now=NOW)
        by_title = {it["title"]: it for it in res.items}
        self.assertEqual(by_title["New region"]["detail"], "No changes")
        self.assertEqual(by_title["Quick check"]["detail"], "")

    def test_order_is_needs_you_then_failed_then_quota_then_finished(self):
        events = [
            _ev("done", agent="gemini", w="4", age=1860, tab="New region"),
            _ev("done", agent="claude", w="3", age=720, tab="Redesign pricing"),
            _ev("limit", agent="codex", w="5", age=900, tab="Quota hit", reset_at=NOW + 5400),
            _ev("error", agent="claude", w="2", age=1200, tab="Upgrade the bundler", body="npm registry timed out"),
            _ev("permission", agent="codex", w="1", age=1500, tab="Migration tests", body="Run the migration against staging?"),
        ]
        agents = [
            _agent(1, "codex", "waiting", title="Migration tests", question="Run the migration against staging?"),
            _agent(2, "claude", "error", title="Upgrade the bundler", error="npm registry timed out"),
            _agent(3, "claude", "done", title="Redesign pricing"),
            _agent(4, "gemini", "done", title="New region"),
            _agent(5, "codex", "limited", title="Quota hit", limit_reset=int(NOW + 5400)),
        ]
        changes = {PID: {"3": {"summary": {"files": 3, "add": 42, "del": 7}},
                         "4": {"summary": {"files": 0, "add": 0, "del": 0}}}}
        res = AW.build(events, agents=agents, changes=changes,
                       live_windows={PID: {"1", "2", "3", "4", "5"}}, now=NOW)
        self.assertEqual([it["title"] for it in res.items],
                         ["Migration tests", "Upgrade the bundler", "Quota hit", "Redesign pricing", "New region"])
        self.assertEqual([it["away_state"] for it in res.items],
                         ["waiting", "error", "limited", "done", "done"])
        self.assertEqual(res.items[0]["detail"], "Run the migration against staging?")
        self.assertEqual(res.items[0]["right"], "Waiting")
        self.assertEqual(res.items[1]["detail"], "npm registry timed out")
        self.assertEqual(res.items[1]["right"], "Failed")
        self.assertIn("Resets in", res.items[2]["detail"])
        self.assertEqual(res.items[2]["right"], "Limit")
        self.assertEqual(res.items[3]["detail"], "3 files +42 −7")
        self.assertEqual(res.items[4]["detail"], "No changes")

    def test_one_agent_appears_once_and_is_not_repeated_under_needs_you(self):
        # Same agent had a done event earlier and is now waiting
        ev_done = _ev("done", agent="codex", w="1", age=1800, tab="Migration tests", ev_id="e-done")
        ev_wait = _ev("permission", agent="codex", w="1", age=600, tab="Migration tests",
                      body="Run the migration?", ev_id="e-wait")
        tabs = [_tab(10, 1, "Migration tests", "api", state="waiting", agent="codex"),
                _tab(11, 2, "shell", "web", state="", agent="")]
        agents = [_agent(1, "codex", "waiting", title="Migration tests", project="api", question="Run the migration?")]
        summary = AW.build([ev_done, ev_wait], agents=agents, tabs=tabs, live_windows={PID: {"1", "2"}}, now=NOW)
        self.assertEqual(len(summary.items), 1)
        self.assertEqual(summary.items[0]["away_state"], "waiting")
        self.assertEqual(set(summary.seen_ids), {"e-done", "e-wait"})

        # Build full palette with pick rows that also carry the same waiting event
        pick_rows = [{"kind": "event", "agent": "codex", "tone": "urgent",
                      "text": "◆  codex  Migration tests — Run the migration?   10m",
                      "action": {"op": "jump", "pid": PID, "w": "1", "ack": "e-wait"}}]
        full = P.build(tabs, pick_rows, key_map={}, away=summary)
        shown = P.filter_items(full, "")
        self.assertEqual([it["title"] for it in shown if it["group"] == AW.GROUP], ["Migration tests"])
        self.assertEqual([it for it in shown if it["group"] == "Needs you"], [])


class CapAndEdgeCaseTests(unittest.TestCase):
    def test_more_than_five_caps_at_five_plus_n_more_in_activity(self):
        events = [_ev("done", agent="claude", w=str(i), age=400 + i * 60, tab=f"Task {i}", ev_id=f"ev-{i}")
                  for i in range(1, 8)]
        live = {PID: {str(i) for i in range(1, 8)}}
        res = AW.build(events, live_windows=live, now=NOW)
        self.assertEqual(len(res.items), 6)
        self.assertEqual(res.items[-1]["title"], "2 more in Activity")
        self.assertEqual(res.items[-1]["action"], {"op": "run", "id": "activity"})
        self.assertEqual(P.page_of(res.items[-1]["action"]), "activity")
        self.assertIsNotNone(P.validate_action(res.items[-1]["action"]))
        self.assertEqual(len(res.seen_ids), 7)
        self.assertEqual(len(res.covered), 7)

    def test_exactly_five_has_no_more_row(self):
        events = [_ev("done", agent="claude", w=str(i), age=400 + i * 60, tab=f"Task {i}")
                  for i in range(1, 6)]
        res = AW.build(events, live_windows={PID: {str(i) for i in range(1, 6)}}, now=NOW)
        self.assertEqual(len(res.items), 5)
        self.assertFalse(any("more in Activity" in it["title"] for it in res.items))

    def test_muted_agents_are_excluded(self):
        ev1 = _ev("permission", agent="claude", w="1", age=900, tab="Muted via agents", body="Allow?")
        ev2 = _ev("done", agent="codex", w="2", age=900, tab="Muted via file")
        ev3 = _ev("done", agent="gemini", w="3", age=900, tab="Not muted")
        agents = [_agent(1, "claude", "waiting", title="Muted via agents", muted=True),
                  _agent(2, "codex", "done", title="Muted via file", muted=False),
                  _agent(3, "gemini", "done", title="Not muted", muted=False)]
        res = AW.build([ev1, ev2, ev3], agents=agents, live_windows={PID: {"1", "2", "3"}},
                       muted={(PID, "2")}, now=NOW)
        self.assertEqual([it["title"] for it in res.items], ["Not muted"])
        # When only muted agents had events, no group appears at all
        only_muted = AW.build([ev1, ev2], agents=agents[:2], live_windows={PID: {"1", "2"}},
                              muted={(PID, "2")}, now=NOW)
        self.assertEqual(only_muted.items, [])

    def test_agent_that_answered_itself_before_return_is_excluded(self):
        # Case 1: settled automatically (ack_auto=True) 1m ago -> excluded, and does NOT hide another away event
        ev_settled = _ev("permission", agent="codex", w="1", age=1200, tab="Self answered",
                         body="Proceed?", status="read", ack_t=NOW - 60, ack_auto=True)
        ev_done = _ev("done", agent="claude", w="2", age=900, tab="Still news")
        # Case 2: still unread in inbox, but agents.json shows it is working again
        ev_stale_wait = _ev("permission", agent="gemini", w="3", age=900, tab="Moved on", body="Allow?")
        # Case 3: limit already reset
        ev_reset = _ev("limit", agent="codex", w="4", age=1800, tab="Limit lifted", reset_at=NOW - 60)
        agents = [_agent(1, "codex", "working"), _agent(2, "claude", "done", title="Still news"),
                  _agent(3, "gemini", "working"), _agent(4, "codex", "idle")]
        res = AW.build([ev_settled, ev_done, ev_stale_wait, ev_reset], agents=agents,
                       live_windows={PID: {"1", "2", "3", "4"}}, now=NOW)
        self.assertEqual([it["title"] for it in res.items], ["Still news"])

    def test_closed_pane_is_excluded(self):
        ev_closed = _ev("done", agent="claude", w="99", age=900, tab="Gone pane")
        ev_dead_kitty = _ev("error", agent="codex", w="1", age=900, pid=99999, tab="Dead kitty", body="boom")
        ev_open_shell = _ev("done", agent="claude", w="2", age=900, tab="Agent exited to shell")
        ev_open_perm_exited = _ev("permission", agent="claude", w="3", age=900, tab="Prompt after exit", body="Allow?")
        # Pane 2 and 3 are open in kitty PID; pane 99 is closed; kitty 99999 is dead.
        # Pane 1 has a live agent so agents.json knows kitty PID.
        agents = [_agent(1, "codex", "working", title="Busy")]
        res = AW.build([ev_closed, ev_dead_kitty, ev_open_shell, ev_open_perm_exited],
                       agents=agents, live_windows={PID: {"1", "2", "3"}},
                       alive=lambda p: p == PID, now=NOW)
        self.assertEqual([it["title"] for it in res.items], ["Agent exited to shell"])

    def test_private_mode_and_hostile_text_redaction(self):
        ev = _ev("permission", agent="claude", w="1", age=900, tab="Bad\x1b]0;x\x07title",
                 body="Run secret\x07command?")
        ev_done = _ev("done", agent="codex", w="2", age=900, tab="Finished")
        changes = {PID: {"2": {"summary": {"files": 2, "add": 10, "del": 3}}}}
        res = AW.build([ev, ev_done], agents=[_agent(1, "claude", "waiting", question="Run secret?")],
                       changes=changes, live_windows={PID: {"1", "2"}}, now=NOW, private=True)
        by_state = {it["away_state"]: it for it in res.items}
        self.assertEqual(by_state["waiting"]["detail"], "")
        self.assertNotIn("\x1b", by_state["waiting"]["title"])
        self.assertNotIn("\x07", by_state["waiting"]["title"])
        self.assertEqual(by_state["done"]["detail"], "2 files +10 −3")


class StoreAndSeenTests(unittest.TestCase):
    def test_opening_palette_marks_away_seen_while_events_stay_in_activity(self):
        with tempfile.TemporaryDirectory() as sdir:
            ev1 = I.make_event("permission", "codex", "1", "screen", NOW - 1200, pid=PID,
                               tab="Migration tests", title="codex permission", body="Run migration?")
            ev2 = I.make_event("done", "claude", "2", "agent", NOW - 720, pid=PID,
                               tab="Redesign pricing", title="claude finished")
            I.add(sdir, ev1)
            I.add(sdir, ev2)
            AS.publish(sdir, PID, [
                {"window_id": 1, "agent": "codex", "state": "waiting", "title": "Migration tests",
                 "cwd": "/code/api", "reason": "Run migration?"},
                {"window_id": 2, "agent": "claude", "state": "done", "title": "Redesign pricing",
                 "cwd": "/code/web"},
            ], NOW, alive=lambda p: p == PID)
            CH.update(sdir, PID, 2, {"summary": {"files": 3, "add": 42, "del": 7}}, now=NOW - 720)
            tabs = [_tab(10, 1, "Migration tests", "api", "waiting", "codex"),
                    _tab(11, 2, "Redesign pricing", "web", "done", "claude")]

            # First open: shows both events. The card marks them once they are drawn.
            first = AW.for_palette(sdir, tabs, PID, NOW)
            self.assertEqual([it["title"] for it in first.items], ["Migration tests", "Redesign pricing"])
            self.assertEqual(first.items[1]["detail"], "3 files +42 −7")

            self.assertFalse(any("away_seen_t" in e for e in I.load(sdir)))     # reading marks nothing
            I.mark_away_seen(sdir, NOW, ids=first.seen_ids)

            # Events STAY unread in inbox and in Activity!
            stored = I.load(sdir)
            self.assertTrue(all(e["status"] == "unread" for e in stored))
            self.assertTrue(all(e.get("away_seen_t") == round(NOW, 1) for e in stored))
            act = A.items([{"pid": PID, "w": 1, "agent": "codex", "state": "waiting", "tab": "Migration tests", "cwd": "/code/api", "since": NOW - 1200},
                           {"pid": PID, "w": 2, "agent": "claude", "state": "done", "tab": "Redesign pricing", "cwd": "/code/web", "since": NOW - 720}],
                          stored, NOW)
            self.assertEqual(len(act), 2)
            self.assertTrue(all(it.get("event") is not None for it in act))

            # Second open shortly after: away group is gone
            second = AW.for_palette(sdir, tabs, PID, NOW + 10)
            self.assertEqual(second.items, [])

            # Compaction preserves away_seen_t
            compacted = I.fold(I.compact(stored))
            self.assertTrue(all(e.get("away_seen_t") == round(NOW, 1) for e in compacted))

            # Going away again later with a brand new event shows only the new event
            ev3 = I.make_event("error", "claude", "2", "agent", NOW + 500, pid=PID,
                               tab="Redesign pricing", title="claude error", body="Build failed")
            I.add(sdir, ev3)
            later = AW.for_palette(sdir, tabs, PID, NOW + 900)
            self.assertEqual([it["title"] for it in later.items], ["Redesign pricing"])
            self.assertEqual(later.items[0]["away_state"], "error")

    def test_settle_marks_ack_auto_and_does_not_suppress_away(self):
        with tempfile.TemporaryDirectory() as sdir:
            ev1 = I.make_event("permission", "codex", "1", "screen", NOW - 1200, pid=PID,
                               tab="Answered itself", body="Allow?")
            ev2 = I.make_event("done", "claude", "2", "agent", NOW - 900, pid=PID, tab="Finished")
            I.add(sdir, ev1)
            I.add(sdir, ev2)
            self.assertEqual(I.settle(sdir, NOW - 60, window="1", pid=PID), 1)
            tabs = [_tab(10, 1, "Answered itself", "api", "working", "codex"),
                    _tab(11, 2, "Finished", "web", "done", "claude")]
            got = AW.for_palette(sdir, tabs, PID, NOW)
            self.assertEqual([it["title"] for it in got.items], ["Finished"])

    def test_an_open_floating_pane_is_not_taken_for_a_closed_one(self):
        with tempfile.TemporaryDirectory() as sdir:
            for w in ("7", "9", "11"):
                I.add(sdir, I.make_event("done", "claude", w, "agent", NOW - 900, pid=PID, tab=f"Run {w}"))
            listing = [{"tabs": [{"windows": [{"id": 7}]}]}, {"wm_class": "kittymux-float", "tabs": [{"windows": [{"id": 9}]}]}]
            got = AW.for_palette(sdir, [_tab(10, 7, "Run 7", "web", "done", "claude")], PID, NOW, listing)
            self.assertEqual({it["action"]["w"] for it in got.items}, {"7", "9"})      # 11 is closed

    def test_a_finished_pane_does_not_hide_another_waiting_pane_of_its_tab(self):
        with tempfile.TemporaryDirectory() as sdir:
            I.add(sdir, I.make_event("done", "claude", "1", "agent", NOW - 900, pid=PID, tab="Two panes"))
            tab = _tab(10, 1, "Two panes", "web", "waiting", "codex")
            tab["windows"] = [1, 2]                                                    # 2 waits, without an inbox event
            away = AW.for_palette(sdir, [tab], PID, NOW)
            rows = [it for it in P.build([tab], [], away=away) if it["action"].get("op") == "focus-tab"]
            self.assertEqual([(it["group"], bool(it.get("extra"))) for it in rows], [("Needs you", False)])

    def test_muted_file_is_respected_by_for_palette(self):
        with tempfile.TemporaryDirectory() as sdir:
            ev = I.make_event("done", "claude", "1", "agent", NOW - 900, pid=PID, tab="Quiet tab")
            I.add(sdir, ev)
            Q.set_muted(sdir, PID, 1, True)
            tabs = [_tab(10, 1, "Quiet tab", "web", "done", "claude")]
            self.assertEqual(AW.for_palette(sdir, tabs, PID, NOW).items, [])


class RenderAndFilterTests(unittest.TestCase):
    def _sample(self):
        events = [
            _ev("permission", agent="codex", w="1", age=2520, tab="Migration tests", body="Run the migration against staging?"),
            _ev("error", agent="claude", w="2", age=1800, tab="Upgrade the bundler", body="npm registry timed out"),
            _ev("done", agent="claude", w="3", age=720, tab="Redesign pricing"),
        ]
        agents = [
            _agent(1, "codex", "waiting", title="Migration tests", question="Run the migration against staging?"),
            _agent(2, "claude", "error", title="Upgrade the bundler", error="npm registry timed out"),
            _agent(3, "claude", "done", title="Redesign pricing"),
        ]
        changes = {PID: {"3": {"summary": {"files": 3, "add": 42, "del": 7}}}}
        tabs = [_tab(10, 1, "Migration tests", "api", "waiting", "codex"),
                _tab(11, 2, "Upgrade the bundler", "web", "error", "claude"),
                _tab(12, 3, "Redesign pricing", "web", "done", "claude")]
        summary = AW.build(events, agents=agents, changes=changes, tabs=tabs,
                           live_windows={PID: {"1", "2", "3"}}, now=NOW)
        return P.build(tabs, [], key_map={}, away=summary)

    def test_typing_filters_away_rows_as_before(self):
        items = self._sample()
        self.assertEqual([it["title"] for it in P.filter_items(items, "staging")], ["Migration tests"])
        self.assertEqual([it["title"] for it in P.filter_items(items, "timed out")], ["Upgrade the bundler"])
        self.assertEqual([it["title"] for it in P.filter_items(items, "3 files")], ["Redesign pricing"])

    def test_text_card_shows_group_and_colours_at_every_width(self):
        items = self._sample()
        for colors in (DARK, LIGHT):
            k = U.Kit(T.from_colors(colors), cells=len)
            for cols in (16, 40, 64, 90):
                v = P.view(items, "", 0, 0, cols, 20, k, gap=True)
                self.assertEqual(len(v.lines), 20)
                for line in v.lines:
                    self.assertEqual(U.line_cells(line, len), cols)
            text = "\n".join("".join(s.text for s in line) for line in P.view(items, "", 0, 0, 72, 20, k, gap=True).lines)
            self.assertIn("Since you last looked", text)
            self.assertIn("Migration tests", text)
            self.assertIn("Waiting", text)
            self.assertIn("Failed", text)
            self.assertIn("Done · 12m", text)

    @unittest.skipIf(CP is None, "cairo/pango/rsvg not available")
    def test_drawn_card_renders_dark_light_and_narrow_with_state_colours(self):
        items = self._sample()
        for colors in (DARK, LIGHT):
            pal = T.from_colors(colors)
            for pane_w in (200, 360, 1000):
                card = CP.render(items, "", 0, 0, pal, pane_w, 700, 1.0,
                                 placeholder="Search tabs, agents and actions", palette=True)
                self.assertLessEqual(card.width, pane_w)
                self.assertGreaterEqual(len(card.hits), 3)
                # The three two-line away rows use PALETTE_AWAY_ROW_H
                for i in range(3):
                    y0, y1, _ = card.hits[i]
                    self.assertEqual(y1 - y0, CP.PALETTE_AWAY_ROW_H)
            # Check that blue (accent), red (alert), and green (ok) appear on the three away rows
            card = CP.render(items, "", 0, 0, pal, 1000, 700, 1.0,
                             placeholder="Search tabs, agents and actions", palette=True)
            w, _, px = decode_png(card.png)
            for row_idx, expected_rgb in ((0, pal.accent), (1, pal.alert), (2, pal.ok)):
                y0, y1, _ = card.hits[row_idx]
                er, eg, eb = (expected_rgb >> 16) & 255, (expected_rgb >> 8) & 255, expected_rgb & 255
                right_half = [px[y][x][:3] for y in range(y0 + 2, y1 - 2) for x in range(w // 2, w - 4)]
                self.assertTrue(
                    any(abs(r - er) <= 45 and abs(g - eg) <= 45 and abs(b - eb) <= 45 for r, g, b in right_half),
                    f"expected colour #{expected_rgb:06x} on away row {row_idx}",
                )


if __name__ == "__main__":
    unittest.main()
