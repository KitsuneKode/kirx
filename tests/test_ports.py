"""Only a real foreground attach child can turn a click into a forward."""
import base64
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_ports as ports
import kittymux_rexattach as RA
import kittymux_rexclient as RC


class Ports(unittest.TestCase):
    def test_links(self):
        for host in ("LocalHost", "127.0.0.1", "[::1]", "0.0.0.0"):
            url = f"HTTPS://{host}:65535/a%20b?q=1&x=2#part"
            self.assertEqual(ports.link(url), (65535, "https", "/a%20b?q=1&x=2#part"))
        self.assertEqual(ports.link("http://localhost"), (80, "http", ""))
        self.assertEqual(ports.link("https://localhost?"), (443, "https", "?"))
        for bad in ("ftp://localhost:42", "http://localhost:0", "http://localhost:65536", "http://localhost:",
                    "http://localhost@example.org", "http://evil@localhost", "http://localhost.evil",
                    "http://[::1]evil:80/", "http://local\nhost", "http://[", "http://localhost:４２",
                    "http://localhost:80\\@evil", "http://localhost:1/\0", "//localhost:42"):
            self.assertIsNone(ports.link(bad), bad)

    def test_local_endpoints(self):
        for raw in ("unix:///tmp/sample", "/tmp/sample", "localhost:81", "http://127.0.0.2:81",
                    "[::1]:81", "0.0.0.0:81", "[::ffff:127.0.0.1]:81", "127.1:81"):
            self.assertFalse(ports.remote(RA.Endpoint.parse(raw)), raw)
        self.assertTrue(ports.remote(RA.Endpoint.parse("workbox:81")))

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

    def test_no_url_in_forward_command(self):
        cmd = ports.command("rex", "workbox:8080", 5173)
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
