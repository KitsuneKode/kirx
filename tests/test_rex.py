import importlib.machinery
import importlib.util
import json
import socket
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

import kittymux_rex as R
import kittymux_rexclient as RC

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = Path(__file__).parent / "fixtures"
VIEW = json.loads((FIXTURES / "rex-session-view.json").read_text())
EVENTS = (FIXTURES / "rex-events.jsonl").read_bytes().splitlines()
SESSION = VIEW["session_id"]
BLOCK = VIEW["windows"][0]["layers"][0]["blocks"][0]["block_id"]


class DiscoverTests(unittest.TestCase):
    def test_a_window_can_be_kept_apart_from_your_rex_sessions(self):
        with patch("kittymux_rex.shutil.which", return_value="/usr/bin/rex"):
            with patch.dict("os.environ", {"KITTYMUX_REX": "0"}):
                self.assertIsNone(R.Client.discover())
            with patch.dict("os.environ", {"KITTYMUX_REX": ""}):
                self.assertIsNotNone(R.Client.discover())

    def test_nothing_restores_a_session_into_a_window_kept_apart(self):
        with tempfile.TemporaryDirectory() as d, socket.socket(socket.AF_UNIX) as server:
            path = str(Path(d) / "rex.sock")
            server.bind(path)
            with patch.dict("os.environ", {"KITTYMUX_REX": ""}):
                self.assertTrue(RC.is_local_rex_ready(path))
            with patch.dict("os.environ", {"KITTYMUX_REX": "0"}):
                self.assertFalse(RC.is_local_rex_ready(path))

    def test_the_demo_window_is_kept_apart(self):
        started = {}

        def start(args, env=None, **_):
            started.update(args=args, env=env or {})
            raise KeyboardInterrupt

        loader = importlib.machinery.SourceFileLoader("kittymux_cli_demo_test", str(ROOT / "bin" / "kittymux"))
        cli = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
        loader.exec_module(cli)
        with tempfile.TemporaryDirectory() as d, patch.object(tempfile, "tempdir", d), \
                patch.object(cli.shutil, "which", side_effect=lambda name: "/usr/bin/kitty" if name == "kitty" else None), \
                patch.object(cli, "_fc_families", return_value=set()), patch.object(cli.subprocess, "Popen", start), \
                patch("builtins.print"), self.assertRaises(KeyboardInterrupt):
            cli.demo([])
        self.assertEqual(started["args"][0], "kitty")
        self.assertEqual(started["env"].get("KITTYMUX_REX"), "0")


class ModelTests(unittest.TestCase):
    def test_endpoint_session_block_identity_and_program_removal(self):
        a, b = R.Model("local"), R.Model("remote")
        for model in (a, b):
            model.set_view(SESSION, VIEW)
        self.assertEqual((a.sessions()[0].windows, a.sessions()[0].blocks), (2, 2))
        for line, state in zip(EVENTS, ("working", "waiting", "working", "")):
            a.event(line)
            self.assertEqual(a.sessions()[0].state, state)
            self.assertEqual(b.sessions()[0].state, "")
        self.assertIn(("local", SESSION, BLOCK), a.blocks)
        self.assertIn(("remote", SESSION, BLOCK), b.blocks)

    def test_view_changes_reconcile_and_old_revisions_do_not_roll_back(self):
        model = R.Model("local")
        model.set_view(SESSION, VIEW)
        model.event(EVENTS[1])
        model.set_view(SESSION, dict(VIEW, revision=2, windows=[]))
        self.assertEqual(model.sessions()[0].state, "waiting")
        model.set_view(SESSION, dict(VIEW, revision=4, windows=[]))
        self.assertEqual(model.sessions()[0].blocks, 0)
        self.assertEqual(model.blocks, {})
        self.assertEqual(model.sessions()[0].state, "")

    def test_stream_validates_events_and_schedules_only_newer_views(self):
        model = R.Model("local")
        model.set_view(SESSION, VIEW)
        self.assertIsNone(model.event(b"broken JSON"))
        self.assertIsNone(model.event(b'{"type":"session_event","payload":null}'))
        def event(revision):
            return json.dumps({"type": "session_event", "payload": {"session_id": SESSION, "event": {
                "type": "session_view_changed", "payload": {"revision": revision},
            }}})
        self.assertIsNone(model.event(event(3)))
        self.assertEqual(model.event(event(4)), SESSION)


class ClientTests(unittest.TestCase):
    @patch("kittymux_rex.subprocess.run")
    def test_read_commands_use_explicit_endpoint_and_cannot_autostart(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "{}", "")
        client = R.Client("/fake/rex", "unix:///tmp/synthetic-rex.sock")
        client.status()
        client.sessions()
        client.view(SESSION)
        for call in run.call_args_list:
            argv = call.args[0]
            self.assertIn("--autostart=false", argv)
            self.assertEqual(argv[argv.index("-S") + 1], client.endpoint)
            self.assertEqual(call.kwargs["env"]["REX_AUTOSTART"], "0")
        self.assertEqual(run.call_args.args[0][-5:], ["api", "call", "-s", SESSION, "session.view"])

    @patch("kittymux_rex.subprocess.run")
    def test_endpoint_reference_is_never_a_user_supplied_address(self, run):
        run.return_value = subprocess.CompletedProcess([], 0, "{}", "")
        client = R.Client("/fake/rex", "unix:///tmp/synthetic-rex.sock")
        self.assertIsNone(client.for_host("unix:///elsewhere"))
        run.assert_not_called()

    def test_validate_full_id(self):
        self.assertTrue(R.valid_session_id(SESSION))
        for bad in ("abc", "session:abc", SESSION + "\n", "--help", None, True):
            self.assertFalse(R.valid_session_id(bad))

    @patch("kittymux_rex.subprocess.run")
    def test_cli_host_entries_wrap_the_same_api_host_records(self, run):
        host_id = "host:0a1b2c3d-0000-4000-8000-000000000003"
        address = "unix:///tmp/synthetic-remote.sock"
        record = {"id": host_id, "label": "studio", "endpoints": [address, "ssh://remote.invalid"]}
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps({"hosts": [{"host": record}]}), "")
        self.assertEqual(R.Client("/fake/rex").hosts(), [(host_id, "studio", (address,))])
        self.assertEqual(run.call_args.args[0][-2:], ["hosts", "--json"])

    @patch("kittymux_rex._local_available", return_value=True)
    @patch("kittymux_rex.Client.discover")
    def test_stop_only_runs_for_the_exact_server_instance(self, discover, _can_read):
        client = discover.return_value
        client.endpoint = ""
        client.status.return_value = {"instance_id": "synthetic-instance"}
        client.run.return_value = subprocess.CompletedProcess([], 0, "", "")
        self.assertTrue(R.server_action("stop", "stale-instance"))
        client.run.assert_not_called()
        self.assertEqual(R.server_action("stop", "synthetic-instance"), "")
        client.run.assert_called_once_with("server", "stop", timeout=12)

    @patch("kittymux_rex._open_sign_in", return_value="")
    @patch("kittymux_rex._local_available", return_value=True)
    @patch("kittymux_rex.Client.discover")
    def test_explicit_login_requests_the_url_from_rex(self, discover, _can_read, open_url):
        client = discover.return_value
        client.endpoint = ""
        client.status.return_value = {"instance_id": "synthetic-instance", "tailscale": {"state": "needs_login"}}
        client.json.return_value = {"tailscale": {"auth_url": "https://example.invalid/sign-in"}}
        self.assertEqual(R.server_action("login", "synthetic-instance"), "")
        client.json.assert_called_once_with("server", "tailscale", "login", "--json", timeout=12)
        open_url.assert_called_once_with("https://example.invalid/sign-in")


    @patch.dict("os.environ", {"XDG_RUNTIME_DIR": "/tmp/synthetic-runtime", "REX_AUTOSTART": "1"}, clear=True)
    def test_cli_runtime_is_scoped_to_the_current_xdg_runtime(self):
        self.assertEqual(R.Client.env()["REX_RUNTIME_DIR"], "/tmp/synthetic-runtime/rex")
        self.assertEqual(R.Client.env()["REX_AUTOSTART"], "0")
