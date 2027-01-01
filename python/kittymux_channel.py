"""One private conversation between a kirX command and the card or pane it opened.

The command listens on a socket in the state folder that only this user may open, takes one caller and removes the name at once. What they
say (a question, an answer, screen text, an action's files) is never written to disk, and each sees at once when the other is gone."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
import re
import secrets
import socket
import struct
import time

NAME = re.compile(r"(question|job)-(\d{1,10})-[a-z0-9]{8}")
LIMIT = 16 * 1024 * 1024          # an action's whole folder (8 MiB) in base64, and its screen
PATH_MAX = 100                    # a socket's path may not be longer than about this


@contextmanager
def _path(state, name):
    """The socket's path, short enough for the system even in a deep state folder."""
    path = os.path.join(state, name)
    if len(os.fsencode(path)) <= PATH_MAX or not os.path.isdir("/proc/self/fd"):
        yield path
        return
    fd = os.open(state, os.O_RDONLY | os.O_DIRECTORY)
    try:
        yield f"/proc/self/fd/{fd}/{name}"
    finally:
        os.close(fd)


def _mine(sock) -> bool:
    if not hasattr(socket, "SO_PEERCRED"):
        return True                                      # the socket's own permissions decide
    _pid, uid, _gid = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    return uid == os.getuid()


class Link:
    def __init__(self, sock):
        self.sock = sock

    def fileno(self) -> int:
        return self.sock.fileno()

    def close(self) -> None:
        self.sock.close()

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()

    def send(self, value, until: float | None = None) -> None:
        data = json.dumps(value).encode()
        self.sock.settimeout(None if until is None else max(.001, until - time.monotonic()))
        self.sock.sendall(struct.pack("!Q", len(data)) + data)

    def recv(self, until: float | None = None):
        """The next value. EOFError: the other side is gone. TimeoutError: it said nothing before `until` (time.monotonic)."""
        size, = struct.unpack("!Q", self._exactly(8, until))
        if size > LIMIT:
            raise EOFError("too much")
        return json.loads(self._exactly(size, until))

    def _exactly(self, count: int, until: float | None) -> bytes:
        out = bytearray()
        while len(out) < count:
            left = None if until is None else until - time.monotonic()
            if left is not None and left <= 0:
                raise TimeoutError
            self.sock.settimeout(left)
            try:
                got = self.sock.recv(min(count - len(out), 1 << 20))
            except ConnectionError:
                got = b""
            if not got:
                raise EOFError("the other side is gone")
            out += got
        return bytes(out)


class Door:
    """Where the card or the pane comes to. Its name holds this process's number, so `sweep` knows which ones were left behind."""

    def __init__(self, state, kind: str):
        os.makedirs(state, mode=0o700, exist_ok=True)
        self.state, self.name = state, f"{kind}-{os.getpid()}-{secrets.token_hex(4)}"
        self.sock = socket.socket(socket.AF_UNIX)
        old = os.umask(0o177)
        try:
            with _path(state, self.name) as path:
                self.sock.bind(path)
        finally:
            os.umask(old)
        self.sock.listen(1)

    def accept(self, until: float) -> Link | None:
        while (left := until - time.monotonic()) > 0:
            self.sock.settimeout(left)
            try:
                peer, _ = self.sock.accept()
            except TimeoutError:
                break
            if _mine(peer):
                self.close()
                return Link(peer)
            peer.close()
        return None

    def close(self) -> None:
        self.sock.close()
        try:
            os.unlink(os.path.join(self.state, self.name))
        except OSError:
            pass

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


def connect(state, name: str) -> Link:
    if not NAME.fullmatch(name):
        raise ValueError("not a kirX conversation")
    sock = socket.socket(socket.AF_UNIX)
    with _path(state, name) as path:
        sock.connect(path)
    if not _mine(sock):
        sock.close()
        raise PermissionError("another user's socket")
    return Link(sock)


def sweep(state) -> None:
    """Remove the names whose command was killed before anybody came."""
    for name in os.listdir(state):
        m = NAME.fullmatch(name)
        if m:
            try:
                os.kill(int(m[2]), 0)
            except ProcessLookupError:
                os.unlink(os.path.join(state, name))
            except OSError:
                pass
