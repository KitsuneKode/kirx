"""Bounded sampling and explicit, read-only access to one Rex terminal."""
from contextlib import contextmanager
import hashlib
from pathlib import Path
import re
import time

from . import runtime, screen, media

WARNING = "This named block may contain private text. Keep captures private."


def validate(req):
    if not any(req.get(k) is not None for k in ("socket", "block", "session")):
        return
    if not Path(req.get("socket") or "").is_absolute():
        raise ValueError("name an absolute Rex Unix socket, session and block")
    for key in ("block", "session"):
        if not re.fullmatch(key + r":[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", req.get(key) or ""):
            raise ValueError("provide full session and block IDs")
    if req["op"] == "compare" and not req["file"].endswith(".png"):
        raise ValueError("named blocks only support picture comparison")


def observer_name(req):
    # A separate namespace prevents addressing an interactive session by mistake.
    target = "\0".join(req[k] for k in ("socket", "session", "block"))
    return "_ro_" + hashlib.sha256(target.encode()).hexdigest()[:24]


class Observer:
    capture = runtime.Terminal.capture
    modes = runtime.Terminal.modes

    def __init__(self, ctrl, req):
        self.ctrl = ctrl
        self.target = dict(session_id=req["session"], block_id=req["block"])
        ctrl.call("session.attach", {"session_id": req["session"]})

    def call(self, method, **args):
        if method not in ("size", "format", "blob_read", "modes"):
            raise ValueError("read-only capture")
        return runtime.Terminal.call(self, method, **args)


@contextmanager
def observe(req):
    validate(req)
    ctrl = runtime.RexControl(runtime.Endpoint(path=req["socket"]))
    try:
        yield Observer(ctrl, req)
    finally:
        ctrl.ws.close()


def cells(term):
    dimensions = term.call("size")
    size = [dimensions["columns"], dimensions["rows"]]
    if size[0] * size[1] > 100_000:
        raise ValueError("block exceeds capture limit")
    cursor = None
    if 25 in term.modes()[1]:
        cursor = screen.cursor(term.capture("vt", extra_cursor=True))
    html = term.capture("html")
    info = term.pictures.info() if hasattr(term, "pictures") else {}
    return dict(size=size, cursor=cursor, html=html, **info)


class Recording:
    def __init__(self):
        self.frames = []
        self.next = time.monotonic()
        self.until = self.next + 10
        self.total = 0
        self.capped = False

    def sample(self, term, final=False):
        now = time.monotonic()
        if self.capped or (not final and now < self.next):
            return
        if len(self.frames) >= 50 or now >= self.until:
            self.capped = True
            return
        frame = cells(term)
        self.total += len(frame["html"].encode())
        if self.total > media.LIMIT:
            self.capped = True
            return
        self.frames.append(frame)
        self.next = now + .2


def record(term, req):
    if req["mode"] == "start":
        if getattr(term, "recording", None):
            raise ValueError("already recording")
        recording = Recording()
        recording.destination = req.get("file")
        recording.sample(term)
        term.recording = recording
        return {"recording": True}
    recording = getattr(term, "recording", None)
    if not recording:
        raise ValueError("no active recording")
    destination = req.get("file") or recording.destination
    if not destination:
        raise ValueError("supply FILE.gif or FILE.cast on start or stop")
    recording.sample(term, final=True)
    term.recording = None
    return dict(frames=recording.frames, capped=recording.capped, destination=destination)
