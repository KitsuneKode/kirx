"""One frame for a typed letter (python/kittymux_letter.py): how long the frame waits for the letter, and for which panes."""
import os
import sys
import types
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_letter as L


class Terminal:
    """kitty's main thread with one pane that echoes `after` seconds: read in by kitty `hold` seconds after it came."""

    def __init__(self, after, hold=0.003, gone=None, noise=False):
        self.now, self.after, self.hold, self.gone, self.noise, self.reads = 0.0, after, hold, gone, noise, 0

    def clock(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds

    def read(self):
        self.reads += 1
        return self.noise                               # True: another pane wrote something

    def show(self, _window):
        if self.gone is not None and self.now >= self.gone:
            return None
        return "a letter" if self.now >= self.after + self.hold else ""

    def key(self, window=7, frame=0.0):
        """Press, draw, and draw again when the answer is there or much later. Returns how long the first frame was held."""
        self.now = 0.0
        L.pressed(self.show, window, self.clock)
        L.settle(self.read, self.show, self.hold, self.clock, self.sleep)
        held = self.now
        self.now = max(held, self.after + self.hold) + frame
        L.settle(self.read, self.show, self.hold, self.clock, self.sleep)
        return held


class SettleTest(unittest.TestCase):
    def setUp(self):
        L._S.slow.clear()
        L._S.key = L._S.asked = None
        self.addCleanup(L._S.slow.clear)

    def test_the_frame_waits_for_the_letter_and_never_longer_than_two_milliseconds(self):
        for hold in (0, 0.003, 0.015, 1):               # input_delay is kitty's own wait: it does not draw a pane with held input
            for after in (0, 0.0005, 0.0015, 1):
                with self.subTest(hold=hold, after=after):
                    self.setUp()
                    held = Terminal(after, hold).key()
                    self.assertLess(held, L.ANSWER_S + 1.5 * L.STEP_S)
                    self.assertGreaterEqual(held, min(after + hold, L.ANSWER_S))

    def test_an_answer_that_kitty_still_holds_is_an_answer(self):
        for _ in range(10):
            self.assertGreater(Terminal(0.001, 0.015).key(), 0)
        self.assertEqual(L._S.slow, {})

    def test_an_answer_that_was_seen_counts_however_long_the_frame_takes(self):
        for _ in range(10):
            self.assertGreater(Terminal(0.0003, 0).key(frame=0.03), 0)

    def test_what_is_held_is_looked_at_last(self):
        """kitty knows of held input from the last read: a wait after it would draw the old frame."""
        calls = []
        t = Terminal(1)
        L.pressed(t.show, 7, t.clock)
        L.settle(lambda: calls.append("read"), t.show, 0, t.clock, lambda s: (calls.append("sleep"), t.sleep(s)))
        self.assertEqual(calls[-1], "read")

    def test_what_another_pane_writes_is_not_the_answer(self):
        self.assertGreaterEqual(Terminal(0.0012, 0, noise=True).key(), 0.0012)
        for _ in range(3):
            held = Terminal(1, noise=True).key()
        self.assertEqual(held, 0)                       # and it does not make a slow pane a fast one

    def test_a_pane_that_closed_is_not_waited_for(self):
        t = Terminal(1, gone=0.0005)
        self.assertLess(t.key(), 0.0005 + 1.5 * L.STEP_S)
        self.assertEqual(L._S.slow, {})

    def test_a_slow_program_is_left_alone_after_two_keys_and_asked_again_later(self):
        waited = [Terminal(1).key() > 0 for _ in range(60)]
        self.assertEqual(waited[:3], [True, True, False])
        self.assertLessEqual(sum(waited), 5)
        self.assertGreater(sum(waited[3:]), 0)

    def test_a_pane_that_answers_again_is_waited_for_again(self):
        for _ in range(3):
            Terminal(1).key()
        for _ in range(L.ASK_AGAIN):
            Terminal(0.001).key()
        self.assertGreater(Terminal(0.001).key(), 0)

    def test_one_slow_pane_does_not_change_another(self):
        for _ in range(5):
            Terminal(1).key(window=1)
        self.assertGreater(Terminal(0.001).key(window=2), 0)

    def test_without_a_key_nothing_waits(self):
        t = Terminal(1)
        L.settle(t.read, t.show, 0.003, t.clock, t.sleep)
        self.assertEqual((t.reads, t.now), (0, 0))

    def test_closed_panes_do_not_pile_up(self):
        for window in range(1, 400):
            Terminal(1).key(window=window)
        self.assertLessEqual(len(L._S.slow), 65)

    def test_warm_card_waits_for_first_frame_and_stops_once_ready(self):
        now = [0.0]
        layer = types.SimpleNamespace(size=None)
        overlay = types.SimpleNamespace(destroyed=False, _kirx_layer=layer)
        def read():
            if now[0] >= 0.008:
                layer.size = [330, 400, 100]
        def sleep(s):
            now[0] += s
        L.wait_card(overlay, clock=lambda: now[0])
        L.settle_card(read, clock=lambda: now[0], sleep=sleep)
        self.assertIsNotNone(layer.size)
        self.assertLess(now[0], 0.012)
        before = now[0]
        L.settle_card(read, clock=lambda: now[0], sleep=sleep)
        self.assertEqual(now[0], before, "waits at most once per warm card")

    def test_warm_card_stops_holding_after_two_slow_or_dead_openings_and_probes_later(self):
        L._S.card_missed = 0
        self.addCleanup(setattr, L._S, "card_missed", 0)

        def run_once(ready_at):
            now = [0.0]
            layer = types.SimpleNamespace(size=None, floats=True)
            overlay = types.SimpleNamespace(destroyed=False, _kirx_layer=layer)
            def read():
                if ready_at is not None and now[0] >= ready_at:
                    layer.size = [330, 400, 100]
            L.wait_card(overlay, clock=lambda: now[0])
            L.settle_card(read, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
            return now[0]

        waited = [run_once(None) > 0 for _ in range(L.ASK_AGAIN + 4)]
        self.assertEqual(waited[:3], [True, True, False], "must stop holding after 2 misses")
        self.assertLessEqual(sum(waited), 3)
        self.assertTrue(any(waited[3:]), "probes again after ASK_AGAIN openings")
        # Once fast again, holding resumes immediately.
        L._S.card_missed = L.ASK_AGAIN
        self.assertGreater(run_once(0.005), 0)
        self.assertEqual(L._S.card_missed, 0)
        self.assertGreater(run_once(0.005), 0)

    def test_warm_card_stops_waiting_immediately_on_text_fallback(self):
        L._S.card_missed = 0
        self.addCleanup(setattr, L._S, "card_missed", 0)
        now = [0.0]
        layer = types.SimpleNamespace(size=None, floats=True)
        overlay = types.SimpleNamespace(destroyed=False, _kirx_layer=layer)
        def read():
            if now[0] >= 0.002:
                layer.floats = False
        L.wait_card(overlay, clock=lambda: now[0])
        L.settle_card(read, clock=lambda: now[0], sleep=lambda s: now.__setitem__(0, now[0] + s))
        self.assertLess(now[0], 0.005)
        self.assertEqual(L._S.card_missed, 0)


class HookTest(unittest.TestCase):
    """kitty's own method in place of ours would be a frame more for every letter, and nobody would see why."""

    def test_every_load_of_the_tab_bar_puts_the_hook_on(self):
        with open(os.path.join(os.path.dirname(L.__file__), "tab_bar.py"), encoding="utf-8") as f:
            text = f.read()
        install = text.index('"kittymux_letter"):\n        __import__(name).install()')
        self.assertGreater(install, text.index("kittymux_reload.reload_all()"))
        self.assertLess(install, text.index("pending = getattr"))       # before what depends on the sidebar's picture

    def test_only_keys_the_program_gets_count_and_a_fault_drops_none(self):
        import kittymux_rest
        seen = []
        fdt = types.SimpleNamespace(GLFW_FKEY_ENTER=1, GLFW_FKEY_KP_ENTER=2)
        letter = types.SimpleNamespace(key_pressed=lambda boss, event: seen.append(event.key) or 1 / 0)
        with patch.dict(sys.modules, {"kitty.fast_data_types": fdt, "kittymux_letter": letter}):
            for used in (True, False):
                key = kittymux_rest.keyboard(lambda boss, event, used=used: used)
                self.assertIs(key(None, types.SimpleNamespace(key=9 + used)), used)
        self.assertEqual(seen, [9])


if __name__ == "__main__":
    unittest.main()
