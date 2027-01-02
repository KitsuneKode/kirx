import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import json
import multiprocessing
import os
import stat
import sys
import tempfile
import time
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_inbox as I  # noqa: E402


def jload(path):
    with open(path) as f:
        return json.load(f)



def ev(kind="permission", agent="claude", w=7, t=1000.0, src="screen", **kw):
    return I.make_event(kind, agent, w, src, t, pid=kw.pop("pid", 42), **kw)


class ClassifyTests(unittest.TestCase):
    def test_what_agents_say(self):
        c = lambda title, body="": I.classify_text(title, body)[0]    # noqa: E731
        self.assertEqual(c("Claude Code", "Claude needs your permission to use Bash"), "permission")
        self.assertEqual(c("Codex", "Approval requested: run `rm -rf build`?"), "permission")
        self.assertEqual(c("Claude Code", "You've hit your usage limit. Resets at 5pm"), "limit")
        self.assertEqual(c("Devin", "Weekly limit reached"), "limit")
        self.assertEqual(c("Agent", "Do you want to proceed?"), "permission")
        self.assertEqual(c("Agent", "Run the following command? (y/n)"), "permission")
        self.assertEqual(c("Agent", "Which file should I edit?"), "question")
        self.assertEqual(c("Agent", "Waiting for your answer"), "question")
        self.assertEqual(c("Codex", "Agent turn complete"), "done")
        self.assertEqual(c("Droid", "Task finished"), "done")
        self.assertEqual(c("Agent", "Build failed: 3 errors"), "error")

    def test_the_idle_notice_is_not_a_completion(self):
        # Claude fires "waiting for your input" ~60 s after it finished: idleness, never a new "finished"
        self.assertEqual(I.classify_text("Claude Code", "Claude is waiting for your input"), ("info", "idle-notice"))

    def test_unrecognised_text_is_info_never_guessed_into_a_completion(self):
        for text in ("Hello", "Started a new session", "Context 41% used", ""):
            self.assertEqual(I.classify_text("Agent", text)[0], "info", text)

    def test_limit_beats_everything_and_permission_beats_question(self):
        self.assertEqual(I.classify_text("x", "permission needed but you hit your usage limit")[0], "limit")
        self.assertEqual(I.classify_text("x", "Do you approve this?")[0], "permission")


class ResetTests(unittest.TestCase):
    def test_relative(self):
        self.assertEqual(I.parse_reset("limit reached · resets in 10h 50m", 1000.0), 1000.0 + 10 * 3600 + 50 * 60)
        self.assertEqual(I.parse_reset("Resets in 2d 3h", 0.0), 2 * 86400 + 3 * 3600)

    def test_clock_time_rolls_to_the_next_occurrence(self):
        noon = 12 * 3600.0                                        # 1970-01-01 12:00 UTC
        self.assertEqual(I.parse_reset("resets at 5pm", noon), 17 * 3600.0)
        self.assertEqual(I.parse_reset("resets at 9:30am", noon), 86400 + 9 * 3600 + 30 * 60)   # already past today: tomorrow
        self.assertEqual(I.parse_reset("resets at 5pm", noon, tz_offset_s=3600), 16 * 3600.0)   # local time is utc+1: 5pm local = 16:00 utc

    def test_no_hint_is_none(self):
        for text in ("", "limit reached", "resets soon", "at 25pm"):
            self.assertIsNone(I.parse_reset(text, 1000.0), text)


class EventTests(unittest.TestCase):
    def test_sanitised_bounded_and_private(self):
        e = I.make_event("permission", "claude\x1b[31m", 3, "agent", 5.0, pid=1, title="T\n" * 100, body="rm -rf ~\x07" * 100)
        self.assertNotIn("\x1b", e["agent"])
        self.assertLessEqual(len(e["title"]), I.TITLE_MAX)
        self.assertLessEqual(len(e["body"]), I.BODY_MAX)
        self.assertNotIn("\n", e["title"])
        p = I.make_event("permission", "claude", 3, "agent", 5.0, pid=1, body="rm -rf ~", private=True)
        self.assertEqual(p["body"], "")

    def test_unknown_kind_becomes_info_and_severity_follows_kind(self):
        self.assertEqual(I.make_event("bogus", "a", 1, "screen", 1.0)["kind"], "info")
        self.assertEqual(ev("permission")["severity"], "needs-you")
        self.assertEqual(ev("limit")["severity"], "warn")
        self.assertEqual(ev("done")["severity"], "info")


class FoldTests(unittest.TestCase):
    def test_the_screens_question_beats_the_agents_stock_line(self):
        # the order seen on 2026-11-11: the screen reads the question, the hook says it 6 s later
        a = ev("permission", src="screen", t=1000.0, body="Allow edit to Notifs.qml?")
        b = ev("permission", src="agent", t=1006.0, body="Claude needs your permission")
        self.assertEqual(I.fold([a, b])[0]["body"], "Allow edit to Notifs.qml?")
        # the other way round, the question still wins
        c = ev("permission", src="agent", t=1000.0, body="Claude needs your permission")
        d = ev("permission", src="screen", t=1004.0, body="Allow edit to Notifs.qml?")
        self.assertEqual(I.fold([c, d])[0]["body"], "Allow edit to Notifs.qml?")

    def test_generic_body(self):
        for t in ("Claude needs your permission", "Claude is waiting for your input", "needs your attention", "Codex needs your approval."):
            self.assertTrue(I.generic_body(t), t)
        for t in ("Allow edit to Notifs.qml?", "Which approach should I take?", ""):
            self.assertFalse(I.generic_body(t), t)

    def test_the_same_thing_reported_by_two_sources_is_one_event(self):
        a = ev("permission", src="agent", t=1000.0)
        b = ev("permission", src="screen", t=1003.0, confidence="low", body="Allow rm?")
        out = I.fold([a, b])
        self.assertEqual(len(out), 1)
        self.assertEqual((out[0]["count"], out[0]["sources"]), (2, ["agent", "screen"]))
        self.assertEqual(out[0]["body"], "Allow rm?")

    def test_after_the_window_or_for_another_window_it_is_a_new_event(self):
        a = ev("permission", t=1000.0)
        self.assertEqual(len(I.fold([a, ev("permission", t=1000.0 + I.MERGE_WINDOW_S + 1)])), 2)
        self.assertEqual(len(I.fold([a, ev("permission", w=8, t=1001.0)])), 2)

    def test_a_high_confidence_source_upgrades_a_low_one(self):
        out = I.fold([ev("done", src="screen", confidence="low", t=1.0), ev("done", src="hook", confidence="high", t=2.0)])
        self.assertEqual(out[0]["confidence"], "high")

    def test_a_limit_is_one_event_per_agent_per_reset_across_windows(self):
        reset = 1_000_000.0
        out = I.fold([ev("limit", w=1, t=10.0, reset_at=reset), ev("limit", w=2, t=12.0, reset_at=reset + 60)])
        self.assertEqual(len(out), 1)
        self.assertEqual(len(I.fold([ev("limit", w=1, t=10.0, reset_at=reset), ev("limit", w=2, t=12.0, reset_at=reset + 7200)])), 2)

    def test_ack_by_id_and_by_window_and_clear(self):
        a, b = ev("permission", w=1, t=1.0), ev("done", w=2, t=2.0)
        out = I.fold([a, b, {"op": "ack", "ids": [a["id"]]}])
        self.assertEqual([e["status"] for e in out], ["read", "unread"])
        out = I.fold([a, b, {"op": "ack", "w": "2", "pid": 42}])
        self.assertEqual([e["status"] for e in out], ["unread", "read"])
        out = I.fold([a, b, {"op": "ack", "w": "2", "pid": 99}])                  # another kitty's window 2
        self.assertEqual([e["status"] for e in out], ["unread", "unread"])
        out = I.fold([a, b, {"op": "clear"}])
        self.assertEqual([e["status"] for e in out], ["dismissed", "dismissed"])

    def test_restore_undoes_a_dismissal_and_forgets_that_it_was_looked_at(self):
        a, b = ev("permission", w=1, t=1000.0), ev("done", w=2, t=1000.0)
        dismissed = [a, b, {"op": "ack", "t": 1060.0, "ids": [a["id"], b["id"]], "status": "dismissed"}]
        out = I.fold(dismissed + [{"op": "restore", "ids": [a["id"]]}])
        self.assertEqual([e["status"] for e in out], ["unread", "dismissed"])
        self.assertNotIn("ack_t", out[0])                                      # the wait is open again, not counted as answered
        self.assertEqual(out[1]["ack_t"], 1060.0)

    def test_restore_only_touches_dismissed_events_and_ignores_junk(self):
        a = ev("permission", w=1, t=1000.0)
        read = I.fold([a, {"op": "ack", "t": 1010.0, "ids": [a["id"]]}, {"op": "restore", "ids": [a["id"]]}])
        self.assertEqual((read[0]["status"], read[0]["ack_t"]), ("read", 1010.0))        # read is not dismissed: left alone
        out = I.fold([a, {"op": "restore", "ids": ["nope", 5, None]}, {"op": "restore"}, {"op": "restore", "ids": "x"}, {"op": "restore", "ids": 5}])
        self.assertEqual([e["status"] for e in out], ["unread"])

    def test_damaged_input_is_ignored(self):
        out = I.fold([None, 5, {"op": "add"}, {"op": "add", "id": "x", "kind": "nope"}, {"op": "?"}, ev("done", t=1.0)])
        self.assertEqual(len(out), 1)

    def test_snapshot_schema(self):
        events = [ev("permission", w=1, t=1.0), ev("done", w=2, t=2.0)]
        s = I.snapshot(events, 3.0)
        self.assertEqual((s["version"], s["unread"], s["needs_you"]), (1, 2, 1))
        self.assertEqual([e["kind"] for e in s["events"]], ["done", "permission"])   # newest first

    def test_snapshot_keeps_old_unread_attention_before_new_read_history(self):
        events = I.fold([ev("permission", w=1, t=1.0), ev("error", w=2, t=2.0),
                         ev("done", w=3, t=3.0), ev("info", w=4, t=4.0),
                         {"op": "ack", "ids": [], "w": "3", "pid": 42, "t": 5.0},
                         {"op": "ack", "ids": [], "w": "4", "pid": 42, "t": 5.0}])
        snap = I.snapshot(events, 6.0, limit=3)
        self.assertEqual([e["w"] for e in snap["events"]], ["4", "2", "1"])
        self.assertEqual((snap["unread"], snap["needs_you"]), (2, 1))

    def test_snapshot_caps_attention_but_counts_every_unread_event(self):
        events = I.fold([ev("permission", w=1, t=1.0), ev("question", w=2, t=2.0),
                         ev("permission", w=3, t=3.0), ev("error", w=4, t=4.0)])
        snap = I.snapshot(events, 5.0, limit=2)
        self.assertEqual([e["w"] for e in snap["events"]], ["3", "2"])
        self.assertEqual((snap["unread"], snap["needs_you"]), (4, 3))

    def test_snapshot_orders_merged_events_by_their_latest_report(self):
        events = I.fold([ev("permission", w=1, t=1.0), ev("done", w=2, t=2.0),
                         ev("permission", w=1, t=3.0)])
        self.assertEqual([e["w"] for e in I.snapshot(events, 4.0)["events"]], ["1", "2"])

    def test_snapshot_zero_or_negative_capacity_keeps_counts_without_rows(self):
        events = I.fold([ev("permission", w=1, t=1.0), ev("done", w=2, t=2.0)])
        for limit in (0, -1):
            snap = I.snapshot(events, 3.0, limit=limit)
            self.assertEqual(snap["events"], [])
            self.assertEqual((snap["unread"], snap["needs_you"]), (2, 1))


class SettleTests(unittest.TestCase):
    """A prompt that no longer needs you leaves the inbox's "needs you" (2026-11-12: an Antigravity permission event stayed
    unread for hours after agy had exited, and one from a kitty that no longer ran; the notch kept showing Antigravity)."""
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def unread(self):
        return sorted((e["kind"], e["pid"], e["w"]) for e in I.load(self.d) if e["status"] == "unread")

    def test_a_windows_prompts_settle_but_its_other_news_stays(self):
        I.add(self.d, ev("permission", w=97, pid=4301, t=10.0))
        I.add(self.d, ev("question", w=97, pid=4301, t=12.0, src="agent"))
        I.add(self.d, ev("done", w=97, pid=4301, t=14.0))
        I.add(self.d, ev("permission", w=98, pid=4301, t=15.0))
        I.settle(self.d, 20.0, window=97, pid=4301)
        self.assertEqual(self.unread(), [("done", 4301, "97"), ("permission", 4301, "98")])
        self.assertEqual(jload(I.snapshot_path(self.d))["needs_you"], 1)

    def test_events_of_a_kitty_that_no_longer_runs_are_retired(self):
        I.add(self.d, ev("permission", w=1, pid=1967425, t=10.0))
        I.add(self.d, ev("done", w=2, pid=1967425, t=11.0))
        I.add(self.d, ev("permission", w=3, pid=4301, t=12.0))
        self.assertEqual(I.retire_gone(self.d, 20.0, alive=lambda pid: pid == 4301), 2)
        self.assertEqual(self.unread(), [("permission", 4301, "3")])
        self.assertEqual(I.retire_gone(self.d, 21.0, alive=lambda pid: pid == 4301), 0)     # nothing left: no write

    def test_retiring_never_waits_for_a_busy_inbox(self):
        """It runs on kitty's main thread: with the inbox locked elsewhere it skips this round instead of blocking."""
        import fcntl
        I.add(self.d, ev("permission", w=1, pid=1967425, t=10.0))
        fd = os.open(os.path.join(self.d, "inbox.lock"), os.O_WRONLY | os.O_CREAT, 0o600)
        fcntl.flock(fd, fcntl.LOCK_EX)
        try:
            self.assertEqual(I.retire_gone(self.d, 20.0, alive=lambda pid: False), 0)
        finally:
            fcntl.flock(fd, fcntl.LOCK_UN)
            os.close(fd)
        self.assertEqual(self.unread(), [("permission", 1967425, "1")])                 # untouched: next round
        self.assertEqual(I.retire_gone(self.d, 21.0, alive=lambda pid: False), 1)


class StoreTests(unittest.TestCase):
    def test_scanner_contention_never_sleeps_and_retries_in_order(self):
        import fcntl
        import types
        import kittymux_agentsnap as agents
        import kittymux_journal as journal
        import kittymux_scan as scan
        from contextlib import ExitStack
        window = types.SimpleNamespace(id=7, title="task")
        with mock.patch.object(scan, "_RT", types.SimpleNamespace()), mock.patch.object(scan, "state_dir", return_value=self.d), \
             mock.patch.object(scan, "_private", return_value=False), mock.patch.object(scan, "_notify") as notify:
            with ExitStack() as stack:
                for name in ("agents", "inbox", "agent-sessions"):
                    lock = stack.enter_context(open(os.path.join(self.d, name + ".lock"), "w"))
                    fcntl.flock(lock, fcntl.LOCK_EX)
                original = fcntl.flock
                def checked(fd, flags):
                    if flags & fcntl.LOCK_EX and not flags & fcntl.LOCK_NB:
                        raise RuntimeError("blocking lock")
                    original(fd, flags)
                with mock.patch.object(fcntl, "flock", side_effect=checked) as locks, mock.patch("time.sleep") as sleep:
                    start = time.monotonic()
                    self.assertFalse(agents.publish(self.d, 123, [], 1))
                    self.assertFalse(journal.flush(self.d, {}, 1))
                    self.assertIsNone(I.add(self.d, ev(), wait=False))
                    self.assertIn("deferred", scan._announce(window, "permission", "claude", "screen", "edit?"))
                    scan._settle_prompts("7", "finished")
                    self.assertLess(time.monotonic() - start, 0.2)
                    sleep.assert_not_called()
                    self.assertTrue(all(args[1] & fcntl.LOCK_NB for args, _ in locks.call_args_list if args[1] & fcntl.LOCK_EX))
                    notify.assert_not_called()
            scan._drain_inbox()
            self.assertEqual([e["status"] for e in I.load(self.d)], ["read"])
            self.assertTrue(agents.publish(self.d, 123, [], 1))
            self.assertTrue(journal.flush(self.d, {}, 1))

    def test_inbox_never_appends_to_or_reads_a_symlink(self):
        from pathlib import Path
        other = Path(self.d, "other")
        other.write_text(json.dumps(ev()) + "\n")
        before = other.read_bytes()
        path = Path(I.store_path(self.d))
        path.symlink_to(other)
        I.add(self.d, ev())
        self.assertEqual(other.read_bytes(), before)
        self.assertEqual(I.load(self.d), [])
        path.unlink()
        Path(I.snapshot_path(self.d) + f".{os.getpid()}.tmp").symlink_to(other)
        I.add(self.d, ev())
        self.assertEqual(other.read_bytes(), before)
        self.assertTrue(Path(I.snapshot_path(self.d)).is_file())

    def test_add_only_folds_once_even_on_merge(self):
        first = ev()
        I.add(self.d, first)
        with mock.patch.object(I, "fold", wraps=I.fold) as fold:
            new, canonical = I.add(self.d, ev())
            self.assertFalse(new)
            self.assertEqual(canonical["id"], first["id"])
            self.assertEqual(fold.call_count, 1)

    def test_compaction_preserves_delayed_event_ids_and_snapshot_time_order(self):
        with mock.patch.object(I, 'STORE_MAX_BYTES', 1):
            reports = [ev('error', t=t) for t in (100, 200, 110)]
            for report in reports:
                new, canonical = I.add(self.d, report)
                self.assertTrue(new)
                self.assertEqual(canonical['id'], report['id'])
        self.assertEqual([e['id'] for e in I.load(self.d)], [e['id'] for e in reports])
        self.assertEqual([e['t'] for e in jload(I.snapshot_path(self.d))['events']], [200, 110, 100])

    def test_retention_does_not_merge_across_a_discarded_intervening_report(self):
        reports = [ev('error', t=t) for t in (100, 200, 110)]
        events = I.fold(reports)
        events[1]['status'] = 'read'
        with mock.patch.object(I, 'KEEP_EVENTS', 2):
            retained = I.fold(I.compact(events, keep_id=reports[2]['id']))
        self.assertEqual([e['id'] for e in retained], [reports[0]['id'], reports[2]['id']])

    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_add_ack_clear_roundtrip_with_a_snapshot_file_and_private_modes(self):
        new, e = I.add(self.d, ev("permission", t=10.0))
        self.assertTrue(new)
        snap = jload(I.snapshot_path(self.d))
        self.assertEqual((snap["unread"], snap["needs_you"]), (1, 1))
        I.ack(self.d, 11.0, window=7, pid=42)
        self.assertEqual(jload(I.snapshot_path(self.d))["unread"], 0)
        for path in (I.store_path(self.d), I.snapshot_path(self.d)):
            self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        I.add(self.d, ev("done", w=9, t=20.0))
        I.clear(self.d, 21.0)
        self.assertEqual([x["status"] for x in I.load(self.d)], ["read", "dismissed"])

    def test_add_reports_duplicates_so_the_caller_does_not_announce_twice(self):
        self.assertTrue(I.add(self.d, ev("permission", src="agent", t=100.0))[0])
        self.assertFalse(I.add(self.d, ev("permission", src="screen", t=102.0))[0])
        I.ack(self.d, 103.0, window=7, pid=42)                                     # you looked: a new occurrence is new again
        self.assertTrue(I.add(self.d, ev("permission", src="screen", t=104.0))[0])

    def test_add_returns_the_canonical_merged_event_and_its_authoritative_body(self):
        first = ev("error", src="screen", t=100.0, body="mentioned in the log", confidence="low")
        I.add(self.d, first)
        incoming = ev("error", src="agent", t=102.0, body="build failed", tag="psp")
        new, canonical = I.add(self.d, incoming)
        self.assertFalse(new)
        self.assertEqual(canonical["id"], first["id"])
        self.assertNotEqual(canonical["id"], incoming["id"])
        self.assertEqual((canonical["body"], canonical["confidence"], canonical["tag"]), ("build failed", "high", "psp"))
        self.assertEqual((canonical["sources"], canonical["count"], canonical["t0"], canonical["t"]),
                         (["agent", "screen"], 2, 100.0, 102.0))
        self.assertEqual(canonical, I.load(self.d)[0])

    def test_compaction_keeps_old_unread_prompts_and_the_canonical_merge(self):
        first = ev("permission", w=1, t=1.0, body="Allow the edit?")
        ops = [first]
        for i in range(I.KEEP_EVENTS + 5):
            history = ev("info", w=i + 10, t=100.0 + i)
            history["status"] = "read"
            ops.append(history)
        with open(I.store_path(self.d), "w") as f:
            f.write("".join(json.dumps(op) + "\n" for op in ops))
        with mock.patch.object(I, "STORE_MAX_BYTES", 1):
            new, canonical = I.add(self.d, ev("permission", w=1, t=2.0, src="agent", body="Allow the edit?"))
        self.assertFalse(new)
        retained = I.load(self.d)
        self.assertEqual(len(retained), I.KEEP_EVENTS)
        self.assertEqual(canonical["id"], first["id"])
        self.assertEqual(canonical, retained[0])
        self.assertEqual(retained[-1]["w"], str(I.KEEP_EVENTS + 14))
        snap = jload(I.snapshot_path(self.d))
        self.assertIn(first["id"], [e["id"] for e in snap["events"]])
        self.assertEqual((snap["unread"], snap["needs_you"]), (1, 1))

    def test_compaction_bounds_unread_attention_and_keeps_the_newest_in_each_priority(self):
        events = I.fold([ev("permission", w=i, t=float(i)) for i in range(I.KEEP_EVENTS + 1)]
                        + [ev("error", w=900, t=900.0)])
        retained = I.fold(I.compact(events))
        self.assertEqual(len(retained), I.KEEP_EVENTS)
        self.assertEqual([e["w"] for e in retained], [str(i) for i in range(1, I.KEEP_EVENTS + 1)])

    def test_add_keeps_its_canonical_event_when_compaction_is_full_of_unread_attention(self):
        first = ev("info", w=900, t=1.0)
        ops = [first] + [ev("permission", w=i, t=100.0 + i) for i in range(I.KEEP_EVENTS + 1)]
        with open(I.store_path(self.d), "w") as f:
            f.write("".join(json.dumps(op) + "\n" for op in ops))
        with mock.patch.object(I, "STORE_MAX_BYTES", 1):
            new, canonical = I.add(self.d, ev("info", w=900, t=2.0))
        self.assertFalse(new)
        retained = I.load(self.d)
        self.assertEqual(len(retained), I.KEEP_EVENTS)
        self.assertEqual(canonical["id"], first["id"])
        self.assertEqual(canonical, retained[0])
        self.assertEqual([e["w"] for e in retained[1:]], [str(i) for i in range(2, I.KEEP_EVENTS + 1)])
        snap = jload(I.snapshot_path(self.d))
        self.assertEqual((len(snap["events"]), snap["unread"], snap["needs_you"]), (I.SNAPSHOT_EVENTS, I.KEEP_EVENTS, I.KEEP_EVENTS - 1))

    def test_the_store_is_bounded_by_compaction(self):
        for i in range(1200):
            I.add(self.d, ev("info", w=i, t=1000.0 + i * 100, body="x" * 150))
        self.assertLessEqual(os.path.getsize(I.store_path(self.d)), I.STORE_MAX_BYTES + 2000)
        self.assertLess(len(I.load(self.d)), 1000)                                   # bounded by bytes, not growing with the 1200 adds
        self.assertEqual(len(jload(I.snapshot_path(self.d))["events"]), I.SNAPSHOT_EVENTS)

    def test_nothing_raises_on_a_hostile_state_dir(self):
        self.assertTrue(I.add("/proc/definitely/not/writable", ev("done", t=1.0))[0])
        I.ack("/proc/definitely/not/writable", 1.0, window=1)
        I.clear("/proc/definitely/not/writable", 1.0)
        self.assertEqual(I.load("/nonexistent"), [])

    def test_a_torn_line_does_not_poison_the_log(self):
        I.add(self.d, ev("done", t=1.0))
        with open(I.store_path(self.d), "a") as f:
            f.write('{"op":"add","id":"half')
        self.assertEqual(len(I.load(self.d)), 1)


class WaitTimeTests(unittest.TestCase):
    """The two times the wait ledger needs: when an event first appeared, and when you first looked at it."""

    def test_first_seen_stays_put_while_a_merged_report_moves_the_newest_time(self):
        a, b = ev("permission", t=1000.0), ev("permission", t=1020.0)
        e = I.fold([a, b])[0]
        self.assertEqual((e["t0"], e["t"], e["count"]), (1000.0, 1020.0, 2))

    def test_acknowledging_records_when_and_only_the_first_time(self):
        a = ev("permission", t=1000.0)
        ops = [a, {"op": "ack", "t": 1090.0, "ids": [a["id"]]}, {"op": "ack", "t": 5000.0, "ids": [a["id"]]}]
        e = I.fold(ops)[0]
        self.assertEqual((e["status"], e["ack_t"]), ("read", 1090.0))

    def test_a_window_ack_and_a_dismissal_and_a_clear_all_count_as_looking(self):
        a, b, c = ev("permission", w=1, t=1000.0), ev("question", w=2, t=1000.0), ev("done", w=3, t=1000.0)
        ops = [a, b, c, {"op": "ack", "t": 1050.0, "w": "1", "pid": 42}, {"op": "ack", "t": 1060.0, "ids": [b["id"]], "status": "dismissed"}, {"op": "clear", "t": 1070.0}]
        got = {e["w"]: e for e in I.fold(ops)}
        self.assertEqual((got["1"]["ack_t"], got["2"]["ack_t"], got["3"]["ack_t"]), (1050.0, 1060.0, 1070.0))
        self.assertEqual((got["2"]["status"], got["3"]["status"]), ("dismissed", "dismissed"))

    def test_an_event_nobody_looked_at_has_no_ack_time(self):
        self.assertNotIn("ack_t", I.fold([ev("permission", t=1000.0)])[0])

    def test_an_older_report_appended_later_is_not_merged_into_a_newer_event_hours_away(self):
        new, old = ev("permission", t=100000.0), ev("permission", t=100000.0 - 5 * 3600)
        folded = I.fold([new, old])
        self.assertEqual(len(folded), 2)
        self.assertEqual({e["t"] for e in folded}, {100000.0, 100000.0 - 5 * 3600})
        self.assertEqual([e["count"] for e in folded], [1, 1])

    def test_a_slightly_out_of_order_report_still_merges_and_time_never_moves_backwards(self):
        a, b = ev("permission", t=1000.0), ev("permission", t=980.0)
        e = I.fold([a, b])[0]
        self.assertEqual((e["count"], e["t"], e["t0"]), (2, 1000.0, 980.0))

    def test_compaction_keeps_both_times(self):
        a = ev("permission", t=1000.0)
        events = I.fold([a, ev("permission", t=1010.0), {"op": "ack", "t": 1100.0, "ids": [a["id"]]}])
        again = I.fold(I.compact(events))[0]
        self.assertEqual((again["t0"], again["ack_t"], again["status"]), (1000.0, 1100.0, "read"))

    def test_events_from_an_old_log_without_the_fields_still_fold(self):
        old = dict(ev("permission", t=1000.0))
        old.pop("op")
        e = I.fold([dict(old, op="add")])[0]
        self.assertEqual(e["t0"], 1000.0)


def _writer(args):
    d, n, base = args
    for i in range(n):
        I.add(d, I.make_event("info", "agent", base + i, "screen", 1000.0 + base + i * 100, pid=base))


class RestoreStoreTests(unittest.TestCase):
    def test_dismiss_then_restore_through_the_store(self):
        with tempfile.TemporaryDirectory() as d:
            a = ev("permission", w=1, t=1000.0)
            I.add(d, a)
            I.ack(d, 1010.0, ids=[a["id"]], status="dismissed")
            self.assertEqual(I.load(d)[0]["status"], "dismissed")
            I.restore(d, 1011.0, [a["id"]])
            got = I.load(d)[0]
            self.assertEqual(got["status"], "unread")
            self.assertNotIn("ack_t", got)


class SourceTests(unittest.TestCase):
    def test_source_is_the_subject_and_an_old_event_without_it_still_folds(self):
        made = ev("permission")
        self.assertEqual(made["source"], "agent")
        self.assertEqual(ev("permission", src="hook")["sources"], ["hook"])
        tool = ev("permission", agent="sudo", origin="tool")
        self.assertEqual((tool["source"], tool["sources"], tool["agent"]), ("tool", ["screen"], "sudo"))
        old = {"op": "add", "id": "old-1", "t": 1.0, "pid": 1, "w": "1", "kind": "permission", "severity": "needs-you",
               "agent": "claude", "tab": "", "title": "t", "body": "b", "sources": ["screen"], "confidence": "high",
               "status": "unread", "count": 1}
        folded = I.fold([old])
        self.assertNotIn("source", folded[0])
        self.assertEqual(folded[0]["sources"], ["screen"])
        merged = I.fold([ev("permission", t=10.0), ev("permission", t=12.0, origin="tool")])
        self.assertEqual(merged[0]["source"], "tool")

    def test_the_snapshot_keeps_source(self):
        with tempfile.TemporaryDirectory() as d:
            I.add(d, ev("permission", agent="sudo", origin="tool", t=10.0))
            self.assertEqual(jload(I.snapshot_path(d))["events"][0]["source"], "tool")


class ConcurrencyTests(unittest.TestCase):
    def test_several_processes_append_without_losing_events(self):
        d = tempfile.mkdtemp()
        with multiprocessing.get_context("fork").Pool(4) as pool:
            pool.map(_writer, [(d, 25, k * 1000) for k in range(4)])
        self.assertEqual(len(I.load(d)), 100)
        jload(I.snapshot_path(d))                                       # the snapshot is always whole JSON


if __name__ == "__main__":
    unittest.main()
