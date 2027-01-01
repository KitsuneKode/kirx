from pathlib import Path
import os
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fanout import GitCase, GIT, sh
import kittymux_worktrees as trees


class Ready(GitCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.repo)
        (self.root / ".git/info/exclude").write_text(".env\ndeps/\ncache/\n-flag\ntarget/\ndanger*\n")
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
        self.assertEqual(len(examples), 1)
        self.assertIn("deps", examples[0])

    def test_failure_and_interrupt_roll_back_against_ahead_commit(self):
        import subprocess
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
        item = trees.create(self.state, self.repo, "late", "codex")
        real = trees.fanout._git

        def race(args, cwd, *rest):
            if args[:2] == ["worktree", "remove"]:
                sh(GIT + ["commit", "--allow-empty", "-qm", "late"], args[-1])
            return real(args, cwd, *rest)

        with patch.object(trees.fanout, "_git", side_effect=race):
            with self.assertRaisesRegex(ValueError, "branch"):
                trees.remove(self.repo, item)
        with self.assertRaisesRegex(ValueError, "branch.*late"):
            trees.remove(self.repo, item)
        self.assertIsNotNone(trees.fanout.resolve_base(self.repo, "late"))

    def test_bare_repositories_protected_even_in_build_output(self):
        for folder in ("deps", "target"):
            with self.subTest(folder=folder):
                item = trees.create(self.state, self.repo, folder, "codex")
                bare = Path(item["path"], folder, "store")
                sh(GIT + ["clone", "--bare", "-q", self.repo, str(bare)], self.t)
                outside = self.root.parent / ("outside-" + folder)
                sh(GIT + ["worktree", "add", "-qb", "new", str(outside)], bare)
                sh(GIT + ["commit", "-qm", "only here", "--allow-empty"], outside)
                with self.assertRaisesRegex(ValueError, "nested"):
                    trees.remove(self.repo, item)
                sh(GIT + ["status"], outside)

    def test_only_rebuildable_and_unchanged_files_are_disposable(self):
        trees.configure(self.state, self.repo, [".env"])
        item = trees.create(self.state, self.repo, "check", "codex")
        folder = Path(item["path"])
        self.assertEqual(trees.ignored(item), (0, []))
        (folder / ".env").write_text("edited")
        (folder / "target").mkdir()
        (folder / "target/output").touch()
        with self.assertRaisesRegex(ValueError, "discard-ignored"):
            trees.remove(self.repo, item)
        self.assertEqual((folder / ".env").read_text(), "edited")
        trees.remove(self.repo, item, discard=True)

    def test_rebuildable_folder_is_disposable(self):
        item = trees.create(self.state, self.repo, "build", "codex")
        out = Path(item["path"], "target")
        out.mkdir()
        (out / "output").touch()
        trees.remove(self.repo, item)
        self.assertFalse(out.exists())

    def test_ignored_names_are_terminal_safe(self):
        item = trees.create(self.state, self.repo, "names", "codex")
        for char in ("\u202e", "\x9b"):
            Path(item["path"], "danger" + char).touch()
        count, rows = trees.ignored(item)
        self.assertEqual(count, 2)
        self.assertTrue(all(row.isascii() and row.isprintable() for row in rows))

    def test_readonly_cache_refused_before_git_removes_any_files(self):
        item = trees.create(self.state, self.repo, "readonly", "codex")
        cache = Path(item["path"], "target")
        cache.mkdir()
        (cache / "file").touch()
        cache.chmod(0o555)
        try:
            with self.assertRaisesRegex(ValueError, "writable"):
                trees.remove(self.repo, item)
            self.assertTrue(Path(item["path"], ".git").is_file())
        finally:
            if cache.exists():
                cache.chmod(0o755)

    def test_changes_during_move_return_to_original_path(self):
        item = trees.create(self.state, self.repo, "move", "codex")
        real = trees.fanout._git
        late = Path(item["path"], "deps/late")

        def race(args, cwd, *rest):
            if args[:3] == ["worktree", "move", item["path"]]:
                late.parent.mkdir()
                late.write_text("keep")
            return real(args, cwd, *rest)

        with patch.object(trees.fanout, "_git", side_effect=race):
            with self.assertRaises(ValueError):
                trees.remove(self.repo, item)
        self.assertEqual(late.read_text(), "keep")
        sh(GIT + ["status"], item["path"])
        late.unlink()
        trees.remove(self.repo, trees.lookup(self.state, self.repo, "move"))

    def test_record_precedes_checkout_hook(self):
        real = trees.fanout._git
        during = []

        def interrupt(args, cwd, *rest):
            if args[:2] == ["worktree", "add"]:
                during.append(trees._record(self.state, self.repo, "hook").exists())
                real(args, cwd, *rest)
                raise KeyboardInterrupt
            return real(args, cwd, *rest)

        with patch.object(trees.fanout, "_git", side_effect=interrupt):
            with self.assertRaises((ValueError, KeyboardInterrupt)):
                trees.create(self.state, self.repo, "hook", "codex")
        self.assertEqual(during, [True])
        item = trees.lookup(self.state, self.repo, "hook")
        self.assertTrue(item["preparing"])
        trees.remove(self.repo, item)

    def test_abrupt_copy_exit_can_finish_or_remove_ahead(self):
        trees.configure(self.state, self.repo, [".env", "-flag"])
        sh(GIT + ["commit", "-qm", "ahead", "--allow-empty"], self.repo)
        sh(GIT + ["update-ref", "refs/remotes/origin/main", "HEAD"], self.repo)
        sh(GIT + ["switch", "-qc", "behind", "HEAD~1"], self.repo)
        for branch in ("finish", "remove"):
            with self.subTest(branch=branch):
                with patch.object(trees, "_copy", side_effect=SystemExit):
                    with self.assertRaises(SystemExit):
                        trees.create(self.state, self.repo, branch, "codex", "origin/main")
                with self.assertRaisesRegex(ValueError, "unfinished.*finish.*remove"):
                    trees.create(self.state, self.repo, branch, "codex")
                item = trees.lookup(self.state, self.repo, branch)
                self.assertTrue(item["preparing"])
                if branch == "finish":
                    trees.finish(self.state, self.repo, item)
                    self.assertFalse(trees.lookup(self.state, self.repo, branch)["preparing"])
                    self.assertTrue(Path(item["path"], ".env").exists())
                trees.remove(self.repo, item)

    def test_submodule_creation_refused(self):
        sub = self.root / "module"
        sh(GIT + ["-c", "protocol.file.allow=always", "submodule", "add", "-q", self.repo, "module"], self.repo)
        with self.assertRaisesRegex(ValueError, "submodule"):
            trees.create(self.state, str(sub), "sub", "codex")
        self.assertFalse((sub / ".worktrees").exists())

    def test_nested_repository_added_after_first_scan_survives_even_with_discard(self):
        item = trees.create(self.state, self.repo, "outer", "codex")
        real = trees.fanout._git
        child = Path(item["path"], "target/inner")

        def race(args, cwd, *rest):
            if args[:3] == ["worktree", "move", item["path"]]:
                sh(GIT + ["worktree", "add", "-qb", "inner", str(child)], self.repo)
                (child / "work").write_text("keep")
            return real(args, cwd, *rest)

        with patch.object(trees.fanout, "_git", side_effect=race):
            with self.assertRaises(ValueError):
                trees.remove(self.repo, item, discard=True)
        self.assertEqual((child / "work").read_text(), "keep")
        sh(GIT + ["status"], child)

    def test_leading_space_preserved_in_ignored_name(self):
        item = trees.create(self.state, self.repo, "space", "codex")
        with (self.root / ".git/info/exclude").open("a") as patterns:
            patterns.write("*cachefile\n")
        Path(item["path"], " cachefile").touch()
        self.assertTrue(trees.ignored(item)[1][0].startswith(" cachefile"))
