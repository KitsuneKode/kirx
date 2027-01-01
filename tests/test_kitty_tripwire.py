import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))

import kitty_tripwire as guard


class Tripwire(unittest.TestCase):
    def test_start_exit_and_reused_pid_do_not_change_an_existing_kitty(self):
        before = {"10:1": ["mykitty-10", 2], "12:2": ["mykitty-12", 3]}
        after = {"10:3": ["mykitty-10", 5], "14:1": ["mykitty-14", 2]}
        self.assertEqual(guard.changes(before, after), [])

    def test_same_count_overall_is_no_excuse_for_changing_two_running_kitties(self):
        before = {"10:1": ["mykitty-10", 2], "12:2": ["mykitty-12", 3]}
        after = {"10:1": ["mykitty-10", 3], "12:2": ["mykitty-12", 2]}
        changes = guard.changes(before, after)
        self.assertEqual(len(changes), 2)
        self.assertIn("mykitty-10", changes[0])
        self.assertIn("pid 10", changes[0])
        self.assertIn("2 -> 3", changes[0])
