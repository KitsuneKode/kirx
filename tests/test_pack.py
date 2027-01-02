"""Packing a project for another computer: nothing of it is lost, no secret is in the file, and the repository is the same to the
last byte afterwards, also when the packing is killed. Real git, real repositories, the real script of the other side. Every
secret here is filler made at run time."""
import hashlib
import os
import re
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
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


class Secrets(Case):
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
        self.write("keys/id_ed25519.pub", "public\n")
        self.write(".env.example", "MODE=\n")
        there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {
            ".env": "secret changes", "new/.env.local": "secret", "staged/server.pem": "secret", "promised/.npmrc": "secret",
            "UPPER/.ENV": "secret", "keys/id_ed25519": "secret"})
        self.assertEqual((there / ".env").read_text(), "MODE=dev\n")
        self.assertTrue((there / ".env.example").exists() and (there / "keys/id_ed25519.pub").exists())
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

    def test_every_name_that_begins_with_env_is_a_secret_but_not_a_sample(self):
        for name in (".env_local", ".env-prod", ".env2", ".envrc", "deep/.ENV_x", ".env.sample", ".env.example"):
            self.write(name, WORD + name)
        self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys((".env_local", ".env-prod", ".env2", ".envrc", "deep/.ENV_x"), "secret"))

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
        self.assertEqual(self.why(p.stays), {"plan.txt": "changed by a git filter"})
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
        stop = threading.Event()
        self.write("busy.txt", "0")

        def writer():
            n = 0
            while not stop.is_set():
                n += 1
                self.write("busy.txt", "w" * (n % 5000))
                self.write("src/app.py", "w" * (n % 5000))
        t = threading.Thread(target=writer)
        t.start()
        try:
            p = P.pack(str(self.repo), str(self.out), str(self.state))
        finally:
            stop.set()
            t.join()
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
        for name in ("", "../x", "a/b", ".ssh", "-n"):
            self.pack()
            self.unpack(name, ok=2)
            self.assertEqual(os.listdir(self.far), [])


class There(Case):
    """The other computer has git settings, hooks and folders of its own."""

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
        self.assertEqual(len(re.findall(r"\bg [a-z]", body)), 11)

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
        r = subprocess.run([str(ROOT / "bin/kirx"), "continue", *args], cwd=cwd or self.repo, env=env, capture_output=True, text=True, timeout=60)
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
