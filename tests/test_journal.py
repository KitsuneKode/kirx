import kmx_tmp  # noqa: F401  (temp dirs made here are removed at exit)
import json
from pathlib import Path
from unittest.mock import patch
import time
import multiprocessing
import os
import stat
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))
import kittymux_journal as J  # noqa: E402

SID = "0a1b2c3d-0000-4000-8000-000000000001"


def obs(**kw):
    d = {"agent": "claude", "sid": SID, "cwd": "/w/a", "tab": "my tab", "argv": ["claude", "--model", "x"], "state": "idle", "kitty_pid": 10, "wid": 7, "mode": "exact"}
    d.update(kw)
    return d


class ObserveTests(unittest.TestCase):
    def test_a_session_accumulates_runs_and_working_time(self):
        r = {}
        self.assertTrue(J.observe(r, obs(state="idle"), 1000.0))
        J.observe(r, obs(state="working"), 1010.0)
        J.observe(r, obs(state="working"), 1100.0)                     # still working: only `last` moves
        self.assertFalse(J.observe(r, obs(state="working"), 1110.0))
        J.observe(r, obs(state="done"), 1130.0)                        # 120 s of work, one finished run
        J.observe(r, obs(state="working"), 1200.0)
        J.observe(r, obs(state="idle"), 1230.0)                        # 30 s more, not a completion
        rec = r[f"claude:{SID}"]
        self.assertEqual((rec["turns"], rec["work_s"], rec["state"], rec["last"]), (1, 150, "idle", 1230))
        self.assertEqual((rec["first"], rec["cwd"], rec["argv"]), (1000, "/w/a", ["claude", "--model", "x"]))

    def test_a_window_bound_record_becomes_the_sessions_record_when_its_id_appears(self):
        r = {}
        J.observe(r, obs(sid=None, state="working"), 1000.0)
        self.assertEqual(list(r), ["claude:w10.7"])
        J.observe(r, obs(sid=SID, state="working"), 1030.0)
        self.assertEqual(list(r), [f"claude:{SID}"])
        self.assertEqual(r[f"claude:{SID}"]["first"], 1000)              # its history came with it
        self.assertEqual(r[f"claude:{SID}"]["sid"], SID)

    def test_fields_update_when_they_change_and_empty_values_do_not_erase(self):
        r = {}
        J.observe(r, obs(), 1.0)
        self.assertTrue(J.observe(r, obs(cwd="/w/b", tab="renamed"), 2.0))
        J.observe(r, obs(cwd="", tab=None, argv=None), 3.0)
        rec = r[f"claude:{SID}"]
        self.assertEqual((rec["cwd"], rec["tab"], rec["argv"]), ("/w/b", "renamed", ["claude", "--model", "x"]))

    def test_closing_finalises_work_and_marks_closed(self):
        r = {}
        J.observe(r, obs(state="working"), 1000.0)
        self.assertFalse(J.close_missing(r, 99, set(), 1100.0))          # another kitty's windows are not ours to close
        self.assertTrue(J.close_missing(r, 10, set(), 1100.0))
        rec = r[f"claude:{SID}"]
        self.assertEqual((rec["open"], rec["work_s"], rec["state"]), (False, 100, ""))
        self.assertFalse(J.close_missing(r, 10, set(), 1200.0))
        self.assertEqual([rec["closed"] for rec in r.values()], [1100.0])

    def test_prune_by_age_and_count(self):
        r = {f"a:{i}": {"agent": "a", "last": 1000.0 + i} for i in range(J.RECORD_MAX + 20)}
        r["old"] = {"agent": "a", "last": 0}
        J.prune(r, 1000.0 + J.MAX_AGE_S - 5)
        self.assertNotIn("old", r)
        self.assertEqual(len(r), J.RECORD_MAX)
        self.assertIn(f"a:{J.RECORD_MAX + 19}", r)                        # the newest survive


class FileTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def test_roundtrip_private_atomic_and_newest_wins_on_merge(self):
        a, b = {}, {}
        J.observe(a, obs(), 1000.0)
        self.assertTrue(J.flush(self.d, a, 1000.0))
        self.assertEqual(stat.S_IMODE(os.stat(J.path_for(self.d)).st_mode), 0o600)
        J.observe(b, obs(state="working", kitty_pid=11), 2000.0)         # another kitty saw the same session later
        J.flush(self.d, b, 2000.0)
        J.flush(self.d, a, 2001.0)                                        # a stale copy must not overwrite the newer record
        rec = J.load(self.d)[f"claude:{SID}"]
        self.assertEqual((rec["kitty_pid"], rec["state"], rec["last"]), (11, "working", 2000))
        self.assertEqual([f for f in os.listdir(self.d) if f.endswith(".tmp")], [])

    def test_bad_or_missing_file_is_empty_and_flush_never_raises(self):
        self.assertEqual(J.load(self.d), {})
        with open(J.path_for(self.d), "w") as f:
            f.write("{not json")
        self.assertEqual(J.load(self.d), {})
        self.assertFalse(J.flush("/proc/not/writable", {"k": {"agent": "a"}}, 1.0))

    def test_the_file_stays_bounded(self):
        mine = {f"a:{i}": {"agent": "a", "last": 1000.0 + i, "cwd": "/x", "argv": ["a"]} for i in range(J.RECORD_MAX * 3)}
        J.flush(self.d, mine, 5000.0)
        self.assertEqual(len(J.load(self.d)), J.RECORD_MAX)


def _w(args):
    """The keys flush() accepted. Only those are its promise: what it refused is still the writer's."""
    d, base = args
    accepted = []
    for i in range(20):
        r = {}
        J.observe(r, obs(sid=f"{base:08x}-0000-4000-8000-{i:012x}", kitty_pid=base, wid=i), 1000.0 + i)
        until = time.monotonic() + 60
        while not J.flush(d, r, 1000.0 + i):                 # a busy lock says False at once; the scanner keeps its record and tries again
            if time.monotonic() > until:                     # far beyond the 3 s stall below: a flush that never succeeds fails the test and does not hang it
                raise TimeoutError("flush() refused one record for 60 s")
            time.sleep(0.01)
        accepted += r
    return accepted


def _stalled(args):
    d, base = args
    if base == 1:
        real, calls = os.replace, []
        def replace(*a, **k):
            calls.append(1)
            if len(calls) == 5:
                time.sleep(3)                                 # a slow disk, or a busy machine, while this writer holds the lock
            return real(*a, **k)
        os.replace = replace
    return _w(args)


class ConcurrencyTests(unittest.TestCase):
    def test_a_writer_that_stalls_with_the_lock_costs_time_but_no_record(self):
        """78 of 80 (2027-01): the writers here used to give up after 200 tries, about 2 s, and dropped what flush() had refused. flush() itself had lost nothing."""
        d = tempfile.mkdtemp()
        with multiprocessing.get_context("fork").Pool(4) as pool:
            accepted = {k for keys in pool.map(_stalled, [(d, k) for k in range(1, 5)]) for k in keys}
        self.assertEqual((len(accepted), accepted - set(J.load(d))), (80, set()))

    def test_several_processes_share_one_journal_without_losing_records(self):
        d = tempfile.mkdtemp()
        with multiprocessing.get_context("fork").Pool(4) as pool:
            accepted = {k for keys in pool.map(_w, [(d, k) for k in range(1, 5)]) for k in keys}
        self.assertEqual((len(accepted), accepted - set(J.load(d))), (80, set()))
        with open(J.path_for(d)) as f:
            json.load(f)


class LifecycleTests(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.key = f"claude:{SID}"

    def seed(self, **kw):
        recs = {}
        J.observe(recs, obs(**kw), 1000.0)
        J.flush(self.d, recs, 1000.0)
        return recs

    def test_a_pin_made_by_the_cli_survives_the_scanners_stale_copy_and_newer_activity(self):
        stale = self.seed()                                              # the scanner's in-memory copy: it has never heard of a pin
        self.assertTrue(J.set_flag(self.d, self.key, "pinned", True, 2000.0))
        J.observe(stale, obs(state="working"), 3000.0)                   # the scanner keeps observing: a newer `last`, no flag
        J.flush(self.d, stale, 3000.0)
        rec = J.load(self.d)[self.key]
        self.assertTrue(rec["pinned"])                                    # the newer activity won, the pin was not erased
        self.assertEqual((rec["state"], rec["last"]), ("working", 3000))
        self.assertTrue(J.set_flag(self.d, self.key, "pinned", False, 4000.0))
        J.flush(self.d, stale, 4100.0)                                    # …and an unpin is not undone by the same stale copy either
        self.assertFalse(J.load(self.d)[self.key]["pinned"])

    def test_pinning_unsettles_and_unknown_keys_or_fields_are_refused(self):
        self.seed()
        self.assertTrue(J.set_flag(self.d, self.key, "settled", True, 2000.0))
        self.assertTrue(J.load(self.d)[self.key]["settled"])
        self.assertTrue(J.set_flag(self.d, self.key, "pinned", True, 2001.0))
        self.assertFalse(J.load(self.d)[self.key]["settled"])
        self.assertFalse(J.set_flag(self.d, "claude:nope", "pinned", True))
        with self.assertRaises(ValueError):
            J.set_flag(self.d, self.key, "last", True)                   # only the two user flags can be set

    def test_pinned_records_are_exempt_from_the_age_and_size_limits(self):
        recs = {f"a:{i}": {"agent": "a", "last": 1000.0 + i} for i in range(J.RECORD_MAX + 20)}
        recs["old-pinned"] = {"agent": "a", "last": 0, "pinned": True}
        recs["old"] = {"agent": "a", "last": 0}
        J.prune(recs, 1000.0 + J.MAX_AGE_S + 5)
        self.assertIn("old-pinned", recs)
        self.assertNotIn("old", recs)
        self.assertEqual(len([k for k, r in recs.items() if not r.get("pinned")]), J.RECORD_MAX)

    def test_lifecycle_states(self):
        now = 10 * 86400.0
        lc = lambda **kw: J.lifecycle(dict(kw), now)                      # noqa: E731
        self.assertEqual(lc(pinned=True, running=True), "pinned")
        self.assertEqual(lc(pinned=True, running=False, last=0), "pinned")  # pinned beats age
        self.assertEqual(lc(running=True, last=now), "running")
        self.assertEqual(lc(running=False, last=now - 3600), "recent")
        self.assertEqual(lc(running=False, last=now - 3600, settled=True), "settled")     # settled by hand
        self.assertEqual(lc(running=False, last=now - 4 * 86400), "settled")              # untouched for > 3 days
        self.assertEqual(J.lifecycle({"running": False, "last": now - 5 * 86400}, now, settle_after=10 * 86400), "recent")

    def test_the_record_of_a_running_window_is_found_by_kitty_and_window(self):
        recs = {}
        J.observe(recs, obs(kitty_pid=10, wid=7), 1000.0)
        J.observe(recs, obs(sid=None, agent="codex", argv=["codex"], kitty_pid=10, wid=8), 1000.0)
        self.assertEqual(J.key_for_window(recs, 10, 7), f"claude:{SID}")
        self.assertEqual(J.key_for_window(recs, 10, "8"), "codex:w10.8")
        self.assertIsNone(J.key_for_window(recs, 11, 7))
        J.close_missing(recs, 10, set(), 2000.0)
        self.assertIsNone(J.key_for_window(recs, 10, 7))                  # a closed window has no running record


class RedactionTests(unittest.TestCase):
    def test_secret_flags_and_credential_shaped_values_are_hidden_but_ordinary_flags_are_kept(self):
        r = J.redact_argv
        self.assertEqual(r(["claude", "--model", "opus", "--resume", SID]), ["claude", "--model", "opus", "--resume", SID])
        self.assertEqual(r(["x", "--api-key", "abc123", "--model", "m"]), ["x", "--api-key", "<redacted>", "--model", "m"])
        self.assertEqual(r(["x", "--token=abc123"]), ["x", "--token=<redacted>"])
        # credential-SHAPED values are built at run time from filler: no real (or key-looking) literal belongs in the repository
        shaped_a, shaped_b = "sbp_" + "x" * 24, "sk-" + "y" * 30
        self.assertEqual(r(["mcp", "--access-token", shaped_a]), ["mcp", "--access-token", "<redacted>"])
        self.assertEqual(r(["x", shaped_b]), ["x", "<redacted>"])
        self.assertEqual(r(["x", "--password"]), ["x", "--password"])                 # a flag at the end has no value to hide
        self.assertEqual(r([5, None]), ["5", "None"])                                  # never raises on odd input

    def test_redaction_precedes_observation_and_every_write(self):
        with tempfile.TemporaryDirectory() as d:
            secret = "glpat-" + "x" * 20
            raw = ["claude", "--model", "opus", "--token", "private", "--url=" + secret]
            recs = {}
            J.observe(recs, obs(argv=raw), 1.0)
            key = f"claude:{SID}"
            self.assertEqual(recs[key]["argv"], ["claude", "--model", "opus", "--token", "<redacted>", "--url=<redacted>"])
            recs[key]["argv"] = raw  # stale scanner from before reload
            self.assertTrue(J.flush(d, recs, 1.0))
            stored = Path(J.path_for(d)).read_text()
            self.assertNotIn(secret, stored)
            self.assertNotIn("private", stored)
            self.assertIn("private", raw)

    def test_an_older_command_kept_as_text_is_masked_to_the_end_of_its_quotes(self):
        with tempfile.TemporaryDirectory() as d:
            argv = 'codex --tok' + 'en "' + "x" * 12 + " " + "y" * 12 + '" --model gpt'
            Path(J.path_for(d)).write_text(json.dumps(dict(version=1, records={"codex:1": dict(agent="codex", last=1, argv=argv)})))
            self.assertEqual(J.load(d)["codex:1"]["argv"], "codex --token <redacted> --model gpt")
            self.assertNotIn("y" * 12, Path(J.path_for(d)).read_text())

    def test_a_title_held_from_before_a_reload_is_masked_though_its_command_is_the_same(self):
        with tempfile.TemporaryDirectory() as d:
            secret, recs = "ghp_" + "x" * 24, {}
            J.observe(recs, obs(), 1.0)
            self.assertTrue(J.flush(d, recs, 1.0))
            key, = recs
            recs[key].update(tab=f"use {secret}", last=2.0)
            self.assertTrue(J.flush(d, recs, 2.0))
            self.assertEqual(J.load(d)[key]["tab"], "use <redacted>")
            self.assertNotIn(secret, Path(J.path_for(d)).read_text())

    def test_the_old_file_stays_while_it_has_a_conversation_the_journal_lost(self):
        now = time.time()
        gone = {"claude:1": dict(obs(argv=["claude", "--token=" + "x" * 12]), last=now - 9 * 86400), "claude:2": dict(obs(sid="2"), last=now - 90 * 86400, pinned=True)}
        for left, kept in ((None, True), ({}, True), ({"claude:3": dict(obs(sid="3"), last=now)}, True), ({"claude:1": gone["claude:1"], "claude:3": dict(obs(sid="3"), last=now)}, True),
                           (gone, False), ({"claude:2": gone["claude:2"], "claude:3": dict(obs(sid="3"), last=now - 86400)}, False)):       # the last: aged out, as in any journal
            with self.subTest(left=left and sorted(left)), tempfile.TemporaryDirectory() as d:
                copy = Path(J.copy_path(d))
                copy.write_text(json.dumps(dict(version=1, records=gone)))
                os.utime(copy, (now - J.COPY_KEEP_S - 1,) * 2)
                Path(J.path_for(d)).write_text("" if left is None else json.dumps(dict(version=1, records=left, masked=J.MASKED)))
                self.assertTrue(J.flush(d, {}, now))
                self.assertEqual(copy.exists(), kept)

    def test_migration_is_lossless_private_retries_and_keeps_the_old_file_for_a_day(self):
        with tempfile.TemporaryDirectory() as d:
            path, copy = Path(J.path_for(d)), Path(J.copy_path(d))
            records = {f"claude:{i}": dict(obs(argv=["claude", "--token=private"], sid=str(i)), last=i, pinned=i == 0) for i in range(J.RECORD_MAX + 1)}
            original = json.dumps(dict(version=1, records=records, extra="keep"))
            path.write_text(original)
            path.chmod(0o644)
            fd = J._lock(d, 0)
            try:
                self.assertNotIn("private", str(J.load(d)))
                self.assertEqual(path.read_text(), original)
            finally:
                J._unlock(fd)
            with patch.object(os, "replace", side_effect=OSError):
                self.assertEqual(len(J.load(d)), len(records))
                self.assertEqual(path.read_text(), original)
            self.assertEqual(len(J.load(d)), len(records))
            doc = json.loads(path.read_text())
            self.assertEqual(doc["extra"], "keep")
            self.assertEqual(set(doc["records"]), set(records))
            self.assertTrue(doc["records"]["claude:0"]["pinned"])
            self.assertNotIn("private", str(doc))
            self.assertEqual(path.stat().st_mode & 0o777, 0o600)
            with patch.object(os, "replace") as replace:
                J.load(d)
                replace.assert_not_called()
            self.assertEqual((copy.read_text(), copy.stat().st_mode & 0o777), (original, 0o600))       # the way back
            now = time.time()
            self.assertTrue(J.flush(d, {}, 301.0))
            self.assertTrue(copy.exists())
            os.utime(copy, (now - J.COPY_KEEP_S - 1,) * 2)
            short = json.loads(path.read_text())
            lost = short["records"].pop("claude:200")
            path.write_text(json.dumps(short))
            self.assertTrue(J.flush(d, {}, 302.0))
            self.assertTrue(copy.exists())                                                             # a conversation of it is missing: it stays
            short["records"]["claude:200"] = lost
            path.write_text(json.dumps(short))
            J._drop_copy(d, short, now)
            self.assertFalse(copy.exists())

    def test_the_old_file_is_kept_without_room_for_a_second_one_and_without_second_names(self):
        original = json.dumps(dict(version=1, records={"claude:1": dict(obs(argv=["claude", "--token=private"]), last=1)}))
        for blocked in ("no room", "no links"):
            with self.subTest(blocked), tempfile.TemporaryDirectory() as d:
                Path(J.path_for(d)).write_text(original)
                written, real = [], J._replace

                def replace(path, raw, sync):
                    written.append(os.path.basename(path))
                    real(path, raw, sync)
                with patch.object(J, "_replace", replace), patch.object(os, "link", side_effect=OSError) if blocked == "no links" else patch.object(J, "MASKED", J.MASKED):
                    self.assertTrue(J.flush(d, {}, 2.0))
                self.assertEqual(written, (["agent-sessions.before-masking.json"] if blocked == "no links" else []) + ["agent-sessions.json"])
                self.assertEqual(Path(J.copy_path(d)).read_text(), original)
                self.assertLess(time.time() - os.stat(J.copy_path(d)).st_mtime, 60)
                self.assertNotIn("private", Path(J.path_for(d)).read_text())

    def test_a_file_that_needs_no_masking_leaves_no_copy(self):
        with tempfile.TemporaryDirectory() as d:
            Path(J.path_for(d)).write_text(json.dumps(dict(version=1, records={"a": dict(agent="claude", last=1, argv=["claude", "--model", "opus"])})))
            self.assertEqual(set(J.load(d)), {"a"})
            self.assertFalse(Path(J.copy_path(d)).exists())

    def test_a_file_that_holds_no_journal_is_moved_aside_reported_and_recording_goes_on(self):
        for raw in (b"", b'{"version":1,"records":{"a', b"[]", b'{"records":[]}', b"\xff\xfe", b"[" * 100000):
            with self.subTest(raw=raw[:30]), tempfile.TemporaryDirectory() as d:
                path = Path(J.path_for(d))
                path.write_bytes(raw)
                self.assertEqual(J.load(d), {})
                self.assertEqual(len(J.health(d)), 1)
                self.assertTrue(J.flush(d, {"new": dict(agent="claude", last=7)}, 8.0))
                self.assertEqual(set(J.load(d)), {"new"})
                aside, = J._aside(d)
                self.assertEqual((Path(aside).read_bytes(), os.stat(aside).st_mode & 0o777), (raw, 0o600))
                self.assertIn(aside, J.health(d)[0])
                for i in range(5):                                                                 # bounded: the newest three
                    path.write_bytes(b"%d" % i)
                    self.assertTrue(J.flush(d, {}, 8.0))
                self.assertEqual([Path(p).read_bytes() for p in J._aside(d)], [b"2", b"3", b"4"])

    def test_an_error_of_the_disk_is_not_a_damaged_file(self):
        with tempfile.TemporaryDirectory() as d:
            J.flush(d, {"a": dict(agent="claude", last=1)}, 2.0)
            with patch.object(J, "_bytes", side_effect=PermissionError(13, "Permission denied")):
                self.assertFalse(J.flush(d, {}, 3.0))
                self.assertIn("Permission denied", J.health(d)[0])
            self.assertEqual((set(J.load(d)), J._aside(d), J.health(d)), ({"a"}, [], []))

    def test_a_linked_journal_works_and_stays_a_link(self):
        with tempfile.TemporaryDirectory() as d, tempfile.TemporaryDirectory() as elsewhere:
            path, target = Path(J.path_for(d)), Path(elsewhere, "history.json")
            target.write_text(json.dumps(dict(records={"old": dict(agent="claude", last=5)})))
            path.symlink_to(target)
            self.assertEqual(set(J.load(d)), {"old"})
            self.assertTrue(J.flush(d, {"new": dict(agent="claude", last=7)}, 8))
            self.assertTrue(path.is_symlink())
            self.assertEqual(set(json.loads(target.read_text())["records"]), {"old", "new"})
            self.assertEqual(sorted(os.listdir(elsewhere)), ["agent-sessions.lock", "history.json"])
            other = Path(elsewhere, "untouched")
            other.write_text("x")
            Path(str(path) + f".{os.getpid()}.tmp").symlink_to(other)                              # a link where a temporary file goes is not followed
            self.assertTrue(J.flush(d, {}, 9))
            self.assertEqual(other.read_text(), "x")

    def test_damaged_records_hide_nothing_stop_nothing_and_survive(self):
        odd = {"odd": "text", "no agent": {"last": 1}, "last is text": dict(agent="claude", last="soon"), "last is null": dict(agent="claude", last=None),
               "cwd is a list": dict(agent="claude", last=1, cwd=["/w"])}
        with tempfile.TemporaryDirectory() as d:
            path = Path(J.path_for(d))
            good = {"good": dict(agent="claude", last=5), "odd argv": dict(agent="codex", last=6, argv=" ".join(("codex", "--token", "private"))), "a number": dict(agent="claude", last=6, argv=["claude", 5])}
            path.write_text(json.dumps(dict(version=1, records={**odd, **good})))
            self.assertEqual(set(J.load(d)), set(good))
            self.assertTrue(J.flush(d, {"new": dict(agent="devin", last=7)}, 8.0))
            self.assertEqual(set(J.load(d)), {*good, "new"})
            self.assertEqual({k: v for k, v in json.loads(path.read_text())["records"].items() if k in odd}, odd)
            self.assertNotIn("private", path.read_text())
            self.assertIn("5 damaged records are kept", J.health(d)[0])

    def test_the_old_file_stays_when_the_new_one_does_not_read_back(self):
        with tempfile.TemporaryDirectory() as d:
            J.flush(d, {"a": dict(agent="claude", last=1)}, 2.0)
            before = Path(J.path_for(d)).read_bytes()
            real = os.fdopen
            class Short:                                         # a disk that says yes and keeps half
                def __init__(self, f): self.f = f
                def __enter__(self): return self
                def __exit__(self, *a): self.f.close()
                def write(self, raw): return self.f.write(raw[:len(raw) // 2])
                def __getattr__(self, name): return getattr(self.f, name)
            with patch.object(os, "fdopen", lambda fd, mode="r", **k: Short(real(fd, mode, **k)) if mode == "w+b" else real(fd, mode, **k)):
                self.assertFalse(J.flush(d, {"b": dict(agent="claude", last=3)}, 4.0))
            self.assertEqual(Path(J.path_for(d)).read_bytes(), before)

    def test_a_lock_on_a_file_that_was_replaced_is_not_a_lock(self):
        import fcntl
        with tempfile.TemporaryDirectory() as d:
            name, real, swapped = Path(d, "agent-sessions.lock"), fcntl.flock, []
            def flock(fd, how):
                if not swapped:                                  # between our open and our flock another file takes the name
                    swapped.append(1)
                    name.unlink()
                    name.touch()
                return real(fd, how)
            with patch.object(fcntl, "flock", flock):
                fd = J._lock(d, 1.0)
            self.assertEqual(os.fstat(fd[0]).st_ino, name.stat().st_ino)
            self.assertIsNone(J._lock(d, 0))
            J._unlock(fd)

    def test_two_state_folders_with_one_journal_take_turns_and_lose_nothing(self):
        with tempfile.TemporaryDirectory() as d:
            for name in ("one", "two", "kept"):
                os.mkdir(os.path.join(d, name))
            one, two, kept = (os.path.join(d, n) for n in ("one", "two", "kept"))
            target = Path(kept, ".agent-sessions-main.json")                                # names of the user's own: not a temporary file of ours
            target.write_text(json.dumps(dict(version=1, records={}, masked=J.MASKED)))
            mine = [Path(kept, n) for n in (".agent-sessions-projects", "agent-sessions.json.12.tmp", "agent-sessions.unreadable-keep.json")]
            for p in mine:
                p.write_text("x")
            left = [Path(kept, ".agent-sessions.12.abcdefgh.tmp"), Path(one, "agent-sessions.json.12.tmp")]        # what killed writers left
            for p in left:
                p.write_text("x")
            for state in (one, two):
                Path(J.path_for(state)).symlink_to(target)
            for first, second in ((one, two), (two, one), (one, kept)):
                if second == kept:
                    Path(J.path_for(kept)).symlink_to(target)                               # the folder it is kept in is itself a state folder
                held = J._lock(first, 0)
                self.assertFalse(J.flush(second, {"late": dict(agent="claude", last=5)}, 6.0))
                J._unlock(held)
            merge = J._for_writing

            def slow(state, now):                                                          # both read before either writes
                got = merge(state, now)
                with patch.object(J, "_for_writing", merge):
                    self.assertFalse(J.flush(two, {"b": dict(agent="claude", last=5)}, 6.0))
                return got
            with patch.object(J, "_for_writing", slow):
                self.assertTrue(J.flush(one, {"a": dict(agent="claude", last=5)}, 6.0))
            self.assertTrue(J.flush(two, {"b": dict(agent="claude", last=5)}, 6.0))
            self.assertEqual(set(json.loads(target.read_text())["records"]), {"a", "b"})
            self.assertEqual([p.exists() for p in (*mine, *left)], [True] * 3 + [False] * 2)

    def test_a_title_is_masked_too(self):
        secret = "ghp_" + "x" * 24
        records = {}
        J.observe(records, obs(tab="use " + secret), 1.0)
        self.assertNotIn(secret, str(records))
        self.assertTrue(J.kittymux_mask.record(old := dict(agent="claude", tab="use " + secret)))
        self.assertEqual(old["tab"], "use <redacted>")


class ReadBackTests(unittest.TestCase):
    def test_entries_insights_and_recoverable(self):
        proc = tempfile.mkdtemp()
        os.makedirs(os.path.join(proc, "10"))                             # kitty 10 is alive; 11 is not
        r = {}
        J.observe(r, obs(), 5000.0)
        J.observe(r, obs(sid=None, agent="codex", argv=["codex"], kitty_pid=11, wid=3, state="working"), 5000.0)
        J.observe(r, obs(sid="aaaaaaaa-0000-4000-8000-000000000001", agent="droid", argv=["droid"], kitty_pid=11, wid=4), 100.0)
        es = J.entries(r, 5100.0, 3600, proc)
        self.assertEqual([e["agent"] for e in es], ["claude", "codex"])      # the droid is older than the window
        self.assertEqual([e["running"] for e in es], [True, False])
        ins = J.insights(es)
        self.assertEqual((ins["sessions"], ins["running"]), (2, 1))
        self.assertEqual([e["agent"] for e in J.recoverable(es)], ["codex"])  # claude is running; codex's kitty is gone

    def test_missing_proc_is_unknown_and_keeps_positive_pid_running(self):
        with tempfile.TemporaryDirectory() as d:
            missing = os.path.join(d, "no-proc")
            self.assertTrue(J._alive(424242, missing))
            self.assertFalse(J._alive(0, missing))
            self.assertFalse(J._alive(-1, missing))

    def test_spans(self):
        self.assertEqual(J.parse_span("90m", 0), 5400)
        self.assertEqual(J.parse_span("2d", 0), 172800)
        self.assertEqual(J.parse_span("junk", 7), 7)
        self.assertEqual([J.human_span(s) for s in (5, 600, 5400, 8000, 300000)], ["5s", "10m", "1h30m", "2h13m", "3d"])


if __name__ == "__main__":
    unittest.main()
