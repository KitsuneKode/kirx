"""The session journal under load: many writers, slow disks, kills and an older kirX on the same file. Every write that flush() accepted must be there at the end.

KMX_JOURNAL_RECORDS=4000 python3 -m unittest tests.test_journal_stress    the long run (the default is short enough for every test run)
"""
import json
import os
from pathlib import Path
import random
import signal
import subprocess
import sys
import tempfile
import time
import unittest

import kmx_tmp  # noqa: F401

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_journal as J  # noqa: E402

OLD = "bc0e6dde"              # a release from before masking: its own reader, temp name and unmasked commands, the same lock file
WRITER = '''
import os, random, sys, time
sys.path.insert(0, sys.argv[1])
import kittymux_journal as J
state, ack, name, todo, seed, lock = sys.argv[2], sys.argv[3], sys.argv[4], int(sys.argv[5]), sys.argv[6], sys.argv[7]
J.RECORD_MAX = 10 ** 9
rnd = random.Random(seed)
real = os.replace
def slow(*a, **k):                                        # the moment a write is most exposed: the old file is read, the new one not yet in place
    time.sleep(rnd.choice([0, 0, 0.002, 0.02]) if rnd.random() > 0.01 else 0.4)
    return real(*a, **k)
os.replace = slow
if lock == "broken":
    J._lock = lambda *a: os.open(os.devnull, os.O_RDONLY)
done = len(open(ack).read().split()) if os.path.exists(ack) else 0
out = open(ack, "a")
while done < todo:
    batch = {f"claude:{name}-{i}": {"agent": "claude", "last": 1000 + i, "cwd": "/w", "argv": ["claude", "--token", "filler"]} for i in range(done, min(done + 5, todo))}
    while not J.flush(state, batch, 2000.0):
        time.sleep(rnd.random() * 0.01)                    # the scanner keeps a refused write and tries again
    out.write("".join(k + "\\n" for k in batch)); out.flush()
    done += len(batch)
'''


def run(directory, records, old_python=None, lock="real", kills=0, writers=8):
    """(accepted keys, keys in the file, kills that hit). A killed writer is started again and carries on after its last accepted record."""
    state, rnd = Path(directory, "state"), random.Random(7)
    state.mkdir(mode=0o700)
    script = Path(directory, "writer.py")
    script.write_text(WRITER)
    each = records // writers

    def start(n):
        code = old_python if old_python and n % 4 == 0 else str(ROOT / "python")
        return subprocess.Popen([sys.executable, str(script), code, str(state), f"{directory}/ack-{n}", f"w{n}", str(each), f"{n}-{rnd.random()}", lock])
    procs = {n: start(n) for n in range(writers)}
    hit, deadline = 0, time.monotonic() + 600
    try:
        while procs and time.monotonic() < deadline:
            time.sleep(0.03)
            J.load(str(state))                             # a reader that migrates while they write: the older kirX keeps storing unmasked commands
            for n in [n for n, p in procs.items() if p.poll() is not None]:
                if procs.pop(n).returncode == -signal.SIGKILL:
                    procs[n] = start(n)
            if hit < kills and procs:
                victim = rnd.choice(list(procs.values()))
                victim.send_signal(signal.SIGKILL)
                hit += 1
    finally:
        for p in procs.values():
            p.kill()
            p.wait()
    accepted = {k for f in Path(directory).glob("ack-*") for k in f.read_text().split()}
    return accepted, set(J.load(str(state))), hit


class StressTests(unittest.TestCase):
    records = int(os.environ.get("KMX_JOURNAL_RECORDS", "400"))

    def check(self, **kw):
        with tempfile.TemporaryDirectory() as d:
            accepted, kept, hit = run(d, self.records, **kw)
            self.assertEqual(len(accepted), self.records // 8 * 8)
            self.assertEqual(accepted - kept, set())
            state = Path(d, "state")
            self.assertTrue(J.flush(str(state), {}, 2000.0))
            left = {p.name for p in state.iterdir()} - ({os.path.basename(J.copy_path(""))} if "old_python" in kw else set())      # the file before masking, kept a day
            self.assertEqual(left, {"agent-sessions.json", "agent-sessions.lock"})      # nothing a killed writer left
            self.assertNotIn("filler", (state / "agent-sessions.json").read_text())
            return hit

    def setUp(self):
        limit = J.RECORD_MAX
        J.RECORD_MAX = 10 ** 9                             # retention is not what is measured here
        self.addCleanup(setattr, J, "RECORD_MAX", limit)

    def test_no_accepted_record_is_lost_when_writers_are_slow_and_killed(self):
        self.assertGreater(self.check(kills=max(8, self.records // 40)), 0)

    def test_an_older_kirx_writing_the_same_file_loses_nothing_either(self):
        with tempfile.TemporaryDirectory() as old:
            for name in ("kittymux_journal.py",):
                got = subprocess.run(["git", "-C", str(ROOT), "show", f"{OLD}:python/{name}"], capture_output=True)
                if got.returncode:
                    self.skipTest("the older release is not in this clone")
                Path(old, name).write_bytes(got.stdout)
            self.check(old_python=old, kills=8)

    def test_control_without_the_lock_records_are_lost(self):
        with tempfile.TemporaryDirectory() as d:
            accepted, kept, _ = run(d, self.records, lock="broken")
            self.assertGreater(len(accepted - kept), 0)
            json.loads(Path(d, "state", "agent-sessions.json").read_text())


if __name__ == "__main__":
    unittest.main()
