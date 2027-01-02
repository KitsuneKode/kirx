#!/usr/bin/env python3
"""What a far machine, a local program or a hasty key may do to the link behind ssh. The sandbox is that of tests/probe_rexssh.py.

    python3 tests/probe_rexssh_break.py [env|config|flood|forward|orphan|suspend|stuck|big|keys]
    KMX_TREE=OLD_CHECKOUT ...      the control: the kirX of the first review fails every part"""
import base64
import hashlib
import json
import os
import re
import signal
import socket
import subprocess
import sys
import threading
import time
import uuid

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
from bench_rexattach import frame, message
from probe_rexssh import HOST, LAB, Machine, Pane, copy_tree, fail, nothing_left, ok, processes, ready, sh, together, until

PARTS = ("env", "config", "flood", "forward", "orphan", "suspend", "stuck", "big", "keys")


def far_rex(body):
    """The far machine's `rex` is not what we hoped for."""
    path = LAB + "/x/bin/rex"
    os.unlink(path)
    with open(path, "w") as f:
        # Both machines have this PATH. The keeper asks the rex of its own one only for the saved machines: there are none.
        f.write('#!/bin/sh\ncase "$*" in *" hosts "*) exit 1;; esac\n' + body + "\n")
    os.chmod(path, 0o755)


def says_socket(path):
    far_rex("echo '" + json.dumps({"listeners": [{"endpoint": "unix://" + path}]}) + "'")


def keeper():
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                if b"rexkeep" in f.read():
                    return int(pid)
        except OSError:
            pass


def peak(pid):
    """Megabytes at most so far, or None when it is gone."""
    try:
        with open(f"/proc/{pid}/status") as f:
            return int(re.search(r"VmHWM:\s+(\d+)", f.read())[1]) // 1024
    except (OSError, TypeError):
        return None


def listens(port):
    try:
        socket.create_connection(("127.0.0.1", port), 1).close()
        return True
    except OSError:
        return False


def env(S, there):
    """ssh fills in ${NAME} in a socket's path. The far side names that path, and would hear what NAME is here."""
    os.environ["KIRX_PROBE"] = "filler" + "x" * 9
    ear = socket.create_server(f"{LAB}/x/{os.environ['KIRX_PROBE']}", family=socket.AF_UNIX)
    ear.settimeout(1)
    says_socket(LAB + "/x/${KIRX_PROBE}")
    try:
        S.open_link(HOST)
    except S.Unlinked as err:
        print("        it says:", err)
    try:
        ear.accept()
        fail("the far side was told a variable of this computer")
    except TimeoutError:
        ok("a path with ${NAME} in it is not used")


def config(S, there):
    """The person's own forwards for this machine belong to their own ssh."""
    with open(os.path.expanduser("~/.ssh/config"), "a") as f:
        f.write("  LocalForward 18080 127.0.0.1:80\n  RemoteForward 19000 127.0.0.1:18081\n")
    S.open_link(HOST)
    far = sh("/usr/bin/ssh", "-oClearAllForwardings=yes", "-oBatchMode=yes", "studio", "cat /proc/net/tcp").stdout
    if listens(18080) or f":{19000:04X} " in far:
        fail("kirX opened the person's own forwards", listens(18080), f":{19000:04X} " in far)
    if (own := sh("/usr/bin/ssh", "-oExitOnForwardFailure=yes", "-oBatchMode=yes", "studio", "true")).returncode:
        fail("their own ssh cannot open them", own.stderr)
    ok("their LocalForward and RemoteForward stay theirs")
    S.let_go(HOST)
    nothing_left()


def flood(S, there):
    """An answer without an end."""
    far_rex("exec cat /dev/zero")
    said = []

    def go():
        try:
            S.open_link(HOST)
        except S.Unlinked as err:
            said.append(str(err))
    threading.Thread(target=go, daemon=True).start()
    until("the keeper", keeper)
    pid, most, end = keeper(), 0, time.monotonic() + 12
    while (now := peak(pid)) is not None:
        most = max(most, now)
        if most > 300 or time.monotonic() > end:
            os.kill(pid, signal.SIGKILL)
            fail(f"it reads without end: {most} MB")
        time.sleep(.05)
    until("a sentence", lambda: said)
    nothing_left()
    ok(f"an endless answer ends the try: {most} MB at most. It says: {said[0]}")


def forward(S, there):
    """`kirx rex forward new -S ssh://...` is a Rex command like any other."""
    there.run("rex run --timeout 40s -s lab --label web --shell=none -- sh -c 'echo from-there >page; exec python3 -m http.server 5173 --bind 127.0.0.1'")
    S.open_link(HOST)
    going = subprocess.Popen(["/tmp/kirx/bin/kirx", "rex", "forward", "new", "18090:5173", "-S", HOST], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
    try:
        until("the page", lambda: going.poll() is not None or sh("curl", "-sm", "5", "http://127.0.0.1:18090/page").stdout == "from-there\n", 15)
        if going.poll() is not None:
            fail("the forward ended", going.stdout.read())
        mine = len(processes("sshd-session"))
        if mine > 2:                                    # ssh's own two: one for root's part, one for the person
            fail("it signed in once more", processes("sshd-session"))
    finally:
        going.terminate()
        going.wait()
    ok("a forward of the person travels in the link")
    S.let_go(HOST)
    nothing_left()


def orphan(S, there):
    """Killed, the keeper can end nothing. ssh has to notice by itself."""
    sys.path.insert(0, copy_tree("quick", PERSIST=6) + "/python")
    for module in [m for m in sys.modules if m.startswith("kittymux_")]:
        del sys.modules[module]
    import kittymux_rexssh as quick
    quick.open_link(HOST)
    until("the list", lambda: quick.rows(HOST).get("sessions"))
    os.kill(keeper(), signal.SIGKILL)
    until("ssh stays signed in", lambda: not processes("kirx-rex/", ".ssh"), 20)
    if quick.rows(HOST):
        fail("a dead keeper still has rows")
    ok("the keeper was killed: ssh signs out by itself")
    quick.open_link(HOST)
    ok("and the next one connects")
    quick.let_go(HOST)


def suspend(S, there):
    """Ctrl+Z and Ctrl+\\ before ssh's question, and at it."""
    os.unlink(os.path.expanduser("~/.ssh/known_hosts"))
    pane = Pane("attach", "-S", HOST, "lab")
    pane.see("Connecting to")
    pane.type("\x1a\x1c")
    pane.see(r"yes/no/\[fingerprint\]\)\? ")
    pane.type("\x1a\x1c")
    time.sleep(1)
    pane.type("\x15yes\n")                              # Ctrl+U: whatever those two left on the line
    pane.see("prompt>", 15)
    ok("they stop nothing: the question is still there, and its answer counts")
    Pane("attach", "-S", HOST, "lab").see("prompt>", 15)
    S.let_go(HOST)
    nothing_left()


def stuck(S, there):
    """A program here asks and never reads."""
    pane = ready()
    rude = socket.socket(socket.AF_UNIX)
    rude.connect(S._file(HOST, "line"))
    rude.settimeout(3)
    until("the list", lambda: S.rows(HOST).get("views"))
    session = next(iter(S.rows(HOST)["views"]))
    ask = json.dumps({"type": "request", "id": "1", "method": "session.view", "payload": {"session_id": session}}).encode() + b"\n"
    try:
        for _ in range(20000):
            rude.sendall(ask)
    except OSError:
        pass
    start = time.monotonic()
    import kittymux_rexclient
    kittymux_rexclient.connect_client(HOST)[0].call("server.whoami", {})
    ok(f"others are answered, after {time.monotonic() - start:.1f} s")
    subprocess.run(["pkill", "-STOP", "sshd"])
    try:
        took = pane.see("Connection lost|Cannot reach|No answer", 45)
    finally:
        subprocess.run(["pkill", "-CONT", "sshd"])
    ok(f"a machine that went silent is still noticed, after {took:.0f} s")
    S.let_go(HOST)


def big(S, there):
    """Hundreds of sessions with thousands of panes."""
    import kittymux_rexattach as RA
    ids = [f"session:{uuid.uuid4()}" for _ in range(100)]
    blocks = [{"block_id": f"block:{i}", "creator_name": "com.superlogical.terminal", "label": "a" * 60} for i in range(5000)]
    view = json.dumps({"revision": 1, "label": "s", "windows": [{"window_id": "w", "label": "w", "layers": [{"blocks": blocks}]}]})[1:]
    sent = []
    door = socket.create_server(LAB + "/x/big.sock", family=socket.AF_UNIX)
    says_socket(LAB + "/x/big.sock")

    def serve(peer):
        head = b""
        while b"\r\n\r\n" not in head:
            head += peer.recv(1)                         # the hello may follow at once
        key = re.search(rb"Sec-WebSocket-Key: (\S+)", head)[1]
        accept = base64.b64encode(hashlib.sha1(key + RA.WS_GUID.encode()).digest())
        peer.sendall(b"HTTP/1.1 101 x\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Accept: " + accept
                     + b"\r\nSec-WebSocket-Protocol: rex.control.v1\r\n\r\n")
        while True:
            if not isinstance(asked := message(peer), dict):
                continue
            if asked["type"] == "hello":
                answer = json.dumps({"type": "welcome", "protocol": "rex.control.v1", "api_revision": 76, "client": {"id": "me"}})
            else:
                found = "{}"
                if asked["method"] == "session.attach_all":
                    found = json.dumps({"sessions": [{"session_id": i, "label": "s"} for i in ids]})
                if asked["method"] == "session.view":
                    found = f'{{"session_id": "{asked["payload"]["session_id"]}", {view}'
                    sent.append(1)
                answer = f'{{"type": "response", "id": "{asked["id"]}", "payload": {found}}}'
            peer.sendall(frame(answer.encode(), 1))

    def quietly(peer):
        try:
            serve(peer)
        except (OSError, AssertionError):
            pass

    def open_door():
        while True:
            threading.Thread(target=quietly, args=(door.accept()[0],), daemon=True).start()
    threading.Thread(target=open_door, daemon=True).start()
    S.open_link(HOST)
    pid = keeper()
    until("the list", lambda: len(S.rows(HOST).get("sessions", ())) == 100, 20)
    until("it read every session", lambda: len(sent) == 100, 15)
    time.sleep(2)
    size, start = os.path.getsize(S._file(HOST, "rows")) / 1e6, time.monotonic()
    S.rows(HOST)
    took = time.monotonic() - start
    if S.state(HOST).state != "linked" or size > 5 or took > .25 or peak(pid) > 150:
        fail("too much", S.state(HOST), size, took, peak(pid))
    ok(f"all 100 sessions are listed: {size:.1f} MB, read in {took * 1000:.0f} ms, {peak(pid)} MB in the keeper")
    S.let_go(HOST)


def keys(S, there):
    """Even when the person's defaults would accept a changed host key, a background link must stop."""
    with open(os.path.expanduser("~/.ssh/config"), "a") as config:
        config.write("  StrictHostKeyChecking no\n  UpdateHostKeys yes\n  LogLevel QUIET\n")
    known = os.path.expanduser("~/.ssh/known_hosts")
    with open(there.keys + "/id.pub") as other:
        wrong = "[127.0.0.1]:2222 " + " ".join(other.read().split()[:2]) + "\n"
    for saved in (wrong, ""):
        with open(known, "w") as f:
            f.write(saved)
        S.forget(HOST, "json")
        try:
            S.open_link(HOST)
        except S.Unlinked as err:
            if not err.found.waits or "needs you to sign in" not in S.state(HOST).why:
                fail("missing sign-in notice", err.found)
        else:
            fail("accepted an untrusted host key")
        with open(known) as f:
            if f.read() != saved:
                fail("changed known_hosts")
    ok("changed and unknown host keys stop a background link without writing")


def inside(part):
    sys.path.insert(0, "/tmp/kirx/python")
    import kittymux_rexssh as S
    there = Machine()
    there.trust()
    with open(LAB + "/there/program.sh", "w") as f:
        f.write("while printf 'prompt> ' && read -r a; do echo got $a; done\n")
    there.run("rex new lab --timeout 90s --json --shell none -- sh program.sh")
    globals()[part](S, there)
    print(f"PASS: {part}")


if __name__ == "__main__":
    if sys.argv[1:2] == ["inside"]:
        inside(sys.argv[2])
    else:
        together(__file__, sys.argv[1:] or PARTS)
