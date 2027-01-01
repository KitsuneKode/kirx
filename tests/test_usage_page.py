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

    def test_forecast_advances_from_the_sample_even_when_read_later(self):
        data = sample()
        account = data["providers"][0]["accounts"][0]
        account.update(sample_ts=100000, collected_at=100600)
        # At the sample 80% had been used in the first 2h. 30m remained
        # at that pace. Ten minutes later collection sees 2h50 to reset.
        account["rows"][0].update(pct=80, rem_s=10200)
        rows = pages.usage(data, now=100900)
        self.assertEqual(rows[2]["end"], 900)
        self.assertEqual(rows[2]["marker"], 9900/18000)
        self.assertEqual(rows[2]["tone"], "hot")
        self.assertEqual(rows[0]["right"], "Out in 15m")
        later = pages.usage(data, now=102000)
        self.assertIsNone(later[2]["end"])
        self.assertIn("ago", later[2]["detail"])
        self.assertNotEqual(later[2]["forecast"], "Used up")

    def test_sample_before_start_or_future_has_no_prediction(self):
        data = sample()
        account = data["providers"][0]["accounts"][0]
        account["rows"][0].update(pct=50, rem_s=17900)
        for stamp in (99800, 100200, None):
            account["sample_ts"] = stamp
            limit = pages.usage(data, now=100000)[2]
            self.assertIsNone(limit["marker"])
            self.assertIsNone(limit["end"])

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


class ReviewCases(unittest.TestCase):
    def page(self, *limits, now=100000, **attributes):
        account = dict(rows=[dict(label="5h", pct=u, rem_s=r, window_s=w) for u, r, w in limits], **attributes)
        return pages.usage({"ts": 100000, "providers": [{"name": "codex", **account}]}, now=now)

    def test_only_old_data_names_the_last_known_balance_in_the_past(self):
        for age, text in ((3540, "59m ago"), (259200, "3d ago")):
            with self.subTest(age=age):
                now = 1000000
                account = dict(name="codex", sample_ts=now-age, collected_at=now,
                               rows=[dict(label="wk", pct=39, rem_s=60480, window_s=604800)])
                rows = pages.usage({"ts": now, "providers": [account]}, now=now)
                self.assertEqual(rows[0]["headline"], ("Codex had 61% left", text + ". No forecast from old data."))
                self.assertEqual(rows[0]["footer"], "Last sample " + text)
                self.assertEqual(rows[1]["forecast"], "")
                self.assertIsNone(rows[1]["marker"])

    def test_footer_uses_the_newest_observation_instead_of_file_age(self):
        data = sample()
        data["providers"] = data["providers"][:1]
        personal, work = data["providers"][0]["accounts"]
        personal["sample_ts"] = 100000 - 3540
        work["sample_ts"] = 100000 - 720
        head = pages.usage(data, now=100000)[0]
        self.assertEqual(head["footer"], "Last sample 12m ago")
        self.assertIn("Claude Code Work", head["headline"][0])
        personal["sample_ts"] = work["sample_ts"] = None
        head = pages.usage(data, now=100000)[0]
        self.assertNotIn("just now", head["footer"])
        self.assertIn("time unknown", head["footer"])

    def test_ages_and_forecast_cutoffs(self):
        for seconds in (299, 300, 720, 900, 901):
            with self.subTest(seconds=seconds):
                head, row = self.page((50, 10800, 18000), sample_ts=100000-seconds)
                self.assertEqual(bool(row["age"]), seconds >= 300)
                self.assertEqual(row["end"], 7200-2*seconds if seconds <= 900 else None)
                if seconds == 720:
                    self.assertIn("12m ago", row["detail"])
                if seconds > 900:
                    self.assertIsNone(row["marker"])
                    self.assertNotIn("runs out", str(head["headline"]))

    def test_overage_beats_all_other_limits_and_survives_the_bridge(self):
        import kittymux_usagebridge as bridge
        for used in (100.4, 105):
            for rows in (self.page((used, 7200, 18000), (20, 302400, 604800)),
                         pages.usage(bridge.adapt({"cachedAt": 100000000, "providers": [
                             {"driver": "codex", "accounts": [{"checkedAt": 100000000, "windows": [
                                 {"label": "5h", "used": used, "resetsAt": 107200000, "durationMins": 300}]}]}]},
                             now=100000), now=100000)):
                self.assertIn("is used up", rows[0]["headline"][0])
                self.assertEqual(rows[1]["right"], "0% left")
            self.assertEqual(M.pace(used, 7200, 18000)[0], "hot")

    def test_require_enough_history(self):
        for used, elapsed, window in ((1, 1, 18000), (0, 1, 18000), (4, 899, 18000),
                                      (4, 599, 3600), (2, 1800, 18000), (4, 1200, 604800)):
            with self.subTest(used=used, elapsed=elapsed):
                head, row = self.page((used, window-elapsed, window))
                self.assertEqual((row["tone"], row["marker"], row["forecast"]), ("muted", None, ""))
                self.assertIn("Resets in", row["detail"])
        self.assertEqual(M.pace(3, 17100, 18000)[0], "calm")
        self.assertEqual(M.pace(3, 3000, 3600)[0], "calm")

    def test_rank_unknown_windows_by_urgency_and_never_suggest_less(self):
        head = self.page((98, 14000, None), (50, 362880, 604800))[0]
        self.assertIn("2% left", head["headline"][0])
        head = self.page((5, 14000, None), (97, 300, 18000))[0]
        self.assertIn("3% left", head["headline"][0])
        data = sample()
        data["providers"] = data["providers"][:1]
        a, b = data["providers"][0]["accounts"]
        a["rows"] = [dict(label="5h", pct=40, window_s=18000, rem_s=12000)]
        b["rows"] = [dict(label="5h", pct=80, window_s=18000, rem_s=900)]
        self.assertNotIn("20% left", pages.usage(data, now=100000)[0]["headline"][1])

    def test_expired_live_rows_never_show_a_balance(self):
        for seconds in (0, -90):
            rows = [dict(label="5h", pct=97, rem_s=seconds)]
            data = {"ts": 100000, "providers": [dict(name="claude", rows=rows)],
                    "live": {"claude": {"ts": 100000, "rows": rows}}}
            head, row = pages.usage(data, now=100000)
            self.assertEqual((row["detail"], row["right"]), ("Reset passed", "Awaiting sample"))
            self.assertNotIn("3% left", str(head))

    def test_duplicate_account_names_keep_stable_numbers(self):
        for field in ("label", "plan"):
            data = sample()
            for a in data["providers"][0]["accounts"]:
                a["label"] = ""
                a[field] = "Work"
            rows = pages.usage(data, now=100000)
            self.assertEqual([r["title"] for r in rows if r["usage"] == "account"], ["Work 1", "Work 2"])
            self.assertIn("Work 1", rows[0]["headline"][0])
            self.assertIn("Work 2", rows[0]["headline"][1])

    def test_clean_labels_before_printing_or_truncation(self):
        for address in ("a@b.invalid", "a%40b.invalid", "a＠b.invalid", "a﹫b.invalid"):
            with self.subTest(address=address):
                self.assertEqual(M.display_name(address), "")
        label = M.display_name("\ud800研\u202e究\u2066室")
        self.assertEqual(label.encode(), "研究室".encode())

    def test_average_is_described_as_an_average(self):
        first, second = self.page((10, 9000, 18000))[0]["headline"]
        self.assertIn("average pace so far", second)
        self.assertIn("average", self.page((78, 7800, 18000))[1]["forecast"])

    def test_open_rows_each_show_keyboard_selection(self):
        try:
            import kittymux_cardpx as CP
            import kittymux_theme as theme
        except (ImportError, ValueError):
            self.skipTest("pixel dependencies unavailable")
        rows = pages.usage(sample(), now=100000, opened={"claude"})
        frames = {CP.render(rows, "", index, 0, theme.from_colors({}), 1240, 900, 1).png for index in range(7)}
        self.assertEqual(len(frames), 7)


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
        usage.opened = {"claude"}
        usage.fold("claude", True)
        self.assertFalse(usage.opened)
        self.assertIsNone(usage.frame())
        card.asyncio_loop.call_later.assert_not_called()

    def test_pointer_reveals_the_final_bars_without_an_intermediate_frame(self):
        from unittest.mock import MagicMock
        import kittymux_usagecard as reader
        card = MagicMock(px=True)
        usage = reader.Usage(card, "", HERE)
        usage.opened = set()
        usage.reset(True)
        self.assertIsNone(usage.frame())
        usage.fold("claude", True)
        self.assertEqual(usage.opened, {"claude"})
        self.assertIsNone(usage.frame())
        card._rebuild.assert_called_once()
        card.asyncio_loop.call_later.assert_not_called()

    def test_only_a_changed_value_uses_a_small_frame_patch(self):
        from unittest.mock import MagicMock, patch
        import kittymux_usagecard as reader
        try:
            import kittymux_cardpx as CP
            import kittymux_theme as T
        except (ImportError, ValueError):
            self.skipTest("pixel dependencies unavailable")
        card = MagicMock(px=True, pressed=None, items=pages.usage(sample(), now=100000, opened={"claude"}))
        usage = reader.Usage(card, "", HERE)
        usage.opened = set()
        with patch.dict(reader.os.environ, REDUCE_MOTION="0"), patch.object(reader.time, "monotonic", return_value=10) as clock:
            usage.reset(True)
            card.items[2]["previous"] = "23% left"
            usage.animate()
            motion = usage.frame()
            self.assertIsNotNone(motion)
            pal = T.from_colors({})
            args = card.items, "", 0, 0, pal, 1240, 900, 1
            first, final = CP.render(*args, usage_motion=motion), CP.render(*args)
            self.assertEqual(first[1:], final[1:])
            self.assertNotEqual(first.png, final.png)
            usage.presented()
            card.asyncio_loop.call_later.assert_called_once()
            self.assertEqual(len(motion.bands), 1)
            clock.return_value += .025
            usage.next_frame()
            self.assertTrue(usage.patch())
            packet = card.write.call_args.args[0]
            self.assertIn("a=f", packet)
            self.assertNotIn("a=T", packet)
            self.assertEqual(packet.count("r=1,"), 1)
            clock.return_value += reader.MAX_FRAME_GAP + .01
            usage.next_frame()
            self.assertTrue(usage.patch())
            self.assertIsNone(usage.tick)
            self.assertIsNone(usage.motion)
            self.assertTrue(usage.slow)

    def test_hover_exactly_on_a_known_pace_meter(self):
        try:
            import kittymux_usagepx as ux
        except (ImportError, ValueError):
            self.skipTest("pixel dependencies unavailable")
        row = pages.usage(sample(), now=100000)[2]
        for scale in (1, 1.33):
            self.assertEqual(ux.tip_at(row, 100*scale, ux.BAR_Y*scale, 440*scale, scale), "Even pace would leave 43%")
            self.assertIsNone(ux.tip_at(row, 100*scale, ux.TOP_Y*scale, 440*scale, scale))
            self.assertIsNone(ux.tip_at(row, 30*scale, ux.BAR_Y*scale, 440*scale, scale))
            self.assertIsNone(ux.tip_at(dict(row, marker=None), 100*scale, ux.BAR_Y*scale, 440*scale, scale))

    def test_rebuild_ages_the_same_snapshot_without_a_timer(self):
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
            self.assertNotEqual(initial, usage.items(data))
            clock.return_value += 3600
            self.assertIn("1h ago", str(usage.items(data)[2]["age"]))
            clock.return_value += 3*3600
            self.assertEqual(usage.items(data)[2]["right"], "Awaiting sample")
            usage.card.asyncio_loop.call_later.assert_not_called()

    def test_rolls_only_changed_values_from_the_same_account(self):
        data = sample()
        before = pages.usage(data, now=100000)
        self.assertFalse(pages.changed_values(before, pages.usage(data, now=100000)))
        data["providers"][0]["accounts"][0]["rows"][0]["pct"] += 1
        rows = pages.usage(data, now=100000)
        self.assertTrue(pages.changed_values(before, rows))
        self.assertEqual([r["previous"] for r in rows if "previous" in r], ["22% left"])
