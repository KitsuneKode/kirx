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
import time
from types import SimpleNamespace

VAR = "kittymux_rex_ports"
_LINK = re.compile(r"(https?)://(localhost|127\.0\.0\.1|\[::1\]|0\.0\.0\.0)(?::([0-9]{1,5}))?([/?#][^\s\x00-\x1f\x7f]*)?", re.I | re.ASCII)


def link(url):
    m = _LINK.fullmatch(url)
    if m:
        scheme, host, port, tail = m.groups()
        n = int(port) if port else (443 if scheme.lower() == "https" else 80)
        if 1 <= n <= 65535:
            return n, scheme.lower(), tail or "", host.lower() == "localhost"


def remote(ep):
    if ep.link or ep.tunnel:  # the local end of our ssh connection, or of a tunnel the person made
        return True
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
        return numbers(viewer.call_in_line("ports"))
    except ProtocolError:
        return ()  # older servers


def resumed(viewer):
    # A data-only reconnect can keep its old control connection.
    if viewer.ports is None:
        viewer.ports = initial(viewer)
        viewer.publish_status()


def marker(viewer):
    """Called only at a clean terminal boundary. Never repeat a port update on a status change."""
    values = []
    if viewer.dropped and viewer.published_ports is not None:      # the ports may be back already: their forwards must still stop
        values.append("-")
        viewer.published_ports = None
    viewer.dropped = False
    if viewer.ports != viewer.published_ports:
        values.append("-" if viewer.ports is None else ",".join(map(str, viewer.ports)))
        viewer.published_ports = viewer.ports
    return b"".join(f"\033]1337;SetUserVar={VAR}=".encode() + base64.b64encode(v.encode()) + b"\007" for v in values)


def listed(uv):
    value = uv.get(VAR, "")
    return [int(s) for s in value[:192].split(",")[:32] if s.isascii() and s.isdecimal() and len(s) <= 5 and 1 <= int(s) <= 65535]


def header(window):
    uv = getattr(window, "user_vars", {})
    if uv.get(VAR) and getattr(window, "_kirx_attached", False):
        return "".join(f"  :{p}" for p in listed(uv)[:3])
    return ""


def command(binary, server, port):
    import kittymux_rex
    client = kittymux_rex.Client(binary, server, local=False)
    return client.command("forward", "open", "--url-only", "--bind", "127.0.0.1", "--port", str(port), str(port))


def notice(port, message):
    """The same short desktop notice as notify_kitty. No action, sound or focus request."""
    try:
        proc = subprocess.Popen(["notify-send", "-a", "kirX", "-t", "1800", "-u", "low",
                                 "-h", "boolean:suppress-sound:true", "--", f"localhost:{port}", message],
                                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                start_new_session=True)
        if __name__ == "__main__":
            threading.Thread(target=proc.wait, daemon=True).start()
        else:
            from kittymux_scan import track_child
            track_child(proc)
    except OSError:
        pass  # Desktop notifications are optional.


def browser_host(port, localhost):
    if localhost:
        # Probe without sending anything to another service. On uncertainty keep the IPv4 literal.
        try:
            with socket.socket(socket.AF_INET6, socket.SOCK_STREAM) as probe:
                probe.bind(("::1", port))
            return "localhost"
        except OSError:
            pass
    return "127.0.0.1"


def browse(program, port, scheme, tail, localhost):
    url = f"{scheme}://{browser_host(port, localhost)}:{port}{tail}"
    try:
        subprocess.run([*program, url], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, check=True)
    except (OSError, ValueError, subprocess.CalledProcessError):
        notice(port, "Check your browser settings and try again.")


class ForwardError(Exception):
    pass


def wait_listener(owner, stream, port, started, progress):
    poll = select.poll()
    poll.register(owner, select.POLLIN)
    poll.register(0, 0)  # HUP only. Clicks stay queued until the listener is ready.
    poll.register(stream, select.POLLIN)
    deadline = started + 6
    line = bytearray()
    while len(line) < 128:
        now = time.monotonic()
        if now >= deadline:
            raise ForwardError("The forward timed out, so check Rex and retry.")
        if now >= progress[0]:
            notice(port, "Opening the forward…")
            progress[0] = deadline
        events = poll.poll(max(1, int((progress[0] - now) * 1000)))
        if not events:
            continue
        if any(fd != stream.fileno() for fd, _ in events):
            raise ForwardError("Reconnect to Rex and try again.")
        part = os.read(stream.fileno(), 128)
        if not part:
            return None
        line.extend(part)
        if b"\n" in line:
            match = re.fullmatch(rb"http://(?:127\.0\.0\.1|localhost):([0-9]{1,5})/?", line.strip())
            if match and 1 <= int(match[1]) <= 65535:
                return int(match[1])
            break
    raise ForwardError("Check the Rex version and try again.")


def serve(owner, cmd):
    started = time.monotonic()
    progress = [started + .4]  # Share one progress notice across both bind attempts.
    for requested in (cmd[-1], "0"):
        cmd[-2] = requested
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE) as child:
            try:
                local = wait_listener(owner, child.stdout, cmd[-1], started, progress)
                if not local:
                    continue
                while select.select([owner, 0, child.stdout], [], [])[0] == [0]:
                    packet = os.read(0, 131072)
                    if not packet:
                        return
                    program, scheme, tail, localhost = json.loads(packet)
                    threading.Thread(target=browse, args=(program, local, scheme, tail, localhost), daemon=True).start()
                return
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        child.kill()
    raise ForwardError("Check the Rex server and retry the forward.")


def supervise(pid, cmd):
    """Watch the viewer pidfd and kitty's socket even if either dies by SIGKILL."""
    failure = "Reconnect to Rex and try again."
    try:
        owner = os.pidfd_open(pid)
        serve(owner, cmd)
    except ForwardError as err:
        failure = str(err)
    except (OSError, ValueError):
        failure = "Check Rex and try starting the forward again."
    # Each queued packet is one click. Never include its content in the notice.
    os.set_blocking(0, False)
    try:
        while os.read(0, 131072):
            notice(cmd[-1], failure)
    except OSError:
        pass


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
    """What this kitty forwards now. The card asks modal-kit.py for it whenever it reads the page."""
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

    port, scheme, tail, localhost = target
    if not switches.enabled("rex-links") and not explicit:
        return False
    boss = get_boss()
    reported = w.user_vars.get(VAR)
    if reported is None:         # an older viewer never says that it lost its connection, so its forward could outlive it
        notice(port, "Close this pane and open it again to use its links.")
        return True
    if reported == "-":
        notice(port, "Reconnect to Rex and try again.")
        return True
    table = live(boss)
    key = ep.link or ep.authority, port
    f = table.get(key)
    if not f:
        client = rex.Client.discover()
        if not client:
            notice(port, "Install or enable Rex to open this link.")
            return True
        if len(table) >= 64:
            notice(port, "Stop a forward to make room for another.")
            return True
        cmd = command(client.binary, "unix://" + ep.path if ep.link else "http://" + ep.authority, port)
        channel = None
        try:
            channel, peer = socket.socketpair(type=socket.SOCK_SEQPACKET)
            with peer:
                proc = subprocess.Popen(["python3", "-I", os.path.realpath(__file__), str(w.child.root_pid), *cmd],
                                        stdin=peer, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        env=client.env(), start_new_session=True)
        except OSError:
            if channel:
                channel.close()
            notice(port, "Check Rex and try starting the forward again.")
            return True
        table[key] = f = SimpleNamespace(proc=track_child(proc), window=w.id, channel=channel, scheme="http")
    if scheme:
        f.scheme = scheme
    program = command_for_open(get_options().open_url_with)
    try:
        f.channel.send(json.dumps((program, f.scheme, tail, localhost)).encode(), socket.MSG_DONTWAIT)
    except OSError:
        notice(port, "The forward stopped, so open the link again.")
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


def machine(ep):
    import kittymux_rexssh as rexssh
    if ep.link and rexssh.paired(ep.link):
        return rexssh.name(ep.link)
    return ep.link.removeprefix("ssh://") or ep.host or "local"


def detected(data):
    return [row(w["id"], n, machine(ep)) for w, ep in attachments(data)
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
    hosts = {w["id"]: machine(ep) for w, ep in attachments(data)}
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
        open_link(w, (n, None, "", True), explicit=True)
