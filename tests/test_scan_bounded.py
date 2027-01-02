import contextlib
import gc
import os
import sys
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_scan as KS  # noqa: E402
from test_scan import FakeWindow, ScanBase  # noqa: E402


class ForegroundTests(ScanBase):
    def test_new_agent_drops_only_its_tabs_cached_shell_before_drawing(self):
        w = FakeWindow(1, "claude", "")
        w.tab_id = 9
        self.add(w)
        cache = {8: "git", 9: "sh"}
        seen = []
        with (mock.patch.object(KS._RT, "drop_foreground", cache.pop, create=True),
              mock.patch.object(KS, "_tab_manager", return_value=object()),
              mock.patch.object(KS, "refresh_bar", lambda tm: seen.append(cache.copy()))):
            KS.poke(w)  # a focus callback can see the new agent before the periodic scan
            KS.scan_all()
        self.assertEqual(seen, [{8: "git"}])

    def test_shell_tool_redraws_on_entry_and_exit_only(self):
        w = FakeWindow(1, None, "")
        w.child.child_fd = 8
        self.add(w)
        self.agent.stop()  # exercise the same foreground read as an actual tty
        with (mock.patch.object(KS.os, "tcgetpgrp", return_value=42),
              mock.patch.object(KS, "scan_prompt"), mock.patch.object(KS, "_tab_manager", return_value=object()),
              mock.patch.object(KS, "refresh_bar") as redraw):
            for name, total in (("bash", 0), ("git", 1), ("git", 1), ("bash", 2)):
                with mock.patch.object(KS, "open", mock.mock_open(read_data=name.encode()+b"\0"), create=True):
                    KS.scan_all()
                self.assertEqual(redraw.call_count, total)
                self.assertFalse(KS._RT.verdicts)

    def test_a_program_without_a_command_line_yet_is_unknown_not_gone(self):
        """In the middle of an exec /proc shows an empty command line. "No agent" there disowned the new agent's first report."""
        import kittymux_psp
        w = FakeWindow(1, None, "")
        w.child.child_fd = 8
        self.agent.stop()
        with mock.patch.object(KS.os, "tcgetpgrp", return_value=42), mock.patch.object(kittymux_psp, "mark_stale") as disown:
            for argv, disowned in ((b"", 0), (b"bash\0", 1)):
                with mock.patch.object(KS, "open", mock.mock_open(read_data=argv), create=True):
                    KS.scan_window(w, 100.0)
                self.assertEqual(disown.call_count, disowned)


class PublishOnceTests(ScanBase):
    def setUp(self):
        super().setUp()
        KS._RT.publish_timer = None

    def test_resizing_every_pane_of_a_tab_publishes_once_after_it(self):
        with mock.patch.object(KS, "_publish_agents") as publish:
            for _ in range(8):                     # pane-state's on_resize, one call per pane
                KS.layout_changed(self.k.boss)
            publish.assert_not_called()            # never between the resize and its frame
            self.assertEqual(len(self.k.timers), 1)
            KS._publish_settled(KS._RT.publish_timer)
            publish.assert_called_once_with(self.k.boss)
            self.assertIsNone(KS._RT.publish_timer)
            KS.layout_changed(self.k.boss)         # the next change is published too, by a timer of its own
            self.assertEqual(len(self.k.timers), 2)
            KS._publish_settled(KS._RT.publish_timer)
            self.assertEqual(publish.call_count, 2)

    def test_a_changed_agent_publishes_after_the_bar_is_drawn(self):
        self.add(FakeWindow(1, "claude", ""))
        with (mock.patch.object(KS, "_publish_agents") as publish, mock.patch.object(KS, "_tab_manager", return_value=None)):
            KS.poke(self.k.boss.all_windows[0])
            publish.assert_not_called()
            self.assertIsNotNone(KS._RT.publish_timer)


class ProcessTableTests(ScanBase):
    """kitty reads the stat file of every process there is to list one pane's group (5 to 7 ms on its main thread)."""
    def setUp(self):
        super().setUp()
        walks, cached = self.walks, self.cached = [], []

        @contextlib.contextmanager
        def cached_process_data():               # as kitty.child's: the table is read on the first question, then kept
            cached[:] = [False]
            yield
            cached.clear()
        child = types.ModuleType("kitty.child")
        child.cached_process_data = cached_process_data
        self.patch = mock.patch.dict(sys.modules, {"kitty.child": child})
        self.patch.start()
        self.addCleanup(self.patch.stop)

        class Child:
            child_fd = None

            @property
            def foreground_processes(self):
                if not (cached and cached[0]):
                    walks.append(1)
                    cached[:1] = [True] if cached else []
                return [{"pid": 424242, "cmdline": ["claude"]}]
        for wid in range(1, 9):
            w = FakeWindow(wid, "claude", "idle")
            w.child = Child()
            self.add(w)

    def test_a_beat_of_the_journal_reads_it_once_for_all_agents(self):
        for now in (1000.0, 1100.0):             # first sight, then the beat a minute later
            del self.walks[:]
            with mock.patch.object(KS.time, "time", return_value=now), mock.patch.object(KS.time, "monotonic", return_value=now):
                KS.scan_all()
            self.assertEqual(len(self.walks), 1)
        self.assertEqual(len(KS._journal_rt()["recs"]), 8)

    def test_focus_history_does_not_read_it(self):
        import kittymux_focushist as F
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        self.addCleanup(os.close, w)
        window = types.SimpleNamespace(child=types.SimpleNamespace(child_fd=r), get_cwd_of_child=lambda: self.fail("read the whole table"))
        with mock.patch("os.tcgetpgrp", return_value=os.getpid()):
            self.assertEqual(F._cwd_of(window), os.getcwd())


class BoundedStateTests(ScanBase):
    """The scanner lives as long as kitty. Windows come and go all day; nothing it keeps may grow with the number of windows it has EVER seen."""

    def sizes(self):
        from collections import deque

        def walk(prefix, value, out, depth=0):
            if depth > 4:
                return
            if isinstance(value, (dict, set, list, deque)):
                out[prefix] = len(value)
                if isinstance(value, dict):
                    for k, v in value.items():
                        if isinstance(v, (dict, set, list, deque)):
                            walk(f"{prefix}.{k}", v, out, depth + 1)

        out = {}
        for name, value in vars(KS._RT).items():
            walk(name, value, out)
        return out

    def churn(self, n, prompt=True):
        """n windows open, are scanned a few times in various states, and close."""
        for i in range(1, n + 1):
            screens = ("• Working (3s • esc to interrupt)\n", "Do you want to proceed?\n❯ 1. Yes\n", "You've hit your usage limit. Try again at 9:21 PM.\n", "› Ask Codex\n")
            w = FakeWindow(i, "codex", screens[i % 4])
            self.add(w)
            for _ in range(3):
                KS.scan_all()
            if prompt:
                plain = FakeWindow(100000 + i, None, "[sudo] password for x: ")
                self.add(plain)
                with mock.patch.object(KS, "fg_job", return_value=(["sudo"], True)):
                    KS.scan_prompt(plain, float(i))
            self.k.boss.all_windows[:] = []
            self.k.boss.window_id_map.clear()
            KS.scan_all()                                         # the closed windows are noticed and forgotten

    def test_nothing_grows_with_the_number_of_windows_ever_seen(self):
        for journal_on in (True, False):
            with self.subTest(journal_on=journal_on), \
                    mock.patch.object(KS, "_journal_enabled", return_value=journal_on), \
                    mock.patch.object(KS, "_notify", return_value="sent"):
                self.churn(40)
                gc.collect()
                small = self.sizes()
                self.churn(400)
                gc.collect()
                big = self.sizes()
            grown = {k: (small.get(k, 0), big[k]) for k in big if big[k] > small.get(k, 0) + 2 and k not in ("decisions", "notify_log")}
            self.assertEqual(grown, {}, f"these containers grew with window churn (journal_on={journal_on}): {grown!r}")

    def test_the_decision_log_and_the_notification_log_are_capped(self):
        with mock.patch.object(KS, "_notify", return_value="sent"):
            self.churn(150)
        self.assertLessEqual(len(vars(KS._RT).get("decisions", [])), 300)
        self.assertLessEqual(len(vars(KS._RT).get("notify_log", [])), 64)

    def test_the_unread_set_forgets_windows_that_closed(self):
        """A window that reported something (a question: one event per window) and closed unseen must not stay in `unread` for ever.
        The old version of this test never announced anything, so the set was always empty and it proved nothing."""
        with mock.patch.object(KS, "_notify", return_value="sent"):
            for i in range(1, 9):
                w = FakeWindow(i, "codex", "› Ask Codex\n")
                self.add(w)
                KS.scan_all()
                w.is_focused = i == 8                                # one of them had the focus: it is in `unread_here` too
                KS._announce(w, "question", "codex", "screen", f"q{i}")
            self.assertEqual(vars(KS._RT).get("unread_here"), {"8"})
            self.assertEqual(len(vars(KS._RT).get("unread", ())), 8, "the test must really populate the set, or it asserts about nothing")
            self.k.boss.all_windows[:] = []
            self.k.boss.window_id_map.clear()
            KS.scan_all()
        self.assertEqual(vars(KS._RT).get("unread", set()), set())
        self.assertEqual(vars(KS._RT).get("unread_here", set()), set())

    def test_two_reports_in_the_focused_pane_are_still_not_a_look(self):
        w = FakeWindow(1, "codex", "› Ask Codex\n")
        self.add(w)
        w.is_focused = True
        with mock.patch.object(KS, "_notify", return_value="sent"):
            KS._announce(w, "error", "codex", "screen", "failed")
            KS._announce(w, "done", "codex", "screen", "")
        self.assertTrue(KS._born_here("1"))

    def test_focus_is_read_when_the_news_arrives_not_when_a_busy_inbox_lets_go(self):
        for before, after in ((False, True), (True, False)):         # either way the user went somewhere in between
            with self.subTest(before=before):
                w = FakeWindow(1, "codex", "› Ask Codex\n")
                self.add(w)
                w.is_focused = before
                with mock.patch.object(KS, "_notify", return_value="sent"):
                    with mock.patch.object(KS._inbox(), "add", return_value=None):
                        KS._announce(w, "question", "codex", "screen", f"q{before}")
                    w.is_focused = after
                    KS._drain_inbox()
                self.assertIn("1", vars(KS._RT)["unread"])
                self.assertFalse(KS._born_here("1"))

    def test_journal_records_in_memory_stop_at_the_files_limits(self):
        J, _ = KS._journal_mod()
        rt = KS._journal_rt()
        now = 10_000_000.0
        for i in range(J.RECORD_MAX + 50):                                   # more sessions than the file keeps
            rt["recs"][f"claude:{i}"] = {"agent": "claude", "last": now - (J.RECORD_MAX + 50 - i), "open": False}
        rt["recs"]["claude:old"] = {"agent": "claude", "last": now - J.MAX_AGE_S - 1, "open": False}
        rt["recs"]["claude:pinned-old"] = {"agent": "claude", "last": now - J.MAX_AGE_S - 1, "open": False, "pinned": True}
        KS._journal_prune_memory(now)
        self.assertLessEqual(len([r for r in rt["recs"].values() if not r.get("pinned")]), J.RECORD_MAX)
        self.assertNotIn("claude:old", rt["recs"])
        self.assertIn("claude:pinned-old", rt["recs"])                       # pinned means keep, in memory too
        self.assertIn(f"claude:{J.RECORD_MAX + 49}", rt["recs"])             # the newest survive

    def test_quitting_writes_what_the_last_pass_did_not(self):
        J, _ = KS._journal_mod()
        rt, now = KS._journal_rt(), KS.time.time()
        rt["recs"]["claude:a"] = {"agent": "claude", "last": now, "open": True}
        rt["dirty"], rt["flushed"] = True, now                               # a write is not due for another JOURNAL_FLUSH_GAP
        KS._quit_capture(self.k.boss, None, {"confirmed": False})
        self.assertEqual(J.load(self.state), {})
        KS._quit_capture(self.k.boss, None, {"confirmed": True})
        self.assertIn("claude:a", J.load(self.state))

    def test_journal_keys_do_not_grow_when_journal_switch_is_off(self):
        with mock.patch.object(KS, "_journal_enabled", return_value=False), \
                mock.patch.object(KS, "_notify", return_value="sent"):
            self.churn(30, prompt=False)
        self.assertEqual(KS._journal_rt()["keys"], {})


if __name__ == "__main__":
    unittest.main()
