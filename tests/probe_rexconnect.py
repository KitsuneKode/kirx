#!/usr/bin/env python3
"""How many times kirX signs in to another machine, and how long the person waits for its first picture, in a real kitty.

    KIRX_REX_ATTACH=python|native python3 tests/probe_rexconnect.py [open:4600]      a machine that takes 4.6 s to sign in
    ... tests/probe_rexconnect.py paired:4600                                        the same machine, paired with Rex
    ... tests/probe_rexconnect.py road                                               what a paired link does when things go away
    KMX_TREE=OLD_CHECKOUT ...                                                        the same for an older kirX

The sandbox and the machine are those of tests/probe_rexssh.py. Every TCP connection to its sshd is counted, whoever makes it."""
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.realpath(__file__)))
import probe_rexssh as lab  # noqa: E402
from probe_rexssh import HOST, LAB, Kitty, Machine, fail, ok, sh, until  # noqa: E402

PROGRAM = "while printf 'prompt> ' && read -r a; do echo got $a; done"


# A pairing needs Rex's relays on the internet. Rex tries the addresses of a machine in turn, so the one that answers here is a loopback
# port behind an unusable pairing: everything kirX does is the same, and the connection itself is not tested.
SECRET = "pair://" + "f0" * 16


def machine(gate=None, paired=False):
    there = Machine(gate=gate)
    with open(LAB + "/there/program.sh", "w") as f:
        f.write(PROGRAM + "\n")
    there.trust()
    if paired:
        there.run("rex server start --extra-listen http://127.0.0.1:7102 --allow-anonymous >/dev/null")
        sh("rex", "hosts", "add", "The Studio", SECRET, "http://127.0.0.1:7102", HOST, check=True)
    else:
        sh("rex", "hosts", "add", "studio", HOST, check=True)
    there.run("rex new lab --timeout 40s --json --shell none -- sh program.sh")
    return there


def secret_kept(*texts):
    """It is in Rex's own files and nowhere else."""
    for top, _, files in [*os.walk(os.environ["XDG_RUNTIME_DIR"] + "/kirx-rex"), *os.walk(LAB + "/x")]:
        for name in files:
            path = os.path.join(top, name)
            if os.path.isfile(path) and SECRET[7:].encode() in open(path, "rb").read():
                fail("the pairing is in a file", path)
    for text in (*texts, *lab.processes("")):
        if SECRET[7:] in text:
            fail("the pairing was shown", text[-300:])


def opened(slow, paired=False):
    """The first open, a split, a new tab and the list of sessions, with a sign-in that takes `slow` ms."""
    import kittymux_rex as rex
    import kittymux_rexssh as S
    gate = {"hold": 0, "met": []}
    machine(gate, paired)
    (host, _, (address, *_)), = rex.Client.discover().hosts()
    window = Kitty()
    first, = window.panes()
    sh("rex", "server", "stop")                         # a Rex server here dials the machines it has saved, too. That is not kirX
    sh("rex", "hosts", "list", check=True)              # and now it is there again: what it dialled is over before we count
    time.sleep(1)
    gate["hold"] = slow / 1000 - .2
    bare = time.monotonic()
    sh("/usr/bin/ssh", "-oBatchMode=yes", "studio", "true", check=True)
    print(f"        ssh studio true: {time.monotonic() - bare:.1f} s")
    gate["met"].clear()

    def step(what, do, seen):
        before, made, start = len(gate["met"]), lab.dials(), time.monotonic()
        do()
        until(what, seen, 40)
        took = time.monotonic() - start
        time.sleep(.5)                                  # what it starts behind the picture counts as well
        made, met = lab.dials() - made, len(gate["met"]) - before
        print(f"        {what}: {took * 1000:.0f} ms, signed in {made} times ({met} connections with those of Rex itself)")
        return made, took

    def prompts():
        return [i for i in window.far(address) if "prompt>" in window.text(i)]

    firsts = step("the first picture", lambda: window.kirx(first, "act", json.dumps({"op": "rex-connect", "host": host})), prompts)
    pane = prompts()[0]
    block = window.panes()[pane][1]["kittymux_rex_block"]
    told = []
    for what in ("split", "new-tab"):
        had = set(window.far(address))
        told.append(step(what, lambda what=what: window.kirx(pane, "rex", what),
                         lambda had=had: any(window.text(i).strip() not in ("", "Connecting to studio.", "Connecting to The Studio.") for i in set(window.far(address)) - had)))
    second = []
    told.append(step("a second pane of the same program", lambda: second.append(sh(
        "kitty", "@", "--to", window.at, "launch", "--type=tab", "/tmp/kirx/bin/kirx", "rex", "attach", "-S", address, block).stdout.strip()),
        lambda: "prompt>" in window.text(second[0])))
    feed = rex.Feed()
    told.append(step("the list of sessions", lambda: None, lambda: any(h.sessions for h in feed.hosts() if h.id == host)))
    feed.close()
    window.process.terminate()
    window.process.wait()
    if paired:
        secret_kept(*(window.text(i) for i in ()))
    S.let_go(address)
    if firsts[0] != (0 if paired else 1) or any(made for made, _ in told):
        fail("expected one sign-in for the first picture and none after it", firsts, told)
    ok(f"{firsts[0]} sign-ins for the first picture, none after that")


def road(_):
    """The link of a paired machine when its session, its server, its keeper or the pairing goes away."""
    import signal
    import kittymux_rex as rex
    import kittymux_rexssh as S
    there = machine(paired=True)
    (host, _, (address, *_, second)), = rex.Client.discover().hosts()
    if second != HOST:
        fail("the addresses", address, second)
    begin = time.monotonic()
    S.open_link(address)
    ok(f"linked in {time.monotonic() - begin:.2f} s")

    def forwards():
        return [f for f in json.loads(there.run("rex forward ls -A --json"))["forwards"] if f["state"] != "orphaned"]

    def let_go():
        """And then a person wants it back, which `ask` says where there is a terminal."""
        S.let_go(address)
        S.forget(address, "json")

    def linked(what):
        def good():
            try:
                S.open_link(address)
                control = S.Line(address, False)
                control.close()
                return True
            except OSError:
                return False
        until(what, good, 20)
    if lab.dials() or len(forwards()) != 1:
        fail("one forward and no ssh", lab.dials(), forwards())
    until("the list", lambda: S.rows(address).get("sessions"))
    if S.rows(address)["host_id"] != host or [s["label"] for s in S.rows(address)["sessions"]] != ["lab"]:
        fail("the list", S.rows(address))
    ok("its list is this machine's, and the forward is in none of its windows")
    let_go()
    until("the forward is gone", lambda: not forwards())
    begin = time.monotonic()
    S.open_link(address)
    ok(f"let go: nothing is left there. Linked again in {time.monotonic() - begin:.2f} s, with what it learned")
    there.run("rex new other --json --shell none -- sh program.sh")
    there.run("rex kill lab")
    linked("another session carries it")
    if lab.dials():
        fail("it signed in with ssh")
    ok("the session that held the forward ended, and the link came back")
    with open(S._file(address, "lock")) as lock:
        os.kill(int(lock.read()), signal.SIGKILL)
    until("the forward of a killed keeper", lambda: not lab.processes("rex", "forward", "new"))
    linked("a new keeper")
    ok("a killed keeper takes its forward along")
    let_go()
    there.run("rex server stop; rex server start >/dev/null")      # without the port: only ssh is left
    S.open_link(address)
    if lab.dials() != 1:
        fail("ssh is the second way", lab.dials())
    let_go()
    ok("the pairing does not answer: ssh, once")
    sh("rex", "hosts", "edit", "The Studio", "--endpoint", SECRET, check=True)
    try:
        S.open_link(address)
        fail("linked without an address")
    except S.Unlinked as err:
        if err.found.why != "This computer is not paired with The Studio any more. Run rex pair there.":
            fail("what it says", err.found)
        said = str(err.found)
    secret_kept(said)
    lab.nothing_left()
    ok("no way left: one sentence, and the pairing itself is shown and stored nowhere")


def inside(part):
    sys.path.insert(0, "/tmp/kirx/python")
    part, _, number = part.partition(":")
    {"open": opened, "paired": lambda slow: opened(slow, True), "road": road}[part](int(number or 4600))


if __name__ == "__main__":
    if sys.argv[1:2] == ["inside"]:
        inside(sys.argv[2])
    else:
        lab.together(__file__, sys.argv[1:] or ["open", "paired", "road"])
