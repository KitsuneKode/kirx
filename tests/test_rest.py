"""The scanner's idle contract, without wall-clock assertions."""
import os
import sys
from types import SimpleNamespace as NS
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_scan as scan
from test_scan import ScanBase, FakeWindow, PERMISSION


class Sleep(ScanBase):
    def test_nothing_to_scan_stops_the_clock(self):
        scan.ensure_started()
        scan.scan_all()
        self.assertFalse(self.k.timers)

    def test_stop_drops_an_event_scan_and_a_stale_callback_cannot_restart_it(self):
        self.add(FakeWindow(1, None, ""))
        scan.ensure_started()
        scan.kittymux_rest.wake()
        old = scan.kittymux_rest._RT.timer
        self.assertEqual(len(self.k.timers), 2)
        scan.stop()
        scan.kittymux_rest.deliver(old)
        self.assertFalse(self.k.timers)

    def test_plain_windows_only_need_the_fallback(self):
        self.add(FakeWindow(1, None, ""))
        scan.scan_all()
        self.assertEqual(scan._RT.interval, 2)

    def test_first_question_in_a_known_shell_is_news_but_restart_is_quiet(self):
        shell = FakeWindow(1, None, "")
        self.add(shell, FakeWindow(2, "claude", PERMISSION))
        scan.scan_all()
        self.assertFalse(scan._inbox().load(self.state))
        shell.agent, shell.text = "claude", PERMISSION
        scan.scan_all()
        scan.scan_all()
        self.assertEqual([(e["w"], e["kind"]) for e in scan._inbox().load(self.state)], [("1", "permission")])

        scan._RT.verdicts.clear()
        scan._RT.book.clear()
        with mock.patch.object(scan, "_announce") as announce:
            scan.scan_all()
            announce.assert_not_called()

    def test_idle_scan_uses_only_real_startup_fields(self):
        self.add(FakeWindow(1, None, ""))
        fdt = sys.modules["kitty.fast_data_types"]
        fdt.get_tab_being_dragged = fdt.get_window_being_dragged = lambda: (0, False)
        missing = []

        class Startup(NS):
            def __getattr__(self, name):
                missing.append(name)
                raise AttributeError(name)

        start = Startup(shaders=(), timer=None)
        with (mock.patch.dict(sys.modules, {"_kittymux_start_rt": start}),
              mock.patch.object(scan.kittymux_rest, "_RT", scan.kittymux_rest.runtime())):
            scan.scan_all()
            self.assertEqual(missing, [])

    def test_quiet_scans_do_not_launch_a_heap_trim(self):
        # Even a worker holds the arena lock needed by the UI thread.
        self.add(FakeWindow(1, None, ""))
        self.k.boss.mouse_handler = self.k.boss.drag_resize_of_window = None
        fdt = sys.modules["kitty.fast_data_types"]
        fdt.get_tab_being_dragged = fdt.get_window_being_dragged = lambda: (0, False)
        rt = scan.kittymux_rest.runtime()
        rt.io, rt.supported = os.devnull, True
        with (mock.patch.dict(sys.modules, {"_kittymux_start_rt": None}),
              mock.patch.object(scan.kittymux_rest, "_RT", rt),
              mock.patch.object(scan.time, "monotonic", return_value=1000) as now,
              mock.patch("threading.Thread.start") as start):
            scan.scan_all()
            now.return_value += 2
            scan.scan_all(scan._RT.scan_timer)
            start.assert_not_called()

    def test_steady_worker_reads_live_screen_but_skips_publish_until_change(self):
        w = FakeWindow(1, "claude", "✳ Reading… (2s · esc to interrupt)")
        self.add(w)
        with (mock.patch.object(scan, "_publish_agents") as publish,
              mock.patch.object(scan, "_screen_text", wraps=scan._screen_text) as read,
              mock.patch.object(scan.time, "monotonic", return_value=1000) as now):
            scan.scan_all()
            publish.reset_mock()
            read.reset_mock()
            now.return_value += .5
            scan.scan_all(scan._RT.scan_timer)
            read.assert_called_once_with(w)
            publish.assert_not_called()
            # An unchanged screen still has a positive marker. A repaint gap
            # starts from the last observation, not the last publication.
            now.return_value += 1.1
            w.text = ""
            scan.scan_all(scan._RT.scan_timer)
            self.assertEqual(scan._RT.verdicts["1"]["state"], "working")
            w.text = "Do you want to proceed?\n ❯ 1. Yes\n 2. No"
            scan.scan_all(scan._RT.scan_timer)
            self.assertEqual(scan._RT.verdicts["1"]["state"], "waiting")
            self.assertTrue(publish.called)

    def test_moving_between_two_steady_panes_is_published(self):
        panes = [FakeWindow(i, "claude", "✳ Reading… (2s · esc to interrupt)") for i in (1, 2)]
        self.add(*panes)
        tab = NS(id=7, active_window=panes[0])

        class Tabs(list):
            active_tab = tab
        with (mock.patch.object(scan, "_publish_agents") as publish,
              mock.patch.object(self.k.boss, "os_window_map", {1: Tabs([tab])}, create=True),
              mock.patch.object(scan, "refresh_bar"),
              mock.patch.object(scan.kittymux_rest, "_RT", scan.kittymux_rest.runtime()),
              mock.patch.object(scan.time, "monotonic", return_value=1000) as now):
            for _ in range(2):
                scan.scan_all(scan._RT.scan_timer)
                now.return_value += .3
            publish.reset_mock()
            scan.scan_all(scan._RT.scan_timer)
            publish.assert_not_called()
            tab.active_window = panes[1]
            scan.scan_all(scan._RT.scan_timer)
            publish.assert_called_once()

    def test_steady_screen_still_heartbeats_and_a_second_pane_cannot_be_hidden(self):
        w = FakeWindow(1, "claude", "✳ Reading… (2s · esc to interrupt)")
        self.add(w)
        with (mock.patch.object(scan, "_publish_agents") as publish,
              mock.patch.object(scan.time, "monotonic", return_value=1000) as now):
            scan.scan_all()
            publish.reset_mock()
            now.return_value += scan.HEARTBEAT + .1
            scan.scan_all(scan._RT.scan_timer)
            publish.assert_called_once()
            self.add(FakeWindow(2, "claude", "Do you want to proceed?\n ❯ 1. Yes\n 2. No"))
            scan.scan_all(scan._RT.scan_timer)
            self.assertEqual(scan._RT.verdicts["2"]["state"], "waiting")

    def test_busy_hook_wakes_the_clock_before_the_idle_fallback(self):
        w = FakeWindow(1, None, "")
        self.add(w)
        scan.scan_all()
        w.agent, w.text = "claude", "✳ Reading… (2s · esc to interrupt)"
        scan.poke(w)
        self.assertEqual(scan._RT.interval, scan.SCAN_FAST)


class Rest(unittest.TestCase):
    def setUp(self):
        import kittymux_rest as rest
        self.r = rest
        patch = mock.patch.object(rest, "_RT", rest.runtime())
        patch.start()
        self.addCleanup(patch.stop)

    def test_only_a_consumed_leader_key_hints_at_a_card(self):
        fdt = NS(GLFW_FKEY_ENTER=10, GLFW_FKEY_KP_ENTER=11)
        boss = NS(mappings=NS(current_keyboard_mode_name="spawn"))
        with (mock.patch.dict(sys.modules, {"kitty.fast_data_types": fdt}),
              mock.patch("kittymux_warm.hint") as hint):
            key = self.r.keyboard(lambda b, e: True)
            self.assertTrue(key(boss, NS(key=20)))
            hint.assert_not_called()
            boss.mappings.current_keyboard_mode_name = "leader"
            self.assertTrue(key(boss, NS(key=20)))
            hint.assert_called_once()

    def test_coalesced_titles_and_stale_callback(self):
        w = NS(title="⠋ Repair build", id=4, is_focused=False)
        with mock.patch.object(self.r.kittymux_timers, "add", return_value=9) as timer:
            self.r.remember(w)
            w.title = "⠙ Repair build"
            self.r.title(None, w, {})
            timer.assert_not_called()
            for i in range(6):
                w.title = f"Fix {i}"
                self.r.title(None, w, {})
            timer.assert_called_once()
            self.assertLessEqual(timer.call_args.args[2], .2)
            self.r.deliver(8)
            self.assertEqual(self.r._RT.timer, 9)

    def test_output_cooldown_is_per_tab_and_does_not_delay_titles(self):
        r = self.r
        tab = NS()
        a, b, c = [NS(title="shell", screen=NS(track_activity=False), tabref=lambda t=t: t)
                   for t in (tab, tab, NS())]
        fdt = NS(get_options=lambda: NS(tab_activity_symbol=""))
        output = r.output(lambda w: False)
        with (mock.patch.dict(sys.modules, {"kitty.fast_data_types": fdt}),
              mock.patch.object(scan._RT, "interval", 2),
              mock.patch.object(r.time, "monotonic", return_value=100) as now,
              mock.patch.object(r, "wake") as wake):
            for w in (a, b, a, c):
                r.track(w)
                if w.screen.track_activity:
                    output(w)
                now.return_value += .2
            self.assertEqual(wake.call_count, 2)
            b.title = "new"
            r.title(None, b, {})
            self.assertEqual(wake.call_count, 3)
            now.return_value = 102
            r.track(a)
            output(a)
            self.assertEqual(wake.call_count, 4)

    def test_output_is_coalesced_without_stealing_kittys_unread_marker(self):
        r = self.r
        w = NS(screen=NS(track_activity=False), title="Shell", tabref=lambda: None)
        fdt = NS(get_options=lambda: NS(tab_activity_symbol=""))
        with mock.patch.dict(sys.modules, {"kitty.fast_data_types": fdt}), mock.patch.object(r.kittymux_timers, "add", return_value=7) as timer:
            r.track(w)
            self.assertTrue(w.screen.track_activity)
            self.assertFalse(r.output(lambda w: False)(w))
            self.assertFalse(w.screen.track_activity)
            w.screen.track_activity = True
            self.assertTrue(r.output(lambda w: True)(w))
            self.assertTrue(w.screen.track_activity)
            timer.assert_called_once()

    def test_buffer_is_small_on_normal_images_but_retries_if_full(self):
        import kittymux_cards as cards
        caps = []

        def png(src, w, h, dst, cap):
            caps.append(cap)
            dst[0] = b"x"
            return 1 if len(caps) == 2 else 0

        with mock.patch.object(cards, "encoder", return_value=png):
            self.assertEqual(cards._png(None, 800, 1200), b"x")
        self.assertLessEqual(caps[0], 256 << 10)
        self.assertGreaterEqual(caps[1], 800 * 1200 * 4)

    def test_idle_trim_waits_for_quiet_runs_once_and_never_during_activity(self):
        r = self.r
        now = [100.0]
        boss = NS(mouse_handler=None, drag_resize_of_window=None, all_windows=())
        fdt = NS(get_boss=lambda: boss, remove_timer=lambda tid: None,
                 get_tab_being_dragged=lambda: (0, False), get_window_being_dragged=lambda: (0, False))
        with (mock.patch.dict(sys.modules, {"kitty.fast_data_types": fdt}),
              mock.patch.object(r.time, "monotonic", lambda: now[0]),
              mock.patch.object(r.kittymux_timers, "add", side_effect=[11, 12, 13]) as add,
              mock.patch("ctypes.CDLL") as libc,
              mock.patch.object(scan._RT, "interval", scan.SCAN_IDLE)):
            r.card_closed()
            r.card_closed()
            self.assertEqual(add.call_count, 1)
            self.assertEqual(add.call_args.args[:3], ("kittymux_rest", "_idle_trim", r.IDLE_TRIM_S))
            # Typing 5 s before deadline defers the trim instead of running while active.
            now[0] += r.IDLE_TRIM_S - 5
            r.note_activity()
            now[0] += 5
            r._idle_trim(11)
            libc.return_value.malloc_trim.assert_not_called()
            self.assertEqual(add.call_count, 2)
            # Working agent defers the trim too.
            now[0] += r.IDLE_TRIM_S
            with mock.patch.object(scan._RT, "interval", scan.SCAN_FAST):
                r._idle_trim(12)
            libc.return_value.malloc_trim.assert_not_called()
            self.assertEqual(add.call_count, 3)
            # Once truly quiet, malloc_trim runs once and leaves no timer behind.
            r._idle_trim(13)
            libc.return_value.malloc_trim.assert_called_once_with(0)
            self.assertIsNone(r._RT.trim_timer)
            self.assertFalse(r._RT.trim_needed)
            r._idle_trim(13)
            libc.return_value.malloc_trim.assert_called_once_with(0)

    def test_idle_trim_disables_itself_only_after_two_slow_trims_in_a_row(self):
        r = self.r
        self.assertEqual(r.TRIM_LIMIT_S, 0.006)
        now = [100.0]
        # 1st: 4 ms (ok), 2nd: 7 ms (slow #1, still enabled), 3rd: 2 ms (resets streak),
        # 4th: 7 ms (slow #1), 5th: 7 ms (slow #2 -> disables fuse).
        durations = [0.004, 0.007, 0.002, 0.007, 0.007]
        perf_vals = []
        t = 1.0
        for d in durations:
            perf_vals.extend((t, t + d))
            t += 1.0
        perf = iter(perf_vals)
        boss = NS(mouse_handler=None, drag_resize_of_window=None, all_windows=())
        fdt = NS(get_boss=lambda: boss, remove_timer=lambda tid: None,
                 get_tab_being_dragged=lambda: (0, False), get_window_being_dragged=lambda: (0, False))
        with (mock.patch.dict(sys.modules, {"kitty.fast_data_types": fdt}),
              mock.patch.object(r.time, "monotonic", lambda: now[0]),
              mock.patch.object(r.time, "perf_counter", lambda: next(perf)),
              mock.patch.object(r.kittymux_timers, "add", side_effect=[21, 22, 23, 24, 25, 26]) as add,
              mock.patch("ctypes.CDLL") as libc,
              mock.patch.object(scan._RT, "interval", scan.SCAN_IDLE)):
            for i, tid in enumerate((21, 22, 23, 24, 25)):
                r.card_closed()
                now[0] += r.IDLE_TRIM_S
                r._idle_trim(tid)
                self.assertEqual(r._RT.trim_disabled, i == 4, f"round {i}")
            self.assertEqual(libc.return_value.malloc_trim.call_count, 5)
            add.reset_mock()
            r.card_closed()
            add.assert_not_called()

class Keys(unittest.TestCase):
    def test_a_key_puts_the_hover_card_away_and_always_arrives(self):
        rest, seen = scan.kittymux_rest, []
        fdt = NS(GLFW_FKEY_ENTER=1, GLFW_FKEY_KP_ENTER=2)
        for cancel in (lambda: seen.append("away"), lambda: 1 / 0):
            with (mock.patch.dict(sys.modules, {"kitty.fast_data_types": fdt, "kittymux_peek": NS(cancel=cancel)}),
                  mock.patch("kittymux_barsize._debug_exc") as noted):
                self.assertEqual(rest.keyboard(lambda boss, event: seen.append("key") or True)(None, NS(key=9)), True)
        self.assertEqual(seen, ["away", "key", "key"])
        noted.assert_called_once()


if __name__ == "__main__":
    unittest.main()
