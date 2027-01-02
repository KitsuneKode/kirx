"""Private test processes only. The gate must see even a detached waiting helper."""
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).parent))
import bench_rest as bench


class Accounting(unittest.TestCase):
    def setUp(self):
        self.proc = Path(self.enterContext(tempfile.TemporaryDirectory()))

    def process(self, pid, private, pss, *threads):
        root = self.proc / str(pid)
        root.mkdir()
        for tid, children in enumerate(threads, pid):
            task = root / "task" / str(tid)
            task.mkdir(parents=True)
            (task / "children").write_text(children)
        (root / "smaps_rollup").write_text(
            f"range\nPrivate_Dirty: {private} kB\nSwap: 4 kB\nPss: {pss} kB\nSwapPss: 2 kB\n")

    def test_worker_thread_child_and_grandchild_count_once(self):
        self.process(10, 100, 110, "20", "30")
        self.process(20, 80, 90, "40")
        self.process(30, 60, 70, "40 50")  # a repeat and a process that ended
        self.process(40, 40, 50, "")
        self.assertEqual(bench.tree_memory(10, self.proc), (296, 328))

    def test_missing_host_is_a_failed_measurement(self):
        with self.assertRaises(FileNotFoundError):
            bench.tree_memory(10, self.proc)
