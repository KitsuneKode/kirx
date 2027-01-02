"""Which server a remote row belongs to. Acting on the wrong machine is worse than not acting, so nothing here falls back to another one."""
import os

import kittymux_ports as ports
import kittymux_rex as rex
import kittymux_rexattach as RA
import kittymux_rexssh as rexssh


class Unavailable(Exception):
    """The machine cannot be used now. The text is for the person."""


def address(host: str) -> str:
    """The address of the machine a palette or sidebar row named."""
    client = rex.Client.discover()
    if client is None:
        raise Unavailable("Install or enable Rex to open this session.")
    if host == "local":
        return client.endpoint or _default_address()
    if not rex.valid_host_id(host):
        raise Unavailable("This row does not say which machine it is on. Open the palette and choose it again.")
    if not rex._local_available(client.endpoint):
        raise Unavailable("The Rex server that lists your machines is not running.")
    label, addresses = next(((name, found) for hid, name, found in client.hosts() if hid == host), ("", ()))
    if not label:
        raise Unavailable("That machine is not in your Rex hosts any more.")
    if not addresses:
        raise Unavailable(rex.only_plain(label))
    usable = [a for a in addresses if _can_open(a)]
    if not usable:
        raise Unavailable(f"kirX cannot open sessions on {label} yet. It connects to a Unix socket or to a port on this computer.")
    for endpoint in sorted(usable, key=lambda a: not (rexssh.is_address(a) and rexssh.linked(a))):
        if rexssh.is_address(endpoint):                  # opening it may need the person, so that is for the one who opens it
            return endpoint
        server = rex.Client(client.binary, endpoint, local=False)
        if server.can_read() and server.status():
            return endpoint
    raise Unavailable(f"{label} is not answering.")


def _default_address() -> str:
    """The exact socket Rex discovery checked. An inherited REX_SERVER may be unrelated."""
    found = rex._default_local_socket_sig()
    if not found or found[0] == "remote":
        raise Unavailable("The Rex server on this computer is not running.")
    return found[0]


def _can_open(endpoint: str) -> bool:
    try:
        RA.Endpoint.parse(endpoint)
    except ValueError:
        return False
    return True


def folder(server: str) -> str:
    """This folder, for a new shell. On another machine it means nothing, and the shell starts where it does there."""
    return "" if ports.remote(RA.Endpoint.parse(server)) else os.getcwd()


def same(a: str, b: str) -> bool:
    return a.removeprefix("unix://") == b.removeprefix("unix://")


def pane_context(ctx: dict, server: str | None, session: str = "") -> dict:
    """The pane's own ids, unless the command names another server or session: there they mean nothing."""
    elsewhere = server and not same(server, ctx["server"] or RA.default_socket())
    if elsewhere or (session and session != ctx["session_id"]):
        return dict.fromkeys(ctx, "")
    return ctx


def default_address() -> str:
    """What a command without -S means, for `rex` and for our own client alike."""
    return os.environ.get("KITTYMUX_REX_ENDPOINT") or RA.default_socket()
