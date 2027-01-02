"""One frame for a typed letter (python/kittymux_letter.py): how long the frame waits for the letter, and for which panes."""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_letter as L


class Clock:
    def __init__(self):
        self.now = 0.0
        self.sleeps = 0

    def __call__(self):
        return self.now

    def sleep(self, seconds):
        self.now += seconds
        self.sleeps += 1


class SettleTest(unittest.TestCase):
    def setUp(self):
        L._S.slow.clear()
        L._S.window = 0
        self.addCleanup(L._S.slow.clear)

    def key(self, answers_after, window=7, hold=0.003):
        clock = Clock()
        L.pressed(window)
        got = L.settle(lambda: clock.now >= answers_after, hold, clock, clock.sleep)
        return got, clock.now

    def test_the_frame_waits_until_the_letter_is_in(self):
        got, waited = self.key(0.001)
        self.assertTrue(got)
        self.assertLess(waited, 0.001 + 2 * L.STEP_S)

    def test_it_never_waits_longer_than_kitty_holds_input_and_two_milliseconds(self):
        got, waited = self.key(1)
        self.assertFalse(got)
        self.assertLess(waited, 0.003 + L.ANSWER_S + 2 * L.STEP_S)

    def test_a_slow_program_is_left_alone_after_two_keys_and_asked_again_later(self):
        waited = [self.key(1)[1] > 0 for _ in range(60)]
        self.assertEqual(waited[:3], [True, True, False])
        self.assertLessEqual(sum(waited), 5)
        self.assertGreater(sum(waited[3:]), 0)

    def test_a_pane_that_answers_again_is_waited_for_again(self):
        for _ in range(3):
            self.key(1)
        while not self.key(0)[0]:
            pass
        self.assertTrue(self.key(0.001)[0])

    def test_one_slow_pane_does_not_change_another(self):
        for _ in range(5):
            self.key(1, window=1)
        self.assertTrue(self.key(0.001, window=2)[0])

    def test_without_a_key_nothing_waits(self):
        read = []
        self.assertFalse(L.settle(lambda: read.append(1), 0.003))
        self.assertEqual(read, [])

    def test_closed_panes_do_not_pile_up(self):
        for window in range(1, 400):
            self.key(1, window=window)
        self.assertLessEqual(len(L._S.slow), 65)


if __name__ == "__main__":
    unittest.main()
