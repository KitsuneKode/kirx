"""Only a real foreground attach child can turn a click into a forward."""
import base64
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_ports as ports
import kittymux_rexattach as RA
import kittymux_rexclient as RC


class Ports(unittest.TestCase):
    def test_links(self):
        for host in ("LocalHost", "127.0.0.1", "[::1]", "0.0.0.0"):
            url = f"HTTPS://{host}:65535/a%20b?q=1&x=2#part"
            self.assertEqual(ports.link(url), (65535, "https", "/a%20b?q=1&x=2#part", host.lower() == "localhost"))
        self.assertEqual(ports.link("http://localhost"), (80, "http", "", True))
        self.assertEqual(ports.link("https://localhost?"), (443, "https", "?", True))
        for bad in ("ftp://localhost:42", "http://localhost:0", "http://localhost:65536", "http://localhost:",
                    "http://localhost@example.org", "http://evil@localhost", "http://localhost.evil",
                    "http://[::1]evil:80/", "http://local\nhost", "http://[", "http://localhost:４２",
                    "http://localhost:80\\@evil", "http://localhost:1/\0", "//localhost:42"):
            self.assertIsNone(ports.link(bad), bad)

    def test_local_endpoints(self):
        for raw in ("unix:///tmp/sample", "/tmp/sample", "localhost:81", "http://127.0.0.2:81",
                    "[::1]:81", "[::ffff:127.0.0.1]:81", "127.1:81"):
            self.assertFalse(ports.remote(RA.Endpoint.parse(raw)), raw)
        self.assertTrue(ports.remote(RA.Endpoint.parse("tunnel://127.0.0.1:81")))
        for addr in ("workbox:81", "0.0.0.0:81", "tunnel://workbox:81", "tunnel://192.0.2.2:81"):
            with self.assertRaisesRegex(ValueError, "SSH"):
                RA.Endpoint.parse(addr)

    def test_forged_window(self):
        w = dict(pid=1, id=1, cmdline=["sh"], user_vars={RC.VAR_SERVER: "workbox:81", RC.VAR_BLOCK: "web",
                 ports.VAR: "5173"})
        self.assertIsNone(ports.endpoint(w))
        self.assertEqual(ports.detected([dict(tabs=[dict(windows=[w])])]), [])
        original = Mock()
        win = Mock(user_vars=w["user_vars"], open_url_handler=None)
        win.as_dict.return_value = w
        ports.wrap_open(original)(win, "http://localhost:5173", 0)
        original.assert_called_once()

    def test_ordinary_click_paths_are_untouched(self):
        original = Mock()
        for uv, url in (({}, "http://localhost:5173"), ({RC.VAR_SERVER: "unix:///tmp/sample"}, "http://localhost"),
                        ({RC.VAR_SERVER: "localhost:81"}, "http://127.0.0.1"),
                        ({RC.VAR_SERVER: "workbox:81"}, "https://example.org/")):
            w = Mock(user_vars=uv, open_url_handler=None)
            ports.wrap_open(original)(w, url, 0, "/tmp")
            original.assert_called_with(w, url, 0, "/tmp")
            w.as_dict.assert_not_called()

    def test_dead_forward_removed_and_only_owner_can_stop(self):
        from types import SimpleNamespace
        boss = SimpleNamespace()
        first, second = Mock(window=3), Mock(window=4)
        first.proc.poll.return_value = second.proc.poll.return_value = None
        ports.live(boss).update({("one", 5173): first, ("two", 5173): second})
        ports.stop(boss, 3, 5173)
        first.channel.close.assert_called_once()
        self.assertEqual(ports.snapshot(boss), [(4, 5173)])
        second.proc.poll.return_value = 0
        self.assertEqual(ports.snapshot(boss), [])
        second.channel.close.assert_called_once()

    def test_event_scope_and_split_escape(self):
        a = RA.Attachment(None, 0, 1)
        a.target = dict(session_id="s", block_id="b")
        block = dict(creator_name=RA.TERMINAL_CREATOR, block_id="other", name="ports_changed",
                     payload=dict(ports=[dict(port=p, protocol="tcp") for p in (5173, 0, True, 5173, 90000)]
                                  + [dict(port=53, protocol="udp"), None]))
        event = dict(type="session_event", payload=dict(session_id="s", event=dict(type="block_event", payload=block)))
        with patch.object(RA.os, "write", side_effect=lambda fd, data: len(data)) as write:
            a.status_event(event)
            write.assert_not_called()
            a.write(b"\x1b[")
            block["block_id"] = "b"
            a.status_event(event)
            self.assertEqual(write.call_count, 1)
            a.write(b"0m")
            self.assertIn(ports.VAR.encode() + b"=" + base64.b64encode(b"5173"), bytes(write.call_args.args[1]))
            block["payload"]["ports"] = []
            a.status_event(event)
            self.assertNotIn(base64.b64encode(b"5173"), bytes(write.call_args.args[1]))

    def test_a_lost_connection_is_reported_even_when_the_ports_are_back(self):
        a = RA.Attachment(None, 0, 1)
        sent = []
        with patch.object(RA.os, "write", side_effect=lambda fd, data: sent.append(bytes(data)) or len(data)):
            a.ports = (5173,)
            a.publish_status()
            a.write(b"\x1b[")                       # the connection goes away in the middle of an escape sequence
            sent.clear()
            a.ports = None
            a.publish_status()
            a.ports = (5173,)
            a.publish_status()
            self.assertEqual(sent, [])
            a.write(b"0m")
        said = b"".join(sent)
        lost, back = (ports.VAR.encode() + b"=" + base64.b64encode(v) + b"\007" for v in (b"-", b"5173"))
        self.assertEqual((said.count(lost), said.count(back)), (1, 1))
        self.assertLess(said.index(lost), said.index(back))

    def test_no_url_in_forward_command(self):
        cmd = ports.command("rex", "127.0.0.1:8080", 5173)
        self.assertIn("--autostart=false", cmd)
        self.assertEqual(cmd[cmd.index("--bind")+1], "127.0.0.1")
        self.assertIn("--url-only", cmd)
        self.assertEqual(cmd[-1], "5173")

    def test_typed_ports(self):
        for bad in ("0", "-1", "65536", "９９", "9" * 5000, "12; echo"):
            self.assertEqual(ports.typed(bad, 3, "workbox"), [])
        row, = ports.typed("5173", 3, "workbox")
        self.assertEqual(row["right"], "workbox")
        self.assertEqual(row["action"], dict(op="port", window=3, port=5173))

    def test_type_a_port_cannot_open_a_prefix_on_another_machine(self):
        other = ports.row(4, 5173, "other", active=True)
        here = ports.row(3, 517, "workbox", active=True)
        self.assertEqual(ports.page([other], "517", 3, "workbox")[0]["action"]["window"], 3)
        self.assertEqual(ports.page([other, here], "517", 3, "workbox")[0], here)
        self.assertEqual(ports.page([other], "other", 3, "workbox"), [other])

    def test_replace_only_a_known_executable(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            proc = Path(tmp)
            root = Path(RC.__file__).resolve().parents[1] / "native"
            native = root / "target/release/kirx-rex-attach"
            old = root / "rex-attach/target/release/kirx-rex-attach"
            for exe, actual, ok in ((old, old, True), (native, native, True), (native, proc / native.name, False),
                                    (proc / native.name, proc / native.name, False),
                                    (Path(sys.executable), Path(sys.executable).resolve(), True),
                                    (proc / "python3.11", proc / "python3.11", True),         # not the one on PATH now
                                    (proc / "python3.11", proc / "sh", False), (proc / "python3-x", proc / "python3-x", False)):
                with self.subTest(exe=exe, actual=actual):
                    (proc / "exe").symlink_to(str(actual) + " (deleted)")
                    self.assertEqual(RC.viewer_executable(proc, str(exe)), ok)
                    (proc / "exe").unlink()

    def test_click_failure_notices(self):
        import kittymux_rex as rex
        import kittymux_switches
        w = Mock(user_vars={RC.VAR_SERVER: "tunnel://127.0.0.1:8080"}, id=12)
        boss = SimpleNamespace()
        kitty = SimpleNamespace(get_boss=lambda: boss, get_options=Mock())
        self.enterContext(patch.dict(sys.modules, {"kitty.fast_data_types": kitty,
                                                   "kitty.utils": SimpleNamespace(command_for_open=Mock())}))
        self.enterContext(patch.object(ports, "endpoint", return_value=RA.Endpoint.parse("tunnel://127.0.0.1:8080")))
        self.enterContext(patch.object(kittymux_switches, "enabled", return_value=True))
        discover = self.enterContext(patch.object(rex.Client, "discover"))
        table = self.enterContext(patch.object(ports, "live", return_value={}))
        def check(word):
            with patch.object(ports, "notice") as send:
                self.assertTrue(ports.open_link(w, ports.link("http://localhost:5173/private?q=hidden")))
                send.assert_called_once()
                self.assertIn(word, send.call_args.args[1])
                self.assertNotIn("hidden", str(send.call_args))
                self.assertNotIn("private", str(send.call_args))
        w.user_vars[ports.VAR] = "-"
        check("Reconnect")
        del w.user_vars[ports.VAR]
        check("open it again")          # a viewer from before the upgrade cannot report a lost connection
        w.user_vars[ports.VAR] = ""     # connected, nothing listening yet
        discover.return_value = None
        check("Install")
        discover.return_value = rex.Client("rex")
        table.return_value = dict.fromkeys(range(64))
        check("Stop")
        table.return_value = {}
        with patch.object(ports.socket, "socketpair", side_effect=OSError):
            check("start")
        with patch.object(ports.subprocess, "Popen", side_effect=OSError):
            check("start")

    def test_per_open_ipv6_check_does_not_connect(self):
        import socket
        with socket.socket(socket.AF_INET6) as decoy:
            decoy.bind(("::1", 0))
            n = decoy.getsockname()[1]
            decoy.listen()
            self.assertEqual(ports.browser_host(n, True), "127.0.0.1")
            decoy.setblocking(False)
            with self.assertRaises(BlockingIOError):
                decoy.accept()
        self.assertEqual(ports.browser_host(n, True), "localhost")
        self.assertEqual(ports.browser_host(n, False), "127.0.0.1")

    def test_supervisor_failure_per_queued_click(self):
        for failure in (OSError(), ports.ForwardError("Check the server.")):
            with patch.object(ports.os, "pidfd_open", return_value=4), patch.object(ports.os, "set_blocking"), \
                 patch.object(ports, "serve", side_effect=failure), patch.object(ports, "notice") as send, \
                 patch.object(ports.os, "read", side_effect=[b"first", b"second", BlockingIOError()]):
                ports.supervise(3, ["rex", "5173"])
                self.assertEqual(send.call_count, 2)
                self.assertNotIn("first", str(send.call_args_list))

    def test_progress_then_timeout(self):
        with patch.object(ports, "notice") as send, patch.object(ports.select, "poll") as poll, \
             patch.object(ports.time, "monotonic", side_effect=[.39, .401, .42, 6.01]):
            poll.return_value.poll.return_value = []
            with self.assertRaisesRegex(ports.ForwardError, "timed out"):
                ports.wait_listener(4, Mock(), 5173, 0, [.4])
            send.assert_called_once_with(5173, "Opening the forward…")
