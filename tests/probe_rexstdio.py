"""Private sshd and real Rex. KMX_TREE points to a checkout before this change for the control."""
import os
import signal
import statistics
import sys
import time
from pathlib import Path

from probe_rexssh import HOST, LAB, Machine, Pane, dials, nothing_left, ok, processes, ready, sh, together, until


def measure(S, trace):
    import kittymux_rexclient as RC

    def attach(name, marker):
        start = time.monotonic()
        pane = Pane("attach", "-S", HOST, name)
        pane.see(marker, 30)
        return pane, time.monotonic() - start

    trace.clear()
    start_open = time.monotonic()
    pane, first = attach("lab", "prompt>")
    until("the session list", lambda: S.rows(HOST).get("blocks"))
    block, session = next(iter(S.rows(HOST)["blocks"].items()))
    other, second = attach(block, "prompt>")
    times = []
    for key in "abcdefgh":
        pane.said = ""
        start = time.monotonic()
        pane.type(key)
        pane.see(key)
        times.append(time.monotonic() - start)
    start = time.monotonic()
    ctrl, _ = RC.connect_client(HOST)
    new = RC.create_split(ctrl, session, block, cwd=RC.query_block_pwd(ctrl, session, block),
                          command=["sh", "-c", "echo split-ready; exec sleep 40"])
    ctrl.ws.close()
    made = time.monotonic() - start
    split, shown = attach(new, "split-ready")
    print(f"200 ms RTT: first {first:.3f}s, second {second:.3f}s, split {made:.3f}+{shown:.3f}={made+shown:.3f}s, echo {statistics.median(times):.3f}s", flush=True)
    print("SSH bursts in ms, + request / - reply", " ".join(("+" if outgoing else "-") + str(round(1000 * (stamp - start_open))) for stamp, outgoing, size in trace if size))
    for p in (pane, other, split):
        os.kill(p.pid, signal.SIGTERM)


def inside(part):
    if part.startswith("delay") and not os.environ.get("DELAYED"):
        sh("tc", "qdisc", "add", "dev", "lo", "root", "netem", "delay", "100ms", check=True)
        os.environ["DELAYED"] = "1"
        os.execvp("setpriv", ["setpriv", "--ambient-caps=-all", "--inh-caps=-all", "python3", "-B", *sys.argv])
    sys.path.insert(0, "/tmp/kirx/python")
    import kittymux_rexssh as S
    config = "MaxSessions 10\nLogLevel DEBUG1\n"
    if part == "unknown":
        # Model a server that doesn't implement this extension. Only the private session helper's
        # channel name changes. Leave ssh, the host's sshd and the entire sign-in alone.
        session = Path("/usr/lib/ssh/sshd-session").read_bytes()
        ext = b"direct-streamlocal@openssh.com"
        assert ext in session
        helper = Path(LAB + "/x/test-session")
        helper.write_bytes(session.replace(ext, b"absent-streamlocal@openssh.com"))
        helper.chmod(0o755)
        config += f"SshdSessionPath {helper}\n"
    elif part != "delay-direct":
        config += "AllowStreamLocalForwarding no\n"
    path = ""
    if part in ("local-bin", "missing", "old", "stopped", "refused"):
        path = LAB + "/x/tools"
        os.mkdir(path)
        for name in ("sh", "sleep"):
            os.symlink("/usr/bin/" + name, path + "/" + name)
        local = Path(LAB + "/there/.local/bin")
        local.mkdir(parents=True)
        if part != "missing":
            rex = local / "rex"
            rex.write_text("#!/bin/sh\n" + {
                "old": 'case "$*" in *dial-stdio*) exit 1;; esac\n',
                "refused": 'case "$*" in *--help*) exit 0;; *dial-stdio*) exit 1;; esac\n',
            }.get(part, "") + 'exec /usr/bin/rex "$@"\n')
            rex.chmod(0o755)
    trace = []
    there = Machine(trace=trace, remote_path=path, config=config)
    there.trust()
    notify = "(while [ ! -f resumed ]; do sleep .1; done; echo resumed) &\n" if part == "reconnect" else ""
    Path(LAB + "/there/program.sh").write_text(notify + "while printf 'prompt> ' && read -r a; do echo got $a; done\n")
    if part not in ("missing", "stopped"):
        there.run("/usr/bin/rex new lab --timeout 90s --json --shell none -- sh program.sh")
    if part in ("missing", "stopped", "old", "refused"):
        try:
            S.open_link(HOST)
        except S.Unlinked as err:
            assert {"missing": "not installed", "stopped": "not running", "old": "Update Rex", "refused": "refused the SSH connection type"}[part] in str(err), err
            ok(str(err))
        else:
            raise AssertionError("connected anyway")
        if part in ("missing", "stopped"):
            # Repair it there. The next open should work without deleting local state or enabling socket forwarding.
            if part == "missing":
                os.symlink("/usr/bin/rex", local / "rex")
            there.run("/usr/bin/rex new lab --timeout 90s --json --shell none -- sh program.sh")
            ready()
    elif part == "unknown":
        ready()
        log = Path(LAB + "/x/sshd.log").read_text()
        assert "failure direct-streamlocal@openssh.com" in log and "server_request_direct_streamlocal" not in log
        assert dials() == 1
        ok("the server did not recognize the channel, but exec in the same connection worked")
    elif part.startswith("delay"):
        measure(S, trace)
    elif part == "quiet":
        pane = ready()
        until("the first list", lambda: S.rows(HOST).get("blocks"))
        pid = int(Path(S._file(HOST, "lock")).read_text())

        def wakeups():
            return {p.parent.name: int(p.read_text().split("\nvoluntary_ctxt_switches:")[1].split()[0])
                    for p in Path(f"/proc/{pid}/task").glob("*/status")}
        time.sleep(2)
        before = wakeups()
        time.sleep(3)
        assert len(before) >= 2 and before == wakeups(), (before, wakeups())
        ok("no voluntary context switches on any keeper thread between heartbeats")
        os.kill(pane.pid, signal.SIGKILL)
        until("pane channels left", lambda: len(processes("__internal dial-stdio")) == 2)
    elif part == "many":
        panes = [ready() for _ in range(20)]
        assert dials() == 6, dials()
        assert len(processes("__internal dial-stdio")) == 82  # local ssh + remote Rex for each of 41 channels
        for i, pane in enumerate(panes):
            pane.type(f"check{i}\n")
            pane.see(f"got check{i}")
        ok(f"20 live panes, {dials()} connections")
        for pane in panes:
            os.kill(pane.pid, signal.SIGTERM)
        until("dial processes left", lambda: len(processes("__internal dial-stdio")) <= 2)
    elif part == "reconnect":
        pane = ready()
        pane.see("prompt>")
        sh("pkill", "-f", "sshd-session", check=True)
        until("new link", lambda: dials() == 2 and S.linked(HOST), 25)
        Path(LAB + "/there/resumed").touch()
        pane.see("resumed", 25)
        pane.type("after\n")
        pane.see("got after")
        assert Path(LAB + "/x/sshd.log").read_text().count("failure direct-streamlocal") == 1
        ok("the pane came back without retrying socket forwarding")
    elif part == "local-bin":
        ready()
    else:
        raise ValueError(part)
    S.let_go(HOST)
    nothing_left()
    until("remote dial still running", lambda: not processes("__internal dial-stdio"))
    print("PASS", part)


if __name__ == "__main__":
    if sys.argv[1:2] == ["inside"]:
        inside(sys.argv[2])
    elif sys.argv[1:2] == ["compare"]:
        from probe_rexssh import outside
        for label, tree, part in (("main", sys.argv[2], "delay-direct"), ("direct", "", "delay-direct"), ("stdio", "", "delay")):
            os.environ["KMX_TREE"] = tree
            print(label, flush=True)
            if outside(part, os.path.basename(__file__)):
                sys.exit(1)
    else:
        together(__file__, sys.argv[1:] or ["many"])
