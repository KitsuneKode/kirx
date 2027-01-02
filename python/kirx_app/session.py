"""A named session keeps one connection open, serializing actions and diffs."""
import json
import os
from pathlib import Path
import re
import select
import signal
import socket
import subprocess
import sys
import tempfile
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    __package__ = "kirx_app"

from . import screen, runtime, capture
from kittymux_rexattach import ProtocolError


def registry():
    path = Path(tempfile.gettempdir()) / f"kirx-app-{os.getuid()}"
    path.mkdir(mode=0o700, exist_ok=True)
    st = path.lstat()
    if st.st_uid != os.getuid() or path.is_symlink() or st.st_mode & 0o077:
        raise ValueError("unsafe app socket directory")
    return path


def address(name):
    if not re.fullmatch("[a-zA-Z0-9_-]{1,32}", name):
        raise ValueError("use 1–32 letters, digits, underscores or dashes for --name")
    return str(registry() / name)


def packet(obj):
    return (json.dumps(obj) + "\n").encode()


def request(name, action):
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(70)
        try:
            sock.connect(address(name))
        except (FileNotFoundError, ConnectionRefusedError):
            raise ValueError("app is not running") from None
        sock.sendall(packet(action))
        with sock.makefile("rb") as stream:
            return json.loads(stream.readline())


def sessions():
    for path in sorted(registry().iterdir()):
        try:
            if path.is_socket() and request(path.name, {"op": "ping"}).get("alive"):
                yield path.name
        except (ValueError, OSError):
            continue


def open_app(name, config):
    address(name)
    proc = subprocess.Popen([sys.executable, "-I", str(Path(__file__).resolve())],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                            start_new_session=True)
    try:
        proc.stdin.write(packet(dict(name=name, **config)))
        proc.stdin.close()
        with proc.stdout:
            line = proc.stdout.readline()
            if not line:
                raise ValueError("app supervisor failed")
            return json.loads(line)
    except BaseException:
        proc.terminate()
        proc.wait()
        raise


def action(term, req, previous, peer=None):
    op = req["op"]
    if op == "ping":
        return {"alive": True}
    if op == "record":
        return capture.record(term, req)
    if op == "shot":
        return {"frames": [capture.cells(term)]}
    timing = None
    if req.get("time"):
        visible = 25 in term.modes()[1]
        timing = dict(before=term.capture("vt", extra_cursor=visible), start=time.monotonic(),
                      changes=0, cursor=visible)
    if op in ("click", "scroll"):
        x, y = req["position"]
        _, modes = term.modes()
        if not screen.reporting(modes):
            raise ValueError("app has not enabled mouse reporting")
        if req.get("label"):
            x, y = screen.locate(term.capture().split("\n"), req["label"])
        if not (1 <= x <= term.size[0] and 1 <= y <= term.size[1]):
            raise ValueError("outside the screen")
        term.act(["type", screen.mouse(term.modes()[1], x, y, req["button"])])
    elif "step" in req:
        term.act(req["step"])
    match = None
    if op == "wait" and not req["idle"]:
        def match(data):
            return (req["text"] in data) != req["gone"]
    def cancelled():
        return peer is not None and select.select([peer], [], [], 0)[0] and not peer.recv(1, socket.MSG_PEEK)

    vt, moving, ok = term.settle(quiet=.15 if timing or op in ("wait", "open", "size") else .045,
                                 limit=req.get("timeout", .8 if op == "open" else .5),
                                 first=op == "open", match=match, cancelled=cancelled, timing=timing)
    settled = time.monotonic()
    frame = screen.snapshot(term, vt)
    result = screen.diff(previous, frame, moving, req.get("full") or req.get("colors"), req.get("colors"))
    if timing is not None:
        start = timing.pop("start")
        timing.setdefault("first_ms", None)
        timing["settled_ms"] = None if moving else round((settled-start)*1000, 1)
        result["timing"] = timing
    previous.clear()
    previous.update(frame)
    if op in ("compare", "snapshot"):
        result["frame"] = frame
    if op == "check":
        result["matched"] = req["text"] in "\n".join(frame["lines"])
    if op == "wait":
        result["matched"] = ok
    if (status := term.exit()) is not None:
        result["exit"] = status.get("exit_code", -1)
    return result


def serve(config):
    path = address(config["name"])
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(path)
        peer = None
        try:
            listener.listen()
            observer = config.get("block") is not None
            context = capture.observe(config) if observer else runtime.launch(config)
            with context as term:
                previous = {}
                result = action(term, config if observer else {"op": "open"}, previous)
                if "exit" in result:
                    return result
                sys.stdout.buffer.write(packet(result))
                sys.stdout.buffer.close()
                deadline = time.monotonic() + (40 if observer else 1800)
                while time.monotonic() < deadline:
                    recording = getattr(term, "recording", None)
                    delay = .4
                    if recording and not recording.capped:
                        recording.sample(term)
                        delay = max(.01, recording.next - time.monotonic())
                    listener.settimeout(delay)
                    try:
                        peer, _ = listener.accept()
                    except TimeoutError:
                        if not observer and term.exit() is not None:
                            break
                        continue
                    peer.settimeout(5)
                    with peer.makefile("rb") as stream:
                        req = json.loads(stream.readline(1024 * 1024))
                    if observer and not (req["op"] == "record" and req["mode"] == "stop"):
                        peer.sendall(packet({"error": "read-only capture"}))
                        peer.close()
                        peer = None
                        continue
                    if req["op"] == "close":
                        result = {"closed": True}
                        break
                    try:
                        result = action(term, req, previous, peer)
                    except (ProtocolError, ValueError) as exc:
                        result = {"error": str(exc)}
                    if (observer and "frames" in result) or "exit" in result:
                        break
                    peer.sendall(packet(result))
                    peer.close()
                    peer = None
                    if req["op"] != "ping":
                        deadline = time.monotonic() + (40 if observer else 1800)
        finally:
            Path(path).unlink(missing_ok=True)
        if peer:
            with peer:
                peer.sendall(packet(result))


def interrupt(*_):
    raise KeyboardInterrupt


def run():
    signal.signal(signal.SIGTERM, interrupt)
    runtime.supervise()
    try:
        result = serve(json.loads(sys.stdin.buffer.readline()))
    except (OSError, ValueError, ProtocolError) as exc:
        result = {"error": str(exc)}
    if result and not sys.stdout.closed:
        sys.stdout.buffer.write(packet(result))


if __name__ == "__main__":
    run()
