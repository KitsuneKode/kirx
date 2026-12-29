"""Usage HUD regressions, importing the real system-Python module."""
import importlib.util
import json
import os
from types import SimpleNamespace
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python" / "collectors"))
spec = importlib.util.spec_from_file_location("mux_usage_test", ROOT / "python" / "kittymux_usagecollect.py")
usage = importlib.util.module_from_spec(spec)
with patch.dict(os.environ, KITTYMUX_HOME=str(ROOT)):
    spec.loader.exec_module(usage)


class UsageTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory(dir=ROOT / "tests")
        self.addCleanup(self.tmp.cleanup)
        state = Path(self.tmp.name)
        for key, value in (("STATE_DIR", state), ("CACHE", state / "cache.json"), ("LIVE", False)):
            p = patch.object(usage.C, key, value)
            p.start()
            self.addCleanup(p.stop)

    def test_sync_cache_persists_empty_failed_live_attempts_and_safe_errors(self):
        mod = SimpleNamespace(__name__="claude", collect=lambda: {
            "name": "claude", "rows": [{"label": "week", "text": "local rows"}]})
        calls = []

        def live(cached):
            if usage.C.live_fresh(cached):
                return cached
            calls.append(1)
            raise RuntimeError("fake credential must not appear")

        mod.live = live
        with patch.object(usage, "load_collectors", return_value=[mod]), \
                patch.object(usage.C, "LIVE", True), patch("time.time", return_value=1800000000.0) as clock:
            first = usage._publish(usage.collect(), live_enabled=True)
            self.assertEqual(first["live"]["claude"]["attempt_ts"], clock.return_value)
            self.assertNotIn("credential", json.dumps(first))
            clock.return_value += 61
            second = usage._publish(usage.collect(), live_enabled=True)
            self.assertEqual(second["live"], first["live"])
            self.assertEqual(len(calls), 1)
            clock.return_value += usage.C.LIVE_TTL
            usage._publish(usage.collect(), live_enabled=True)
            self.assertEqual(len(calls), 2)


if __name__ == "__main__":
    unittest.main()
