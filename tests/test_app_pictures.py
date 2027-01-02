import sys
from pathlib import Path
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from kirx_app import fuzz, pictures, screen


class AppPictures(unittest.TestCase):
    def test_split_upload_placement_and_delete(self):
        tracker = pictures.Pictures()
        tracker.feed(b"\033_Ga=q,i=8;AAAA\033\\\033_Ga=t,i=7,m=1;AAAA\033\\\033_Gm=0;AAAA\033\\")
        self.assertFalse(tracker.info())
        for byte in b"\033[11;16H\033_Ga=p,i=7,p=1,c=48,r=1,q=2\033\\":
            tracker.feed(bytes([byte]))
        self.assertEqual(tracker.info(), dict(pictures=1, placements=[[16, 11, 48, 1]]))
        tracker.feed(b"\033_Ga=d,d=I,i=7,q=2\033\\")
        self.assertFalse(tracker.info())

    def test_automatic_dimensions_are_unknown(self):
        tracker = pictures.Pictures()
        tracker.feed(b"\033[1;1H\033_Ga=p,i=9,c=0,r=1;\033\\")
        self.assertEqual(tracker.info(), dict(pictures=1, placements=[]))

    def test_fallback_does_not_hide_neighbouring_changes(self):
        boxes = [[4, 1, 3, 1]]
        self.assertIsNone(fuzz.differences("海 ─── a", "海     a", boxes))
        self.assertEqual(fuzz.differences("海 ─── a", "海     b", boxes), ("redraw mismatch", [1]))
        self.assertEqual(screen.mask("text", 2, boxes), "text")
