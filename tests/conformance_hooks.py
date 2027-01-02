"""Compare installed launchers in private sessions. Requires a release build."""
import base64
import concurrent.futures
import fcntl
import json
import os
from pathlib import Path
import pty
import shutil
import signal
import subprocess
import tempfile
import termios
import time
import unittest

ROOT = Path(__file__).resolve().parents[1]
RELEASE = ROOT / "native/target/release"
ABI = {"status": "status-3", "tabs": "tabs-1"}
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
        for name, abi in ABI.items():
            binary = RELEASE / f"kirx-{name}"
            self.assertTrue(binary.is_file(), f"build {binary} first")
            self.assertEqual(subprocess.check_output([binary, "--kirx-abi"]), f"{abi}\n".encode())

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
                    "```\nopen?", "Statement.", "Use src/a.rs?", "A? B: **Next?**", "雪😀?\n\n",
                    "Long " * 40 + "end. Ready?", "Long " * 40 + "end. Ready??", "A. Use b.rs?", "A! B?c d?", "Go. Why?!?"):
            self.compare(STATUS, "--print", "done", data=json.dumps({"last_assistant_message": msg}).encode())
        for case in json.loads((ROOT / "tests/fixtures/status-payloads.json").read_text()):
            with self.subTest(case=case["name"]):
                self.compare(STATUS, "--print", case["state"], data=json.dumps(case["payload"]).encode())
        for data in (b"{}", b"oops", b'{"message":"first\\nsecond"}', b'{"message":false,"last-assistant-message":"yes"}',
                     b'{"message":"rea\xffdy"}'):
            self.compare(STATUS, "--print", "waiting", data=data)
        for data in (b'\xef\xbb\xbf{"message":"ready"}', b'{"message":"ready"} trailing', b'{"message":"ready"}\xff'):
            self.assertIn(b"cmVhZHk=", self.compare(STATUS, "--print", "waiting", data=data)[1])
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
        self.assertEqual(invoke(self.env, "native", RELEASE / "kirx-tabs"),
                         invoke(self.env, "python", TABS, "tabs", "--json"))
        # A write that fails is a failure, never success and never a second answer.
        path.write_bytes(json.dumps({"windows": windows}).encode())
        with open("/dev/full", "wb") as full:
            p = subprocess.run([TABS, "tabs", "--json"], env=dict(self.env, KIRX_NATIVE_HOOKS="native"), stdout=full,
                               stderr=subprocess.PIPE, timeout=4)
        self.assertEqual((p.returncode, p.stderr), (74, b""))
        self.env.update(KITTYMUX_STATE="", XDG_STATE_HOME=str(self.root))
        (self.root / "kittymux").mkdir()
        path.rename(self.root / "kittymux/tabs.json")
        self.compare(TABS, "tabs", "--json")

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

    def test_guard_and_dispatch(self):
        # A missing or stale helper must not see the payload. A matching helper must run.
        bindir = self.root / "bin"
        bindir.mkdir()
        for name in ("kirx", "kittymux", "mux-status"):
            shutil.copy(ROOT / "bin" / name, bindir)
        for name in ("python", "lib"):
            (self.root / name).symlink_to(ROOT / name)
        release = self.root / "native/target/release"
        release.mkdir(parents=True)
        for name, cmd in (("tabs", ["kirx", "tabs", "--json"]), ("status", ["mux-status", "--print", "working"])):
            cmd[0] = bindir / cmd[0]
            expected = invoke(self.env, "python", *cmd)
            self.assertTrue(expected[1])
            self.assertEqual(invoke(self.env, "native", *cmd), expected)
            stub = release / f"kirx-{name}"
            for abi in ("old", "status-1", "status-2", ABI[name]):
                stub.write_text(f'#!/bin/bash\nif [[ $1 == --kirx-abi ]]; then echo {abi}; else echo ran; fi\n')
                stub.chmod(0o700)
                self.assertEqual(invoke(self.env, "native", *cmd), expected if abi != ABI[name] else (0, b"ran\n", b""))
                self.assertEqual(invoke(self.env, "python", *cmd), expected)

    def test_deadlines(self):
        stub = self.root / "kitty"
        stub.write_text('#!/bin/bash\necho $$ > "$HOME/pid"\nexec sleep 10\n')
        stub.chmod(0o700)
        self.env.update(KITTY_LISTEN_ON="unix:/private", KITTY_WINDOW_ID="7", TMUX="private")
        for mode in ("python", "native"):
            self.assertEqual(invoke(self.env, mode, STATUS, "working"), (0, b"", b""))
            # The hook's deadline must end the kitty call too, not only the launcher.
            child = Path("/proc", (self.root / "pid").read_text().strip())
            (self.root / "pid").unlink()
            end = time.monotonic() + 1
            while child.exists() and time.monotonic() < end:
                time.sleep(0.01)
            left = child.exists()
            if left:
                os.kill(int(child.name), signal.SIGKILL)
            self.assertFalse(left, mode)
            with subprocess.Popen([STATUS, "--print", "waiting"], env=dict(self.env, KIRX_NATIVE_HOOKS=mode),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True) as p:
                self.assertEqual(p.wait(timeout=2), 0)
                self.assertIn(b"kittymux_status=", p.stdout.read())
            # A pipe left open after the whole payload still carries its question.
            with subprocess.Popen([STATUS, "--print", "done"], env=dict(self.env, KIRX_NATIVE_HOOKS=mode),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True) as p:
                p.stdin.write(b'{"last_assistant_message":"Ready to continue?"}'.ljust(8192))
                p.stdin.flush()
                self.assertEqual(p.wait(timeout=2), 0)
                self.assertIn(base64.b64encode(b"waiting"), p.stdout.read(), mode)


if __name__ == "__main__":
    unittest.main()
