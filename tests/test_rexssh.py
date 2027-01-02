"""The link to a machine behind ssh, without a network: a stand-in for ssh writes down how it was called. tests/probe_rexssh.py has the
real thing."""
import fcntl
import gc
import itertools
import json
import os
import pty
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import kittymux_groups as G                            # noqa: E402
import kittymux_inbox as inbox                         # noqa: E402
import kittymux_palette as P                           # noqa: E402
import kittymux_rex as R                               # noqa: E402
import kittymux_rexattach as RA                        # noqa: E402
import kittymux_rexkeep as K                           # noqa: E402
import kittymux_rexlink as link                        # noqa: E402
import kittymux_rexssh as S                            # noqa: E402

HOST = "ssh://studio"
STUDIO = "host:0a1b2c3d-0000-4000-8000-000000000002"


class Case(unittest.TestCase):
    def setUp(self):
        top = tempfile.TemporaryDirectory()
        self.addCleanup(top.cleanup)
        self.top = Path(top.name)
        for name in ("run", "config", "bin"):
            (self.top / name).mkdir(mode=0o700)
        env = mock.patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.top / "run"), XDG_CONFIG_HOME=str(self.top / "config"), KITTYMUX_STATE=str(self.top / "state"),
                              PATH=f"{self.top / 'bin'}:{os.environ['PATH']}")
        env.start()
        self.addCleanup(env.stop)

    def ssh(self, says="", rc=255):
        """Instead of the real one. Its words and its arguments, one line each."""
        fake = self.top / "bin/ssh"
        fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >>"{self.top}/args"\necho "{says}" >&2\nexit {rc}\n')
        fake.chmod(0o755)

    def args(self):
        path = self.top / "args"
        return path.read_text().splitlines() if path.exists() else []

    def note(self, *found):
        S._private_folder(HOST)
        S._write(S._file(HOST, "json"), S.Link(*found))


class AddressTests(Case):
    def test_only_a_plain_ssh_address(self):
        for good in (HOST, "ssh://me@studio", "ssh://studio:2222", "ssh://studio.example.net/"):
            self.assertTrue(S.is_address(good), good)
        for bad in ("studio", "ssh://", "ssh://-oProxyCommand=x", "ssh://a b", "ssh://studio/$(x)", "ssh://studio\n", "https://studio", None):
            self.assertFalse(S.is_address(bad), bad)
        with self.assertRaises(ValueError):
            S.socket_path("ssh://-oProxyCommand=x")

    def test_commands_go_through_the_link_and_other_addresses_stay(self):
        self.assertEqual(S.reach(HOST), "unix://" + S.socket_path(HOST))
        self.assertEqual(S.reach("/run/demo.sock"), "/run/demo.sock")
        self.assertNotIn("studio", S.socket_path(HOST))
        self.assertEqual(RA.Endpoint.parse(HOST), RA.Endpoint(path=S.socket_path(HOST), link=HOST))
        self.assertFalse(RA.Endpoint.parse(HOST).near)


class SshTests(Case):
    def test_ctrl_z_while_the_link_starts_leaves_nobody_waiting(self):
        """native/rex-attach waits for this helper to end, and a stopped one never would."""
        fake, started = self.top / "bin/ssh", self.top / "started"
        fake.write_text(f'#!/bin/sh\n: >"{started}"\nsleep 1\nexit 255\n')
        fake.chmod(0o755)
        for key in (b"\x1a", b"\x1c"):
            started.unlink(missing_ok=True)
            pid, tty = pty.fork()
            if pid == 0:
                done = subprocess.run([sys.executable, S.__file__, HOST, "ask"], stdout=subprocess.PIPE)
                os._exit(7 if b"studio" in done.stdout and os.tcgetpgrp(0) == os.getpgrp() else 8)
            self.addCleanup(os.close, tty)
            end, code = time.monotonic() + 15, None
            while not started.exists() and time.monotonic() < end:
                time.sleep(.02)
            os.write(tty, key)
            while code is None and time.monotonic() < end - 7:
                ended, status = os.waitpid(pid, os.WNOHANG)
                code = os.waitstatus_to_exitcode(status) if ended else None
                time.sleep(.02)
            if code is None:
                os.killpg(os.tcgetpgrp(tty), signal.SIGKILL)
                os.waitpid(pid, 0)
            self.assertEqual(code, 7, key)

    def test_ssh_is_called_with_the_persons_own_rules(self):
        self.ssh(rc=0)
        for ask in (False, True):
            self.assertTrue(S.sign_on(HOST, ask))
            said = self.args()
            (self.top / "args").unlink()
            self.assertEqual("-oBatchMode=yes" in said, not ask)
            self.assertEqual(said[-2:], ["--", HOST])
            self.assertIn("-oControlPath=" + S._file(HOST, "ssh"), said)
            self.assertIn("-oStrictHostKeyChecking=" + ("ask" if ask else "yes"), said)
            self.assertIn("-oUpdateHostKeys=no", said)
            self.assertNotIn("-F", said)

    def test_what_ssh_said_becomes_one_state(self):
        for said, state, act in (("Host key verification failed.", link.REFUSED, "Answer"),
                                 ("WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!\nHost key verification failed.", link.REFUSED, "Answer"),
                                 ("me@studio: Permission denied (publickey).", link.REFUSED, "Answer"),
                                 ("machine studio is suspended; a background token does not wake it", link.ASLEEP, "Wake"),
                                 ("connect to host studio port 22: Connection refused", link.REFUSED, ""),
                                 ("connect to host studio port 22: No route to host", link.LOST, ""), ("", link.LOST, "")):
            found = S.explain(said, HOST)
            self.assertEqual((found.state, found.act), (state, act), said)
            self.assertTrue(found.why.isascii() and found.why.startswith(("studio", "Cannot reach studio")), found.why)
        self.assertEqual(S.unanswered("sh: rex: command not found", HOST).why, "Rex is not installed on studio.")
        self.assertEqual(S.unanswered("", HOST).why, "Rex is not running on studio.")

    def test_host_key_needs_the_person(self):
        for message in ("Host key verification failed.", "REMOTE HOST IDENTIFICATION HAS CHANGED!"):
            with self.subTest(message=message):
                self.assertIn("needs you to sign in", S.explain(message, HOST).why)

    def test_a_refused_login_is_not_tried_again_without_the_person(self):
        self.ssh("me@studio: Permission denied (publickey).")
        for _ in range(3):
            with self.assertRaises(S.Unlinked) as caught:
                S.open_link(HOST)
            self.assertEqual(caught.exception.found.act, "Answer")
        self.assertEqual(self.args().count("-oControlMaster=yes"), 1)


class StateTests(Case):
    def test_states(self):
        self.assertEqual(S.state(HOST).state, link.LET_GO)
        self.note(link.ASLEEP, 7.0, "studio is asleep.", "Wake")
        self.assertEqual(S.state(HOST), S.Link(link.ASLEEP, 7.0, "studio is asleep.", "Wake"))
        self.note(link.LINKED, 9.0, "")                 # nobody holds the lock: whoever kept it was killed
        self.assertEqual((S.state(HOST).state, S.state(HOST).heard), (link.LOST, 9.0))

    def test_letting_go_of_nothing(self):
        self.ssh()
        S._private_folder(HOST)
        S.let_go(HOST)
        self.assertEqual(S.state(HOST), S.Link(link.LET_GO, None, "Link closed.", "Connect"))
        self.assertEqual(self.args(), [])

    def test_a_folder_others_can_enter_is_refused(self):
        (self.top / "run/kirx-rex").mkdir(mode=0o755)
        os.chmod(self.top / "run/kirx-rex", 0o755)
        with self.assertRaises(S.Unlinked):
            S.open_link(HOST)


class FarWordsTests(Case):
    def far(self, said):
        with mock.patch.object(K, "_status", return_value=said), mock.patch.object(S, "_accepts", return_value=True), \
             mock.patch.object(K, "_forward", side_effect=lambda host, far: far):
            return K.connect(HOST)

    def test_only_a_plain_path_is_taken_from_the_far_side(self):
        S._private_folder(HOST)
        status = lambda path: 'Welcome!\n{"listeners": [{"endpoint": "https://a"}, {"endpoint": "unix://%s"}]} bye' % path      # noqa: E731
        self.assertEqual(self.far(status("/run/user/1000/rex/server.sock")), "/run/user/1000/rex/server.sock")
        shutil.rmtree(self.top / "run/kirx-rex")         # a new day: this computer was restarted
        self.assertEqual(self.far("not asked again"), "/run/user/1000/rex/server.sock")
        shutil.rmtree(self.top / "state")
        for bad in ("/tmp/${HOME}", "/tmp/a:b", "/tmp/a b", "/tmp/%h", "relative", "/" + "a" * 101, "/tmp/a\\n"):
            with self.assertRaises(S.Unlinked, msg=bad):
                self.far(status(bad))

    def test_an_answer_without_an_end_is_cut(self):
        fake = self.top / "bin/ssh"
        fake.write_text("#!/bin/sh\nexec cat /dev/zero\n")
        fake.chmod(0o755)
        self.assertEqual(len(K._status(HOST)), K.ANSWER)

    def test_commands_inside_the_link_ignore_the_persons_forwards(self):
        words = S.inside(HOST, "-O", "forward")
        self.assertEqual(words[words.index("-F") + 1], "none")
        self.assertIn("-oProxyCommand=false", words)

    def test_the_cli_is_never_sent_to_ssh_itself(self):
        command = R.Client("rex", HOST, local=False).command("ls")
        self.assertEqual(command[command.index("-S") + 1], S.reach(HOST))


class DeskTests(Case):
    def desk(self):
        S._private_folder(HOST)
        control = mock.Mock(request_id=0, revision=76, client_id="me")
        desk = K.Desk(HOST, control)
        self.addCleanup(desk.door.close)
        return desk

    def view(self, n, size=10):
        sid = f"session:0a1b2c3d-0000-4000-8000-{n:012}"
        return sid, {"session_id": sid, "revision": 1, "label": "lab", "windows": [{"window_id": "w", "label": "x" * size, "layers": []}]}

    def answer(self, desk, payload):
        desk.event({"type": "response", "id": str(desk.control.request_id), "payload": payload})

    def test_a_machine_with_too_much_to_say_is_still_listed(self):
        desk = self.desk()
        self.answer(desk, {"sessions": []})
        views = [self.view(n, K.VIEWS // 3) for n in range(5)]
        for sid, view in views:
            desk.model.labels[sid] = "lab"
            desk.look(sid)
            self.answer(desk, view)
        desk.publish()
        found = S._file(HOST, "rows")
        self.assertLess(os.path.getsize(found), 2 * K.VIEWS)
        rows = json.loads(Path(found).read_text())["sessions"]
        self.assertEqual([s["windows"] for s in rows], [1, 1, None, None, None])

    def test_a_view_that_grew_too_large_is_neither_kept_nor_forgotten(self):
        desk = self.desk()
        self.answer(desk, {"sessions": []})
        (one, small), (two, other) = self.view(1, 400), self.view(2, 400)
        with mock.patch.object(K, "VIEWS", 1000):
            for sid, view in ((one, small), (one, dict(small, revision=2, label="x" * 1000)), (two, other)):
                desk.model.labels[sid] = "lab"
                desk.look(sid)
                self.answer(desk, view)
        desk.publish()
        self.assertLessEqual(sum(len(json.dumps(v)) for v in desk.model.views.values()), 1000)
        rows = json.loads(Path(S._file(HOST, "rows")).read_text())["sessions"]
        self.assertEqual([s["windows"] for s in rows], [None, 1], "listed without its windows, not with old ones")

    def test_panes_that_went_away_are_forgotten_and_new_ones_known_at_once(self):
        desk = self.desk()
        self.answer(desk, {"sessions": []})
        known = lambda: json.loads(Path(S._file(HOST, "rows")).read_text())["blocks"]
        for n in range(3):
            sid, view = self.view(n)
            for stage in ("made", "seen", "closed", "ended"):
                if stage == "made":
                    desk.event({"type": "event", "payload": {"type": "session_created", "payload": {"session": {"session_id": sid, "label": "a"}}}})
                    self.answer(desk, view)
                    desk.request(mock.Mock(), {"id": "1", "method": "session.new_split", "payload": {"session_id": sid}})
                    self.answer(desk, {"block_ids": ["block:new"]})
                elif stage == "ended":
                    desk.request(mock.Mock(), {"id": "1", "method": "session.new_split", "payload": {"session_id": sid}})
                    self.answer(desk, {"block_ids": ["block:late"]})
                    desk.event({"type": "event", "payload": {"type": "session_destroyed", "payload": {"session_id": sid}}})
                else:
                    blocks = [{"block_id": "block:new", "creator_name": "other"}] if stage == "seen" else []
                    desk.look(sid)
                    self.answer(desk, dict(view, revision=2 + len(stage), windows=[{"window_id": "w", "layers": [{"blocks": blocks}]}]))
                desk.publish()
                self.assertEqual(known(), {"block:new": sid} if stage in ("made", "seen") else {}, stage)

    def test_a_notice_that_was_not_saved_is_tried_again(self):
        desk, store = self.desk(), self.top / "state/inbox.jsonl"
        with mock.patch.object(K.sockets, "discover", return_value=[]):
            store.mkdir(parents=True)                    # nothing can be added to it
            self.assertEqual(self.agents(desk, ["waiting"]), [])
            store.rmdir()
            desk.publish()
            event, = inbox.load(self.top / "state")
            self.assertEqual(list(desk.told.values()), [event["id"]])
            self.agents(desk, ["working"])
            with mock.patch.object(inbox, "_refresh", side_effect=OSError):      # it was saved, only its list was not
                self.agents(desk, ["waiting"])
            desk.publish()
            self.assertEqual([e["status"] for e in inbox.load(self.top / "state")], ["read", "unread"])
            self.assertEqual(list(desk.told.values()), [inbox.load(self.top / "state")[-1]["id"]])

    def test_a_new_connection_leaves_nothing_of_the_old_one_open(self):
        S._private_folder(HOST)
        held, far = [], []

        def connect(_):
            held.append(len(os.listdir("/proc/self/fd")))
            if len(held) == 3:
                raise K.Stop
            ours, theirs = socket.socketpair()
            far.append(theirs)
            self.addCleanup(theirs.close)
            control = mock.Mock(request_id=0, revision=76, client_id="me", drain=mock.Mock(side_effect=ConnectionResetError))
            control.ws.sock = ours
            control.ws.close = ours.close
            theirs.sendall(b"x")
            return control
        old = signal.getsignal(signal.SIGTERM)
        self.addCleanup(signal.signal, signal.SIGTERM, old)
        clock = mock.Mock(wraps=time, monotonic=mock.Mock(side_effect=itertools.count(time.monotonic(), 6)))
        gc.disable()
        self.addCleanup(gc.enable)
        with mock.patch.object(K, "connect", connect), mock.patch.object(K, "tell"), mock.patch.object(K, "saved_machine"), mock.patch.object(K, "time", clock), \
                mock.patch.object(S, "_accepts", return_value=True), mock.patch.object(S, "hang_up"):
            K.main(HOST, -1)
        self.assertEqual(held[2], held[1] + 1)           # only the far end of the second line, which is this test's

    def test_sessions_have_a_limit(self):
        desk = self.desk()
        for n in range(K.SESSIONS + 5):
            desk.event({"type": "event", "payload": {"type": "session_created", "payload": {"session": {"session_id": self.view(n)[0], "label": "a"}}}})
        self.assertEqual(len(desk.model.labels), K.SESSIONS)

    def test_a_command_that_stops_reading_is_dropped(self):
        desk = self.desk()
        with socket.socket(socket.AF_UNIX) as stuck:
            stuck.connect(S._file(HOST, "line"))
            desk.turn([desk.door])
            client, = desk.clients
            start = time.monotonic()
            for _ in range(200):
                if client in desk.clients:
                    stuck.sendall(b'{"type": "request", "id": "1", "method": "x"}\n')
                    desk.turn([client])
                    self.answer(desk, {"much": "x" * 100_000})
            self.assertEqual(desk.clients, {})
            self.assertLess(time.monotonic() - start, 3)

    def agents(self, desk, states, answered=True):
        """A session with one agent for each state."""
        sid, view = self.view(1)
        view["windows"][0]["layers"] = [{"blocks": [{"block_id": f"block:{i}", "creator_name": S.TERMINAL} for i in range(len(states))]}]
        desk.model.labels[sid] = "lab"
        desk.model.set_view(sid, view)
        for i, state in enumerate(states):
            desk.model.blocks[HOST, sid, f"block:{i}"] = {"": (state, "claude")}
        desk.asking = 0 if answered else 1
        desk.publish()
        return sorted((e["w"], e["status"]) for e in inbox.load(self.top / "state"))

    def test_an_agent_that_waits_there_is_in_the_inbox_until_it_goes_on(self):
        desk, shown = self.desk(), []
        with mock.patch.object(K.sockets, "discover", return_value=["a kitty"]), mock.patch.object(K.RC, "_kitty_ls"), \
             mock.patch.object(K.RC, "kitty_rex_map", lambda _: shown):
            self.assertEqual(self.agents(desk, ["waiting"], answered=False), [], "still reading")
            self.assertEqual(self.agents(desk, ["waiting", "working"]), [("block:0", "unread")])
            again = K.Desk(HOST, desk.control)           # the line broke: no second notice
            self.addCleanup(again.door.close)
            self.assertEqual(self.agents(again, ["waiting", "working"]), [("block:0", "unread")])
            self.assertEqual(self.agents(again, ["working", "working"]), [("block:0", "read")])
            shown.append("block:1")                      # its own pane reports it
            self.assertEqual(self.agents(again, ["working", "waiting"]), [("block:0", "read")])

    def test_reconnect_waits_for_list_view_and_status(self):
        with mock.patch.object(K.sockets, "discover", return_value=[]):
            self.assertEqual(self.agents(self.desk(), ["waiting"]), [("block:0", "unread")])
            original, = inbox.load(self.top / "state")
            rows = Path(S._file(HOST, "rows"))
            rows.unlink()
            again = self.desk()
            sid, view = self.view(1)
            view["windows"][0]["layers"] = [{"blocks": [{"block_id": "block:0", "creator_name": S.TERMINAL}]}]
            for stage, reply in (("list", {"sessions": [{"session_id": sid}]}), ("view", view),
                                 ("status", {"records": [{"state": "blocked", "app": "claude"}]})):
                again.publish()
                with self.subTest(waiting_for=stage):
                    self.assertEqual(inbox.load(self.top / "state"), [original])
                    self.assertFalse(rows.exists())
                self.answer(again, reply)
            again.publish()
            self.assertTrue(rows.exists())
            self.assertEqual(inbox.load(self.top / "state"), [original])

    @mock.patch.object(K.sockets, "discover", return_value=[])
    def test_unknown_is_not_an_answer(self, _):
        self.agents(self.desk(), ["waiting"])
        original = inbox.load(self.top / "state")
        sid, view = self.view(1)
        view["windows"][0]["layers"] = [{"blocks": [{"block_id": "block:0", "creator_name": S.TERMINAL}]}]
        for missing in ("view", "budget", "status", "empty", "truncated", "incomplete"):
            with self.subTest(missing=missing):
                desk = self.desk()
                with mock.patch.object(K, "SESSIONS", 0 if missing == "truncated" else 10):
                    self.answer(desk, {"sessions": [{"session_id": sid}]})
                if missing == "budget":
                    with mock.patch.object(K, "VIEWS", 1):
                        self.answer(desk, view)
                elif missing == "incomplete":
                    self.answer(desk, dict(view, windows=[{}]))
                elif missing != "truncated":
                    if missing in ("status", "empty"):
                        self.answer(desk, view)
                    if missing == "empty":
                        self.answer(desk, {"records": []})
                    else:
                        desk.event({"type": "response", "id": str(desk.control.request_id), "error": {"status": 500}})
                desk.publish()
                self.assertEqual(inbox.load(self.top / "state"), original)

    @mock.patch.object(K.sockets, "discover", return_value=[])
    def test_one_notice_per_wait_even_after_reading(self, _):
        self.agents(self.desk(), ["waiting"])
        sdir = self.top / "state"
        event, = inbox.load(sdir)
        inbox.ack(sdir, time.time(), ids=[event["id"]])
        for state in ("waiting", "", "waiting"):
            self.assertEqual(self.agents(self.desk(), [state]), [("block:0", "read")])
        self.agents(self.desk(), ["done"])
        self.assertEqual(self.agents(self.desk(), ["waiting"]), [("block:0", "read"), ("block:0", "unread")])

    @mock.patch.object(K.sockets, "discover", return_value=[])
    def test_settle_only_the_block_that_was_seen_working(self, _):
        self.agents(self.desk(), ["waiting", "waiting"])
        self.assertEqual(self.agents(self.desk(), ["", "working"]), [("block:0", "unread"), ("block:1", "read")])

    @mock.patch.object(K.sockets, "discover", return_value=[])
    def test_two_sessions_with_the_same_block_name_are_independent(self, _):
        desk = self.desk()
        self.agents(desk, ["waiting"])
        sid, view = self.view(2)
        view["windows"][0]["layers"] = [{"blocks": [{"block_id": "block:0", "creator_name": S.TERMINAL}]}]
        desk.model.set_view(sid, view)
        desk.model.set_records(sid, "block:0", [{"state": "blocked"}])
        desk.publish()
        self.agents(desk, ["working"])
        self.assertEqual([e["status"] for e in inbox.load(self.top / "state")], ["read", "unread"])

    def test_a_missing_list_is_not_an_empty_list(self):
        desk = self.desk()
        with self.assertRaises(RA.ProtocolError):
            self.answer(desk, {})

    def test_a_real_empty_list_settles_the_question(self):
        with mock.patch.object(K.sockets, "discover", return_value=[]):
            self.agents(self.desk(), ["waiting"])
            again = self.desk()
            self.answer(again, {"sessions": []})
            again.publish()
            self.assertEqual([e["status"] for e in inbox.load(self.top / "state")], ["read"])

    def test_one_machine_does_not_fill_the_inbox(self):
        with mock.patch.object(K.sockets, "discover", return_value=[]):
            self.assertEqual(len(self.agents(self.desk(), ["waiting"] * 50)), K.NEWS)


class NameTests(Case):
    def test_a_name_the_link_knows_needs_no_question(self):
        S._private_folder(HOST)
        sid, other = (f"session:0a1b2c3d-0000-4000-8000-00000000000{n}" for n in (1, 2))

        def rows(creator=S.TERMINAL, label="two"):
            blocks = [{"block_id": "block:a", "creator_name": S.TERMINAL}, {"block_id": "block:b", "creator_name": creator}]
            view = {"active_window_id": "w2", "windows": [{"window_id": "w1", "focused_block_id": "block:a"},
                                                         {"window_id": "w2", "focused_block_id": "block:b", "layers": [{"blocks": blocks}]}]}
            S._write(S._file(HOST, "rows"), {"keeper": os.getpid(), "sessions": [{"id": sid, "label": "lab"}, {"id": other, "label": label}],
                                             "views": {sid: view}, "blocks": {"block:a": sid}})
        Path(S.socket_path(HOST)).touch()
        keeper = self.enterContext(open(S._file(HOST, "lock"), "w"))
        fcntl.flock(keeper, fcntl.LOCK_EX)
        keeper.write(str(os.getpid()))
        keeper.flush()
        rows()
        for name in ("lab", sid, sid.partition(":")[2]):
            self.assertEqual(S.find(HOST, name), {"session_id": sid, "block_id": "block:b"})
        self.assertEqual(S.find(HOST, "block:a"), {"session_id": sid, "block_id": "block:a"})
        for unknown in ("two", "three"):                 # its view has not come yet, or it does not exist: the server will say
            self.assertEqual(S.find(HOST, unknown), {})
        rows(label="lab")
        self.assertEqual(S.find(HOST, "lab"), {}, "two of that name")
        rows(creator="x")
        self.assertEqual(S.find(HOST, "lab"), {}, "no terminal")


class ListingTests(Case):
    def test_only_the_live_keepers_saved_machine_gets_its_rows(self):
        self.note(link.LINKED, 1.0, "")
        Path(S.socket_path(HOST)).touch()
        client = R.Client("rex")
        with mock.patch.object(R.Client, "discover", return_value=client), mock.patch.object(
                client, "hosts", return_value=[(STUDIO, "studio", (HOST,))]):
            desk = K.Desk(HOST, mock.Mock(request_id=0), K.saved_machine(HOST))
        self.addCleanup(desk.door.close)
        desk.event({"type": "response", "id": "1", "payload": {"sessions": []}})
        desk.publish()
        follower = R.Follower.__new__(R.Follower)
        follower.addresses, follower.host_id, follower.label = (HOST,), STUDIO, "studio"
        with open(S._file(HOST, "lock"), "w") as keeper:
            fcntl.flock(keeper, fcntl.LOCK_EX)
            keeper.write("0")
            keeper.flush()
            with self.subTest("another keeper"):
                self.assertIsNone(follower._linked())
            keeper.seek(0)
            keeper.write(str(os.getpid()))
            keeper.flush()
            self.assertIsNotNone(follower._linked())
            follower.host_id = STUDIO[:-1] + "3"
            with self.subTest("replacement"):
                self.assertIsNone(follower._linked())
        with self.subTest("dead keeper"):
            self.assertEqual(S.rows(HOST), {})

    def test_opening_the_palette_does_not_connect(self):
        from tests.test_modal import _load_palette
        kit = _load_palette()
        palette = mock.Mock(rex_feed=None)
        with mock.patch.object(kit.R, "Feed") as feed:
            kit.Palette._start_palette(palette)
        feed.assert_called_once_with(palette._rex_moved)


class SharedLineTests(Case):
    def test_requests_go_out_together_and_need_no_attach(self):
        ours, theirs = socket.socketpair()
        with ours, theirs:
            control = RA.RexControl.__new__(RA.RexControl)
            control.ws = S.Line.__new__(S.Line)
            control.ws.sock, control.ws.data = ours, b""
            control.shared, control.request_id, control.sent, control.answers, control.on_event = True, 0, {}, {}, None
            RA.attach_to(control, "session:a", ("one", {}), ("two", {}))
            asked = [json.loads(line) for line in theirs.recv(4096).splitlines()]
            self.assertEqual([a["method"] for a in asked], ["one", "two"])
            for a in reversed(asked):                   # answers come in any order
                theirs.sendall(json.dumps({"type": "response", "id": a["id"], "payload": {"is": a["method"]}}).encode() + b"\n")
            self.assertEqual([control.call(m, {})["is"] for m in ("one", "two")], ["one", "two"])
            theirs.setblocking(False)
            with self.assertRaises(BlockingIOError):
                theirs.recv(1)


class LookTests(Case):
    def test_a_machine_that_is_not_linked_offers_to_connect(self):
        host = R.Host(STUDIO, "studio", offline=True, far="studio is asleep.")
        row, = P.from_rex((host,))
        self.assertEqual((row["title"], row["detail"]), ("Connect", "is asleep."))
        self.assertEqual(P.validate_action(row["action"]), {"op": "rex-connect", "host": STUDIO})
        self.assertIsNone(P.validate_action({"op": "rex-connect", "host": "local"}))

    def test_far_away_is_said_once(self):
        rows = (R.Window("w", "Editor", "", (), ""),)
        host = R.Host(STUDIO, "studio", tuple(R.Session(f"s{i}", f"otter {i}", 1, 1, rows=rows) for i in range(2)), lag=.44)
        self.assertEqual([g.heading for g in G.rex_groups((host,))], ["otter 0 · studio · far away, 0.4 s", "otter 1 · studio"])
        self.assertIn("far away, 0.4 s", P.from_rex((host,))[0]["section"])

    def test_connecting_tab_leaves_notice_unread_until_workspace_opens(self):
        from kirx_cli import actions, rex_workspace
        from kirx_cli.inbox import inbox_jump
        sid = "session:0a1b2c3d-0000-4000-8000-000000000001"
        event = inbox.make_event("question", "claude", "block:a", "agent", time.time())
        event["rex"] = {"server": HOST, "session": sid}
        state = self.top / "state"
        inbox.add(state, event)

        def status():
            return inbox.load(state)[0]["status"]

        with mock.patch.object(actions, "_own_kitty_socket", return_value="unix:/fake"), mock.patch.object(
                actions, "_run", return_value=(0, "")) as launch:
            self.assertEqual(inbox_jump(event), 0)
        self.assertEqual(status(), "unread")
        cmd = launch.call_args.args[0]
        env = dict(arg.split("=", 1) for arg in cmd if arg.startswith("KIRX_REX_NOTICE="))
        with mock.patch.object(rex_workspace, "_own_kitty_socket", return_value="unix:/fake"), \
             mock.patch.object(K.RC, "connect_client", return_value=(mock.Mock(), HOST)), \
             mock.patch.object(K.RC, "resolve_or_create_session", return_value=(sid, {})), \
             mock.patch.object(K.RC, "open_workspace_in_kitty") as opened:
            for panes, failed, want in (([], ["block:a"], "unread"), ([], [], "unread"), ([7], [], "read")):
                opened.return_value = dict(session_id=sid, label="lab", opened=panes, reused=[], failed=failed)
                with mock.patch.dict(os.environ, env):
                    rex_workspace.workspace(cmd[cmd.index("workspace"):], start_empty=False)
                self.assertEqual(status(), want)

    def test_a_session_there_opens_through_a_handle_kitty_gave_us(self):
        """`kitty --listen-on` is off and a key started kirx: the only way to kitty is the descriptor it inherited."""
        from kirx_cli import actions
        seen = self.top / "seen"
        (self.top / "bin/kirx").write_text(f"#!/bin/sh\n{sys.executable} -c 'import os,sys; sys.path.insert(0, \"{ROOT}/python\"); import kittymux_sockets as s; print(s.own([], lambda p: False))' >'{seen}'\n")
        (self.top / "bin/kirx").chmod(0o755)
        ours, theirs = socket.socketpair()
        with ours, theirs, mock.patch.object(actions, "HOME_DIR", str(self.top)), mock.patch.object(actions, "_own_kitty_socket", return_value=f"fd:{ours.fileno()}"), \
                mock.patch.object(actions.kittymux_rexssh, "linked", return_value=True):
            self.assertEqual(actions.open_far(HOST), 0)
            self.assertEqual(seen.read_text().strip(), f"fd:{ours.fileno()}")

    def test_an_agent_there_is_started_by_its_name(self):
        """Where it is installed on this computer says nothing about the other one, nor whether it is."""
        from kirx_cli import spawn
        far = {"session_id": "session:a", "window_id": "w", "block_id": "block:a", "server": HOST}
        ctrl = mock.Mock()
        ctrl.call.return_value = {"window_id": "w2", "block_ids": ["block:b"]}
        for server, here, command in ((HOST, "/home/alice/bin/claude", ["claude"]), (HOST, None, ["claude"]), ("/run/rex.sock", "/home/alice/bin/claude", ["/home/alice/bin/claude"])):
            for where in ("--tab", "--vsplit"):
                with self.subTest(server=server, here=here, where=where), mock.patch.object(spawn, "_focused_socket", return_value="unix:/fake"), \
                        mock.patch.object(spawn, "_rex_pane_ctx", return_value=dict(far, server=server)), mock.patch.object(spawn.shutil, "which", return_value=here), \
                        mock.patch.object(K.RC, "connect_client", return_value=(ctrl, server)), mock.patch.object(K.RC.RA, "attach_to"), \
                        mock.patch.object(K.RC, "query_block_pwd", return_value=""), mock.patch.object(spawn, "_focus_cwd", return_value="/home/alice"), \
                        mock.patch.object(K.RC, "launch_attached_pane", return_value=5), mock.patch("builtins.print"):
                    self.assertEqual(spawn.spawn(["claude", where]), 0)
                    options = ctrl.call.call_args.args[1]["layout"]["block"]["options"]
                    self.assertEqual((options["command"], options.get("cwd")), (command, None if server == HOST else "/home/alice"))

    def test_an_event_from_there_opens_its_session(self):
        event = inbox.make_event("question", "claude", "block:a", "agent", time.time(), tab="lab · studio")
        action = inbox.action(dict(event, rex={"server": HOST, "session": "session:a"}))
        self.assertEqual(P.validate_action(action), {"op": "rex-event", "id": event["id"]})
        self.assertEqual(inbox.action(dict(event, pid=1, w=2))["op"], "jump")


if __name__ == "__main__":
    unittest.main()
