"""A row names a machine. Nothing may act on another one, and a refusal says why."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_palette as P  # noqa: E402
import kittymux_rex as R  # noqa: E402
import kittymux_rexclient as RC  # noqa: E402
import kittymux_rexhost as H  # noqa: E402
from kirx_cli import actions, rex, rex_context, rex_files, rex_panes, rex_workspace, spawn  # noqa: E402

SESSION = "session:0a1b2c3d-0000-4000-8000-000000000001"
STUDIO = "host:0a1b2c3d-0000-4000-8000-000000000002"
LOCAL = "unix:///synthetic/local.sock"
CONTEXT = {"session_id": SESSION, "window_id": "window:w", "block_id": "block:b", "server": "http://127.0.0.1:8010"}


class Address(unittest.TestCase):
    def client(self, *addresses, answering=()):
        client = R.Client("rex", LOCAL)
        client.hosts = lambda: [(STUDIO, "studio", addresses)] if addresses else []
        self.enterContext(mock.patch.object(R.Client, "discover", return_value=client))
        self.enterContext(mock.patch.object(R, "_local_available", return_value=True))
        self.enterContext(mock.patch.object(R.Client, "status", lambda c: {"pid": 1} if c.endpoint in answering else None))

    def refusal(self, host=STUDIO):
        with self.assertRaises(H.Unavailable) as err:
            H.address(host)
        return str(err.exception)

    def test_the_named_machine_or_nothing(self):
        self.client("unix:///gone", "http://127.0.0.1:8010", answering=("http://127.0.0.1:8010",))
        self.assertEqual(H.address(STUDIO), "http://127.0.0.1:8010")
        self.assertEqual(H.address("local"), LOCAL)
        self.assertIn("not in your Rex hosts", self.refusal(STUDIO[:-1] + "3"))
        self.assertIn("which machine", self.refusal("studio"))

    def test_a_silent_or_unsupported_machine_is_refused_by_name(self):
        self.client("http://127.0.0.1:8010")
        self.assertEqual(self.refusal(), "studio is not answering.")
        self.client("https://studio.example.test")
        self.assertIn("cannot open sessions on studio", self.refusal())
        self.client()
        self.assertIn("not in your Rex hosts", self.refusal())

    def test_a_machine_saved_with_a_plain_address_is_never_dialled_and_says_what_to_do(self):
        says = "studio is saved with a plain address. Add it to Rex as ssh://HOST."
        for plain in ("http://192.0.2.2:8010", "192.0.2.2:8010", "tcp://studio.example:8010"):
            client = R.Client("rex", LOCAL)
            saved = {"hosts": [{"id": STUDIO, "label": "studio", "endpoints": [plain]}]}
            with mock.patch.object(R.Client, "json", return_value=saved), mock.patch.object(R.Client, "discover", return_value=client), \
                 mock.patch.object(R, "_local_available", return_value=True), mock.patch.object(R.subprocess, "run") as run, \
                 mock.patch.object(R.subprocess, "Popen") as popen:
                self.assertEqual(client.hosts(), [(STUDIO, "studio", ())])
                self.assertEqual(self.refusal(), says)
                self.assertIsNone(client.for_host(STUDIO))
                follower = R.Follower(client, STUDIO, "studio", lambda: None, ())
                follower.thread.join(5)
                row, = P.from_rex((follower.host,))
                self.assertEqual((row["title"], row["detail"], row.get("action") or {}), ("Add it to Rex as ssh://HOST", "", {}))
                run.assert_not_called()
                popen.assert_not_called()


class Actions(unittest.TestCase):
    def act(self, **action):
        with mock.patch.object(actions.kittymux_pick, "installed_agents", return_value=[]):
            return actions.act_cmd([json.dumps(action)])

    def test_a_remote_session_opens_on_its_own_machine(self):
        with mock.patch.object(H, "address", return_value="http://127.0.0.1:8010") as address, \
             mock.patch.object(rex, "rex_cmd", return_value=0) as cmd:
            self.assertEqual(self.act(op="rex-workspace", host=STUDIO, id=SESSION), 0)
        address.assert_called_once_with(STUDIO)
        cmd.assert_called_once_with(["workspace", SESSION, "-S", "http://127.0.0.1:8010"], start_empty=False)

    def test_an_unknown_machine_opens_nothing_and_says_so(self):
        with mock.patch.object(H, "address", side_effect=H.Unavailable("studio is not answering.")), \
             mock.patch.object(rex, "rex_cmd") as cmd, \
             mock.patch.object(actions, "_own_kitty_socket", return_value="unix:/fake"), \
             mock.patch.dict(os.environ, KITTY_WINDOW_ID="7"), \
             mock.patch.object(RC, "_kitty_rc") as kitty, mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.act(op="rex-workspace", host=STUDIO, id=SESSION), 1)
        cmd.assert_not_called()
        self.assertEqual(kitty.call_args.args[-1], "show_error Rex 'studio is not answering.'")
        with mock.patch.object(rex, "rex_cmd") as cmd, mock.patch("sys.stderr", io.StringIO()):
            self.assertEqual(self.act(op="rex-workspace", id=SESSION), 2)       # a card from before the host was sent
        cmd.assert_not_called()


class Panes(unittest.TestCase):
    """The pane's ids belong to the pane's server."""
    def pane(self, *argv, ctx=CONTEXT):
        ctrl = mock.Mock()
        ctrl.undoable.return_value = {}
        ctrl.call.return_value = {"sessions": [{"session_id": "session:first"}]}
        with mock.patch.object(rex_panes, "_own_kitty_socket", return_value="fake"), mock.patch("sys.stderr", io.StringIO()), \
             mock.patch.object(rex_panes, "_run"), mock.patch.object(rex_panes, "_rex_pane_ctx", side_effect=[ctx]), \
             mock.patch.object(RC, "connect_client", side_effect=lambda s, **_: (ctrl, s)) as connect, mock.patch("builtins.print"):
            code = rex_panes.pane_action(list(argv))
        return code, connect, [c.args for c in ctrl.call.call_args_list]

    def test_a_remote_pane_keeps_its_server_for_every_action(self):
        for argv, method in ((("rename", "web"), "session.set_window_label"), (("close",), "block.close"), (("zoom",), "session.zoom_block")):
            with self.subTest(argv[0]):
                code, connect, calls = self.pane(*argv)
                self.assertEqual((code, connect.call_args.args), (0, ("http://127.0.0.1:8010",)))
                self.assertIn(method, [c[0] for c in calls])
                self.assertEqual(calls[-1][1]["session_id"], SESSION)

    def test_ids_never_cross_to_another_server(self):
        code, connect, calls = self.pane("close", "-S", LOCAL)
        self.assertEqual((code, [c[0] for c in calls]), (2, ["session.list"]))      # no block was named for that server
        code, _, calls = self.pane("rename", "web", "-S", LOCAL)
        self.assertEqual((code, calls), (2, []))

    def test_a_pane_kitty_cannot_describe_is_not_taken_for_a_local_one(self):
        unknown = rex_context.PaneUnknown()
        for argv in (("rename", "web"), ("close",), ("split",), ("new-tab",)):
            code, connect, calls = self.pane(*argv, ctx=unknown)
            self.assertEqual((code, calls), (1, []))
            connect.assert_not_called()
        for module, run in ((rex_workspace, lambda: rex_workspace.run(["run", "true"])), (rex, lambda: rex.detach(["detach"])),
                            (spawn, lambda: spawn.spawn(["claude"]))):
            with mock.patch.object(module, "_rex_pane_ctx", side_effect=unknown), mock.patch("sys.stderr", io.StringIO()), \
                 mock.patch.object(module, "_focused_socket" if module is spawn else "_own_kitty_socket", return_value="fake"), \
                 mock.patch.object(RC, "connect_client") as connect, mock.patch.object(spawn, "_launch") as launch:
                self.assertEqual(run(), 1)
                connect.assert_not_called()
                launch.assert_not_called()
        for reply in ((1, ""), (0, ""), (0, "{")):
            with mock.patch.object(rex_context, "_run", return_value=reply), self.assertRaises(rex_context.PaneUnknown):
                rex_context._rex_pane_ctx("fake", "7")


class ForwardNew(unittest.TestCase):
    def command(self, *argv):
        with mock.patch.object(rex_files.os, "execvp") as run, mock.patch.object(rex_files.os, "closerange"):
            rex_files.forward(["forward", "new", *argv])
        return run.call_args.args[1]

    def test_the_forward_is_this_process_and_holds_no_file_of_its_parent(self):
        # A lock once stayed taken for 17 minutes: the command had handed it down, and its forward outlived it.
        with tempfile.TemporaryDirectory() as d, open(os.path.join(d, "lock"), "w") as lock:
            fake = os.path.join(d, "rex")
            with open(fake, "w") as f:
                f.write('#!/bin/sh\necho "$$"; ls -l /proc/$$/fd\n')
            os.chmod(fake, 0o700)
            child = subprocess.Popen([sys.executable, os.path.join(ROOT, "bin", "kittymux"), "rex", "forward", "new", "5173", "-S", LOCAL],
                                     env=dict(os.environ, PATH=d + ":" + os.environ["PATH"]), stdout=subprocess.PIPE, text=True,
                                     pass_fds=[lock.fileno()])
            pid, _, files = child.communicate(timeout=20)[0].partition("\n")
        self.assertEqual(int(pid), child.pid)
        self.assertIn("pipe:", files)
        self.assertNotIn(lock.name, files)

    def test_the_command_names_new_and_its_server(self):
        with mock.patch.object(R.Client, "discover", return_value=R.Client("rex")), \
             mock.patch.dict(os.environ, KITTYMUX_REX_ENDPOINT=LOCAL):
            self.assertEqual(self.command("8080:5173"), ["rex", "--autostart=false", "-S", LOCAL, "forward", "new",
                                                         "-L", "127.0.0.1:8080:127.0.0.1:5173"])
            self.assertEqual(self.command("R:9000:3000", "-S", "http://127.0.0.1:8010", "--session", "calm-otter")[2:],
                             ["-S", "http://127.0.0.1:8010", "forward", "new", "--session", "calm-otter", "-R", "127.0.0.1:9000:127.0.0.1:3000"])

    @unittest.skipUnless(shutil.which("rex"), "rex is not installed")
    def test_the_real_parser_takes_it(self):
        nowhere = "unix:///synthetic/no-server.sock"
        for spec in ("5173", "R:9000:3000"):
            cmd = self.command(spec, "-S", nowhere, "--session", "calm-otter")
            env = dict(os.environ, REX_AUTOSTART="0")
            for argv, parsed in ((cmd, True), ([c for c in cmd if c != "new"], False)):       # the second is what we used to run
                got = subprocess.run(argv, capture_output=True, text=True, env=env, timeout=20)
                self.assertNotEqual(got.returncode, 0)
                self.assertEqual("unknown" not in got.stderr, parsed, got.stderr)


if __name__ == "__main__":
    unittest.main()
