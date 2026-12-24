"""Usage HUD regressions, importing the real system-Python module."""
import importlib.util
import json
import os
import time
import threading
from datetime import datetime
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
        for key, value in (("STATE_DIR", state), ("CACHE", state / "cache.json"),
                           ("HIST", state / "history.json"), ("LIVE", False)):
            p = patch.object(usage.C, key, value)
            p.start()
            self.addCleanup(p.stop)

    def test_history_records_exact_dated_daily_counters_not_display_text(self):
        providers = [
            {"name": "claude", "rows": [{"label": "week", "text": "9.9M tok"}],
             "daily": {"day": "2026-03-09", "claude_fresh": 1234}},
            {"name": "devin", "rows": [{"label": "today", "text": "1 sess · 2k tok"}],
             "daily": {"day": "2026-03-09", "devin_tok": 2345}}]
        mods = [SimpleNamespace(__name__=p["name"], collect=lambda p=p: p) for p in providers]
        with patch.object(usage, "load_collectors", return_value=mods):
            usage.get_data(True)
        hist = json.loads(usage.C.HIST.read_text())
        self.assertEqual(hist["2026-03-09"]["burn"], 3579)
        self.assertEqual(hist["2026-03-09"]["claude_fresh"], 1234)
        self.assertEqual(hist["2026-03-09"]["devin_tok"], 2345)
        providers[0]["daily"]["claude_fresh"] = 0
        with patch.object(usage, "load_collectors", return_value=mods[:1]):
            usage.get_data(True)
        self.assertEqual(json.loads(usage.C.HIST.read_text())["2026-03-09"]["burn"], 2345)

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
            first = usage.get_data(True)
            self.assertEqual(first["live"]["claude"]["attempt_ts"], clock.return_value)
            self.assertNotIn("credential", json.dumps(first))
            clock.return_value += 61
            second = usage.get_data(False)
            self.assertEqual(second["live"], first["live"])
            self.assertEqual(len(calls), 1)
            clock.return_value += usage.C.LIVE_TTL
            usage.get_data(True)
            self.assertEqual(len(calls), 2)

if __name__ == "__main__":
    unittest.main()
