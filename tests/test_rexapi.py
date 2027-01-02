"""Which Rex control API revisions we speak, and what a person reads when there is none in common."""
from pathlib import Path
import re
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_rexapi as API  # noqa: E402


class Revisions(unittest.TestCase):
    def test_advice_names_the_side_to_update(self):
        # What Rex 1.1.0 really closed with when it was offered 77 to 200.
        recorded = b"no common API revision: server speaks 0 to 76, client needs 77 to 200; update the server"
        self.assertIn("no common revision", str(API.RevisionMismatch.told(recorded)))      # 0 to 76 does meet our range: no advice
        for low, high, advice in ((77, 99, "Update kirX."), (0, 19, "Update Rex there.")):
            err = API.RevisionMismatch.told(recorded.replace(b"0 to 76", b"%d to %d" % (low, high)))
            self.assertTrue(str(err).endswith(advice), err)
            self.assertLess(len(err.short), 40)
        for odd in (b"", b"server speaks x to y", b"server speaks " + b"9" * 400 + b" to 1"):
            self.assertIn("no common revision", str(API.RevisionMismatch.told(odd)))

    def test_undo_is_asked_for_in_the_words_of_the_revision(self):
        self.assertEqual(API.undoable(32, 60.0), {"undoable": True})
        self.assertEqual(API.undoable(33, 60.0), {"undoable_for_secs": 60})

    def test_both_clients_offer_the_same_range(self):
        rust = (ROOT / "native/rex-attach/src/control.rs").read_text()
        low, high = re.search(r"const API: [^=]*= (\d+)\.\.=(\d+);", rust).groups()
        self.assertEqual((int(low), int(high)), (API.API_MIN, API.API_MAX))

    def test_nothing_sends_the_old_field_by_itself(self):
        for path in (ROOT / "python").rglob("*.py"):
            if path.name != "kittymux_rexapi.py":
                self.assertNotRegex(path.read_text(), r'"undoable"\s*:', path.name)


if __name__ == "__main__":
    unittest.main()
