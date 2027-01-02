"""Packing a project while an agent writes to it, and a packing that is killed."""
import os
import signal
import subprocess
import sys
import time
from pathlib import Path
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pack import Case, KEY, ROOT, WORD, everything  # noqa: E402
import kittymux_pack as P  # noqa: E402


class Moving(Case):
    """An agent goes on working while its files are read."""

    def test_written_to_once_while_it_is_read_the_new_words_go(self):
        self.write("new.py", "old words\n")
        real, hits = P._Git.__call__, []

        def git(this, *args, **kw):
            out = real(this, *args, **kw)
            if args[0] == "update-index" and "--add" in args and not hits:
                hits.append(1)
                self.write("new.py", "new words\n")
                self.write("src/app.py", "also\n")
            return out
        with mock.patch.object(P._Git, "__call__", git):
            p = P.pack(str(self.repo), str(self.out), str(self.state))
        there = self.unpack()
        self.assertEqual(((there / "new.py").read_text(), (there / "src/app.py").read_text(), p.moving), ("new words\n", "also\n", []))

    def test_a_key_that_appears_after_the_first_look_is_taken_back_out(self):
        self.write("new.py", "x = 1\n")
        real, hits = P._Git.__call__, []

        def git(this, *args, **kw):
            if args[0] == "update-index" and "--add" in args and not hits:
                hits.append(1)
                self.write("new.py", KEY)
            return real(this, *args, **kw)
        with mock.patch.object(P._Git, "__call__", git):
            p = P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertEqual(self.why(p.stays), {"new.py": "looks like a key"})
        self.assertNotIn(KEY.encode(), self.reach())

    def test_one_that_is_put_back_while_it_is_read_goes_as_it_was(self):
        for where in ("committed", "staged"):
            with self.subTest(where):
                self.write("src/app.py", "one\n")
                if where == "staged":
                    self.write("src/app.py", "staged\n")
                    self.git("add", "src/app.py")
                clean = (self.repo / "src/app.py").read_bytes()
                self.write("src/app.py", "two\n")
                self.write("new.txt", "new\n")
                real, hits = P._Git.__call__, []

                def git(this, *args, **kw):
                    out = real(this, *args, **kw)
                    if args[0] == "update-index" and "--add" in args and not hits:
                        hits.append(1)
                        self.write("src/app.py", clean)
                    return out
                with mock.patch.object(P._Git, "__call__", git):
                    p = P.pack(str(self.repo), str(self.out), str(self.state))
                there = self.unpack()
                self.assertEqual(((there / "src/app.py").read_bytes(), p.moving, p.changes), (clean, [], 1 + (where == "staged")))

    def test_a_secret_that_changes_while_others_are_read_leaves_nothing_to_compare_with(self):
        """Its words of a moment ago may be in a file that was read by then, whether it is written anew, goes away or is only now there."""
        self.write(".gitignore", "deep/\n")
        self.commit()
        self.git("init", "-q", str(self.repo / "deep/inner"))
        for name, before, after in ((".env", WORD, "new words"), ("deep/.env", WORD, "new words"), ("deep/inner/.env", WORD, "new words"), (".env", WORD, None), ("a.key", None, "new words")):
            with self.subTest(name, after=after):
                if before:
                    self.write(name, before)
                self.write("settings.txt", WORD)
                real = P._capture

                def capture(*args):
                    got = real(*args)
                    self.write(name, after) if after else (self.repo / name).unlink()
                    return got
                with mock.patch.object(P, "_capture", capture):
                    p = P.pack(str(self.repo), str(self.out), str(self.state))
                self.assertEqual(self.why(p.stays).get("settings.txt"), "not compared")
                self.assertNotIn(WORD.encode(), self.reach())
                (self.repo / name).unlink(missing_ok=True)

    def meanwhile(self, when, do):
        """`do()` once, just before the first git command for which `when(args)` holds."""
        real, hits = P._Git.__call__, []

        def git(this, *args, **kw):
            if not hits and when(args):
                hits.append(1)
                do()
            return real(this, *args, **kw)
        with mock.patch.object(P._Git, "__call__", git):
            p = P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertTrue(hits, "it never happened")
        return p

    def test_one_that_becomes_ignored_while_it_is_read_is_out_again(self):
        """At every command that asks git about new files, or reads them: the report and the copy say the same."""
        asks = [lambda a: a[0] == "update-index" and "--add" in a]
        asks += [lambda a, n=n: a[:2] == ("ls-files", "-o") and next(self.turn) == n for n in range(6)]
        for i, when in enumerate(asks):
            with self.subTest(i):
                self.write(".gitignore", "*.log\n")
                self.write("plan.txt", "a plan\n")
                self.turn = iter(range(99))

                def do():
                    self.write(".gitignore", "*.log\nplan.txt\n")
                    self.write("plan.txt", WORD)
                try:
                    p = self.meanwhile(when, do)
                except AssertionError as e:
                    self.assertIn("never happened", str(e))
                    continue
                stays = self.why(p.stays).get("plan.txt") == "ignored"
                self.assertEqual(stays, not (self.unpack() / "plan.txt").exists())
                if stays:
                    self.assertNotIn(WORD.encode(), self.reach())

    def test_a_folder_that_becomes_ignored_or_a_project_of_its_own(self):
        for how, why in (("ignored", "new/"), ("another project", "new/")):
            with self.subTest(how):
                self.write("new/a.txt", WORD)
                p = self.meanwhile(lambda a: a[0] == "update-index" and "--add" in a, lambda: self.write(".gitignore", "new/\n") if how == "ignored"
                                   else (self.write(".gitignore", ""), self.git("init", "-q", str(self.repo / "new"))))
                self.assertEqual(self.why(p.stays).get(why), how)
                self.assertNotIn(WORD.encode(), self.reach())
                self.write(".gitignore", "")

    def test_a_rule_to_encrypt_that_comes_while_it_is_read_holds(self):
        self.write("plan.txt", WORD)
        p = self.meanwhile(lambda a: a[0] == "update-index" and "--add" in a, lambda: self.write(".gitattributes", "plan.txt filter=git-crypt\n"))
        self.assertEqual(self.why(p.stays), {"plan.txt": "changed by a git filter", ".gitattributes": "not compared"})
        self.assertNotIn(WORD.encode(), self.reach())

    def test_a_key_that_is_there_only_while_git_reads_stays(self):
        """The words on disk are clean before and after, with the same size and time: only the object itself can tell."""
        full = self.write("src/app.py", "k" * len(KEY))
        was, real = full.stat(), P._Git.__call__

        def git(this, *args, **kw):
            reads = args[0] == "update-index" and "--add" in args
            if reads:
                self.write("src/app.py", KEY)
            out = real(this, *args, **kw)
            if reads:
                self.write("src/app.py", "k" * len(KEY))
                os.utime(full, ns=(was.st_atime_ns, was.st_mtime_ns))
            return out
        with mock.patch.object(P._Git, "__call__", git), mock.patch.object(P, "_state", lambda top, path: path):
            P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertNotIn(KEY.encode(), self.reach())
        self.assertEqual((self.unpack() / "src/app.py").read_text(), "one\n")

    def cut_short(self, *busy):
        """Git as it is when these files are written to under it, every time: it gives up on all it was told to read."""
        real, n = P._Git.__call__, [0]

        def git(this, *args, **kw):
            if args[0] == "update-index" and "--add" in args and (hit := [x for x in busy if x.encode() in kw["feed"].split(b"\0")]):
                n[0] += 1
                self.write(hit[0], "w" * n[0])
                Path(kw["index"] + ".lock").touch()         # git that dies of a memory fault cannot clean up
                raise P._Failed("update-index", -7, "")
            return real(this, *args, **kw)
        return mock.patch.object(P._Git, "__call__", git)

    def test_one_cut_short_under_git_every_time_takes_nothing_else_with_it(self):
        for name in ("busy.txt", "quiet.txt", "src/app.py"):
            self.write(name, "new\n")
        with self.cut_short("busy.txt", "src/app.py"):
            p = P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertEqual(p.moving, ["busy.txt", "src/app.py"])
        there = self.unpack()
        self.assertEqual(((there / "quiet.txt").read_text(), (there / "src/app.py").read_text()), ("new\n", "one\n"))
        self.assertFalse((there / "busy.txt").exists())

    def test_git_failing_while_nothing_moves_is_an_error(self):
        self.write("new.txt", "new\n")
        real = P._Git.__call__

        def git(this, *args, **kw):
            if args[0] == "update-index" and "--add" in args:
                raise P._Failed("update-index", 128, "fatal: no")
            return real(this, *args, **kw)
        with mock.patch.object(P._Git, "__call__", git), self.assertRaises(P.CannotPack):
            P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertFalse(self.out.exists())

    def test_one_that_never_settles_is_named_and_left_as_committed(self):
        real, n = P._Git.__call__, [0]

        def git(this, *args, **kw):
            """An agent that writes after every reading. A thread that writes all the time may not get its turn on a busy machine."""
            out = real(this, *args, **kw)
            if args[0] == "update-index" and "--add" in args:
                n[0] += 1
                self.write("busy.txt", "w" * n[0])
                self.write("src/app.py", "w" * n[0])
            return out
        self.write("busy.txt", "")
        self.write("src/app.py", "")
        with mock.patch.object(P._Git, "__call__", git):
            p = P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertEqual(n[0], P.ROUNDS)
        self.assertEqual(p.moving, ["busy.txt", "src/app.py"])
        there = self.unpack()
        self.assertEqual((there / "src/app.py").read_text(), "one\n")
        self.assertFalse((there / "busy.txt").exists())


class Killed(Case):
    def test_at_any_moment_the_repository_is_untouched_and_the_next_pack_cleans_up(self):
        for i in range(60):
            self.write(f"src/f{i}", os.urandom(200_000))
        self.write("src/app.py", "two\n")
        self.git("add", "src/app.py")
        before = everything(self.repo)
        code = "import sys; sys.path.insert(0, sys.argv[1]); import kittymux_pack as P; P.pack(*sys.argv[2:])"
        args = [sys.executable, "-c", code, str(ROOT / "python"), str(self.repo), str(self.out), str(self.state)]
        start = time.monotonic()
        subprocess.run(args, check=True)
        whole = time.monotonic() - start
        self.out.unlink()
        early = left = 0
        for part in range(1, 9):
            p = subprocess.Popen(args, start_new_session=True)
            time.sleep(whole * part / 9)
            os.killpg(p.pid, signal.SIGKILL)
            early += p.wait() != 0
            self.assertEqual(everything(self.repo), before)
            left += any((self.state / "pack-tmp").iterdir())
            if self.out.exists():           # killed on its way out: then the file is whole
                self.assertEqual(self.status(self.unpack()), self.status(self.repo))
            self.out.unlink(missing_ok=True)
        self.assertGreater(early, 4, "the kills came too late to prove anything")
        self.assertGreater(left, 2, "nothing was left behind, so the cleaning up proves nothing")
        self.pack()
        self.same(self.unpack())

    def test_the_comparison_sees_what_an_ordinary_git_add_does(self):
        """The control."""
        self.write("new.py", "x")
        before = everything(self.repo)
        self.git("add", "-A")
        self.assertNotEqual(everything(self.repo), before)

    def test_a_damaged_copy_leaves_nothing_there(self):
        self.write("big", os.urandom(50_000))
        self.pack()
        whole = self.out.read_bytes()
        for cut in (40, len(whole) // 2, len(whole) - 5):
            self.out.write_bytes(whole[:cut])
            self.unpack(ok=5)
            self.assertEqual(os.listdir(self.far), [])

    def test_bad_names_are_refused_there(self):
        for name in ("", "../x", "a/b", ".ssh", ".git", "-n"):
            self.pack()
            self.unpack(name, ok=2)
            self.assertEqual(os.listdir(self.far), [])


if __name__ == "__main__":
    unittest.main()
