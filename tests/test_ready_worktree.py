from pathlib import Path
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fanout import GitCase, GIT, sh
import kittymux_worktrees as trees


class Ready(GitCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.repo)
        (self.root / ".git/info/exclude").write_text(".env\ndeps/\ncache/\n-flag\n")
        self.env = self.root / ".env"
        self.env.write_text("sample")
        self.env.chmod(0o600)
        (self.root / "deps").mkdir()
        (self.root / "deps/$(touch surprise)").write_text("sample")
        (self.root / "-flag").touch()

    def test_explicit_copy_and_guarded_cleanup(self):
        self.assertEqual(trees.selection(self.state, self.repo), [])
        trees.configure(self.state, self.repo, [".env", "deps", "-flag"])
        item = trees.create(self.state, self.repo, "lake", "claude")
        path = Path(item["path"])
        copy = path / ".env"
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(copy.stat().st_ino, self.env.stat().st_ino)
        self.assertFalse(copy.is_symlink())
        self.assertTrue((path / "deps/$(touch surprise)").is_file())
        self.assertTrue((path / "-flag").is_file())
        (path / "new").touch()
        with self.assertRaises(ValueError):
            trees.remove(self.repo, item)
        sh(GIT + ["add", "new"], path)
        sh(GIT + ["commit", "-qm", "change"], path)
        with self.assertRaises(ValueError):
            trees.remove(self.repo, item)
        sh(GIT + ["merge", "--ff-only", "lake"], self.repo)
        trees.remove(self.repo, item)
        self.assertFalse(path.exists())

    def test_replacement_checkout_is_not_ours_to_delete(self):
        item = trees.create(self.state, self.repo, "study", "codex")
        sh(GIT + ["worktree", "remove", item["path"]], self.repo)
        sh(GIT + ["worktree", "add", "-q", item["path"], "study"], self.repo)
        with self.assertRaises(ValueError):
            trees.remove(self.repo, item)
        self.assertTrue(Path(item["path"]).exists())

    def test_paths_and_links(self):
        (self.root / "cache").symlink_to(self.t)
        for name in (".git", "../r/.env", self.repo, "a.txt", "deps/../.env", "cache", "cache/r/.env", "a\n"):
            with self.assertRaises(ValueError, msg=name):
                trees.configure(self.state, self.repo, [name])
        trees.configure(self.state, self.repo, ["deps"])
        (self.root / "deps/link").symlink_to(self.env)
        with self.assertRaises(ValueError):
            trees.create(self.state, self.repo, "test", "claude")
        self.assertFalse((self.root / ".worktrees/test").exists())
        (self.root / ".worktrees").mkdir(exist_ok=True)
        os.rename(self.root / ".worktrees", self.root / "old")
        (self.root / ".worktrees").symlink_to(self.t)
        with self.assertRaises(ValueError):
            trees.create(self.state, self.repo, "test", "claude")

    def test_nested_checkout_and_missing_pointer_are_preserved(self):
        for kind in ("linked", "missing", "clone"):
            with self.subTest(kind=kind):
                item = trees.create(self.state, self.repo, kind, "codex")
                child = Path(item["path"], "deps", "inner")
                if kind == "clone":
                    sh(GIT + ["clone", "-q", self.repo, str(child)], self.t)
                    sh(GIT + ["commit", "--allow-empty", "-qm", "only here"], child)
                else:
                    sh(GIT + ["worktree", "add", "-qb", "inner-" + kind, str(child)], self.repo)
                    if kind == "missing":
                        (child / ".git").unlink()
                (child / "work").write_text("keep")
                with self.assertRaisesRegex(ValueError, "nested"):
                    trees.remove(self.repo, item)
                self.assertEqual((child / "work").read_text(), "keep")

    def test_hidden_edits(self):
        for flag in ("skip-worktree", "assume-unchanged"):
            with self.subTest(flag=flag):
                item = trees.create(self.state, self.repo, flag, "codex")
                path = Path(item["path"])
                sh(GIT + ["update-index", "--" + flag, "a.txt"], path)
                (path / "a.txt").write_text("keep")
                with self.assertRaisesRegex(ValueError, "index"):
                    trees.remove(self.repo, item)
                self.assertTrue(path.exists())

    def test_ignore_preview_counts_files_and_limits_names(self):
        item = trees.create(self.state, self.repo, "preview", "codex")
        path = Path(item["path"], "deps")
        path.mkdir()
        for n in range(12):
            (path / str(n)).touch()
        count, examples = trees.ignored(item)
        self.assertEqual(count, 12)
        self.assertEqual(len(examples), 5)
        self.assertIn("deps/0", examples)

    def test_failure_and_interrupt_roll_back_against_ahead_commit(self):
        import subprocess
        from unittest.mock import patch
        sh(GIT + ["commit", "-qm", "ahead", "--allow-empty"], self.repo)
        sh(GIT + ["update-ref", "refs/remotes/origin/main", "HEAD"], self.repo)
        sh(GIT + ["switch", "-qc", "behind", "HEAD~1"], self.repo)
        trees.configure(self.state, self.repo, [".env"])
        for error in (OSError("failed"), KeyboardInterrupt()):
            with self.subTest(error=type(error)):
                recorded = []

                def interrupt(*args):
                    recorded.append(trees._record(self.state, self.repo, "try").is_file())
                    raise error

                with patch.object(trees, "_copy", side_effect=interrupt):
                    with self.assertRaisesRegex(ValueError, "removed"):
                        trees.create(self.state, self.repo, "try", "codex", "origin/main")
                self.assertEqual(recorded, [True])
                self.assertFalse((self.root / ".worktrees/try").exists())
                self.assertFalse(subprocess.check_output(GIT + ["branch", "--list", "try"], cwd=self.repo))
                self.assertFalse(trees._record(self.state, self.repo, "try").exists())

    def test_interrupted_dirty_copy_is_recoverable(self):
        from unittest.mock import patch
        trees.configure(self.state, self.repo, [".env"])

        def interrupt(repo, path, name):
            Path(path, "new").write_text("keep")
            raise KeyboardInterrupt

        with patch.object(trees, "_copy", side_effect=interrupt):
            with self.assertRaisesRegex(ValueError, "kept.*retry"):
                trees.create(self.state, self.repo, "retry", "codex")
        item = trees.lookup(self.state, self.repo, "retry")
        self.assertEqual(Path(item["path"], "new").read_text(), "keep")

    def test_internal_links_copy_and_external_links_fail_at_choice(self):
        deps = self.root / "deps"
        (deps / ".bin").mkdir()
        (deps / "run").touch()
        (deps / ".bin/run").symlink_to("../run")
        trees.configure(self.state, self.repo, ["deps"])
        item = trees.create(self.state, self.repo, "run", "codex")
        copy = Path(item["path"], "deps")
        self.assertEqual((copy / ".bin/run").resolve(), copy / "run")
        for target in ("../../.env", str(self.env), "../../r/deps/run"):
            with self.subTest(target=target):
                link = deps / "escape"
                link.symlink_to(target)
                try:
                    with self.assertRaisesRegex(ValueError, "deps/escape"):
                        trees.configure(self.state, self.repo, ["deps"])
                finally:
                    link.unlink()

    def test_deleted_selection_is_named_and_skipped(self):
        from contextlib import redirect_stderr
        from io import StringIO
        trees.configure(self.state, self.repo, [".env", "-flag"])
        self.env.unlink()
        with redirect_stderr(StringIO()) as output:
            item = trees.create(self.state, self.repo, "missing", "codex")
        self.assertIn(".env", output.getvalue())
        self.assertTrue(Path(item["path"], "-flag").exists())

    def test_git_names_and_chmod(self):
        for branch in ("fix/#12", "über", "user@x", "ordinary"):
            with self.subTest(branch=branch):
                item = trees.create(self.state, self.repo, branch, "codex")
                Path(item["path"], ".git").chmod(0o600)
                trees.remove(self.repo, item)

    def test_late_commit_survives_and_retry_explains_missing_tree(self):
        from unittest.mock import patch
        item = trees.create(self.state, self.repo, "late", "codex")
        real = trees.fanout._git

        def race(args, cwd, *rest):
            if args[:2] == ["worktree", "remove"]:
                sh(GIT + ["commit", "--allow-empty", "-qm", "late"], item["path"])
            return real(args, cwd, *rest)

        with patch.object(trees.fanout, "_git", side_effect=race):
            with self.assertRaisesRegex(ValueError, "branch"):
                trees.remove(self.repo, item)
        with self.assertRaisesRegex(ValueError, "branch.*late"):
            trees.remove(self.repo, item)
        self.assertIsNotNone(trees.fanout.resolve_base(self.repo, "late"))
