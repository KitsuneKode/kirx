"""Linux PTY benchmark and scripted Rex peer. No kitty or installed Rex needed."""
import base64
import hashlib
import json
import math
import os
from pathlib import Path
import select
import socket
import statistics
import struct
import subprocess
import tempfile
import termios
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import ExitStack

ROOT = Path(__file__).resolve().parents[1]
BINARY = ROOT / "native/target/release/kirx-rex-attach"
CREATOR = "com.superlogical.terminal"
START = b'GHOSTSNP\x00\xff\x1b_rex1;27;{"type":"resize"}\x1b\\'
WELCOME = struct.pack("<B16s3xIQ", 129, bytes(16), 5000, 27)
PAINT = b"\x1b[!p\x1b[2J\x1b[Hready"


def frame(payload, op=2):
    n = len(payload)
    size = bytes([n]) if n < 126 else struct.pack(">BH", 126, n) if n < 65536 else struct.pack(">BQ", 127, n)
    return bytes([128 | op]) + size + payload


def message(sock):
    def read(n):
        data = sock.recv(n, socket.MSG_WAITALL)
        while len(data) < n:
            part = sock.recv(n - len(data))
            assert part, "unexpected peer close"
            data += part
        return data

    op, length = read(2)
    assert length & 128 and op in (129, 130, 136, 138)
    n = length & 127
    if n >= 126:
        n = int.from_bytes(read(2 if n == 126 else 8), "big")
    assert n <= 1048576
    mask = read(4)
    payload = bytes(c ^ mask[i % 4] for i, c in enumerate(read(n)))
    return json.loads(payload) if op == 129 else payload


def event(kind, body):
    return frame(json.dumps({"type": "event", "payload": {"type": "session_event", "payload": {
        "session_id": "session:lab", "event": {"type": kind, "payload": body}}}}).encode(), 1)


class Pane(ExitStack):
    def __init__(self, tcp=False):
        super().__init__()
        tmp = self.enter_context(tempfile.TemporaryDirectory())
        self.listener = self.enter_context(socket.socket(socket.AF_INET if tcp else socket.AF_UNIX))
        self.server = tmp + "/peer"
        self.listener.bind(("127.0.0.1", 0) if tcp else self.server)
        if tcp:
            self.server = "ws://127.0.0.1:" + str(self.listener.getsockname()[1])
        self.listener.listen()
        self.listener.settimeout(5)
        self.fd, self.slave = os.openpty()
        self.callback(os.close, self.fd)
        self.callback(os.close, self.slave)
        termios.tcsetwinsize(self.fd, (24, 80))
        self.attrs = termios.tcgetattr(self.slave)
        self.proc = Path()
        self.painted = False
        self.in_line = True                             # this Rex runs client.action in order, and says so
        self.env = dict(os.environ, HOME=tmp, KITTYMUX_STATE=tmp, XDG_RUNTIME_DIR=tmp,
                        KITTYMUX_SOCKET_DIRS=tmp, REX_SERVER=self.server, REX_AUTOSTART="0")

    def launch(self, *args, **kwargs):
        cmd = [ROOT / "bin/kirx", "rex", *(args or ["attach", "-S", self.server, "--", "lab"])]
        self.start = time.perf_counter()
        self.child = subprocess.Popen(cmd, stdin=self.slave, stdout=self.slave, env=self.env, **kwargs)
        self.callback(self.child.wait)
        self.callback(self.child.kill)
        self.proc = Path("/proc", str(self.child.pid))

    def accept(self, channel, protocol):
        sock = self.enter_context(self.listener.accept()[0])
        sock.settimeout(5)
        headers = b""
        while not headers.endswith(b"\r\n\r\n"):
            part = sock.recv(4096)
            assert part and len(headers) < 16384
            headers += part
        assert headers.startswith(f"GET /api/{channel} HTTP/1.1\r\n".encode())
        assert f"Sec-WebSocket-Protocol: {protocol}\r\n".encode() in headers
        key = headers.split(b"Sec-WebSocket-Key: ")[1].split(b"\r\n")[0]
        accept = base64.b64encode(hashlib.sha1(key + b"258EAFA5-E914-47DA-95CA-C5AB0DC85B11",
                                              usedforsecurity=False).digest())
        sock.sendall(b"HTTP/1.1 101 Switching Protocols\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
                     b"Sec-WebSocket-Accept: " + accept + b"\r\nSec-WebSocket-Protocol: " + protocol.encode() + b"\r\n\r\n")
        return sock

    def request(self):
        """The next request by its own name, also when it came through client.action."""
        req = message(self.ctrl)
        if req["method"] == "client.action":
            if not self.in_line:
                self.answer(req, error={"code": "method_not_found", "status": 404})
                return self.request()
            req["action"], req["method"] = True, req["payload"]["action"]
        return req

    def answer(self, req, result=None, extra=b"", error=None):
        result = result or {}
        if req.get("action"):
            result = {"result": result, "client_actions": [], "ordered_after": "0"}
        body = {"error": error} if error else {"payload": result}
        self.ctrl.sendall(frame(json.dumps({"type": "response", "id": req["id"], **body}).encode(), 1) + extra)

    def reply(self, method, result=None, extra=b""):
        req = self.request()
        assert req["method"] == method, req
        self.answer(req, result, extra)
        return req["payload"]

    def hello(self, reconnect=False):
        self.ctrl = self.accept("control", "rex.control.v1")
        hello = message(self.ctrl)
        assert hello["type"] == "hello" and (hello["api_min_revision"], hello["api_revision"]) == (20, 76)
        assert hello.get("reconnect_token") == ("again" if reconnect else None)

    def refuse(self, revision):
        """Answer with a revision the client does not know, or close with a sentence as Rex does when there is none."""
        self.hello(reconnect=self.painted)
        if isinstance(revision, bytes):
            self.ctrl.sendall(frame(struct.pack(">H", 1008) + revision, 8))
        else:
            self.welcome(revision)

    def welcome(self, revision):
        self.ctrl.sendall(frame(json.dumps({"type": "welcome", "protocol": "rex.control.v1", "api_revision": revision,
                                           "client": {"id": "me", "reconnect_token": "again"}}).encode(), 1))

    def gone(self):
        """A new line, on which the server says that the session has ended."""
        self.hello(reconnect=True)
        self.welcome(76)
        req = message(self.ctrl)
        assert req["method"] == "session.attach", req
        self.ctrl.sendall(frame(json.dumps({"type": "response", "id": req["id"], "error": {"status": 404}}).encode(), 1))

    def control(self, reconnect=False, owner="me", ports=(), revision=76):
        self.hello(reconnect)
        self.welcome(revision)
        if not reconnect:
            self.reply("session.list", {"sessions": [{"session_id": "session:lab"}]})
        block = {"block_id": "block:term", "creator_name": CREATOR}
        self.reply("session.attach", {"view": {"windows": [{"window_id": "w", "layers": [{"blocks": [block]}]}]}})
        self.own("request", owner)
        assert self.reply(CREATOR + ".resize")["args"] == {"columns": 80, "rows": 24}
        if ports is None:
            for _ in range(1 + self.in_line):           # in line, and once more without the line
                req = self.request()
                assert req["method"] == CREATOR + ".ports", req
                self.answer(req, error="unknown")
        else:
            self.reply(CREATOR + ".ports", {"ports": list(ports)})
        self.reply(CREATOR + ".program_status")

    def own(self, mode, owner="me"):
        assert self.reply("session.own_block", {"blocks": [{"block_id": "block:term", "owner": owner}]})["mode"] == mode

    def fresh(self, stream=START, extra=b""):
        self.reply("data.connect", {"ticket": base64.urlsafe_b64encode(bytes(16)).decode().rstrip("=")})
        self.reply(CREATOR + ".process")
        self.reply(CREATOR + ".format", {"content": "ready"}, extra)
        self.data = self.accept("data", "rex.data.terminal.v1")
        assert message(self.data) == b"\1" + bytes(16)
        self.data.sendall(frame(WELCOME) + frame(stream))
        self.before_paint, after = self.until(PAINT).split(PAINT, 1)
        self.painted = True
        return after

    def open(self, *args, **kwargs):
        self.launch(*args)
        self.control(**kwargs)
        self.fresh()
        elapsed = (time.perf_counter() - self.start) * 1000
        native = self.proc.joinpath("exe").resolve() == BINARY
        assert native == (self.env.get("KIRX_REX_ATTACH") == "native"), "unexpected client executable"
        return elapsed

    def read(self):
        assert select.select([self.fd], [], [], 5)[0], "PTY timed out"
        return os.read(self.fd, 65536)

    def until(self, end):
        buf = bytearray()
        while end not in buf:
            assert len(buf) < 1048576
            buf += self.read()
        return bytes(buf)

    def transfer(self, stall=False):
        chunk = b"v" * 50000
        wire = frame(chunk)
        start = time.perf_counter()
        with ThreadPoolExecutor(1) as pool:
            def send():
                for _ in range(2000):
                    self.data.sendall(wire)
            future = pool.submit(send)
            if stall:
                time.sleep(.2)
                assert not future.done(), "missing backpressure"
            left = 100_000_000
            while left > 0:
                data = self.read()
                assert data == b"v" * len(data), (len(data), data[:20])
                left -= len(data)
            assert left == 0
            future.result()
        return 100 / (time.perf_counter() - start)

    def pss(self):
        return int((self.proc / "smaps_rollup").read_text().split("Pss:")[1].split()[0]) * 1024 / 1e6

    def switches(self):
        return int((self.proc / "status").read_text().split("\nvoluntary_ctxt_switches:")[1].split()[0])


def bench():
    samples = {k: [] for k in ("paint_ms", "echo_ms", "100MB_MB/s", "PSS_1_MB", "PSS_10_total_MB", "idle/s")}
    for _ in range(5):
        with ExitStack() as stack:
            panes = []
            for _ in range(10):
                p = stack.enter_context(Pane())
                samples["paint_ms"].append(p.open())
                panes.append(p)
                if len(panes) == 1:
                    samples["PSS_1_MB"].append(p.pss())
            time.sleep(.15)
            samples["PSS_10_total_MB"].append(sum(q.pss() for q in panes))
            before = [q.switches() for q in panes]
            t = time.perf_counter()
            time.sleep(1)
            elapsed = time.perf_counter() - t
            samples["idle/s"].extend((q.switches() - b) / elapsed for q, b in zip(panes, before))
            for _ in range(100):
                t = time.perf_counter()
                os.write(p.fd, b"k")
                assert p.reply(CREATOR + ".write")["args"]["data"] == "k"
                p.data.sendall(frame(b"k"))
                assert p.read() == b"k"
                samples["echo_ms"].append((time.perf_counter() - t) * 1000)
            samples["100MB_MB/s"].append(p.transfer())
    for key, values in samples.items():
        print(f"{key:20s} n={len(values):3} median={statistics.median(values):.4f} "
              f"p95={sorted(values)[math.ceil(.95 * len(values)) - 1]:.4f}")


if __name__ == "__main__":
    bench()
