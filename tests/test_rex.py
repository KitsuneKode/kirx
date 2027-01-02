import importlib
import json
import socket
import subprocess
import sys
import tempfile
import threading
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


class Kept(unittest.TestCase):
    def test_a_session_of_kept_tabs_is_forgotten_when_it_ends(self):
        """Its id stayed in the list for as long as kitty ran."""
        model, other = R.Model("local", kept="kirX"), SESSION[:-1] + ("0" if SESSION[-1] != "0" else "1")
        say = lambda kind, **payload: model.event(json.dumps({"type": kind, "payload": payload}))       # noqa: E731
        self.assertIsNone(say("session_created", session={"session_id": other, "label": "kirX"}))
        self.assertEqual((model.is_kept(other, None), len(model.skip)), (True, 1))
        self.assertIsNone(say("session_destroyed", session_id=other))
        self.assertEqual((model.skip, model.labels), (set(), {}))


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

        from kirx_cli import demo as cli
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

    def test_kittys_own_tabs_have_no_second_row_here_but_another_machines_do(self):
        new = json.dumps({"type": "session_created", "payload": {"session": {"session_id": SESSION, "label": "kirX"}}})
        changed = json.dumps({"type": "session_event", "payload": {"session_id": SESSION, "event": {"type": "session_view_changed", "payload": {"revision": 9}}}})
        here, there = R.Model("unix:///a", "kirX"), R.Model("unix:///b")
        self.assertEqual([here.event(new), here.event(changed), here.sessions()], [None, None, ()])
        self.assertEqual([there.event(new), there.event(changed), len(there.sessions())], [SESSION, SESSION, 1])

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
    def test_discovery_and_manual_forward_never_dial_plain_remote_rex(self, run):
        from kirx_cli.rex_files import forward
        from contextlib import redirect_stderr
        import io
        for address in ("http://192.0.2.2:8010", "workbox:8010", "http://localhost.example:8010"):
            self.assertFalse(R._allowed_address(address))
            with patch.dict("os.environ", {"REX_SERVER": address}), patch("shutil.which", return_value="/fake/rex"):
                for args in ([], ["-S", address]):
                    err = io.StringIO()
                    with redirect_stderr(err):
                        self.assertEqual(forward(["forward", "new", "5173", *args]), 1)
                    self.assertIn("SSH", err.getvalue())
            run.assert_not_called()
        self.assertTrue(R._allowed_address("https://remote.example:443"))
        self.assertTrue(R._allowed_address("http://127.0.0.1:8010"))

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
        self.assertEqual(R.Client("/fake/rex").hosts(), [(host_id, "studio", (address, "ssh://remote.invalid"))])
        self.assertEqual(run.call_args.args[0][-2:], ["hosts", "--json"])

    @patch("kittymux_rex.subprocess.run")
    def test_a_host_saved_only_with_a_plain_address_stays_listed_with_what_to_do_and_is_never_dialled(self, run):
        import types
        hosts = [{"id": f"host:0a1b2c3d-0000-4000-8000-00000000000{n}", "label": label, "endpoints": [address]}
                 for n, (label, address) in enumerate((("studio", "http://192.0.2.2:8010"), ("workbox", "workbox:8010"), ("attic", "tailnet://attic"), ("other", "gopher://x")))]
        run.return_value = subprocess.CompletedProcess([], 0, json.dumps({"hosts": [{"host": h} for h in hosts]}), "")
        client = R.Client("/fake/rex")
        self.assertEqual([(label, at) for _id, label, at in client.hosts()], [("studio", ()), ("workbox", ()), ("attic", ())])
        run.reset_mock()
        follower = types.SimpleNamespace(host_id=hosts[0]["id"], label="studio", addresses=(), host=None, stop=threading.Event(), notify=lambda: None, client=None)
        follower._publish = lambda host: setattr(follower, "host", host)
        R.Follower._follow(follower)
        self.assertEqual((follower.host.offline, follower.host.why), (True, "studio is saved with a plain address. Add it to Rex as ssh://HOST."))
        import kittymux_palette as P
        row, = P.from_rex((follower.host,))
        self.assertEqual((row["title"], row["action"]), ("Add it to Rex as ssh://HOST", {}))
        run.assert_not_called()

    @patch.dict("os.environ", {"XDG_RUNTIME_DIR": "/tmp/synthetic-runtime", "REX_AUTOSTART": "1"}, clear=True)
    def test_cli_runtime_is_scoped_to_the_current_xdg_runtime(self):
        self.assertEqual(R.Client.env()["REX_RUNTIME_DIR"], "/tmp/synthetic-runtime/rex")
        self.assertEqual(R.Client.env()["REX_AUTOSTART"], "0")

    def test_stopped_local_rex_without_socket_does_not_call_systemctl(self):
        with tempfile.TemporaryDirectory() as d, \
                patch.dict("os.environ", {"XDG_RUNTIME_DIR": d}, clear=True), \
                patch("kittymux_rex.subprocess.run") as run:
            self.assertFalse(R._local_available(""))
            run.assert_not_called()

    def test_inactive_socket_activated_rex_does_not_poll_systemctl_repeatedly(self):
        with tempfile.TemporaryDirectory() as d:
            rex_dir = Path(d) / "rex"
            rex_dir.mkdir()
            sock_path = str(rex_dir / "server.sock")
            with socket.socket(socket.AF_UNIX) as srv:
                srv.bind(sock_path)
                out = "Id=rex.socket\nActiveState=active\n\nId=rex.service\nActiveState=inactive\n"
                with patch.dict("os.environ", {"XDG_RUNTIME_DIR": d}, clear=True), \
                        patch("kittymux_rex.shutil.which", return_value="/usr/bin/systemctl"), \
                        patch("kittymux_rex.subprocess.run", return_value=subprocess.CompletedProcess([], 0, out, "")) as run:
                    self.assertFalse(R._local_available("", fresh=True))
                    importlib.reload(R)
                    self.assertFalse(R._local_available(""))
                    self.assertFalse(R._local_available(""))
                    self.assertEqual(run.call_count, 1)


class SidebarTests(unittest.TestCase):
    def setUp(self):
        self.model = R.Model("local")
        self.model.set_view(SESSION, VIEW)

    def hosts(self):
        return (R.Host("local", "workstation", self.model.sessions()),)

    def event(self, name, payload):
        data = json.loads(EVENTS[0])
        data["payload"]["event"]["payload"].update(name=name, payload=payload)
        self.model.event(json.dumps(data))

    def test_windows_own_their_marks_folders_and_status(self):
        import kittymux_groups as G
        self.event("process_changed", {"foreground": {"name": "nvim", "cwd": "/code/web"}})
        self.model.set_records(SESSION, BLOCK, [{"state": "working", "effective_app": "codex"}])
        group, = G.rex_groups(self.hosts())
        self.assertEqual(group.heading, "calm-otter")
        editor, logs = group.rows
        self.assertEqual((editor.title, editor.path, editor.mark, editor.stack, editor.state),
                         ("Editor", "web", "codex", ("",), "working"))
        self.assertEqual((logs.title, logs.state), ("Logs", ""))
        self.event("program_status_removed", {"ids": [""]})
        self.event("pwd_changed", {"pwd": "file:///code/new%20place"})
        row = G.rex_groups(self.hosts())[0].rows[0]
        self.assertEqual((row.mark, row.path, row.state), ("neovim", "new place", ""))
        self.model.set_view(SESSION, dict(VIEW, revision=4, windows=[]))
        self.model.set_view(SESSION, dict(VIEW, revision=5))
        self.assertFalse(G.rex_groups(self.hosts())[0].rows[0].path)

    def test_empty_session_is_search_only_and_takes_no_digit(self):
        import kittymux_groups as G
        import kittymux_palette as P
        self.model.set_view(SESSION, dict(VIEW, revision=4, windows=[]))
        self.assertFalse(G.rex_groups(self.hosts()))
        items = P.from_rex(self.hosts())
        self.assertFalse(P.filter_items(items, ""))
        item, = P.filter_items(items, "calm")
        self.assertEqual((item["title"], item["detail"], item["right"]), ("calm-otter", "empty", ""))
        self.assertEqual(item["section"], "Rex · This computer")
        self.assertEqual(P.validate_action(item["action"]), {"op": "rex-workspace", "host": "local", "id": SESSION, "empty": True})

    def test_only_matching_host_window_is_replaced_by_a_live_tab(self):
        import kittymux_groups as G
        local, = self.hosts()
        remote = R.Host("remote", "studio", local.sessions, endpoint="unix:///studio.sock")
        here = G.Row(8, "Window 00000001", "web", active=True)
        tab = G.Row(9, "sh", "web")
        windows = {("local", SESSION, VIEW["windows"][0]["window_id"]): here}
        groups = G.sidebar([here, tab], (local, remote), windows)
        self.assertEqual([[r.tab_id for r in g.rows] for g in groups], [[9], [8, 0], [0, 0]])
        self.assertEqual(groups[-1].heading, "calm-otter · studio")
        self.assertEqual(groups[-1].heading_detail, " · studio")
        self.assertEqual(groups[1].rows[0].scope, groups[1].rows[1].scope)
        self.assertNotEqual(groups[1].rows[0].scope, groups[-1].rows[0].scope)
        self.assertNotEqual(groups[1].rows[0].scope, tab.scope)
        self.assertEqual(G.step(groups, 9, 1), 8)
        self.assertFalse(groups[1].rows[0].rex_session)
        self.assertEqual(groups[1].rows[0].title, "Editor")

    def attach(self, *rows):
        return {("local", SESSION, w["window_id"]): r for w, r in zip(VIEW["windows"], rows)}

    def test_two_windows_joined_in_one_tab_both_stay(self):
        import kittymux_groups as G
        here = G.Row(8, "Editor", "web")
        group, = G.sidebar([here], self.hosts(), self.attach(here, here))
        self.assertEqual([(r.tab_id, r.title) for r in group.rows], [(8, "Editor"), (0, "Logs")])

    def test_fresh_output_does_not_hide_a_question(self):
        import kittymux_groups as G
        self.model.set_records(SESSION, BLOCK, [{"state": "blocked", "effective_app": "codex"}])
        for live, shown, asks in (("", "waiting", 1), ("unread", "waiting", 1), ("error", "error", 0)):
            here = G.Row(8, "Editor", "web", state=live)
            groups = G.sidebar([here], self.hosts(), self.attach(here))
            with self.subTest(live=live):
                self.assertEqual((groups[0].rows[0].state, G.needs_you(groups)), (shown, asks))
        quiet = G.Row(9, "Logs", "web", state="unread")
        groups = G.sidebar([quiet], self.hosts(), {("local", SESSION, VIEW["windows"][1]["window_id"]): quiet})
        self.assertEqual(groups[0].rows[1].state, "unread")

    def test_an_attached_tab_is_ordered_by_what_it_is_doing(self):
        import kittymux_groups as G
        self.model.set_records(SESSION, BLOCK, [{"state": "blocked", "effective_app": "codex"}])
        idle, here = G.Row(7, "notes", "web"), G.Row(8, "Editor", "web")
        groups = G.sidebar([idle, here], self.hosts(), self.attach(here), activity=True)
        self.assertEqual([(g.heading or g.project, [r.tab_id for r in g.rows]) for g in groups],
                         [("Needs you", [8]), (G.REST, [7]), ("calm-otter", [0])])

    def test_a_viewer_without_a_name_takes_the_windows_own(self):
        import kittymux_bartext
        import kittymux_groups as G
        cmd = [["python3", "/bin/kirx", "rex", "attach", "block:example"]]
        self.assertTrue(kittymux_bartext.unnamed_viewer("Window 00000001", cmd))
        self.assertFalse(kittymux_bartext.unnamed_viewer("Fix login", cmd))
        self.assertFalse(kittymux_bartext.unnamed_viewer("", [["zsh"]]))
        here = G.Row(8, "shell", "web", unnamed=True)
        self.assertEqual(G.sidebar([here], self.hosts(), self.attach(here))[0].rows[0].title, "Editor")

    def test_offline_keeps_last_remote_windows_once_and_clears_stale_activity(self):
        import kittymux_groups as G
        self.model.event(EVENTS[1])
        follower = R.Follower.__new__(R.Follower)
        follower.host_id = "remote"
        follower.host = R.Host("remote", "studio", self.model.sessions())
        follower.stop = R.threading.Event()
        calls = []
        follower.notify = lambda: calls.append(1)
        follower._publish(None)
        follower._publish(None)
        group, = G.rex_groups((follower.host,))
        self.assertTrue(group.offline)
        self.assertEqual(group.heading, "calm-otter · studio · Offline")
        self.assertEqual([r.state for r in group.rows], ["", ""])
        self.assertEqual(calls, [1])

    def test_settled_windows_fold_by_identity(self):
        import kittymux_groups as G
        self.model.set_view(SESSION, dict(VIEW, revision=4, windows=[
            dict(VIEW["windows"][1], window_id=str(i)) for i in range(8)]))
        folded, = G.rex_groups(self.hosts())
        self.assertEqual(folded.hidden, 8)
        opened, = G.rex_groups(self.hosts(), expanded={folded.project})
        self.assertEqual(len(opened.rows), 8)
