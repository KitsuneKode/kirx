import json
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).parent
sys.path.insert(0, str(HERE.parent / "python"))
import kittymux_meters as M
import kittymux_pages as pages


def sample():
    return dict(json.loads((HERE / "fixtures/usage-page.json").read_text()), ts=100000)


class UsagePage(unittest.TestCase):
    def test_pace(self):
        self.assertEqual(M.pace(78, 7800, 18000), ("warm", 7800 / 18000, 10200 * 22 / 78))
        self.assertEqual(M.pace(50, 1800, 3600), ("calm", .5, None))
        self.assertEqual(M.pace(80, 10800, 18000), ("hot", .6, 1800))
        self.assertEqual(M.pace(99, 60, 18000)[0], "calm")
        self.assertEqual(M.pace(100, None, None), ("hot", None, None))
        for reset, window in ((None, 18000), (100, None), (0, 100), (200, 100), (100, 100)):
            self.assertEqual(M.pace(40, reset, window), ("muted", None, None))

    def test_grouping(self):
        data = sample()
        for n in (1, 2, 5):
            accounts = data["providers"][0]["accounts"] = (sample()["providers"][0]["accounts"] * 3)[:n]
            rows = pages.usage(data, now=data["ts"], opened={"claude"})
            heads = [r for r in rows if r["usage"] == "provider"]
            self.assertEqual([r["title"] for r in heads], ["Claude Code", "Codex", "Cursor"])
            self.assertEqual(len(heads[0]["minis"]), n)
            self.assertEqual(heads[0]["right"], "Out in 48m")
            self.assertEqual(heads[1]["right"], "72% left")
            self.assertEqual(len([r for r in rows if r["usage"] == "limit"]), 2 * len(accounts))
        rows = pages.usage(sample(), now=100000)
        self.assertEqual(rows[0]["headline"], ("Claude Code Personal runs out in about 48m", "Claude Code Work has 77% left."))

    def test_single_shared_account_does_not_repeat_its_plan_as_a_label(self):
        import kittymux_usagebridge as bridge
        account = {"plan": "Plus", "checkedAt": 100000000,
                   "windows": [{"label": "5 hours", "used": 12, "resetsAt": 112900000, "durationMins": 300}]}
        data = {"cachedAt": 100000000, "providers": [{"driver": "codex", "accounts": [account]}]}
        rows = pages.usage(bridge.adapt(data, now=100000), now=100000)
        self.assertEqual([r["usage"] for r in rows], ["provider", "limit"])
        self.assertEqual(rows[0]["detail"], "Plus")
        self.assertEqual(rows[0]["headline"][0], "Codex has 88% left")

    def test_age_unknown_duration_expired_and_used_up(self):
        data = sample()
        account = data["providers"][0]["accounts"][0]
        account["sample_ts"] = data["ts"] - 7200
        rows = pages.usage(data, now=data["ts"], opened={"claude"})
        self.assertIn("2h ago", str(rows[0]["right"]))
        self.assertIsNone(rows[2]["marker"])
        del account["sample_ts"]
        row = account["rows"][0]
        del row["window_s"]
        self.assertIsNone(pages.usage(data, now=100000, opened={"claude"})[2]["marker"])
        row["pct"] = 100
        self.assertEqual(pages.usage(data, now=100000)[0]["right"], "Back in 2h 10m")
        self.assertNotIn("0% left", [r["right"] for r in pages.usage(data, now=108000, opened={"claude"})])
        del row["rem_s"]
        self.assertEqual(pages.usage(data, now=100000)[0]["right"], "Used up")

    def test_narrow_text_keeps_the_value_and_countdown(self):
        import kittymux_palette as P
        import kittymux_theme as T
        import kittymux_ui as U
        data = sample()
        data["providers"][0]["accounts"][0]["rows"][0].update(pct=100, rem_s=2520)
        rows = pages.usage(data, now=100000)
        kit = U.Kit(T.from_colors({}))
        text = ["".join(s.text for s in P._row(kit, it, False, 30)) for it in rows]
        self.assertIn("0% left", text[2])
        self.assertIn("42m", text[0])

    def test_private_labels(self):
        data = sample()
        a, b = data["providers"][0]["accounts"]
        a.update(label="設計室" * 100 + "@example.invalid", plan="個人")
        b.update(label="", plan="test@example.invalid")
        rows = pages.usage(data, now=100000, opened={"claude"})
        self.assertNotIn("@", str(rows))
        self.assertEqual([r["title"] for r in rows if r["usage"] == "account"], ["個人", "Account 2"])
        a["label"] = "研究" * 100
        self.assertTrue(pages.usage(data, now=100000, opened={"claude"})[1]["title"].startswith("研究"))


class FolderAccounts(unittest.TestCase):
    def test_real_local_collection_uses_distinct_config_folders(self):
        import os
        import tempfile
        from unittest.mock import patch
        import kittymux_usagecollect as collector
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            default = home / ".codex"
            other = home / "other"
            for root, used in ((default, 15), (other, 55)):
                sessions = root / "sessions"
                sessions.mkdir(parents=True)
                event = {"payload": {"rate_limits": {"primary": {"used_percent": used}}}}
                (sessions / "rollout-sample.jsonl").write_text(json.dumps(event))
            (home / "linked").symlink_to(other)
            (home / "usage-accounts.json").write_text(json.dumps({
                "codex": [{"dir": "~/.codex", "label": "Personal"}, {"dir": "~/linked", "label": "Work"}]}))
            env = {"CODEX_HOME": str(other), "CLAUDE_CONFIG_DIR": str(home / "second")}
            with patch.dict(os.environ, env, clear=True), patch.object(collector.C, "HOME", home), \
                    patch.object(collector.C, "STATE_DIR", home), patch.object(collector.C, "LIVE", False):
                mod = next(m for m in collector.load_collectors() if m.__name__ == "codex")
                with patch.object(collector, "load_collectors", return_value=[mod]):
                    result = collector.collect()
                self.assertEqual(len(collector._folders("claude")), 2)
            self.assertNotIn(str(home), str(result))
            accounts = list(M.accounts(result["providers"][0]))
            self.assertEqual([(label, a["rows"][0]["pct"]) for a, label, plan in accounts],
                             [("Personal", 15), ("Work", 55)])


class UsagePixels(unittest.TestCase):
    def test_changes_keep_the_same_hit_bands_and_card_bounds(self):
        try:
            import kittymux_cardpx as CP
            import kittymux_theme as theme
        except (ImportError, ValueError):
            self.skipTest("pixel dependencies unavailable")
        for scale, width in ((1, 360), (1, 780), (1.33, 780)):
            bounds = []
            for pct in (0, 1, 75, 99, 100):
                data = sample()
                data["providers"][0]["accounts"][0]["rows"][0]["pct"] = pct
                rows = pages.usage(data, now=100000, opened={"claude"})
                card = CP.render(rows, "", 0, 0, theme.from_colors({}), width, 1100, scale)
                bounds.append((card.x, card.y, card.width, card.height, card.hits))
            self.assertEqual(len(set(bounds)), 1)


class UsageMotion(unittest.TestCase):
    def test_keyboard_reduced_motion_and_final_frame_are_quiet(self):
        from unittest.mock import MagicMock, patch
        import kittymux_usagecard as reader
        card = MagicMock(px=True)
        usage = reader.Usage(card, "", HERE)
        usage.opened = {"claude"}
        usage.fold("claude", False)
        self.assertIsNone(usage.frame())
        with patch.dict(reader.os.environ, REDUCE_MOTION="1"):
            usage.fold("claude", True)
            self.assertIsNone(usage.frame())
        card.asyncio_loop.call_later.assert_not_called()
        try:
            import kittymux_usagepx as ux
        except (ImportError, ValueError):
            self.skipTest("pixel dependencies unavailable")
        with patch.dict(reader.os.environ, REDUCE_MOTION="0"), patch.object(reader.time, "monotonic", return_value=10) as clock:
            usage.fold("claude", True)
            self.assertEqual(usage.frame(), ("claude", 0, True))
            usage.frame()
            card.asyncio_loop.call_later.assert_called_once()
            clock.return_value += ux.CLOSE + .01
            self.assertIsNone(usage.frame())
            self.assertIsNone(usage.tick)
            card._relist.assert_called_once()

    def test_a_slow_reader_finishes_and_stops_scheduling(self):
        from unittest.mock import MagicMock, patch
        import kittymux_usagecard as reader
        try:
            import kittymux_usagepx
        except (ImportError, ValueError):
            self.skipTest("pixel dependencies unavailable")
        card = MagicMock(px=True, items=pages.usage(sample(), now=100000))
        usage = reader.Usage(card, "", HERE)
        with patch.dict(reader.os.environ, REDUCE_MOTION="0"), patch.object(reader.time, "monotonic", return_value=10) as clock:
            usage.reset(True)
            self.assertIsNotNone(usage.frame())
            clock.return_value += reader.MAX_FRAME_GAP + .01
            self.assertIsNone(usage.frame())
            self.assertIsNone(usage.tick)
            self.assertTrue(usage.slow)
            card.asyncio_loop.call_later.assert_called_once()

    def test_reopening_does_not_recompute_the_marker(self):
        from unittest.mock import MagicMock, patch
        import kittymux_usagecard as reader
        usage = reader.Usage(MagicMock(px=True), "", HERE)
        data = sample()
        with patch.object(reader.time, "time", return_value=100000) as clock:
            initial = usage.items(data)
            clock.return_value += 45
            usage.fold("claude", False)
            self.assertEqual(len(usage.items(data)), 3)
            usage.fold("claude", False)
            self.assertEqual(initial, usage.items(data))
            self.assertNotEqual(initial, usage.items(sample()))

    def test_rolls_only_changed_values_from_the_same_account(self):
        data = sample()
        before = pages.usage(data, now=100000)
        self.assertFalse(pages.changed_values(before, pages.usage(data, now=100000)))
        data["providers"][0]["accounts"][0]["rows"][0]["pct"] += 1
        rows = pages.usage(data, now=100000)
        self.assertTrue(pages.changed_values(before, rows))
        self.assertEqual([r["previous"] for r in rows if "previous" in r], ["22% left"])
