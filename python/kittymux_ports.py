"""Rex localhost links. Only the browser sees the path. Each listener belongs to one live pane."""
import base64
import ipaddress
import json
import os
import re
import select
import socket
import subprocess
import sys
import threading
from types import SimpleNamespace

VAR = "kittymux_rex_ports"
_LINK = re.compile(r"(https?)://(?:localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(?::([0-9]{1,5}))?([/?#][^\s\x00-\x1f\x7f]*)?", re.I | re.ASCII)


def link(url):
    m = _LINK.fullmatch(url)
    if m:
        scheme, port, tail = m.groups()
        n = int(port) if port else (443 if scheme.lower() == "https" else 80)
        if 1 <= n <= 65535:
            return n, scheme.lower(), tail or ""


def remote(ep):
    host = ep.host.rstrip(".").lower()
    if ep.path or host in ("", "localhost", socket.gethostname().lower()):
        return False
    try:
        addr = ipaddress.ip_address(socket.inet_aton(host) if ":" not in host else host)
    except (ValueError, OSError):
        return True
    addr = getattr(addr, "ipv4_mapped", None) or addr
    return not (addr.is_loopback or addr.is_unspecified)


def endpoint(w):
    import kittymux_rexclient as RC
    if RC.attach_child(w):
        try:
            return RC.RA.Endpoint.parse(w["user_vars"][RC.VAR_SERVER])
        except ValueError:
            pass


def numbers(payload):
    rows = payload.get("ports")
    if not isinstance(rows, list):
        return ()
    return tuple(sorted({r["port"] for r in rows if isinstance(r, dict) and r.get("protocol", "tcp") == "tcp"
                         and type(r.get("port")) is int and 1 <= r["port"] <= 65535})[:32])


def initial(viewer):
    from kittymux_rexattach import ProtocolError
    try:
        return numbers(viewer.terminal("ports"))
    except ProtocolError:
        return ()  # older servers


def resumed(viewer):
    # A data-only reconnect can keep its old control connection.
    if viewer.ports is None:
        viewer.ports = initial(viewer)
        viewer.publish_status()


def marker(viewer):
    """Called only at a clean terminal boundary. Never repeat a port update on a status change."""
    if viewer.ports == getattr(viewer, "published_ports", None):
        return b""
    viewer.published_ports = viewer.ports
    value = "-" if viewer.ports is None else ",".join(map(str, viewer.ports))
    return f"\033]1337;SetUserVar={VAR}=".encode() + base64.b64encode(value.encode()) + b"\007"


def listed(uv):
    value = uv.get(VAR, "")
    return [int(s) for s in value[:192].split(",")[:32] if s.isascii() and s.isdecimal() and len(s) <= 5 and 1 <= int(s) <= 65535]


def header(window):
    uv = getattr(window, "user_vars", {})
    if uv.get(VAR) and getattr(window, "_kirx_attached", False):
        return "".join(f"  :{p}" for p in listed(uv)[:3])
    return ""


def command(binary, authority, port):
    import kittymux_rex
    client = kittymux_rex.Client(binary, "http://" + authority, local=False)
    return client.command("forward", "open", "--url-only", "--bind", "127.0.0.1", "--port", str(port), str(port))


def browse(program, url):
    try:
        subprocess.run([*program, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    except (OSError, ValueError):
        pass


def supervise(pid, cmd):
    """Kitty holds the other end of stdin. A pidfd covers even a SIGKILL of the viewer.
    Rex may keep listening through a disconnect. Kitty closes its end then too."""
    owner = os.pidfd_open(pid)
    poll = select.poll()
    poll.register(owner, select.POLLIN)
    poll.register(0, 0)  # HUP even while waiting for the first URL from Rex
    for requested in (cmd[-1], "0"):
        if poll.poll(0):
            return
        cmd[-2] = requested
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as child:
            try:
                poll.register(child.stdout, select.POLLIN)
                try:
                    if len(events := poll.poll(6000)) != 1 or events[0][0] != child.stdout.fileno():
                        return
                    line = child.stdout.readline(128).strip()
                finally:
                    poll.unregister(child.stdout)
                if not line and requested != "0":
                    continue
                result = re.fullmatch(rb"http://(?:127\.0\.0\.1|localhost):([0-9]{1,5})/?", line)
                if not result or not 1 <= int(result[1]) <= 65535:
                    return
                while select.select([owner, 0, child.stdout], [], [])[0] == [0]:
                    packet = os.read(0, 131072)
                    if not packet:
                        return
                    program, scheme, tail = json.loads(packet)
                    url = f"{scheme}://127.0.0.1:{int(result[1])}{tail}"
                    threading.Thread(target=browse, args=(program, url), daemon=True).start()
                return
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        child.kill()


if __name__ == "__main__":
    supervise(int(sys.argv[1]), sys.argv[2:])
    sys.exit()


def live(boss):
    table = vars(boss).setdefault("_kirx_forwards", {})
    for key, old in list(table.items()):
        if old.proc.poll() is not None:
            old.channel.close()
            del table[key]
    return table


def snapshot(boss):
    return [(f.window, port) for (_, port), f in live(boss).items()]


def stop(boss, wid, port=None):
    for key, f in list(getattr(boss, "_kirx_forwards", {}).items()):
        if f.window == wid and (port is None or port == key[1]):
            f.channel.close()
            del boss._kirx_forwards[key]


def open_link(w, target, *, explicit=False):
    """Only pass pane and port to the long-lived process. The click itself goes over a private socket."""
    from kittymux_rexattach import Endpoint
    # The normal Unix-socket case never needs to inspect the process table.
    try:
        ep = Endpoint.parse(w.user_vars.get("kittymux_rex_server", ""))
    except ValueError:
        return False
    if not remote(ep) or not endpoint(w.as_dict()):
        return False
    from kitty.fast_data_types import get_boss, get_options
    from kitty.utils import command_for_open
    import kittymux_rex as rex
    import kittymux_switches as switches
    from kittymux_scan import track_child

    port, scheme, tail = target
    if not switches.enabled("rex-links") and not explicit:
        return False
    boss = get_boss()
    if w.user_vars.get(VAR) == "-":
        return True
    table = live(boss)
    key = ep.authority, port
    f = table.get(key)
    if not f:
        client = rex.Client.discover()
        if not client or len(table) >= 64:
            return True
        cmd = command(client.binary, ep.authority, port)
        channel, peer = socket.socketpair(type=socket.SOCK_SEQPACKET)
        try:
            with peer:
                proc = subprocess.Popen(["python3", "-I", os.path.realpath(__file__), str(w.child.root_pid), *cmd],
                                        stdin=peer, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        env=client.env(), start_new_session=True)
        except OSError:
            channel.close()
            return True
        table[key] = f = SimpleNamespace(proc=track_child(proc), window=w.id, channel=channel, scheme="http")
    if scheme:
        f.scheme = scheme
    program = command_for_open(get_options().open_url_with)
    try:
        f.channel.send(json.dumps((program, f.scheme, tail)).encode(), socket.MSG_DONTWAIT)
    except OSError:
        pass
    return True


def wrap_open(original):
    def open_url(w, url, hyperlink_id, *args, **kw):
        if "kittymux_rex_server" in w.user_vars and not getattr(w, "open_url_handler", None) and (target := link(url)):
            if hyperlink_id:
                from kitty.fast_data_types import get_options
                if get_options().allow_hyperlinks != 1:
                    return original(w, url, hyperlink_id, *args, **kw)
            if open_link(w, target):
                return
        return original(w, url, hyperlink_id, *args, **kw)
    return open_url


def wrap_confirm(original):
    def confirmed(w, url, cwd, q):
        if q == "o" and "kittymux_rex_server" in w.user_vars and (target := link(url)) and open_link(w, target):
            return
        return original(w, url, cwd, q)
    return confirmed


def wrap_var(original):
    def set_var(w, key, val):
        old = w.user_vars.get(key)
        result = original(w, key, val)
        if key == VAR and w.user_vars.get(key) != old:
            from kitty.fast_data_types import get_boss
            if w.user_vars.get(VAR) == "-":
                stop(get_boss(), w.id)
            w._kirx_attached = bool(w.user_vars.get("kittymux_rex_server") and endpoint(w.as_dict()))
            if w._kirx_attached:
                w.title_updated()
        return result
    return set_var


def install():
    from kitty.window import Window
    from kittymux_barsize import _hook
    _hook(Window, "open_url", wrap_open)
    _hook(Window, "set_user_var", wrap_var)
    if hasattr(Window, "hyperlink_open_confirmed"):
        _hook(Window, "hyperlink_open_confirmed", wrap_confirm)


def row(wid, port, host, *, active=False):
    from kittymux_palette import _item
    title = f"localhost:{port}"
    action = dict(op="port", window=wid, port=port)
    item = _item("" if active else "Ports", title if active else "Open " + title,
                 right=host, action=action)
    if active:
        item["stop"] = dict(action, op="port-stop")
    return dict(item, icon="arrow-right")


def typed(query, wid, host):
    if host and re.fullmatch("[0-9]{1,5}", query) and 1 <= int(query) <= 65535:
        return [row(wid, int(query), host)]
    return []


def page(items, query, wid, host):
    # A number is a request for this pane, even when it also matches a different machine.
    new = typed(query, wid, host)
    if not new:
        return items
    return [it for it in items if it["action"] == new[0]["action"]] or new


def attachments(data):
    for osw in data:
        for tab in osw["tabs"]:
            for w in tab["windows"]:
                if w.get("user_vars", {}).get("kittymux_rex_server") and (ep := endpoint(w)):
                    yield w, ep


def detected(data):
    return [row(w["id"], n, ep.host or "local") for w, ep in attachments(data)
            for n in listed(w["user_vars"])]


def local_endpoint(client):
    """Use the exact socket Rex discovery checked. An inherited REX_SERVER may be unrelated."""
    import kittymux_rex as rex
    import kittymux_rexattach as ra
    if client.endpoint:
        return ra.Endpoint.parse(client.endpoint)
    sig = rex._default_local_socket_sig()
    if not sig or sig[0] == "remote":
        raise ValueError("No local socket")
    return ra.Endpoint.parse(sig[0])


def forwards(data, origin, snapshot):
    import kittymux_rex as rex
    import kittymux_remote as rm
    import kittymux_rexattach as ra
    hosts = {w["id"]: ep.host or "local" for w, ep in attachments(data)}
    items = [row(wid, n, hosts[wid], active=True) for wid, n in snapshot if wid in hosts]
    client = rex.Client.discover()
    if client and client.can_read():
        try:
            local = local_endpoint(client)
            items.extend(rm.forward_items(rm.discover_forwards(local)))
        except (ValueError, OSError, ra.ProtocolError):
            pass
    return items, hosts.get(origin, "")


def act(boss, action):
    from kittymux_palette import validate_action
    action = validate_action(action, in_kitty=True)
    if not action or action["op"] not in ("port", "port-stop", "port-local"):
        return
    n = action["port"]
    if action["op"] == "port-local":
        boss.open_url(f"http://127.0.0.1:{n}")
        return
    wid = action["window"]
    w = boss.window_id_map.get(wid)
    if w is None or not (ep := endpoint(w.as_dict())):
        return
    if action["op"] == "port-stop":
        stop(boss, wid, n)
    elif not remote(ep):
        boss.open_url(f"http://localhost:{n}")
    else:
        open_link(w, (n, None, ""), explicit=True)
