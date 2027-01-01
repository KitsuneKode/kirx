"""Compare installed launchers in private sessions. Requires a release build."""
import concurrent.futures
import fcntl
import json
import os
from pathlib import Path
import pty
import shutil
import socket
import subprocess
import tempfile
import termios
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "native/target/release"
STATUS, TABS = ROOT / "bin/mux-status", ROOT / "bin/kirx"


def invoke(env, mode, *cmd, data=b""):
    p = subprocess.run(cmd, input=data, capture_output=True, timeout=4, start_new_session=True,
                       env=dict(env, KIRX_NATIVE_HOOKS=mode))
    return p.returncode, p.stdout, p.stderr


class Hooks(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name)
        self.env = dict(HOME=tmp.name, PATH=f"{root}:{os.environ['PATH']}", KITTYMUX_STATE=tmp.name,
                        KITTYMUX_SOCKET_DIRS=tmp.name, REX_AUTOSTART="0", LC_ALL="C.UTF-8")
        for name, version in (("status", 2), ("read", 3)):
            binary = RELEASE / f"kirx-{name}"
            self.assertTrue(binary.is_file(), f"build {binary} first")
            self.assertRegex(subprocess.check_output([binary, "--kirx-abi"]).decode(), rf"^{name}-{version}-[0-9a-f]{{16}}$")

    def files(self):
        return {f.name: (f.stat().st_mode, f.read_bytes()) for f in self.root.iterdir() if f.is_file()}

    def compare(self, *cmd, data=b""):
        before = self.files()
        shell = invoke(self.env, "python", *cmd, data=data)
        self.assertEqual(self.files(), before)
        self.assertEqual(invoke(self.env, "native", *cmd, data=data), shell)
        self.assertEqual(self.files(), before)
        return shell

    def test_hook(self):
        for args in ([], ["bogus"], ["--msg"], ["working"], ["--msg", "clear", "idle"], ["--msg", b"a\xffb", "waiting"],
                     ["--msg", "a\nb\r\tc\x1b]0;evil\x07\x01", "waiting"],
                     ["--msg", "a" + "界😀" * 90, "waiting"], ["--msg", "", "done"],
                     ["done", "ignored", '{"last-assistant-message":"Done. Next?"}']):
            with self.subTest(args=args):
                self.compare(STATUS, "--print", *args)
        for msg in ("**Ready?**", "Done.\n1) *What next?*”", "Done.\n```\nwhat?\n```",
                    "```\nopen?", "Statement.", "Use src/a.rs?", "A? B: **Next?**", "雪😀?\n\n"):
            self.compare(STATUS, "--print", "done", data=json.dumps({"last_assistant_message": msg}).encode())
        for data in (b"{}", b"oops", b'{"message":"first\\nsecond"}', b'{"message":false,"last-assistant-message":"yes"}'):
            self.compare(STATUS, "--print", "waiting", data=data)
        self.assertEqual(self.compare(STATUS, "working"), (0, b"", b""))
        self.env.update(KITTY_LISTEN_ON=f"unix:{self.root}/missing", KITTY_WINDOW_ID="7")
        self.assertEqual(self.compare(STATUS, "done"), (0, b"", b""))

    def test_tty(self):
        def controlling_tty():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)

        for mode in ("python", "native"):
            master, slave = pty.openpty()
            try:
                cmd = [STATUS, "--msg", "Allow 界?", "waiting"]
                expected = invoke(self.env, "python", STATUS, "--print", *cmd[1:])[1]
                p = subprocess.run(cmd, env=dict(self.env, KIRX_NATIVE_HOOKS=mode), stdin=slave,
                                   preexec_fn=controlling_tty, capture_output=True, timeout=4)
                self.assertEqual((p.returncode, p.stdout, p.stderr), (0, b"", b""))
                os.set_blocking(master, False)
                self.assertEqual(os.read(master, 4096), expected)
            finally:
                os.close(slave)
                os.close(master)

    def test_tabs(self):
        path = self.root / "tabs.json"
        self.compare(TABS, "tabs", "--json")
        windows = [None, 7, {}, {"kitty_pid": 0}, {"kitty_pid": True}, {"kitty_pid": False}, {"kitty_pid": "123"}, {"kitty_pid": 2147483647},
                   {"kitty_pid": os.getpid(), "tabs": [{"title": "雪😀\x1b]0;evil\x07\n\\\" \x7f", "a": False}]},
                   {"kitty_pid": os.getppid(), "tabs": [{"z": [], "since": 0.000012, "a": [1.0, -0.0, -1.2e-5, 1e-6, 1e17, 1e-100, 1e100, None]}]}]
        for data in (b"{", b"\xff", b"null", b'{"windows":{}}',
                     b'{"windows":[{"n":-0,"big":123456789012345678901}]}', json.dumps({"windows": windows}).encode()):
            path.write_bytes(data)
            path.chmod(0o600)
            self.compare(TABS, "tabs", "--json")
        # The native command itself must handle the normal case without falling back.
        self.assertEqual(invoke(self.env, "native", RELEASE / "kirx-read", "tabs", "--json"),
                         invoke(self.env, "python", TABS, "tabs", "--json"))
        self.env.update(KITTYMUX_STATE="", XDG_STATE_HOME=str(self.root))
        (self.root / "kittymux").mkdir()
        path.rename(self.root / "kittymux/tabs.json")
        self.compare(TABS, "tabs", "--json")

    def read(self, *args, fallback=False):
        before = self.files()
        start = time.time()
        expected = invoke(self.env, "python", TABS, *args)
        self.assertEqual(before, self.files())
        actual = invoke(self.env, "native", TABS, *args)
        direct = invoke(self.env, "native", RELEASE / "kirx-read", *args)

        def normalize(result):
            code, out, err = result
            if args[0] == "inbox" and code == 0:
                # Only this clock sample varies. Check its spelling and range.
                updated = json.loads(out)["updated"]
                self.assertTrue(round(start, 1) <= updated <= round(time.time(), 1))
                stamp = f'\n "updated": {updated:.1f},'.encode()
                self.assertIn(stamp, out)
                out = out.replace(stamp, b"")
            return code, out, err

        if os.getenv("KIRX_READ_CONTROL") == "1":
            actual = actual[0], actual[1] + b" ", actual[2]
        self.assertEqual(normalize(actual), normalize(expected))
        if fallback:
            self.assertEqual(direct, (75, b"", b""))
        else:
            self.assertEqual(normalize(direct), normalize(expected))
        self.assertEqual(before, self.files())
        return actual

    def test_target(self):
        path = self.root / "tabs.json"
        self.read("target", "missing")
        path.write_bytes(b"{")
        self.read("target", "missing", fallback=True)
        pid = os.getpid()
        kid = "kid:" + "ab" * 8
        windows = [
            dict(kitty_pid=2147483647, tabs=[dict(members=[dict(window_id=8, active=True, title="stale")])]),
            dict(kitty_pid=pid, tabs=[dict(tab_id=3, title="tab", members=[
                dict(window_id=1, kind="pane", title="cut", full_title="雪😀", active=True, kid=kid),
                dict(window_id=2, kind="dock"), dict(window_id=3, kind="overlay"),
                dict(window_id=4, title="same", kid="bad"), dict(window_id=5)])]),
            dict(kitty_pid=str(os.getppid()), tabs=[dict(windows=[dict(window_id="1", title="same")])])]
        path.write_text(json.dumps(dict(windows=windows)))
        for query in ("  雪😀 ", kid, f"kitty:{pid}:1", "1", "01", "same", "tab", "cut", "stale", "2", "3", "", "help"):
            with self.subTest(query=query):
                self.read("target", query)
        self.read("target")
        self.read("target", "a", "b")
        self.read("target", "don't\n", fallback=True)

    def test_read_log(self):
        log = self.root / "inbox.jsonl"
        for cmd in ("inbox", "activity"):
            self.read(cmd, "--json")
        events = [dict(op="add", id=f"test-{i}", t=i // 2 + 0.1, pid=7, w=str(i), status="unread",
                       agent="codex", title="雪😀", kind="question", severity="needs-you" if i == 0 else "info",
                       sources=["hook"], body="Synthetic question?", nested={"z": True, "a": ["界"]}) for i in range(70)]
        ops = [*events, dict(op="ack", ids=["test-2"], t=41, status="dismissed", auto=True),
               dict(op="restore", ids=["test-2"]), dict(op="ack", pid=7, w=3, t=42),
               dict(op="away_seen", t=43, ids=["test-5"]), dict(events[-1], id="fresh", t=36, sources=["screen"]),
               dict(events[-1], id="compact", _folded=True), dict(op="unknown")]
        log.write_text("\n".join(map(json.dumps, ops)))
        (self.root / "inbox-snapshot.json").write_text("{}")
        self.read("inbox", "--json")
        self.read("inbox", "list", "--all", "--json", "--limit", "2")
        self.read("inbox", "--limit", "bad", "--json", fallback=True)
        result = self.read("activity", "--json")
        self.assertNotIn(b"body", result[1])
        with log.open("a") as f:
            f.write('\n{"op":"clear","all":true}\n')
        self.read("inbox", "--json")
        self.read("activity", "--json")
        limit = dict(events[0], kind="limit", reset_at=3700, t=40.0)
        reports = [limit, dict(limit, id="earlier", w="2", t=12.0, sources=["agent"]),
                   dict(limit, id="separate", reset_at=7200, w="3")]
        log.write_text("\n".join(map(json.dumps, reports)))
        self.read("inbox", "--json")
        for extra in (b'{"op":', b'{"value":"\xff"}', json.dumps(dict(events[-1], id="new", t=39, prompt_fp="test")).encode()):
            log.write_bytes(json.dumps(events[-1]).encode() + b"\n" + extra)
            for cmd in ("inbox", "activity"):
                self.read(cmd, "--json", fallback=True)

    def test_activity_journal(self):
        journal = self.root / "agent-sessions.json"
        record = dict(agent="codex", last=time.time(), cwd=str(self.root), argv=["codex", "--token", "private-argument"])
        journal.write_text(json.dumps({"records": {"sample": record}}))
        self.assertNotIn(b"private-argument", self.read("activity", "--json")[1])
        record["last"] = "invalid"
        journal.write_text(json.dumps({"records": {"sample": record}}))
        # The picker raises on this broken timestamp even with no live windows.
        self.read("activity", "--json", fallback=True)

    def test_activity_socket(self):
        # Both kitties have pane 1. The stale focused scan entry is gone from ls.
        pids = [os.getpid(), os.getppid()]
        self.env["KITTY_LISTEN_ON"] = f"unix:{self.root}/mykitty-{pids[1]}"
        self.env["KITTY_WINDOW_ID"] = "8"
        for pid in pids:
            (self.root / f"scan-{pid}.json").write_text(json.dumps({
                "1": dict(agent="codex", state="waiting", reason="Continue?"),
                "8": dict(agent="claude", state="working")}))
        self.read("activity", "--json")  # missing sockets
        servers = []
        for pid in pids:
            server = socket.socket(socket.AF_UNIX)
            self.addCleanup(server.close)
            server.bind(str(self.root / f"mykitty-{pid}"))
            server.listen()
            servers.append(server)
        stub = self.root / "kitty"
        stub.write_text("""#!/usr/bin/env python3
import socket,sys
with socket.socket(socket.AF_UNIX) as s:
    s.settimeout(.04)
    s.connect(sys.argv[3][5:])
    try: s.recv(1)
    except TimeoutError: pass
""")
        stub.chmod(0o700)
        self.read("activity", "--json", fallback=True)
        for server in servers:
            server.setblocking(False)
            for _ in range(2):  # one per launcher, none from the native probe
                server.accept()[0].close()
            with self.assertRaises(BlockingIOError):
                server.accept()
        data = [dict(is_focused=True, tabs=[dict(id=1, title="雪", windows=[dict(
            id=1, title="雪", cwd="", foreground_processes=[dict(cmdline=["codex", "private-argument"])])])])]
        stub.write_text("#!/bin/bash\nprintf '%s\\n' '" + json.dumps(data) + "'\n")
        windows = json.loads(self.read("activity", "--json", fallback=True)[1])["windows"]
        self.assertEqual([(w["pid"], w["w"]) for w in windows], [(p, 1) for p in reversed(pids)])
        self.assertNotIn("private-argument", str(windows))
        for pid in pids:
            (self.root / f"scan-{pid}.json").write_text("{}")
        self.read("activity", "--json")
        (self.root / f"scan-{pids[0]}.json").write_text("{")
        self.read("activity", "--json", fallback=True)

    def test_concurrent_delivery(self):
        # The hook writes no files. Capture the exact argv that kitty would receive, one per pane.
        stub = self.root / "kitty"
        stub.write_text('#!/bin/bash\numask 077\nprintf "%s\\0" "$@" > "$HOME/$KITTY_WINDOW_ID"\n')
        stub.chmod(0o700)

        def one(i):
            env = dict(self.env, KITTY_WINDOW_ID=str(i), KITTY_LISTEN_ON="unix:/private/" + str(i % 2), TMUX="private")
            return invoke(env, mode, STATUS, "--msg", f"ask 界 {i}\n\x1b", "waiting")

        results = []
        for mode in ("python", "native"):
            with concurrent.futures.ThreadPoolExecutor(20) as pool:
                codes = list(pool.map(one, range(20)))
            self.assertEqual(codes, [(0, b"", b"")] * 20)
            results.append(self.files())
            for i in range(20):
                p = self.root / str(i)
                self.assertEqual(p.stat().st_mode & 0o777, 0o600)
                p.unlink()
        self.assertEqual(*results)

    def test_parallel_replacement(self):
        # Compare the isolated write primitive to the scanner's existing atomic publisher.
        helper = RELEASE / "examples/write_fixture"
        self.assertTrue(helper.is_file(), "build -p kirx-state --example write_fixture")
        python = ["python3", "-c", "import sys, kittymux_agentsnap as snap; "
                  "snap._write(sys.argv[1], sys.stdin.read())", self.root / "fixture.json"]
        env = dict(self.env, PYTHONPATH=str(ROOT / "python"))
        data = json.dumps({"title": "界" * 2000}, ensure_ascii=False).encode()
        results = []
        for mode, cmd in (("python", python), ("native", [helper])):
            with concurrent.futures.ThreadPoolExecutor(20) as pool:
                calls = [pool.submit(invoke, env, mode, *cmd, data=data) for _ in range(20)]
                self.assertEqual([call.result() for call in calls], [(0, b"", b"")] * 20)
            results.append(self.files())
            self.assertEqual(results[-1], {"fixture.json": (0o100600, data)})
            (self.root / "fixture.json").unlink()
        self.assertEqual(*results)

    def checkout(self):
        # A real tree, so editing the copy can simulate a pull without rebuilding.
        root = self.root / "checkout"
        for name in ("bin", "lib", "python", "native"):
            shutil.copytree(ROOT / name, root / name, ignore=shutil.ignore_patterns("target", "__pycache__"))
        release = root / "native/target/release"
        release.mkdir(parents=True)
        return root, release

    def stub(self, release, name, script):
        # The real probe must validate this synthetic checkout first.
        path = release / f"kirx-{name}"
        probe = RELEASE / path.name
        path.write_text('#!/bin/bash\nif [[ $1 == --kirx-abi ]]; then exec "'
                        + str(probe) + '" "$@"; fi\n' + script + '\n')
        path.chmod(0o700)

    def test_failed_writes(self):
        with open("/dev/full", "wb") as full:
            for exe in (TABS, RELEASE / "kirx-read"):
                for args, dest in [(("inbox", "--json"), "stdout"), (("target", "missing"), "stderr")]:
                    with self.subTest(exe=exe, dest=dest):
                        streams = dict(stdout=subprocess.PIPE, stderr=subprocess.PIPE)
                        streams[dest] = full
                        p = subprocess.run([exe, *args], env=self.env, timeout=3, **streams)
                        self.assertEqual(p.returncode, 120)

    def test_full_device_matches_python(self):
        # A small reply can fail in the interpreter's final flush (120).
        # A large reply can fail in print itself (1), depending on Python.
        with open("/dev/full", "wb") as full:
            def run(mode):
                result = subprocess.run([TABS, "inbox", "--json"], stdout=full, stderr=subprocess.PIPE,
                                        env=dict(self.env, KIRX_NATIVE_HOOKS=mode), timeout=4)
                return result.returncode, result.stderr

            for size in (0, 4000):
                events = [dict(op="add", id=f"sample-{i}", t=i, pid=7, w=str(i), kind="question",
                               status="unread", body="x" * size) for i in range(60)]
                (self.root / "inbox.jsonl").write_text("\n".join(map(json.dumps, events)))
                with self.subTest(size=size):
                    expected = run("python")
                    self.assertNotEqual(expected[0], 0)
                    self.assertEqual(run("native"), expected)

    def test_packaged_helpers(self):
        root, release = self.checkout()
        (root / "RELEASE").write_text("v0.0.1\n")
        for path in (root / "native").iterdir():
            if path.name != "target":
                shutil.rmtree(path) if path.is_dir() else path.unlink()
        for name, args, source in [
            ("read", ["kirx", "tabs", "--json"], "python/kirx_cli/common.py"),
            ("status", ["mux-status", "--print", "working"], "lib/mux-status.sh"),
        ]:
            with self.subTest(helper=name):
                exe = release / f"kirx-{name}"
                shutil.copy(RELEASE / exe.name, exe)
                cmd = [root / "bin" / args[0], *args[1:]]
                expected = invoke(self.env, "python", *cmd)
                # The source tree exports the exact build identity for the archive.
                identity = subprocess.check_output([RELEASE / exe.name, "--kirx-abi", ROOT])
                manifest = exe.with_suffix(".manifest")
                self.assertEqual(invoke(self.env, "native", exe, "--kirx-abi"), (75, b"", b""))
                manifest.write_bytes(identity)
                self.assertEqual(invoke(self.env, "native", exe, "--kirx-abi"), (0, identity, b""))
                self.assertEqual(invoke(self.env, "native", *cmd), expected)
                self.stub(release, name, "echo ran")
                self.assertEqual(invoke(self.env, "native", *cmd), (0, b"ran\n", b""))
                manifest.write_text("stale\n")
                self.assertEqual(invoke(self.env, "native", *cmd), expected)
                manifest.write_bytes(identity)
                with (root / source).open("a") as f:
                    f.write("\n")
                self.assertEqual(invoke(self.env, "native", *cmd), expected)

    def test_late_reader(self):
        path = self.root / "tabs.json"
        path.write_text(json.dumps(dict(windows=[dict(title="t" * 300000)])))
        for exe in (TABS, RELEASE / "kirx-read"):
            with self.subTest(exe=exe):
                r, w = os.pipe()
                try:
                    os.set_blocking(w, False)
                    fcntl.fcntl(w, fcntl.F_SETPIPE_SZ, 4096)
                    p = subprocess.run([exe, "tabs", "--json"], env=self.env, stdout=w, timeout=3)
                    self.assertEqual(p.returncode, 120)
                    self.assertTrue(os.read(r, 4096).startswith(b"{"))
                finally:
                    os.close(r)
                    os.close(w)

    def test_source_change(self):
        root, release = self.checkout()
        for name, cmd, files in [
            ("read", [root / "bin/kirx", "tabs", "--json"],
             ["python/kittymux_inbox.py", "python/kirx_cli/target.py", "native/hooks/src/bin/kirx-read/activity.rs",
              "python/kittymux_retired.py", "python/kittymux_cliargs.py", "python/kirx_cli/common.py",
              "python/kittymux_launcher.py"]),
            ("status", [root / "bin/mux-status", "--print", "working"],
             ["lib/mux-status.sh", "native/hooks/src/question.rs", "native/kitty/src/lib.rs"]),
        ]:
            self.stub(release, name, "echo ran")
            expected = invoke(self.env, "python", *cmd)
            self.assertEqual(invoke(self.env, "native", *cmd), (0, b"ran\n", b""))
            for filename in files:
                path = root / filename
                original, stamp = path.read_bytes(), path.stat().st_mtime_ns
                with self.subTest(filename=filename):
                    try:
                        path.write_bytes(original + b"\n")
                        os.utime(path, ns=(stamp, stamp))
                        self.assertEqual(invoke(self.env, "native", *cmd), expected)
                    finally:
                        path.write_bytes(original)

    def test_failed_install(self):
        root, release = self.checkout()
        # Stop after the build section. A failed build may leave one fresh
        # helper behind even though its sibling did not finish.
        install = (ROOT / "install.sh").read_text().split("if (( BUILD_CARDS ));")[0]
        (root / "install.sh").write_text(install)
        for tool in ("kitty", "cargo", "rustc", "fzf", "jq"):
            path = self.root / tool
            path.write_text("#!/bin/bash\necho 'kitty 0.51.1'\n")
            path.chmod(0o700)
        (self.root / "cargo").write_text(
            '#!/bin/bash\ncd "$HOME/checkout/native/target/release"\n'
            'if [[ -f kirx-read || -f kirx-status ]]; then touch "$HOME/stale"; fi\n'
            'touch kirx-status\nexit 1\n')
        for name in ("read", "status"):
            self.stub(release, name, "echo stale")
        subprocess.run(["bash", root / "install.sh"], env=self.env, check=True, capture_output=True)
        self.assertFalse((self.root / "stale").exists())
        self.assertFalse(list(release.glob("kirx-*")))

        # Installing a source-free release must not clear its helper pairs.
        (root / "RELEASE").write_text("v0.0.1\n")
        (root / "native/Cargo.toml").unlink()
        for name in ("read", "status"):
            self.stub(release, name, "echo packaged")
            (release / f"kirx-{name}.manifest").write_bytes(
                subprocess.check_output([RELEASE / f"kirx-{name}", "--kirx-abi"]))
        before = {f.name: f.read_bytes() for f in release.iterdir()}
        subprocess.run(["bash", root / "install.sh"], env=self.env, check=True, capture_output=True)
        self.assertEqual(before, {f.name: f.read_bytes() for f in release.iterdir()})

    def test_reader_failure(self):
        root, release = self.checkout()
        cmd = [root / "bin/kirx", "tabs", "--json"]
        expected = invoke(self.env, "python", *cmd)
        for script, result in [
            ("exit 75", expected), ("kill -KILL $$", expected),
            ("exit 255", expected), ("exit 120", (120, b"", b"")), ("exit 4", expected),
            ("printf partial; kill -KILL $$", expected),
            ("printf partial; exec sleep 2", expected),
            ("printf panic >&2; exit 101", expected),
            ("printf 'dumped core' >&2; exit 139", expected),
            ("printf noise >&2; echo ran", (0, b"ran\n", b"")),
        ]:
            with self.subTest(script=script):
                self.stub(release, "read", script)
                self.assertEqual(invoke(self.env, "native", *cmd), result)

    def test_reader_removed_after_probe(self):
        root, release = self.checkout()
        cmd = [root / "bin/kirx", "tabs", "--json"]
        stub = release / "kirx-read"
        stub.write_text('#!/bin/bash\nmv "$0" "$0.old"\nexec "' + str(RELEASE / stub.name) + '" "$@"\n')
        stub.chmod(0o700)
        self.assertEqual(invoke(self.env, "native", *cmd), invoke(self.env, "python", *cmd))
        self.assertFalse(stub.exists())

    def test_python_encoding(self):
        root, release = self.checkout()
        self.stub(release, "read", "echo ran")
        cmd = [root / "bin/kirx", "tabs", "--json"]
        for overrides in (dict(PYTHONIOENCODING="utf-16"), dict(PYTHONUTF8="0"), dict(PYTHONUNBUFFERED="1"),
                          dict(PYTHONCOERCECLOCALE="warn"), dict(LC_ALL="C")):
            with self.subTest(overrides=overrides):
                env = dict(self.env, **overrides)
                self.assertEqual(invoke(env, "native", *cmd), invoke(env, "python", *cmd))

    def test_guard_and_dispatch(self):
        # A missing or stale helper must not see the payload. A matching helper must run.
        root, release = self.checkout()
        for name, args in (("read", ["kirx", "tabs", "--json"]), ("status", ["mux-status", "--print", "working"])):
            with self.subTest(helper=name):
                cmd = [root / "bin" / args[0], *args[1:]]
                expected = invoke(self.env, "python", *cmd)
                self.assertTrue(expected[1])
                self.assertEqual(invoke(self.env, "native", *cmd), expected)
                stub = release / f"kirx-{name}"
                stub.write_text(f'#!/bin/bash\nif [[ $1 == --kirx-abi ]]; then echo {name}-1; else echo ran; fi\n')
                stub.chmod(0o700)
                self.assertEqual(invoke(self.env, "native", *cmd), expected)
                self.stub(release, name, "echo ran")
                self.assertEqual(invoke(self.env, "native", *cmd), (0, b"ran\n", b""))
                self.assertEqual(invoke(self.env, "python", *cmd), expected)

    def test_deadlines(self):
        stub = self.root / "kitty"
        stub.write_text("#!/bin/bash\nexec sleep 10\n")
        stub.chmod(0o700)
        self.env.update(KITTY_LISTEN_ON="unix:/private", KITTY_WINDOW_ID="7", TMUX="private")
        for mode in ("python", "native"):
            self.assertEqual(invoke(self.env, mode, STATUS, "working"), (0, b"", b""))
            with subprocess.Popen([STATUS, "--print", "waiting"], env=dict(self.env, KIRX_NATIVE_HOOKS=mode),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True) as p:
                self.assertEqual(p.wait(timeout=2), 0)
                self.assertIn(b"kittymux_status=", p.stdout.read())


if __name__ == "__main__":
    unittest.main()
