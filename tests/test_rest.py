"""The scanner's idle contract, without wall-clock assertions."""
import os
import sys
from types import SimpleNamespace as NS
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(__file__))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))

import kittymux_scan as scan
from test_scan import ScanBase, FakeWindow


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
        self.assertGreaterEqual(scan._RT.interval, 4)
        self.assertLess(scan._RT.interval, 6)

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

    def test_no_trim_when_busy_changed_or_too_small(self):
        r = self.r
        boss = NS(all_windows=[])
        with (mock.patch.object(r, "activity", return_value=1) as io,
              mock.patch.object(r, "blocked", return_value=False) as blocked,
              mock.patch.object(r, "launch") as launch):
            r.request()
            r.maintain(boss, 20)
            io.return_value = 2
            r.maintain(boss, 25)
            blocked.return_value = True
            r.maintain(boss, 30)
            launch.assert_not_called()
            blocked.return_value = False
            r.maintain(boss, 35)
            r.maintain(boss, 40)
            launch.assert_called_once()
            self.assertFalse(r.worth(1 << 20, 100 << 20))
            self.assertTrue(r.worth(22 << 20, 100 << 20))
            r._RT.resident = 100 << 20
            self.assertFalse(r.worth(22 << 20, 101 << 20))

    def test_unsupported_allocator_and_last_moment_output_do_not_trim(self):
        r = self.r
        with mock.patch.object(r.ct, "CDLL", return_value=object()):
            r.release(1)
        self.assertFalse(r._RT.supported)
        libc = mock.Mock()
        libc.mallinfo2.return_value = NS(fordblks=16 << 20)
        r._RT.pending = False
        with (mock.patch.object(r.ct, "CDLL", return_value=libc),
              mock.patch.object(r, "resident", return_value=90 << 20),
              mock.patch.object(r, "activity", return_value=2)):
            r.release(1)
            self.assertTrue(r._RT.pending)
            libc.malloc_trim.assert_not_called()
            r.release(2)
            libc.malloc_trim.assert_called_once_with(0)

    def test_output_is_coalesced_without_stealing_kittys_unread_marker(self):
        r = self.r
        w = NS(screen=NS(track_activity=False), title="Shell")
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
