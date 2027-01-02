"""Packing a project for another computer: nothing of it is lost, no secret is in the file, and the repository is the same to the
last byte afterwards, also when the packing is killed. Real git, real repositories, the real script of the other side. Every
secret here is filler made at run time."""
import errno
import hashlib
import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_pack as P  # noqa: E402

KEY = "sbp_" + "x" * 40                       # shaped like a key, and nobody's
WORD = "filler-" + "y" * 20                   # a secret no pattern can know: only the file's name tells
GIT = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
       # a commit starts git's own upkeep in the background, and that writes into .git while a test watches it
       "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false"}


def everything(root):
    """Every file under `root`, .git too: mode, time and content."""
    got = {}
    for folder, dirs, files in os.walk(os.fsencode(root)):
        for name in dirs + files:
            path = os.path.join(folder, name)
            st = os.lstat(path)
            what = os.readlink(path) if os.path.islink(path) else b""
            if os.path.isfile(path) and not os.path.islink(path) and st.st_mode & 0o400:
                with open(path, "rb") as f:
                    what = hashlib.sha256(f.read()).digest()
            got[path] = st.st_mode, st.st_mtime_ns, what
    return got


class Case(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = Path(t.name)
        self.far, self.state, self.repo, self.out = self.t / "far", self.t / "state", self.t / "web", self.t / "web.bundle"
        self.far.mkdir()
        self.enterContext(mock.patch.dict(os.environ, GIT))
        self.git("init", "-q", "-b", "login", str(self.repo), cwd=self.t)
        self.write("src/app.py", "one\n")
        self.write("README.md", "hello\n")
        self.write(".gitignore", "node_modules/\n*.log\n")
        self.commit("first")

    def git(self, *args, cwd=None, ok=True):
        r = subprocess.run(["git", *args], cwd=cwd or self.repo, capture_output=True, timeout=60)
        if ok and r.returncode:
            self.fail(f"git {args}: {r.stderr.decode()}")
        return r.stdout.decode("utf-8", "surrogateescape")

    def write(self, name, text, root=None):
        p = (root or self.repo) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode())
        return p

    def commit(self, message="more"):
        self.git("add", "-A", "-f")
        self.git("commit", "-qm", message)

    def pack(self, folder=None):
        """Pack, and see that nothing in the project changed and nothing of ours was left behind."""
        before = everything(self.repo)
        try:
            return P.pack(str(folder or self.repo), str(self.out), str(self.state))
        finally:
            after = everything(self.repo)
            self.assertEqual([p for p in after.keys() | before.keys() if after.get(p) != before.get(p)], [], "packing wrote into the repository")
            self.assertEqual(list((self.state / "pack-tmp").iterdir()), [])
            self.assertFalse(Path(str(self.out) + ".part").exists())

    def unpack(self, name="web", ok=0):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.far), **GIT}
        sent = shutil.copy(self.out, self.t / "sent.bundle")
        r = subprocess.run(["sh", str(ROOT / "assets/remote/unpack.sh"), sent, name], env=env, cwd=self.far, capture_output=True, text=True)
        self.assertEqual(r.returncode, ok, r.stderr)
        self.assertEqual([x for x in os.listdir(self.far) if x.startswith(".kirx")], [], "left behind there")
        self.assertTrue(ok == 2 or not os.path.exists(sent), "the copy itself stayed there")
        return Path(r.stdout.splitlines()[-1]) if not ok else r.stderr

    def send(self):
        self.packed = self.pack()
        return self.unpack()

    def status(self, root):
        # without the locks: a plain `git status` may write the index anew, and the next comparison would blame the pack
        return sorted(self.git("--no-optional-locks", "status", "--porcelain", "-z", "--no-renames", cwd=root).split("\0"))

    def same(self, there, but=()):
        """The same commit, branch, staged files and changes there."""
        for args in (("rev-parse", "HEAD"), ("branch", "--show-current"), ("diff", "--cached", "--binary", "--no-renames"), ("log", "--format=%H %s")):
            self.assertEqual(self.git(*args, cwd=there), self.git(*args), args)
        self.assertEqual(self.status(there), [x for x in self.status(self.repo) if x[3:] not in but])

    def reach(self):
        """Every byte a person could get out of the file, unpacked by git itself."""
        bare = self.t / "opened"
        shutil.rmtree(bare, ignore_errors=True)
        self.git("init", "-q", "--bare", str(bare), cwd=self.t)
        self.git("fetch", "-q", str(self.out), "refs/*:refs/*", cwd=bare)
        r = subprocess.run("git cat-file --batch-all-objects --batch --unordered; git for-each-ref", shell=True, cwd=bare, capture_output=True)
        return r.stdout + self.out.read_bytes()

    def why(self, which):
        return {path: why for path, why in which}


class Work(Case):
    def test_staged_changed_deleted_new_and_half_staged_files_arrive_as_they_are(self):
        self.write("gone.txt", "x\n")
        self.write("run.sh", "#!/bin/sh\n")
        self.commit()
        self.write("src/app.py", "two\n")
        self.git("add", "src/app.py")
        self.write("src/app.py", "three\n")
        self.write("src/new.py", "new\n")
        self.write("added.py", "added\n")
        self.git("add", "added.py")
        (self.repo / "gone.txt").unlink()
        (self.repo / "run.sh").chmod(0o755)
        self.write("empty", "")
        self.write("node_modules/x/index.js", "big")
        self.write("debug.log", "noise")
        there = self.send()
        self.same(there)
        self.assertEqual((there / "src/app.py").read_text(), "three\n")
        self.assertTrue(os.access(there / "run.sh", os.X_OK))
        self.assertFalse((there / "node_modules").exists() or (there / "debug.log").exists())
        self.assertEqual(self.packed.changes, 6)
        self.assertEqual(self.why(self.packed.stays), {"node_modules/": "ignored", "debug.log": "ignored"})

    def test_a_clean_project_a_subfolder_and_a_second_send(self):
        self.packed = self.pack(self.repo / "src")
        self.same(self.unpack())
        self.assertEqual(self.packed.changes, 0)
        self.pack()
        self.assertEqual(self.unpack().name, "web-2")
        (self.far / "web-3").symlink_to("nowhere")
        self.pack()
        self.assertEqual(self.unpack().name, "web-4")

    def test_names_with_newlines_quotes_and_bytes_that_are_not_text(self):
        odd = ["a\nb.py", 'q"uote.py', "tab\there", " lead", "-rf", "é.txt", "back\\slash", ":(top)x", "*", os.fsdecode(b"raw\xff")]
        for name in odd[:5]:
            self.write(name, "1")
        self.commit()
        for name in odd:
            self.write(name, "2" + KEY[:3])
        self.same(self.send())

    def test_a_branch_and_a_tag_of_one_name(self):
        for branch in ("login", "heads/login", "heads/heads/x"):
            with self.subTest(branch):
                self.git("checkout", "-q", "-B", branch)
                self.git("tag", "-f", branch)
                packed = self.pack()
                there = self.unpack()
                self.assertEqual((packed.branch, self.git("symbolic-ref", "HEAD", cwd=there)), (branch, f"refs/heads/{branch}\n"))

    def test_a_rename_that_only_changes_case(self):
        self.git("mv", "README.md", "readme.md")
        os.rename(self.repo / "src/app.py", self.repo / "src/App.py")
        there = self.send()
        self.same(there)
        self.assertEqual(sorted(os.listdir(there / "src")), ["App.py"])

    def test_a_computer_that_cannot_hold_both_cases_says_so_and_keeps_nothing(self):
        self.write("Readme.md", "other\n")
        self.pack()
        real = shutil.which("git")
        self.write("git", f'#!/bin/sh\n"{real}" "$@"; e=$?\ncase " $* " in *" read-tree --reset -u "*) printf "hello\\n" > Readme.md;; esac\nexit $e\n', self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            self.assertIn("differ only in case", self.unpack(ok=4))
        self.assertEqual(os.listdir(self.far), [])

    def test_links_go_as_links_and_what_they_point_to_outside_never_does(self):
        self.write("private/notes", WORD, self.t)
        (self.repo / "out").symlink_to(self.t / "private/notes")
        (self.repo / "dir").symlink_to(self.t / "private")
        (self.repo / "in").symlink_to("README.md")
        (self.repo / "through").symlink_to("src/app.py")        # out again, by way of src
        shutil.rmtree(self.repo / "src")
        (self.repo / "src").symlink_to(self.t / "private")
        there = self.send()
        self.same(there)
        self.assertEqual(os.readlink(there / "in"), "README.md")
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual({p for p, why in self.packed.goes if why == "link to outside"}, {"out", "dir", "src", "through"})

    def test_links_to_outside_are_named_from_every_tree(self):
        (self.repo / "committed").symlink_to("../up")
        (self.repo / "deep").mkdir()
        (self.repo / "deep/fine").symlink_to("../README.md")
        (self.repo / "deep/loop").symlink_to("loop")
        self.commit()
        (self.repo / "staged").symlink_to("deep/../../up")
        self.git("add", "staged")
        (self.repo / "staged").unlink()
        (self.repo / "committed").unlink()
        (self.repo / "disk").symlink_to(self.repo / "README.md")     # inside here, and nowhere there
        self.send()
        self.assertEqual(sorted(self.packed.goes), [(x, "link to outside") for x in ("committed", "disk", "staged")])

    def test_a_file_that_became_a_folder_and_a_folder_that_became_a_file(self):
        self.write("lib/x.py", "x")
        self.commit()
        (self.repo / "README.md").unlink()
        self.write("README.md/deep/a", "a")
        self.write("README.md/.env", WORD)
        shutil.rmtree(self.repo / "lib")
        self.write("lib", "now a file")
        self.same(self.send(), but=["README.md/"])
        self.assertTrue((self.far / "web/README.md/deep/a").exists())
        self.assertNotIn(WORD.encode(), self.reach())

    def test_no_commit_yet_no_branch_and_a_worktree(self):
        self.git("checkout", "-q", "--detach")
        self.write("x", "x")
        self.same(self.send())
        tree = self.t / "tree"
        self.git("worktree", "add", "-q", "-b", "side", str(tree))
        self.write("y", "y", tree)
        self.packed = self.pack(tree)
        there = self.unpack("tree")
        self.assertEqual(self.git("branch", "--show-current", cwd=there), "side\n")
        self.assertEqual(self.status(there), self.status(tree))
        self.git("checkout", "-q", "--orphan", "fresh")
        self.pack()
        there = self.unpack("orphan")
        self.assertEqual(self.status(there), self.status(self.repo))

    def test_with_no_commit_yet_it_arrives_on_its_branch(self):
        for branch in ("fresh", "heads/login", "deep/er/x"):
            with self.subTest(branch):
                self.git("checkout", "-q", "--orphan", branch)
                self.write("x", branch)
                packed = self.pack()
                there = self.unpack()
                self.assertEqual((packed.branch, self.git("symbolic-ref", "HEAD", cwd=there)), (branch, f"refs/heads/{branch}\n"))
                self.assertEqual(self.git("for-each-ref", cwd=there), "")
                self.assertEqual(self.status(there), self.status(self.repo))

    def test_a_name_git_refuses_is_named(self):
        for name in ("sub/.GIT/x", "git~1", "sub/fine.txt"):
            self.write(name, "x")
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(("sub/.GIT/x", "git~1"), "git refuses its name"))
        self.assertTrue((there / "sub/fine.txt").exists())
        self.assertEqual(self.packed.new, ["sub/fine.txt"])

    def test_every_new_file_that_goes_is_named(self):
        self.write("staged.py", "s")
        self.git("add", "staged.py")
        for name in ("loose.py", "a/b.txt", ".env", "node_modules/x"):
            self.write(name, name)
        self.write("src/app.py", "two\n")
        self.send()
        self.assertEqual(self.packed.new, ["a/b.txt", "loose.py", "staged.py"])

    def test_new_files_whose_line_ends_change_are_named(self):
        self.git("config", "core.autocrlf", "input")
        self.write(".gitattributes", "kept.txt -text\nback.txt text eol=crlf\n")
        self.commit()
        for name in ("dos.txt", "kept.txt", "back.txt"):
            self.write(name, "a\r\nb\r\n")
        self.write("unix.txt", "a\nb\n")
        there = self.send()
        self.assertEqual(self.packed.goes, [("dos.txt", "other line ends")])
        self.assertEqual({x: (there / x).read_bytes() for x in ("dos.txt", "kept.txt", "back.txt")}, {"dos.txt": b"a\nb\n", "kept.txt": b"a\r\nb\r\n", "back.txt": b"a\r\nb\r\n"})

    def test_a_promised_file_is_new_and_not_staged(self):
        self.write("later.py", "later\n")
        self.git("add", "-N", "later.py")
        there = self.send()
        self.assertEqual(self.git("diff", "--cached", "--name-only", cwd=there), "")
        self.assertEqual((there / "later.py").read_text(), "later\n")

    def test_line_ends_are_kept_as_git_keeps_them_here(self):
        self.write("dos.txt", "a\r\nb\r\n")
        self.commit()
        self.write(".gitattributes", "* text=auto\n")
        self.write("dos.txt", "a\r\nc\r\n")
        there = self.send()
        self.assertEqual(self.git("diff", "--binary", cwd=there), self.git("diff", "--binary"))
        self.assertEqual((there / "dos.txt").read_bytes(), b"a\r\nc\r\n")

    def test_the_index_in_any_form(self):
        for key, value in (("core.splitIndex", "true"), ("index.version", "4"), ("core.untrackedCache", "true")):
            with self.subTest(key):
                self.git("config", key, value)
                self.write("src/app.py", key)
                self.git("add", "src/app.py")
                self.write("src/app.py", key + "!")
                self.git("status")
                self.pack()
                self.same(self.unpack())


class Kinds(Case):
    """Repositories that are more than files."""

    def test_an_unfinished_merge_or_rebase_is_refused_before_anything_is_made(self):
        self.git("checkout", "-qb", "other")
        self.write("README.md", "theirs\n")
        self.commit()
        self.git("checkout", "-q", "login")
        self.write("README.md", "ours\n")
        self.commit()
        for command, words in ((("merge", "other"), "Finish the merge first."), (("rebase", "other"), "Finish the rebase first.")):
            with self.subTest(command):
                self.git(*command, ok=False)
                with self.assertRaisesRegex(P.CannotPack, words):
                    self.pack()
                self.assertFalse(self.out.exists())
                self.git(command[0], "--abort")
        self.git("merge", "other", ok=False)
        (self.repo / ".git/MERGE_HEAD").unlink()           # a conflict without its merge, as `stash pop` leaves
        with self.assertRaisesRegex(P.CannotPack, "Resolve the conflicts first."):
            self.pack()

    def test_a_submodule_stays_and_is_named(self):
        sub = self.t / "sub"
        self.git("init", "-q", str(sub), cwd=self.t)
        self.write("inner", WORD, sub)
        self.git("add", ".", cwd=sub)
        self.git("commit", "-qm", "s", cwd=sub)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "libs/sub")
        self.git("commit", "-qm", "sub")
        self.write("libs/sub/inner", "changed " + WORD)
        self.write("src/app.py", "two\n")
        there = self.send()
        self.assertIn(("libs/sub", "submodule"), self.packed.stays)
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.git("ls-files", "--stage", "libs/sub", cwd=there), self.git("ls-files", "--stage", "libs/sub"))
        self.assertEqual((there / "src/app.py").read_text(), "two\n")

    def test_a_repository_inside_stays(self):
        self.git("init", "-q", str(self.repo / "nested"))
        self.write("nested/a", WORD)
        self.send()
        self.assertEqual(self.why(self.packed.stays), {"nested/": "another project"})
        self.assertNotIn(WORD.encode(), self.reach())

    def test_a_sparse_checkout_arrives_whole_and_nothing_reads_as_deleted(self):
        self.write("docs/big.md", "docs\n")
        self.commit()
        for extra in ([], ["--sparse-index"]):
            with self.subTest(extra):
                self.git("sparse-checkout", "set", "--cone", *extra, "src")
                self.assertFalse((self.repo / "docs").exists())
                self.write("src/app.py", "two\n")
                self.packed = self.pack()
                there = self.unpack()
                self.assertEqual((there / "docs/big.md").read_text(), "docs\n")
                self.assertEqual(self.status(there), ["", " M src/app.py"])
                self.assertEqual(self.packed.changes, 1)

    def filter(self, name, clean):
        """A clean filter that, like git-lfs, writes into .git when it runs."""
        self.write(".gitattributes", f"*.bin filter={name}\n")
        os.utime(self.write("big.bin", "the real thing\n"), (1, 1))     # older than the index, as in any project of more than a second
        self.git("config", f"filter.{name}.clean", f"sh -c 'touch .git/ran-$$; {clean}'")
        self.git("config", f"filter.{name}.smudge", "false")
        self.git("config", f"filter.{name}.required", "true")
        self.commit()

    def test_large_files_arrive_with_their_content_and_git_lfs_never_runs(self):
        self.filter("lfs", "echo pointer")
        self.write("src/app.py", "two\n")
        there = self.send()
        self.assertEqual((there / "big.bin").read_text(), "the real thing\n")
        self.assertEqual(self.git("show", ":big.bin", cwd=there), "pointer\n")
        self.assertEqual(self.packed.changes, 1)
        self.write("big.bin", "changed\n")
        self.assertEqual(self.pack().changes, 2)
        self.assertEqual((self.unpack() / "big.bin").read_text(), "changed\n")

    def test_what_git_crypt_keeps_closed_never_leaves_open(self):
        self.filter("git-crypt", "echo closed")
        self.write("big.bin", WORD)
        self.write("new.bin", WORD)
        self.write("loose.bin", "closed\n")
        self.git("add", "-f", "loose.bin")
        self.write("loose.bin", WORD)
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(("big.bin", "new.bin", "loose.bin"), "changed by a git filter"))
        self.assertEqual((there / "big.bin").read_text(), "closed\n")
        self.assertFalse((there / "loose.bin").exists())    # staged, and nobody can tell here whether it was closed

    def test_staged_under_a_filter_that_is_not_installed_stays(self):
        """Git stores the open words without a sound when the rule is there and the program is not."""
        self.write("old.bin", "committed\n")
        self.write(".gitattributes", "*.bin filter=git-crypt diff=git-crypt\n*.sec filter=age\n")
        self.commit()
        for name in ("old.bin", "new.bin", "deep/new.sec", "gone.bin", "promised.bin"):
            self.write(name, WORD + name)
        self.git("add", "old.bin", "new.bin", "deep/new.sec", "gone.bin")
        self.git("add", "-N", "promised.bin")
        (self.repo / "gone.bin").unlink()
        there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(("old.bin", "new.bin", "deep/new.sec", "gone.bin", "promised.bin"), "changed by a git filter"))
        self.assertEqual((there / "old.bin").read_text(), "committed\n")
        self.assertNotIn(WORD.encode(), self.reach())

    def test_a_shallow_copy_sends_its_last_version(self):
        for i in range(4):
            self.write("n", str(i))
            self.commit()
        shallow = self.t / "shallow"
        self.git("clone", "-q", "--depth", "2", f"file://{self.repo}", str(shallow), cwd=self.t)
        self.repo = shallow
        self.write("n", "changed")
        self.write("m", "new")
        there = self.send()
        self.assertIn(("", "only the last version"), self.packed.goes)
        self.assertEqual(self.status(there), self.status(shallow))
        self.assertEqual(self.git("rev-parse", "HEAD^{tree}", cwd=there), self.git("rev-parse", "HEAD^{tree}"))

    def test_a_folder_that_is_no_project_and_a_damaged_one(self):
        with self.assertRaisesRegex(P.CannotPack, "cannot read this folder"):
            P.pack(str(self.far), str(self.out), str(self.state))
        oid = self.git("rev-parse", "HEAD:README.md").strip()
        (self.repo / ".git/objects" / oid[:2] / oid[2:]).unlink()
        with self.assertRaises(P.CannotPack):
            self.pack()
        self.assertFalse(self.out.exists())


class Programs(Case):
    """Packing runs nothing that the person or the repository has set up."""

    def setUp(self):
        super().setUp()
        self.ran = self.t / "ran"
        self.script = self.write("script", f"#!/bin/sh\necho x >>'{self.ran}'\ncat\n", self.t)
        self.script.chmod(0o755)

    def hooks(self, *where):
        for name in ("fmt", "a b.c=d"):
            for event in ("post-index-change", "reference-transaction"):
                self.git("config", *where, "--add", f"hook.{name}.event", event)
            self.git("config", *where, f"hook.{name}.command", str(self.script))

    def test_hooks_that_are_settings_do_not_run(self):
        self.write("new.py", "x")
        for where in (("--local",), ("--global",)):
            with self.subTest(where), mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.t / "global")}):
                self.hooks(*where)
                self.pack()
                self.assertFalse(self.ran.exists())
                self.write("README.md", where[0])
                self.git("add", "README.md")                # the control: git itself does run them, where it knows such hooks
                if self.ran.exists():
                    self.ran.unlink()
                elif tuple(map(int, re.findall(r"\d+", self.git("version"))[:2])) >= (2, 98):
                    self.fail("the control saw nothing")
                for name in ("fmt", "a b.c=d"):
                    self.git("config", *where, "--remove-section", f"hook.{name}")

    def test_a_hook_or_lfs_that_is_set_up_while_it_packs_does_not_run(self):
        real, hits = P._Git.__call__, []

        def git(this, *args, **kw):
            if args[0] == "ls-files" and not hits:
                hits.append(1)
                self.hooks("--local")
                self.write(".gitattributes", "*.bin filter=lfs\n*.nb filter=nbstripout\n")
                for name in P.RAW_FILTERS:
                    self.git("config", f"filter.{name}.clean", str(self.script))
            return real(this, *args, **kw)
        self.write("new.bin", "x")
        self.write("new.nb", "y")
        with mock.patch.object(P._Git, "__call__", git):
            P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertTrue(hits)
        self.assertFalse(self.ran.exists())

    def test_a_signed_commit_is_not_checked_with_the_program_for_it(self):
        signed = self.git("cat-file", "commit", "HEAD").replace("\n\n", "\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n filler\n -----END PGP SIGNATURE-----\n\n", 1)
        oid = self.git("hash-object", "-t", "commit", "-w", str(self.write("signed", signed, self.t))).strip()
        self.git("update-ref", "refs/heads/login", oid)
        self.git("config", "log.showSignature", "true")
        self.git("config", "gpg.program", str(self.script))
        self.pack()
        self.assertFalse(self.ran.exists())
        self.git("log", "-1")
        self.assertTrue(self.ran.exists(), "the control saw nothing")


class Secrets(Case):
    def test_a_copy_or_a_link_of_a_secret_in_a_project_inside_stays(self):
        sub = self.t / "sub"
        for folder in (sub, self.repo / "inner", self.repo / "node_modules/dep"):
            self.git("init", "-q", str(folder), cwd=self.t)
            self.write("deep/.env", f"{folder.name} {WORD}", folder)
            self.write("plain.txt", folder.name, folder)
            self.git("add", ".", cwd=folder)
            self.git("commit", "-qm", "s", cwd=folder)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "libs/sub")
        self.git("commit", "-qm", "sub")
        for name in ("inner", "node_modules/dep", "libs/sub"):
            last = name.split("/")[-1]
            shutil.copy(self.repo / name / "deep/.env", self.repo / f"{last}-copy.txt")
            os.link(self.repo / name / "deep/.env", self.repo / f"{last}-link.txt")
            shutil.copy(self.repo / name / "plain.txt", self.repo / f"{last}-plain.txt")
        self.git("add", "inner-copy.txt", "sub-link.txt")
        there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual({x for x, why in self.packed.stays if why == "the same as a secret"}, {f"{x}-{kind}.txt" for x in ("inner", "dep", "sub") for kind in ("copy", "link")})
        self.assertTrue(all((there / f"{x}-plain.txt").exists() for x in ("inner", "dep", "sub")))

    def test_projects_inside_with_too_many_files_to_look_at_keep_all_that_is_not_committed(self):
        self.git("init", "-q", str(self.repo / "inner"))
        for i in range(9):
            self.write(f"inner/{i}", "x")
        self.write("inner/z/.env", WORD)
        self.write("notes.txt", WORD)
        self.write("src/app.py", "two " + WORD)
        with mock.patch.object(P, "INSIDE_MAX", 5):
            there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {"inner/": "another project", "notes.txt": "not compared", "src/app.py": "not compared"})
        self.assertEqual((there / "src/app.py").read_text(), "one\n")
        self.assertEqual(self.pack().changes, 1)

    def test_names_that_hold_secrets(self):
        secrets = (".env/prod.txt", "a/.env.d/x", "credentials.yml", "credentials.yaml", "secret.yml", "secrets.yaml", "prod.env.local", "my.env.example", "server.pem.bak",
                   "id_rsa.old", "credentials.json.orig", ".npmrc~", "a.key.bak~", "terraform.tfvars.json", ".aws/config", "home/.docker/config.json", ".env.example.bak")
        for name in secrets:
            self.assertTrue(P.secret_name(name), name)
        for name in (".env.example", "a/.env.sample", ".env.template/readme", "env/prod.txt", "vite-env.d.ts", "config", "docker/config.json", "notes.bak", "aws/config", ".venv/x", "a~"):
            self.assertFalse(P.secret_name(name), name)
        self.write(".env/prod.txt", WORD)
        self.write("server.pem.bak", WORD + "2")
        self.send()
        self.assertEqual(self.why(self.packed.stays), {".env/prod.txt": "secret", "server.pem.bak": "secret"})

    def test_more_shapes_of_keys(self):
        for i, words in enumerate(("redis://:" + "z" * 12 + "@db.invalid/0", "-----BEGIN PGP " + "PRIVATE KEY BLOCK-----", "sk_" + "live_" + "x" * 24, "rk_" + "live_" + "x" * 24)):
            self.write(f"k{i}.txt", f"a\n{words}\n")
        for how in ("utf-16", "utf-16-le", "utf-16-be"):
            self.write(f"{how}.txt", f"a\nkey={KEY}\n".encode(how))
        self.write("fine.txt", "a\nredis://db.invalid/0\n".encode("utf-16"))
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(("k0.txt", "k1.txt", "k2.txt", "k3.txt", "utf-16.txt", "utf-16-le.txt", "utf-16-be.txt"), "looks like a key"))
        self.assertTrue((there / "fine.txt").exists())

    def test_an_uncommitted_secret_stays_however_far_it_got(self):
        """New, staged, promised and changed after it was committed: four ways a file can hold something nobody has sent anywhere."""
        self.write(".env", "MODE=dev\n")
        self.commit()
        self.write(".env", WORD)
        self.git("add", "-f", ".env")
        self.write("new/.env.local", WORD)
        self.write("staged/server.pem", WORD)
        self.git("add", "-f", "staged/server.pem")
        self.write("promised/.npmrc", WORD)
        self.git("add", "-N", "promised/.npmrc")
        self.write("UPPER/.ENV", WORD)
        self.write("keys/id_ed25519", WORD)
        self.write(".env.example", "MODE=\n")
        there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {
            ".env": "secret changes", "new/.env.local": "secret", "staged/server.pem": "secret", "promised/.npmrc": "secret",
            "UPPER/.ENV": "secret", "keys/id_ed25519": "secret"})
        self.assertEqual((there / ".env").read_text(), "MODE=dev\n")
        self.assertTrue((there / ".env.example").exists())
        self.assertIn((".env", "committed"), self.packed.goes)

    def test_the_search_can_see_a_secret(self):
        """The control: under a name that says nothing the same words do go, and `reach` finds them."""
        self.write("notes.txt", WORD)
        self.send()
        self.assertIn(WORD.encode(), self.reach())

    def test_a_key_inside_a_file_stays_and_the_committed_version_goes_instead(self):
        for i, text in enumerate((KEY, "-----BEGIN " + "PRIVATE KEY-----\n", "https://me:" + "z" * 12 + "@example.invalid/x")):
            self.write(f"new{i}.py", "a = 1\n" + text)
        self.write("src/app.py", "key = '" + KEY + "'\n")
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), {**{f"new{i}.py": "looks like a key" for i in range(3)}, "src/app.py": "key in the changes"})
        self.assertEqual(self.packed.goes, [])
        self.assertNotIn(KEY.encode(), self.reach())
        self.assertEqual((there / "src/app.py").read_text(), "one\n")

    def test_a_key_that_is_only_staged_is_found_too(self):
        for name in ("staged.py", "cleaned.py", "both.py", "deleted.py"):
            self.write(name, KEY)
        self.write("src/app.py", KEY)
        self.git("add", ".")
        self.write("cleaned.py", "gone from here, not from the index")
        self.write("both.py", KEY + "!")
        self.write("src/app.py", "gone here too")
        (self.repo / "deleted.py").unlink()
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), {
            "staged.py": "looks like a key", "both.py": "looks like a key", "cleaned.py": "key in the staged version",
            "src/app.py": "key in the staged version", "deleted.py": "key in the staged version"})
        self.assertNotIn(KEY.encode(), self.reach())
        self.assertEqual((there / "src/app.py").read_text(), "gone here too")
        self.assertEqual(self.git("show", ":src/app.py", cwd=there), "one\n")

    def test_a_key_on_disk_over_a_clean_staged_version(self):
        self.write("src/app.py", "two\n")
        self.git("add", ".")
        self.write("src/app.py", KEY)
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), {"src/app.py": "key in the changes"})
        self.assertNotIn(KEY.encode(), self.reach())
        self.assertEqual(self.git("show", ":src/app.py", cwd=there) + (there / "src/app.py").read_text(), "two\ntwo\n")

    def test_when_the_version_that_goes_has_a_key_too_that_is_said(self):
        self.write("src/app.py", KEY)
        self.commit()
        self.write("src/app.py", KEY + "\nmore")
        self.send()
        self.assertEqual(self.why(self.packed.stays), {"src/app.py": "key in the changes"})
        self.assertEqual(self.packed.goes, [("src/app.py", "looks like a key")])

    def test_every_name_that_begins_with_env_is_a_secret_but_three_samples(self):
        samples = (".env.example", "deep/.env.sample", ".ENV.template")
        secrets = (".env_local", ".env-prod", ".env2", ".envrc", "deep/.ENV_x", ".env.example.com", ".env.example.local", ".env.local.example", ".env.dist",
                   "my.env.example.env", "prod.tfstate.example")
        for name in (*samples, *secrets):
            self.write(name, WORD + name)
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(secrets, "secret"))
        self.assertTrue(all((there / name).exists() for name in samples))

    def test_another_name_of_a_file_that_stays_stays_too(self):
        self.write(".gitignore", "private.pem\n.env.ignored\n")
        self.write("known.txt", "x\n")
        self.commit()
        self.write(".env", "A=" + WORD)
        self.write(".env.ignored", "B=" + WORD)
        self.write("private.pem", "C=" + WORD)
        os.link(self.repo / ".env", self.repo / "hard.txt")
        os.link(self.repo / "private.pem", self.repo / "hard2.txt")
        self.write("copy.txt", "B=" + WORD)
        self.write("known.txt", "B=" + WORD)
        self.write(".env.empty", "")
        self.write("empty.txt", "")
        there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual({x: w for x, w in self.packed.stays if w == "the same as a secret"}, dict.fromkeys(("hard.txt", "hard2.txt", "copy.txt", "known.txt"), "the same as a secret"))
        self.assertEqual((there / "known.txt").read_text(), "x\n")
        self.assertTrue((there / "empty.txt").exists())

    def test_another_name_of_one_that_stays_stays_when_it_is_staged_and_at_any_size(self):
        """Staged, on disk or both, small or too large to search: one rule."""
        self.write(".gitignore", "ignored.key\n")
        self.commit()
        filler = {"small": "", "large": "x" * 9000}
        for size, more in filler.items():
            for name in ("backup.key", "ignored.key"):
                self.write(f"{size}/{name}", f"{size} {name} {WORD} {more}\r\n")
                os.link(self.repo / size / name, self.repo / size / f"{name}-link")
                self.write(f"{size}/{name}-copy", f"{size} {name} {WORD} {more}\r\n")
                self.write(f"{size}/{name}-unix", f"{size} {name} {WORD} {more}\n")       # as git stores it with text=auto
            self.git("add", "-f", *(f"{size}/{name}-{kind}" for name in ("backup.key", "ignored.key") for kind in ("link", "copy", "unix")))
            self.write(f"{size}/ignored.key-copy", "harmless by now")
        with mock.patch.object(P, "SCAN_MAX", 5000):
            there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual({x for x, why in self.packed.stays if why == "the same as a secret"},
                         {f"{size}/{name}-{kind}" for size in filler for name in ("backup.key", "ignored.key") for kind in ("link", "copy", "unix")})
        self.assertEqual((there / "small/ignored.key-copy").read_text(), "harmless by now")

    def test_a_staged_link_to_an_older_version_of_a_secret_stays(self):
        """The same file under two names, staged, then written to: its words differ now, and it is still that file."""
        self.write("backup.key", WORD)
        os.link(self.repo / "backup.key", self.repo / "data.bin")
        self.git("add", "data.bin")
        with open(self.repo / "backup.key", "a") as f:
            f.write(" and more")
        self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {"backup.key": "secret", "data.bin": "the same as a secret"})

    def test_what_a_link_that_stays_points_to_stays(self):
        self.write("settings.txt", WORD)
        os.symlink("settings.txt", self.repo / ".env")
        self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {".env": "secret", "settings.txt": "the same as a secret"})

    def test_an_empty_secret_keeps_no_other_empty_file(self):
        for name in (".env", "a/__init__.py", "b.txt"):
            self.write(name, "")
        self.git("add", ".env", "b.txt")
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), {".env": "secret"})
        self.assertTrue((there / "a/__init__.py").exists() and (there / "b.txt").exists())

    def test_a_file_is_hashed_as_git_hashes_it(self):
        for words in (b"a\r\nb\r\n", b"\r\r\n\r\r\r\nx\r", b"no end", b"a\n\r\n" * 9, b"x" * 50):
            (self.repo / "f").write_bytes(words)
            for rule in ("-text", "text eol=crlf"):
                want = self.git("-c", f"core.attributesFile={self.write('../rule', f'* {rule}')}", "hash-object", "f").strip()
                for piece in (1, 2, 3, 1000):
                    with self.subTest(words=words, rule=rule, piece=piece), mock.patch.object(P, "PIECE", piece), open(self.repo / "f", "rb") as f:
                        self.assertIn(want, P._objects(f, "sha1"))

    def test_a_copy_of_what_a_filter_closes_stays(self):
        self.write(".gitattributes", "closed.txt filter=git-crypt\n")
        self.commit()
        self.write("closed.txt", WORD)
        self.git("add", "closed.txt")
        self.write("closed.txt", "other words")
        self.write("copy.txt", WORD)
        self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {"closed.txt": "changed by a git filter", "copy.txt": "the same as a secret"})

    def test_a_sample_that_is_committed_and_equal_to_a_secret_is_no_reason(self):
        self.write(".env.example", "MODE=dev\n")
        self.commit()
        self.write(".env", "MODE=dev\n")
        self.write("mode.txt", "MODE=dev\n")
        self.send()
        self.assertEqual(self.why(self.packed.stays), {".env": "secret"})

    def test_one_too_large_to_search_is_named_and_its_beginning_is_searched(self):
        with mock.patch.object(P, "SCAN_MAX", 5000):
            self.write("staged.bin", "x" * 6000 + " " + KEY)
            self.git("add", "staged.bin")
            self.write("disk.bin", "y" * 6000)
            self.write("early.bin", KEY + " " + "z" * 6000)
            self.write("small.bin", "z")
            self.pack()
            self.packed = P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertEqual(self.packed.goes, [("disk.bin", "too large to search"), ("staged.bin", "too large to search")])
        self.assertEqual(self.why(self.packed.stays), {"early.bin": "looks like a key"})

    def test_a_secret_name_that_only_a_merge_brought_is_in_the_history(self):
        self.git("checkout", "-qb", "side")
        self.write("side.txt", "s")
        self.commit()
        self.git("checkout", "-q", "login")
        self.write("main.txt", "m")
        self.commit()
        self.git("merge", "-q", "--no-commit", "--no-ff", "side")
        self.write("evil/.env", WORD)
        self.commit("merge")
        self.git("rm", "-q", "-f", "evil/.env")
        self.git("commit", "-qm", "away")
        self.send()
        self.assertEqual(self.packed.goes, [("evil/.env", "in the history")])

    def test_what_git_was_told_to_overlook_stays_and_is_named(self):
        self.write("local.ini", "a\n")
        self.write("other.ini", "a\n")
        self.commit()
        self.git("update-index", "--skip-worktree", "local.ini")
        self.git("update-index", "--assume-unchanged", "other.ini")
        self.write("local.ini", WORD)
        self.write("other.ini", WORD)
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(("local.ini", "other.ini"), "git overlooks its changes"))
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual((there / "local.ini").read_text(), "a\n")

    def test_an_address_without_a_real_password_is_no_secret(self):
        for i, text in enumerate(("postgres://app:${PASSWORD}@db/x", "https://me:{token}@example.invalid", "redis://app:" + "z" * 8 + "@localhost/0")):
            self.write(f"new{i}.py", text)
        self.send()
        self.assertEqual(self.packed.stays, [])

    def test_one_that_was_removed_is_still_in_the_history_and_that_is_said(self):
        self.write("old/.env", WORD)
        self.commit()
        self.git("rm", "-q", "old/.env")
        self.git("commit", "-qm", "away")
        self.send()
        self.assertEqual(self.packed.goes, [("old/.env", "in the history")])

    def test_a_token_in_a_remote_other_branches_stashes_and_reflogs_stay(self):
        self.git("remote", "add", "origin", f"https://x-token:{WORD}@example.invalid/web.git")
        self.git("config", "http.extraHeader", "Authorization: " + WORD)
        for where in ("stash", "branch", "reset"):
            self.write("leak.txt", WORD + where)
            self.git("add", "leak.txt")
            if where == "stash":
                self.git("stash", "-q")
                continue
            if where == "branch":
                self.git("checkout", "-qb", "elsewhere")
            self.git("commit", "-qm", where)
            self.git(*(("checkout", "-q", "login") if where == "branch" else ("reset", "-q", "--hard", "HEAD^")))
        self.write("src/app.py", "two\n")
        there = self.send()
        self.same(there)
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.git("remote", cwd=there) + self.git("for-each-ref", "--format=%(refname)", cwd=there), "refs/heads/login\n")
        self.assertNotIn(WORD, "".join(p.read_text(errors="replace") for p in (there / ".git").rglob("*") if p.is_file()))

    def test_a_failure_never_repeats_what_git_said(self):
        with mock.patch.object(P.subprocess, "run", return_value=mock.Mock(returncode=1, stdout=b"", stderr=WORD.encode())):
            with self.assertRaises(P.CannotPack) as e:
                P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertNotIn(WORD, str(e.exception) + repr(e.exception.__cause__))

    def test_the_file_is_private(self):
        self.pack()
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)


class There(Case):
    """The other computer has git settings, hooks and folders of its own."""

    def test_a_full_disk_is_called_that_at_every_step(self):
        self.pack()
        whole, real = self.out.read_bytes(), shutil.which("git")
        for step, words in (("init", "fatal: cannot mkdir x: No space left on device"), ("fetch", "fatal: sha1 file write error. Out of diskspace"),
                            ("read-tree", "error: could not write: Disk quota exceeded")):
            with self.subTest(step):
                self.out.write_bytes(whole)
                self.write("git", f'#!/bin/sh\ncase " $* " in *" {step} "*) echo "{words}" >&2; exit 128;; esac\nexec "{real}" "$@"\n', self.t / "bin").chmod(0o755)
                with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
                    self.assertEqual(self.unpack(ok=4), "this computer has no room for the project\n")
                self.assertEqual(os.listdir(self.far), [])
        self.out.write_bytes(whole)
        self.write("mktemp", "#!/bin/sh\necho 'mktemp: No space left on device' >&2; exit 1\n", self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            self.assertEqual(self.unpack(ok=4), "this computer has no room for the project\n")

    def test_both_sides_take_the_same_names(self):
        for name, fine in ((".dotfiles", True), ("..x", True), (".github", True), (".", False), ("..", False), (".git", False), (".GiT", False), (".ssh", False),
                           (".SSH", False), ("-n", False), ("a\nb", False), ("", False)):
            with self.subTest(name):
                self.assertEqual(P.can_arrive(name), fine)
                self.pack()
                there = self.unpack(name, ok=0 if fine else 2)
                self.assertEqual(there.name if fine else os.listdir(self.far), name if fine else [])
                if fine:
                    shutil.rmtree(there)
        self.repo = self.repo.rename(self.t / "-web")
        with self.assertRaisesRegex(P.CannotPack, "folder's name"):
            self.pack()

    def test_none_of_its_git_settings_hooks_or_filters_runs(self):
        self.write("words.txt", "as they are\n")
        self.commit()
        self.write(".gitattributes", "*.txt filter=up\n")
        self.commit()
        ran, hooks = self.t / "ran", self.t / "hooks"
        hooks.mkdir()
        for name in ("reference-transaction", "post-checkout", "post-index-change"):
            self.write(name, f"#!/bin/sh\necho {name} >>'{ran}'\n", hooks).chmod(0o755)
        text = (f"[core]\n\thooksPath = {hooks}\n\tfsmonitor = \"echo monitor >>'{ran}'; false\"\n\tattributesFile = {self.t}/attributes\n[init]\n\ttemplateDir = {self.t}/template\n"
                f"[filter \"up\"]\n\tsmudge = \"echo smudge >>'{ran}'; tr a-z A-Z\"\n\tclean = tr A-Z a-z\n\trequired = true\n")
        self.write("attributes", "*.py filter=up\n", self.t)
        self.write("template/hooks/reference-transaction", f"#!/bin/sh\necho template >>'{ran}'\n", self.t).chmod(0o755)
        settings = self.write("settings", text, self.t)
        one = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "include.path", "GIT_CONFIG_VALUE_0": str(settings)}
        for where, env in (("global", {"GIT_CONFIG_GLOBAL": str(settings)}), ("system", {"GIT_CONFIG_SYSTEM": str(settings)}), ("inherited", one),
                           ("parameters", {"GIT_CONFIG_PARAMETERS": f"'include.path'='{settings}'"}), ("home", {}), ("xdg", {"XDG_CONFIG_HOME": str(self.t / "xdg")}),
                           ("template", {"GIT_TEMPLATE_DIR": str(self.t / "template")})):
            with self.subTest(where):
                (self.far / ".gitconfig").write_text(text if where == "home" else "")
                self.write("xdg/git/config", text, self.t)
                self.pack()
                sent = shutil.copy(self.out, self.t / "sent.bundle")
                r = subprocess.run(["sh", str(ROOT / "assets/remote/unpack.sh"), sent, "web"], cwd=self.far, capture_output=True, text=True,
                                   env={"PATH": os.environ["PATH"], "HOME": str(self.far), **env})
                self.assertEqual(r.returncode, 0, r.stderr)
                there = Path(r.stdout.splitlines()[-1])
                self.assertEqual(((there / "words.txt").read_text(), (there / "src/app.py").read_text()), ("as they are\n", "one\n"))
                self.assertEqual(ran.read_text() if ran.exists() else "", "")

    def test_there_is_one_way_to_call_git(self):
        text = (ROOT / "assets/remote/unpack.sh").read_text()
        body = text.replace(text[text.index("g() {"):text.index('"$@"; }')], "")
        calls = [x for x in body.splitlines() if re.search(r"(?<![\w./-])git ", x.split("#")[0]) and "command -v git" not in x and "git is too old" not in x]
        self.assertEqual(calls, [], "git without its protection")
        self.assertEqual(len(re.findall(r"\b(?:g|try) [a-z]", body)), 13)

    def race(self, folder):
        """Unpack while somebody makes ~/web at the last moment: between the look and the rename."""
        real = shutil.which("mv")
        self.write("mv", f'#!/bin/sh\nif [ ! -e "$HOME/raced" ]; then : >"$HOME/raced"; {folder}; fi\nexec "{real}" "$@"\n', self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            there = self.unpack()
        (self.far / "raced").unlink()
        return there

    def test_a_folder_that_appears_at_the_last_moment_is_never_touched(self):
        self.pack()
        # as if it had just been made: whatever is at the name by then, with something in it
        there = self.race('mkdir -p "$HOME/web"; echo mine >"$HOME/web/file"')
        self.assertEqual(there.name, "web-2")
        self.assertEqual(sorted(os.listdir(self.far / "web")), ["file"])
        self.assertEqual((there / "README.md").read_text(), "hello\n")
        shutil.rmtree(self.far / "web")
        shutil.rmtree(there)
        self.pack()
        there = self.race('rmdir "$HOME/web" 2>/dev/null; echo mine >"$HOME/web"')
        self.assertEqual((there.name, (self.far / "web").read_text()), ("web-2", "mine\n"))

    def test_it_renames_without_gnu_mv(self):
        self.pack()
        self.write("mv", "#!/bin/sh\necho 'mv: illegal option -- T' >&2; exit 64\n", self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            self.assertEqual(self.unpack().name, "web")
        self.same(self.far / "web")

    def test_only_its_own_abandoned_folders_go(self):
        gone = subprocess.Popen(["true"])
        gone.wait()
        mine = self.far / ".kirx-unpack-AbCdEf"
        other = [self.far / x for x in (".kirx-unpack-notes-of-mine", ".kirx-unpack-GhIjKl", ".kirx-unpack-MnOpQr", ".kirx-unpack-StUvWx")]
        for folder in (mine, *other[:3]):
            folder.mkdir()
        (mine / "pid").write_text(f"kirx-unpack {gone.pid}\n")
        (other[0] / "pid").write_text(f"kirx-unpack {gone.pid}\n")     # not a name mktemp makes
        (other[1] / "pid").write_text(f"{gone.pid}\n")                 # not our mark
        (other[2] / "pid").write_text(f"kirx-unpack {os.getpid()}\n")  # still going
        other[3].symlink_to(self.t / "state")                          # a link to somewhere else
        self.write("state/pid", f"kirx-unpack {gone.pid}\n", self.t)
        self.pack()
        sent = shutil.copy(self.out, self.t / "sent.bundle")
        subprocess.run(["sh", str(ROOT / "assets/remote/unpack.sh"), sent, "web"], env={"PATH": os.environ["PATH"], "HOME": str(self.far)}, cwd=self.far, check=True, capture_output=True)
        self.assertEqual(sorted(x for x in os.listdir(self.far) if x.startswith(".kirx")), sorted(x.name for x in other))


class Command(Case):
    def run_it(self, *args, cwd=None):
        env = {**os.environ, "KITTYMUX_STATE": str(self.state)}
        before = everything(self.repo)
        # a test run in the background hands down "ignore Ctrl+C"
        r = subprocess.run([str(ROOT / "bin/kirx"), "continue", *args], cwd=cwd or self.repo, env=env, capture_output=True, text=True, timeout=60,
                           preexec_fn=lambda: signal.signal(signal.SIGINT, signal.default_int_handler))
        self.assertEqual(everything(self.repo), before)
        self.assertFalse(list(self.state.glob("pack-tmp/*")), "the copy was left behind")
        return r

    def test_the_dry_run_says_what_goes_and_what_stays_and_keeps_nothing(self):
        self.write("old.pem", "x")
        self.commit()
        self.write("src/app.py", "two\n")
        self.write(".env", WORD)
        self.write("esc\033[31m\n.env", WORD)
        for i in range(20):
            self.write(f"{i}.log", "x")
        r = self.run_it("--dry-run", cwd=self.repo / "src")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn("web, branch login\n  1 changed file, ", r.stdout)
        for line in (r"  \.env +holds a secret, by its name", r"  esc \[31m \.env +holds", r"  0\.log +ignored by git", r"  and 8 more: ignored by git", r"  old\.pem +committed before"):
            self.assertRegex(r.stdout, line)
        self.assertNotIn(WORD, r.stdout)
        self.assertNotIn("\033", r.stdout)

    def test_a_long_list_of_new_files_is_cut_and_shown_whole_when_asked(self):
        for i in range(45):
            self.write(f"new{i:02}.py", "x")
        self.write("long/" + "n" * 90 + "/end.py", "x")
        r = self.run_it("--dry-run")
        named = re.findall(r"^  (?:new\d\d\.py|long/n{90}/end\.py)$", r.stdout, re.M)
        self.assertEqual(len(named), 40)
        self.assertIn("  and 6 more. To see all: kirx continue --dry-run --all\n", r.stdout)
        r = self.run_it("--dry-run", "--all")
        self.assertEqual(len(re.findall(r"^  (?:new\d\d\.py|long/n{90}/end\.py)$", r.stdout, re.M)), 46)
        self.assertNotIn(" more", r.stdout)

    def test_ctrl_c_ends_it_with_one_sentence(self):
        real = shutil.which("git")
        self.write("git", f'#!/bin/sh\n[ "$1" != check-attr ] || {{ kill -INT $PPID; sleep 1; }}\nexec "{real}" "$@"\n', self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            r = self.run_it("--dry-run")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (130, "", "kirx continue: Stopped. Nothing was sent.\n"))

    def test_a_full_disk_is_one_sentence(self):
        """Whoever meets it first: git, in either of its wordings, or Python at any of its own writes."""
        room, full = "This computer has no room for the copy.", OSError(errno.ENOSPC, "No space left on device")
        for words in ("error: No space left on device", "fatal: sha1 file write error. Out of diskspace", "fatal: Disk quota exceeded"):
            real = P._Git.__call__

            def git(this, *args, words=words, **kw):
                if args[0] == "update-index":
                    raise P._Failed("update-index", 128, words)
                return real(this, *args, **kw)
            self.write("new.txt", "x")
            with self.subTest(words), mock.patch.object(P._Git, "__call__", git), self.assertRaisesRegex(P.CannotPack, room):
                self.pack()
        self.write("git", f"#!/bin/sh\n[ \"$1\" = update-index ] || exec '{shutil.which('git')}' \"$@\"\necho 'fatal: unable to write new index file' >&2; exit 128\n", self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            with mock.patch.object(P.shutil, "disk_usage", return_value=mock.Mock(free=0)), self.assertRaisesRegex(P.CannotPack, room):
                self.pack()
        for where, what in ((P.os, "makedirs"), (P.tempfile, "mkdtemp"), (P.os, "mkdir"), (P.shutil, "copy2"), (P.shutil, "copyfileobj")):
            with self.subTest(what), mock.patch.object(where, what, side_effect=full), self.assertRaisesRegex(P.CannotPack, room):
                P.pack(str(self.repo), str(self.out), str(self.state))
        with mock.patch.object(P.tempfile, "mkdtemp", side_effect=PermissionError(13, "no")), self.assertRaisesRegex(P.CannotPack, "could not be written"):
            P.pack(str(self.repo), str(self.out), str(self.state))

    def test_every_reason_has_words(self):
        source = (ROOT / "python/kittymux_pack.py").read_text()
        from kirx_cli import continue_on
        for why in continue_on.STAYS | continue_on.GOES:
            self.assertIn(f'"{why}"', source)
        p = P.Pack("/x", stays=[("a", w) for w in continue_on.STAYS], goes=[("a", w) for w in continue_on.GOES], moving=["a"])
        self.assertEqual(len(continue_on.report(p, "x")), 2 + 2 + len(continue_on.STAYS) + 2 + len(continue_on.GOES) + 3 + 3)

    def test_it_sends_nothing_yet_and_says_why_it_cannot_pack(self):
        self.assertEqual([self.run_it(*a).returncode for a in ((), ("studio",), ("--dry-run", "a", "b"), ("--dry-run", "--x"), ("--help",))], [2, 2, 2, 2, 0])
        r = self.run_it("--dry-run", str(self.far))
        self.assertEqual((r.returncode, r.stderr), (1, "kirx continue: Git cannot read this folder as a project.\n"))


if __name__ == "__main__":
    unittest.main()
