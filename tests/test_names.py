"""Session names like Rex's: adjective-noun, fresh, safe as a file name and a kitty session name."""
import os
import random
import re
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "python"))
import kittymux_names as N  # noqa: E402


class SessionNames(unittest.TestCase):
    def test_a_name_is_two_plain_words(self):
        for _ in range(50):
            self.assertRegex(N.session_name(), r"^[a-z]+-[a-z]+$")

    def test_a_taken_name_is_not_given_again(self):
        rng = random.Random(1)
        first = N.session_name(rng=random.Random(1))
        self.assertNotEqual(N.session_name({first}, rng=random.Random(1)), first)

    def test_it_never_loops_when_everything_is_taken(self):
        everything = {f"{a}-{n}" for a in N.ADJECTIVES for n in N.NOUNS}
        name = N.session_name(everything, rng=random.Random(3))
        self.assertNotIn(name, everything)
        self.assertTrue(re.fullmatch(r"[a-z]+-[a-z]+-\d+", name))


if __name__ == "__main__":
    unittest.main()
