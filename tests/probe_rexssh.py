#!/usr/bin/env python3
"""A pane on a machine behind ssh, from the first question to the last goodbye. Two private homes in one sandbox, a private sshd, keys
made here and thrown away, each its own network and no other: the person's home, runtime folder, processes and ~/.ssh do not exist in it.

    KIRX_REX_ATTACH=python|native python3 tests/probe_rexssh.py [questions|sleep|silence|idle|inbox|kitty]
    ... tests/probe_rexssh.py measure:100      numbers for a machine 100 ms away (there and back)
    ... tests/probe_rexssh.py typing:450       only what a person who types feels, beside `ssh studio cat`

KMX_TREE=OLD_CHECKOUT runs an older kirX. tests/probe_rexssh_break.py has the ways in which a far machine or a local program may misbehave."""
import contextlib
import fcntl
import glob
import json
import os
import pty
import re
import select
import shutil
import signal
import socket
import statistics
import struct
import subprocess
import sys
import tempfile
import termios
import threading
import time
import tty

ROOT = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
LAB, HOST = "/tmp/lab", "ssh://studio"
PARTS = ("questions", "sleep", "silence", "idle", "inbox", "kitty")
SECRET = "correct " + "horse"


def outside(part, script=os.path.basename(__file__)):
    for need in ("bwrap", "rex", "ssh", "sshd", "ssh-keygen"):
        if not shutil.which(need, path=os.environ["PATH"] + ":/usr/sbin"):
            print(f"SKIP: {need} missing")
            return 0
    if subprocess.run(["bwrap", "--unshare-all", "--dev-bind", "/", "/", "true"], stderr=subprocess.DEVNULL).returncode:
        print("SKIP: needs unprivileged namespaces")
        return 0
    home, run = os.path.expanduser("~"), f"/run/user/{os.getuid()}"
    with tempfile.TemporaryDirectory(prefix="kirx-ssh.") as top:
        os.chmod(top, 0o755)
        for name in ("here", "there", "x"):
            os.mkdir(os.path.join(top, name))
        bind = ["bwrap", "--unshare-all", "--die-with-parent", "--dev-bind", "/", "/", "--proc", "/proc", "--tmpfs", "/home", "--tmpfs", "/root", "--tmpfs", "/etc/ssh"]
        rex = os.path.realpath(shutil.which("rex"))
        # The copies are read from outside the folders that vanish.
        copies = ["--ro-bind", os.environ.get("KMX_TREE") or ROOT, "/tmp/kirx", "--ro-bind", ROOT + "/tests", "/tmp/kirx/tests", "--ro-bind", os.path.dirname(rex), "/tmp/rexbin", "--bind", top, LAB, "--bind", top + "/here", home]
        env = {"HOME": home, "USER": os.environ.get("USER") or "me", "PATH": "/tmp/lab/x/bin:/usr/bin:/usr/sbin:/bin", "XDG_RUNTIME_DIR": run,
               "TMPDIR": LAB + "/x", "KITTYMUX_STATE": LAB + "/x/state", "TERM": "xterm-kitty", "LANG": "C.UTF-8", "DO_NOT_TRACK": "1", "KIRX_REX_ATTACH": os.environ.get("KIRX_REX_ATTACH", "")}
        if part.startswith("delay"):
            bind.extend(["--cap-add", "CAP_NET_ADMIN"])
        return subprocess.run([*bind, "--tmpfs", "/tmp", *copies, "--tmpfs", "/run/user", "--dir", run, "--chmod", "700", run, "--clearenv",
                               *(w for k, v in env.items() for w in ("--setenv", k, v)), "python3", "-B", "/tmp/kirx/tests/" + script, "inside", part],
                              timeout=150).returncode


class Pane:
    """kirx rex attach in a terminal, and what it has printed since the last look."""

    def __init__(self, *args, tree="/tmp/kirx"):
        self.pid, self.fd = pty.fork()
        if not self.pid:
            if args == (None,):                         # the same program in plain ssh, which sends each key as it comes
                tty.setraw(0)
                os.execv("/usr/bin/ssh", ["ssh", "-T", "studio", "echo ready; exec sh program.sh"])
            os.execv(tree + "/bin/kirx", ["kirx", "rex", *args])
        fcntl.ioctl(self.fd, termios.TIOCSWINSZ, struct.pack("4H", 24, 100, 0, 0))
        self.said = self.all = ""

    def see(self, text, seconds=12):
        end, start = time.monotonic() + seconds, time.monotonic()
        while not (found := re.search(text, self.said)):
            if time.monotonic() > end or not self.read(end - time.monotonic()):
                fail(f"never saw {text!r}", self.said[-1500:])
        self.said = self.said[found.end():]
        return time.monotonic() - start

    def read(self, seconds):
        if select.select([self.fd], [], [], max(0, seconds))[0]:
            try:
                more = os.read(self.fd, 65536).decode("utf-8", "replace")
            except OSError:
                return False
            self.all += more
            self.said += re.sub(r"\x1b\[[\d;]*m", "", more)
        return True

    def type(self, text):
        os.write(self.fd, text.encode())


def fail(why, *more):
    print("FAIL:", why)
    for text in more:
        print(repr(text))
    for log in glob.glob(LAB + "/x/*.log"):
        print(log, open(log, errors="replace").read()[-2500:])
    sys.exit(1)


def ok(text):
    print("  ok  ", text, flush=True)


def until(what, test, seconds=10):
    end = time.monotonic() + seconds
    while not test():
        if time.monotonic() > end:
            fail(what)
        time.sleep(.05)


def sh(*argv, **kw):
    return subprocess.run(argv, text=True, capture_output=True, timeout=45, **kw)


class Machine:
    """The other computer: its own home, reached only through a private sshd."""

    def __init__(self, passphrase="", ms=0, config="", remote_path="", trace=None, gate=None):
        x, self.keys = LAB + "/x", LAB + "/x/keys"
        os.makedirs(self.keys, 0o700)
        os.makedirs(x + "/bin")
        os.symlink("/tmp/rexbin/rex", x + "/bin/rex")
        # Counts the connections kirX makes (a local Rex server dials the ssh machines it has saved, too), and can play the cloud machine that is paused.
        with open(x + "/bin/ssh", "w") as f:
            f.write(f'#!/bin/sh\ncase "$*" in *ControlMaster=yes*kirx-rex*) echo "$*" >>{x}/dials; if [ -e {x}/suspended ]; then\n'
                    'echo "machine studio is suspended; a background SSH token does not wake it" >&2; exit 255; fi;; esac\nexec /usr/bin/ssh "$@"\n')
        os.chmod(x + "/bin/ssh", 0o755)
        for name, secret in (("host", ""), ("id", passphrase)):
            sh("ssh-keygen", "-qt", "ed25519", "-N", secret, "-f", f"{self.keys}/{name}", check=True)
        with open(self.keys + "/sshd", "w") as f:
            f.write(f"Port 2222\nListenAddress 127.0.0.1\nHostKey {self.keys}/host\nAuthorizedKeysFile {self.keys}/id.pub\nPasswordAuthentication no\n"
                    f"KbdInteractiveAuthentication no\nPerSourcePenalties no\nUsePAM no\nPidFile none\nStrictModes no\nSetEnv PATH={remote_path or x + '/bin:/usr/bin'}\n{config}")
        # What the person has in their own file. kirX must not need to change it.
        os.makedirs(os.path.expanduser("~/.ssh"), 0o700)
        with open(os.path.expanduser("~/.ssh/config"), "w") as f:
            f.write(f"Host studio\n  HostName 127.0.0.1\n  Port 2222\n  User {os.environ['USER']}\n  IdentityFile {self.keys}/id\n  IdentitiesOnly yes\n")
        self.passed = road(socket.create_server(("127.0.0.1", 2222)), x + "/road", ms, trace, gate)
        home, run = os.path.expanduser("~"), os.environ["XDG_RUNTIME_DIR"]
        self.rex = road(socket.create_server(("127.0.0.1", 7102)), x + "/rex-road", ms)       # only a machine that listens there answers
        self.sshd = subprocess.Popen(["bwrap", "--dev-bind", "/", "/", "--proc", "/proc", "--bind", LAB + "/there", home, "--tmpfs", "/run/user",
                                      "--dir", run, "--chmod", "700", run, "--die-with-parent", "--unshare-net", "sh", "-c",
                                      f"python3 -B /tmp/kirx/tests/probe_rexssh.py door & exec {shutil.which('sshd')} -D -e -f {self.keys}/sshd"],
                                     stderr=open(LAB + "/x/sshd.log", "a"))
        until("sshd did not start", lambda: b"SSH" in sh_banner())

    def trust(self):
        with open(self.keys + "/host.pub") as key, open(os.path.expanduser("~/.ssh/known_hosts"), "w") as f:
            f.write("[127.0.0.1]:2222 " + " ".join(key.read().split()[:2]) + "\n")

    def run(self, *argv):
        out = sh("/usr/bin/ssh", "-oBatchMode=yes", "studio", *argv)
        if out.returncode:
            fail("the other machine", out.stdout, out.stderr)
        return out.stdout


def copy_tree(name, **numbers):
    """kirX with other numbers in it, so that minutes pass in seconds."""
    tree = f"{LAB}/x/{name}"
    shutil.copytree("/tmp/kirx", tree, ignore=shutil.ignore_patterns(".git", "target", "site", "node_modules", "docs", ".worktrees"))
    built = "/native/target/release/"
    os.makedirs(tree + built)
    if os.path.exists("/tmp/kirx" + built + "kirx-rex-attach"):
        shutil.copy("/tmp/kirx" + built + "kirx-rex-attach", tree + built)
    for path in (tree + "/python/kittymux_rexkeep.py", tree + "/python/kittymux_rexssh.py"):
        text = open(path).read()
        for name, number in numbers.items():
            text = re.sub(rf"^{name} = \d+ ", f"{name} = {number} ", text, flags=re.M)
        with open(path, "w") as f:
            f.write(text)
    return tree


def road(door, there, ms=0, trace=None, gate=None):
    """Carry everything that comes in at a listening socket to another one. It takes ms there and back, and what passes is counted.
    `gate`: {"hold": seconds before the far side says its first word, "met": the time of each connection}."""
    passed = [0]

    def carry(source, sink, held=0):
        late = []                                       # (when it arrives, what)
        try:
            while True:
                wait = max(0, late[0][0] - time.monotonic()) if late else None
                if select.select([source], [], [], wait)[0]:
                    data = source.recv(65536)
                    if trace is not None:
                        trace.append((time.monotonic(), source.family == socket.AF_INET, len(data)))
                    passed[0] += len(data)
                    late.append((time.monotonic() + ms / 2000 + held, data))
                    held = 0
                while late and late[0][0] <= time.monotonic():
                    data = late.pop(0)[1]
                    if not data:
                        return sink.shutdown(socket.SHUT_WR)
                    sink.sendall(data)
        except OSError:                                 # a reset travels on, as on a real road
            for end in (source, sink):
                with contextlib.suppress(OSError):
                    end.shutdown(socket.SHUT_RDWR)

    def serve():
        while True:
            near = door.accept()[0]
            far = socket.socket(socket.AF_UNIX if isinstance(there, str) else socket.AF_INET)
            try:
                far.connect(there)
            except OSError:
                near.close()
                continue
            if gate is not None:
                gate["met"].append(time.monotonic())
            for pair in ((near, far), (far, near)):
                if pair[0].family == socket.AF_INET:
                    pair[0].setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                threading.Thread(target=carry, args=(*pair, gate["hold"] if gate and pair[0] is far else 0), daemon=True).start()
    threading.Thread(target=serve, daemon=True).start()
    return passed


def typing(pane):
    """Milliseconds from a key to its echo."""
    took = []
    for i in range(40):
        pane.said = ""
        start = time.monotonic()
        pane.type("abcdefgh"[i % 8])
        pane.see("abcdefgh"[i % 8], 5)
        took.append((time.monotonic() - start) * 1000)
        time.sleep(.03)
    return f"{statistics.median(took):.1f} ms (95 %: {sorted(took)[37]:.1f})"


def rhythm(pane):
    """The same for somebody who types a key each 80 ms and does not wait."""
    keys, typed, seen = "abcdefghijklmnopqrstuvwxyz", {}, {}
    start, pane.said = time.monotonic(), ""
    while len(seen) < len(keys) and time.monotonic() < start + 20:
        if len(typed) < len(keys) and time.monotonic() >= start + len(typed) * .08:
            key = keys[len(typed)]
            typed[key] = time.monotonic()
            pane.type(key)
        pane.said = ""
        pane.read(.01)
        seen.update({key: time.monotonic() for key in pane.said if key in typed and key not in seen})
    took = sorted((seen[key] - typed[key]) * 1000 for key in seen)
    if len(took) < len(keys):
        fail("keys were lost", sorted(seen))
    return f"{statistics.median(took):.0f} ms (the slowest: {took[-1]:.0f})"


def line(pane, pause=0, answer="got "):
    """A line typed fast, and then Return: ms from Return to the program's answer."""
    took = []
    for word in ("alpha", "bravo", "delta", "gamma", "kappa"):
        for key in word:
            pane.type(key)
            time.sleep(.03)
        time.sleep(pause)
        pane.said = ""
        start = time.monotonic()
        pane.type("\n")
        pane.see(answer + word, 9)
        took.append((time.monotonic() - start) * 1000)
        time.sleep(1)
    return f"{statistics.median(took):.0f} ms (the slowest: {max(took):.0f})"


def typed(there):
    """The same line in plain ssh, in the pane, and a paste."""
    plain = Pane(None)
    plain.see("ready", 20)
    print(f"  `ssh studio`, a fast line and Return: {line(plain)}", flush=True)
    pane = Pane("attach", "-S", HOST, "lab")
    pane.see("prompt>", 40)
    time.sleep(1)
    print(f"  the pane, a fast line and Return: {line(pane)}. After a pause of 2 s: {line(pane, 2)}", flush=True)
    print(f"  one key each 80 ms: {rhythm(pane)}", flush=True)
    pane.type("last\n\x1c\x1c")                         # and gone. Rex forgets what it has not done when a client leaves
    os.waitpid(pane.pid, 0)
    pane = Pane("attach", "-S", HOST, "lab")
    pane.see("got [a-z]*last", 20)
    there.run("rex run --timeout 40s -s lab --label paste --shell=none -- sh -c 'stty raw -echo; echo ready; head -c 100000 | cksum; sleep 9'")
    import kittymux_rexssh as S
    until("the list", lambda: len(S.rows(HOST).get("blocks", ())) == 2, 20)
    other = Pane("attach", "-S", HOST, "paste")
    other.see("ready", 20)
    text = "".join(f"{i:07d} " for i in range(12500))
    want = sh("sh", "-c", "head -c 100000 | cksum", input=text).stdout.strip()
    start = time.monotonic()
    threading.Thread(target=other.type, args=(text,), daemon=True).start()
    other.see(want, 60)
    print(f"  a paste of 100 KB: {time.monotonic() - start:.1f} s, whole and in order")


def measure(ms, passed, S):
    shutil.copy(LAB + "/there/program.sh", os.path.expanduser("~/program.sh"))
    sh("rex", "new", "near", "--timeout", "40s", "--json", "--shell", "none", "--", "sh", os.path.expanduser("~/program.sh"), check=True)
    near = Pane("attach", "near")
    print(f"  a pane here: {near.see('prompt>', 15):.2f} s, a key {typing(near)}")
    start = time.monotonic()
    sh("rex", "-S", HOST, "ls", check=True)
    print(f"  Rex's own way, `rex -S ssh:// ls`: {time.monotonic() - start:.2f} s, every time")
    start, first = time.monotonic(), Pane("attach", "-S", HOST, "lab")
    first.see("Connecting to studio")
    first.see("prompt>", 40)
    print(f"  the first pane, {ms} ms away: {time.monotonic() - start:.2f} s")
    until("the list", lambda: S.rows(HOST).get("blocks"))      # a pane may be there first
    block = next(iter(S.rows(HOST)["blocks"]))
    times = []
    for _ in range(3):
        start, pane = time.monotonic(), Pane("attach", "-S", HOST, block)
        pane.see("prompt>", 20)
        times.append(time.monotonic() - start)
        os.kill(pane.pid, signal.SIGTERM)
    print(f"  one more pane: {statistics.median(times):.2f} s")
    print(f"  a key: {typing(first)}. One each 80 ms: {rhythm(first)}")
    keep = [int(p.split("/")[2]) for p in glob.glob("/proc/[0-9]*/cmdline")
            if (line := open(p, "rb").read()) and (b"rexkeep" in line or b"kirx-rex/" in line and b".ssh" in line)]

    def cpu():
        return sum(sum(map(int, open(f"/proc/{p}/stat").read().rsplit(")", 1)[1].split()[11:13])) for p in keep) * 10
    memory = {open(f"/proc/{p}/comm").read().strip(): int(re.search(r"Pss:\s+(\d+)", open(f"/proc/{p}/smaps_rollup").read())[1]) / 1024 for p in keep}
    print("  the link:", ", ".join(f"{n} {m:.1f} MB" for n, m in memory.items()))
    if ms <= 100:
        before, sent = cpu(), passed[0]
        time.sleep(30)
        print(f"  30 idle seconds: {cpu() - before} ms of CPU, {passed[0] - sent} bytes")
    S.let_go(HOST)
    start, pane = time.monotonic(), Pane("attach", "-S", HOST, "lab")
    pane.see("prompt>", 40)
    print(f"  the first pane, the next day: {time.monotonic() - start:.2f} s")
    until("the list", lambda: block in S.rows(HOST).get("blocks", {}))
    import kittymux_rexclient as RC
    session, times = S.rows(HOST)["blocks"][block], []
    for _ in range(3):                                  # what `kirx rex new-tab` does before its tab is there
        start = time.monotonic()
        control, _ = RC.connect_client(HOST)
        RC.create_window(control, session, cwd=RC.query_block_pwd(control, session, block))
        control.ws.close()
        times.append(time.monotonic() - start)
    print(f"  a new tab there, until it exists: {statistics.median(times):.2f} s")
    S.let_go(HOST)


def sh_banner():
    try:
        with socket.create_connection(("127.0.0.1", 2222), 1) as s:
            return s.recv(20)
    except OSError:
        return b""


def dials():
    try:
        with open(LAB + "/x/dials") as f:
            return sum(1 for _ in f)
    except FileNotFoundError:
        return 0


def processes(*words):
    found = []
    for path in glob.glob("/proc/[0-9]*/cmdline"):
        try:
            line = open(path, "rb").read().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if all(w in line for w in words):
            found.append(line)
    return found


def nothing_left():
    until("something still runs", lambda: not processes("kirx-rex/", ".ssh") and not processes("rexkeep"))
    left = [f for f in os.listdir(os.environ["XDG_RUNTIME_DIR"] + "/kirx-rex") if not f.endswith((".json", ".lock", ".turn", ".use", "no-ssh"))]
    if left:
        fail("files left behind", left)


def ready(tree="/tmp/kirx"):
    pane = Pane("attach", "-S", HOST, "lab", tree=tree)
    pane.see("prompt>", 15)
    pane.type("one\n")
    pane.see("got one")
    return pane


def inside(part):
    sys.path.insert(0, "/tmp/kirx/python")
    import kittymux_remote
    import kittymux_rexattach as RA
    import kittymux_rexkeep as rexkeep
    import kittymux_rexssh as S
    stdio = part.startswith("stdio-")
    part, _, ms = part.removeprefix("stdio-").partition(":")
    asking = part == "questions"
    if part == "inbox":
        assert not os.listdir(os.environ["XDG_RUNTIME_DIR"]) and not sh_banner()
        assert sh("rex", "--autostart=false", "ls", "--json").returncode != 0
    there = Machine(SECRET if asking else "", int(ms or 0) if part in ("measure", "typing") else 100 if part == "kitty" else 0,
                    config="AllowStreamLocalForwarding no\nMaxSessions 10\n" if stdio else "")
    program = "while printf 'prompt> ' && read -r a; do echo got $a; done"
    if part == "inbox":                                 # an agent that reports about itself
        program = "while sleep .1; do if [ -f say ]; then printf '\\033]7501;state=%s:app=claude\\033\\\\' \"$(cat say)\"; rm say; fi; done"
    with open(LAB + "/there/program.sh", "w") as f:
        f.write(program + "\n")
    if asking:                                          # set the other machine up without the key that asks
        plain = there.keys + "/plain"
        sh("ssh-keygen", "-qt", "ed25519", "-N", "", "-f", plain, check=True)
        with open(there.keys + "/id.pub", "a") as f:
            f.write(open(plain + ".pub").read())
        sh("/usr/bin/ssh", "-oBatchMode=yes", "-oStrictHostKeyChecking=no", "-oUserKnownHostsFile=/dev/null", "-i", plain, "studio",
           "rex new lab --timeout 40s --json --shell none -- sh program.sh", check=True)
    else:
        there.trust()
        there.run("rex new lab --timeout 40s --json --shell none -- sh program.sh")

    if part == "measure":
        return measure(int(ms), there.passed, S)
    if part == "typing":
        return typed(there)
    if part == "kitty":
        in_kitty(there, S, stdio)

    if asking:
        try:
            S.open_link(HOST)
            fail("a link without asking")
        except S.Unlinked as err:
            if (err.found.state, err.found.act) != ("refused", "Answer"):
                fail("an unknown host key", err.found)
        before = dials()
        for _ in range(3):
            try:
                S.open_link(HOST)
            except S.Unlinked:
                pass
        if dials() != before:
            fail("it knocked again without the person")
        ok("a try in the background asks nothing, changes nothing and is not repeated")
        pane = Pane("attach", "-S", HOST, "lab")
        pane.see("authenticity of host")
        pane.see(r"yes/no/\[fingerprint\]\)\? ")
        pane.type("yes\n")
        pane.see("passphrase for key")
        pane.type(SECRET + "\n")
        pane.see("prompt>", 15)
        if SECRET in pane.all or "Sign in to studio. These questions come from ssh." not in pane.all:
            fail("the sign-in", pane.all[-1500:])
        pane.type("one\n")
        pane.see("got one")
        ok("ssh's own questions, answered in the pane, then the program")
        for top, _, files in [*os.walk(os.environ["XDG_RUNTIME_DIR"]), *os.walk(os.path.expanduser("~"))]:
            for name in files:
                path = os.path.join(top, name)
                if os.path.isfile(path) and SECRET.encode() in open(path, "rb").read():
                    fail("the passphrase is in a file", path)
        ok("the answer is in no file")
        subprocess.run(["pkill", "-f", "sshd-session"])
        pane.see("studio did not accept the login.*Answer Enter", 25)
        pane.type("\r")
        pane.see("passphrase for key", 15)
        pane.type("wrong\n")
        pane.see("passphrase for key", 15)
        pane.type("\x03")                              # ssh's, not the pane's
        pane.see("studio did not accept the login.*Answer Enter", 15)
        pane.type("\r")
        pane.see("passphrase for key", 15)
        pane.type(SECRET + "\n")
        pane.see("got one", 15)
        ok("the line broke: the pane waits for the person, then asks again")
        S.let_go(HOST)

    if part == "sleep":
        pane = ready()
        if [f for f in kittymux_remote.discover_forwards(RA.Endpoint.parse(HOST)) if "kirx" in f.local]:
            fail("the link shows among the person's port forwards")
        sh("rex", "-S", S.reach(HOST), "ls", check=True)
        heard = S.state(HOST)
        if heard.state != "linked" or not 0 <= time.time() - heard.heard < 20:
            fail("the state of a link", heard)
        ok("linked, and not among the port forwards")
        subprocess.run(["pkill", "-f", "sshd-session"])
        pane.type("x")                                  # only to see what becomes of it
        pane.see(r"prompt>|Connection lost", 12)
        time.sleep(3)
        pane.type("\n")
        pane.see("got", 12)
        ok("a broken ssh comes back by itself")
        open(LAB + "/x/suspended", "w").close()
        subprocess.run(["pkill", "-f", "sshd-session"])
        took = pane.see("studio is asleep. Its work is paused too. +Wake Enter +Close", 30)
        now = S.state(HOST)
        if now.state != "asleep" or now.heard is None:
            fail("the state of a sleeping machine", now)
        before = dials()
        nothing_left()
        time.sleep(8)
        if dials() != before:
            fail("it kept knocking", before, dials())
        ok(f"asleep after {took:.0f} s and {before} tries, then none")
        os.unlink(LAB + "/x/suspended")
        pane.type("\r")
        pane.see("prompt>", 15)
        ok("Wake connects, and ssh wakes it")
        S.let_go(HOST)
        pane.see("Link closed. +Connect Enter +Close")
        nothing_left()
        if S.state(HOST).state != "let-go":
            fail("let go", S.state(HOST))
        pane.type("\r")
        pane.see("prompt>", 15)
        ok("let go: nothing runs, and Enter connects again")
        os.kill(int(open(S._file(HOST, "lock")).read()), signal.SIGKILL)
        time.sleep(.5)
        pane.type("again\n")
        pane.see("prompt>", 20)
        ok("the keeper was killed: the pane comes back")
        S.let_go(HOST)
        nothing_left()

    if part == "silence":
        pane = ready()
        time.sleep(17)                                  # so that an answer has been heard after the first one
        frozen, asked = time.time(), time.monotonic()
        subprocess.run(["pkill", "-STOP", "sshd"])
        pane.see("Connection lost|Cannot reach|No answer", 45)
        took, heard = time.monotonic() - asked, S.state(HOST).heard
        if took > 40 or heard > frozen + 1 or frozen - heard > 20:
            fail("silence", took, heard - frozen)
        ok(f"silence noticed after {took:.0f} s, last heard {frozen - heard:.0f} s before it began")
        subprocess.run(["pkill", "-CONT", "sshd"])
        pane.see("prompt>", 45)
        pane.type("two\n")
        pane.see("got two")
        ok("and back")
        S.let_go(HOST)
        nothing_left()

    if part == "idle":                                  # a minute stands for the five
        if rexkeep.IDLE != 300:
            fail("five minutes")
        keep = copy_tree("quick", IDLE=20)
        pane, other = ready(tree=keep), ready(tree=keep)
        if len(processes("rexkeep")) != 1 or dials() != 1:
            fail("one link for two panes", processes("rexkeep"), dials())
        other.type("\x1c\x1c")
        until("the pane did not close", lambda: os.waitpid(other.pid, os.WNOHANG)[0])
        time.sleep(40)
        if S.state(HOST).state != "linked":
            fail("let go while a pane is open", S.state(HOST))
        pane.type("\x1c\x1c")
        until("the pane did not close", lambda: os.waitpid(pane.pid, os.WNOHANG)[0])
        until("never let go", lambda: S.state(HOST).state == "let-go", 40)
        nothing_left()
        ok("two panes share one link, and it is let go after the last one")
        if "lab" not in there.run("rex ls"):
            fail("the session ended")

    if part == "inbox":                                 # no pane, no kitty: only the process that keeps the link
        import kittymux_inbox as inbox
        import kittymux_layout
        assert "lab" in there.run("rex --autostart=false ls --json")
        assert sh("rex", "--autostart=false", "ls", "--json").returncode != 0
        S.open_link(HOST)
        for state, want in (("working", []), ("blocked", ["unread"]), ("working", ["read"]), ("blocked", ["unread", "read"])):
            with open(LAB + "/there/say.new", "w") as f:
                f.write(state)
            os.rename(LAB + "/there/say.new", LAB + "/there/say")
            until(f"{state}: the inbox", lambda: sorted(e["status"] for e in inbox.load(kittymux_layout.state_dir()) if e.get("rex")) == sorted(want), 15)
        event = [e for e in inbox.load(kittymux_layout.state_dir()) if e["status"] == "unread"][0]
        if "studio" not in event["tab"] or event["rex"]["server"] != HOST or inbox.action(event)["op"] != "rex-event":
            fail("the event", event)
        ok("an agent there that waits is in the inbox, and leaves it when it goes on")
        S.let_go(HOST)
        S.forget(HOST, "json")
        S.open_link(HOST)
        until("the waiting agent after reconnect", lambda: any(s["state"] == "waiting" for s in S.rows(HOST).get("sessions", ())))
        if [e["id"] for e in inbox.load(kittymux_layout.state_dir()) if e["status"] == "unread"] != [event["id"]]:
            fail("the same question was announced again")
        ok("the unanswered question kept its original notice across reconnect")
        inbox.ack(kittymux_layout.state_dir(), time.time(), ids=[event["id"]])
        S.let_go(HOST)
        S.forget(HOST, "json")
        S.open_link(HOST)
        until("still waiting after reading", lambda: any(s["state"] == "waiting" for s in S.rows(HOST).get("sessions", ())))
        S.let_go(HOST)
        if [e["status"] for e in inbox.load(kittymux_layout.state_dir())] != ["read", "read"]:
            fail("a read question returned")
        ok("reading the question does not start a new wait")
        nothing_left()
    print(f"PASS: {part}")


class Kitty:
    """A real kitty in the sandbox, with kirX in it."""

    def __init__(self, **env):
        config, run = LAB + "/x/config", os.environ["XDG_RUNTIME_DIR"]
        os.mkdir(config)
        os.mkdir("/tmp/.X11-unix", 0o1777)
        for module in glob.glob("/tmp/kirx/python/kittymux_*.py") + ["/tmp/kirx/python/tab_bar.py"]:
            os.symlink(module, os.path.join(config, os.path.basename(module)))
        with open(config + "/kitty.conf", "w") as f:
            f.write("allow_remote_control socket-only\nlisten_on unix:${XDG_RUNTIME_DIR}/mykitty\ninclude /tmp/kirx/kittymux.conf\n"
                    "shell_integration disabled\nconfirm_os_window_close 0\n")
        os.environ.update(KITTY_CONFIG_DIRECTORY=config, KITTYMUX_SOCKET_DIRS=run, KITTYMUX_LEGACY_SOCKET_DIR=run, KITTYMUX_STATE=LAB + "/x/state",
                          KITTYMUX_NOTIFY="0", KITTYMUX_PXBAR="0", KITTYMUX_USAGE_LIVE="0", LIBGL_ALWAYS_SOFTWARE="1", __GLX_VENDOR_LIBRARY_NAME="mesa")
        os.makedirs(LAB + "/x/state", exist_ok=True)
        with open(LAB + "/x/display", "w+") as display:
            subprocess.Popen(["sh", "-c", 'exec /tmp/kirx/tests/xvfb.sh -noreset -screen 0 1040x650x24 3>&1 2>/dev/null'], stdout=display)
            until("Xvfb", lambda: os.path.getsize(LAB + "/x/display"))
            display.seek(0)
            os.environ["DISPLAY"] = ":" + display.read().strip()
        os.environ.update(env)
        self.process = kitty = subprocess.Popen(["kitty", "-o", "linux_display_server=x11", "sh"], stderr=open(LAB + "/x/kitty.log", "w"), cwd=LAB)
        self.at = at = f"unix:{run}/mykitty-{kitty.pid}"
        until("kitty", lambda: os.path.exists(at[5:]), 20)
        until("the first window", self.panes, 20)

    def panes(self):
        listing = json.loads(sh("kitty", "@", "--to", self.at, "ls").stdout or "[]")
        return {w["id"]: (t["title"], w["user_vars"]) for o in listing for t in o["tabs"] for w in t["windows"]}

    def far(self, host=HOST):
        return [i for i, (_, uv) in self.panes().items() if uv.get("kittymux_rex_server") == host]

    def text(self, pane):
        return sh("kitty", "@", "--to", self.at, "get-text", "--match", f"id:{pane}").stdout

    def kirx(self, pane, *args):
        return sh("/tmp/kirx/bin/kirx", *args, env=dict(os.environ, KITTY_LISTEN_ON=self.at, KITTY_WINDOW_ID=str(pane)))


def in_kitty(there, S, stdio=False):
    """Open, split, forward and come back, from a real kitty, 100 ms away."""
    import kittymux_ports
    import kittymux_rex
    import kittymux_rexhost
    there.run("rex run --timeout 40s -s lab --label web --shell=none -- sh -c 'cd; echo from-there >page; exec python3 -m http.server 5173 --bind 127.0.0.1'")
    sh("rex", "new", "near", "--timeout", "40s", "--json", "--shell", "none", "--", "sleep", "600", check=True)
    sh("rex", "hosts", "add", "studio", "http://192.0.2.2:8010", check=True)
    (host, _, usable), = kittymux_rex.Client.discover().hosts()
    try:
        fail("a plain address was taken", usable, kittymux_rexhost.address(host))
    except kittymux_rexhost.Unavailable as why:
        if usable or str(why) != "studio is saved with a plain address. Add it to Rex as ssh://HOST.":
            fail("a plain address", usable, why)
    sh("rex", "hosts", "edit", "studio", "--endpoint", HOST, check=True)          # what that sentence says to do
    if kittymux_rex.Client.discover().hosts() != [(host, "studio", (HOST,))]:
        fail("the same machine, now behind ssh", kittymux_rex.Client.discover().hosts())
    window = Kitty()
    kitty, at, panes, far, text, kirx = window.process, window.at, window.panes, window.far, window.text, window.kirx
    first, = panes()
    start = time.monotonic()
    done = kirx(first, "act", json.dumps({"op": "rex-connect", "host": host}))
    until("a tab at once", lambda: any("Connecting to studio." in text(i) for i in panes() if i != first), 5)
    said = time.monotonic() - start
    until("the session", lambda: len(far()) == 2 and any("prompt>" in text(i) for i in far()), 30)
    print(f"        the tab after {said:.1f} s, the session after {time.monotonic() - start:.1f} s")
    until("the tab that connected stays open", lambda: len(panes()) == 3)
    ok("a machine saved with a plain address is refused. Saved as ssh://, as kirX says, it opens from the palette's action, and the tab is there at once")
    pane = next(i for i in far() if "prompt>" in text(i))
    for action in (["split"], ["new-tab"]):
        before, start = set(far()), time.monotonic()
        done = kirx(pane, "rex", *action)
        new = set(far()) - before
        if done.returncode or len(new) != 1:
            fail(action, done.stdout, done.stderr)
        made = time.monotonic() - start
        until("its shell", lambda: text(*new).strip() not in ("", "Connecting to studio."), 15)
        print(f"        {action[0]}: there after {made:.1f} s, its shell after {time.monotonic() - start:.1f} s")
    ok("split and new tab run there")
    web = next(i for i in far() if "prompt>" not in text(i) and "Serving HTTP" in text(i))
    until("the port in the pane's header", lambda: panes()[web][1].get(kittymux_ports.VAR) == "5173")
    forward = subprocess.Popen(kittymux_ports.command("rex", HOST, 5173), stdout=subprocess.PIPE, text=True)      # what a click on its link runs
    url = forward.stdout.readline().strip()

    def page():
        return sh("curl", "-sm", "5", url.rstrip("/") + "/page").stdout.strip() == "from-there"
    until("the page", page)
    subprocess.run(["pkill", "-f", "sshd-session"])
    time.sleep(1)
    until("both panes again", lambda: S.state(HOST).state == "linked" and not any(panes()[i][1].get("kittymux_rex_link") for i in far()), 30)
    sh("kitty", "@", "--to", at, "send-text", "--match", f"id:{pane}", "two\\n")
    until("the program", lambda: "got two" in text(pane))
    back = time.monotonic()
    until("the page again", page, 40)
    ok(f"its localhost link opens through the link. ssh broke: the panes are back, and the forward {time.monotonic() - back:.0f} s later")
    # Four panes plus control and the port need a second connection. A transient forward may release it.
    with open(LAB + "/x/dials") as log:
        slots = [re.search(r"\.(ssh\d*) ", line)[1] for line in log]
    masters = slots.count("ssh")
    if masters != 2 or not (4 <= dials() <= 6 if stdio else dials() == 2) or len(processes("rexkeep")) != 1:
        fail("expected one main connection before and after the break", slots, processes("rexkeep"))
    forward.terminate()
    kitty.terminate()
    kitty.wait()
    forward.wait()
    S.let_go(HOST)
    nothing_left()
    ok(f"{len(slots)} connections in all, and nothing is left")


def together(script, parts):
    """Each part in a sandbox of its own, at the same time."""
    if len(parts) == 1:
        sys.exit(outside(parts[0], os.path.basename(script)))
    runs = [(p, subprocess.Popen([sys.executable, script, p], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)) for p in parts]
    bad = 0
    for name, run in runs:
        print(f"{name}:\n{run.communicate()[0]}", end="")
        bad |= run.returncode
    sys.exit(bad)


if __name__ == "__main__":
    if sys.argv[1:] == ["door"]:                        # on the other machine: its only way in
        road(socket.create_server(LAB + "/x/road", family=socket.AF_UNIX), ("127.0.0.1", 2222))
        road(socket.create_server(LAB + "/x/rex-road", family=socket.AF_UNIX), ("127.0.0.1", 7102))
        signal.pause()
    if sys.argv[1:2] == ["inside"]:
        inside(sys.argv[2])
    else:
        together(__file__, sys.argv[1:] or PARTS)
