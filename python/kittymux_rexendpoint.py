"""Where a Rex server is: a Unix socket, a port of this computer, or another machine that a link leads to. Nothing else is ever dialled."""

import ipaddress
import socket
from dataclasses import dataclass
from urllib.parse import urlsplit

import kittymux_rexlink as rexlink
import kittymux_rexssh as rexssh

HANDSHAKE_TIMEOUT = 5


@dataclass(frozen=True)
class Endpoint:
    path: str = ""
    host: str = ""
    port: int = 0
    link: str = ""             # the machine this socket leads to: an ssh:// or paired:// address (kittymux_rexssh)
    tunnel: bool = False

    def __post_init__(self):
        if self.path or self.host == "localhost":
            return
        try:
            addr = ipaddress.ip_address(self.host)
            if "%" not in self.host and (getattr(addr, "ipv4_mapped", None) or addr).is_loopback:
                return
        except ValueError:
            pass
        raise ValueError("For Rex on another machine, use ssh://HOST, or the local end of an SSH or TLS tunnel.")

    @classmethod
    def parse(cls, endpoint):
        if endpoint.startswith("unix://"):
            endpoint = endpoint.removeprefix("unix://")
        if endpoint.startswith("/"):
            return cls(path=endpoint)
        if rexssh.is_address(endpoint):
            return cls(path=rexssh.socket_path(endpoint), link=endpoint)
        url = urlsplit(endpoint if "://" in endpoint else "tcp://" + endpoint)
        if (url.scheme not in ("tcp", "http", "ws", "tunnel") or not url.hostname or not url.port
                or url.username is not None or url.path not in ("", "/") or url.query or url.fragment
                or not url.netloc.isascii() or any(c.isspace() for c in url.netloc)):
            raise ValueError("use a Unix socket path, a loopback host:port or ssh://HOST")
        host = "127.0.0.1" if url.hostname == "127.1" else url.hostname
        return cls(host=host, port=url.port, tunnel=url.scheme == "tunnel")

    @property
    def near(self):
        """The server is on this computer: trying costs nothing, and the network does not matter."""
        return bool(self.path) and not self.link

    def connect(self):
        if self.link:
            rexssh.open_link(self.link, rexssh.at_prompt())
        if not self.path:
            # Connect to numeric addresses only, even with a broken localhost mapping.
            if self.host == "localhost":
                try:
                    return socket.create_connection(("::1", self.port), HANDSHAKE_TIMEOUT)
                except OSError:
                    return socket.create_connection(("127.0.0.1", self.port), HANDSHAKE_TIMEOUT)
            return socket.create_connection((self.host, self.port), HANDSHAKE_TIMEOUT)
        sock = socket.socket(socket.AF_UNIX)
        try:
            sock.settimeout(HANDSHAKE_TIMEOUT)
            # With a timeout Python waits until three quarters of this are free: see MANY in kittymux_rextyped.
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 1 << 20)
            sock.connect(self.path)
            return sock
        except BaseException as err:
            sock.close()
            if self.link and isinstance(err, (ConnectionRefusedError, FileNotFoundError)):
                raise rexssh.Unlinked(rexssh.Link(rexlink.LOST, None, "Connection lost.")) from None      # it is closing right now
            raise

    @property
    def authority(self):
        if self.path:
            return "localhost"
        host = f"[{self.host}]" if ":" in self.host else self.host
        return f"{host}:{self.port}"
