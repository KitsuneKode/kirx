import json
import re
import subprocess
import sys
import time

import kittymux_inbox
import kittymux_layout

from .common import OK
from .sockets import _inbox_socket, _run


def _run_input(cmd: list[str], data: bytes, timeout: float = 4.0) -> tuple[bool, int]:
    """_run with bytes on stdin (kitty @ send-text --stdin: sent exactly, no escape processing). (started, status): started is False
    only when it could not be started (nothing was sent); once it has started, any status, a signal's negative one or a timeout
    (124) included, may follow bytes that were delivered."""
    inherited = {}
    try:
        if "--to" in cmd and cmd.index("--to") + 1 < len(cmd):
            import kittymux_sockets
            fd = kittymux_sockets.socket_fd(cmd[cmd.index("--to") + 1])
            if fd is not None:
                inherited["pass_fds"] = (fd,)
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **inherited)
    except Exception:
        return False, 0
    try:
        proc.communicate(data, timeout=timeout)
        return True, proc.returncode
    except Exception:
        proc.kill()
        proc.wait()
        return True, 124


def answer_cmd(argv: list[str]) -> int:
    """`kirx answer KEY allow|deny [--expect QUESTION | --prompt-id ID]` or `kirx answer KEY text WORDS… [--expect QUESTION]` — answer an
    agent's prompt from outside its pane (the rice notch's buttons). KEY is the agents.json row's `key` (w<kitty pid>.<window>).
    The pane's screen is read again first; nothing is typed unless the same prompt is still there (kittymux_answer.plan). The Inbox
    passes --prompt-id FINGERPRINT:COLUMNS, the fingerprint of the whole request its event was made for (kittymux_inbox.prompt_fp) and the
    pane's width then (kittymux_answer.event_expect); a resized pane is refused.
    Order: the width (`kitty @ ls`), then the screen (`get-text`), the check, and `send-text` straight after, so the screen read is the
    last thing before the keys go. kitty's send-text takes no condition, so the check and the send are not one step: the keys reach
    the window about 20 ms after kitty read the screen, up to about 45 ms, measured on the test rig (kitty 0.51.1, three runs: the
    check 0.3 ms, send-text ~20 ms, the read itself up to ~22 ms); it can be longer under load. A second read before sending would not
    shrink it (it costs the same as the first). Another request in
    that gap would need the agent to dismiss this one and draw a new one within those milliseconds; it is one key, and agents show
    one prompt at a time. The gap is narrowed, not closed. The reads must finish within kittymux_answer.READ_S, or nothing is typed;
    "sending" goes to stdout just before the keys, so a caller that gives up can tell "maybe sent" from "nothing typed".
    --dry-run checks the same and prints the keys instead of typing them.
    Exit 0 sent, 4 sent but unconfirmed (send-text started, then failed or overran SEND_S), 3 refused (the reason on stderr),
    1 that kitty or pane is gone (or send-text could not start: nothing typed), 2 usage."""
    import kittymux_agentsnap
    import kittymux_answer
    dry = "--dry-run" in argv                     # check everything, print what would be typed, type nothing
    argv = [a for a in argv if a != "--dry-run"]
    expect = None
    if "--expect" in argv:
        i = argv.index("--expect")
        if i + 1 >= len(argv):
            print("kirx answer: --expect needs the question", file=sys.stderr)
            return 2
        expect, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    prompt_id = None                              # the Inbox: allow/deny only the prompt its event was made for
    if "--prompt-id" in argv:
        i = argv.index("--prompt-id")
        if i + 1 >= len(argv):
            print("kirx answer: --prompt-id needs the event's request pin (FINGERPRINT:COLUMNS)", file=sys.stderr)
            return 2
        prompt_id, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    m = re.fullmatch(r"w(\d+)\.(\d+)", argv[0]) if argv else None
    if m is None or len(argv) < 2 or argv[1] not in ("allow", "deny", "text") or (argv[1] != "text" and len(argv) != 2):
        print("usage: kirx answer KEY allow|deny [--expect Q | --prompt-id ID] [--dry-run]  |  kirx answer KEY text WORDS… [--expect Q] [--dry-run]", file=sys.stderr)
        return 2
    pid, wid, how = m.group(1), m.group(2), argv[1]
    sdir = kittymux_layout.state_dir()
    try:
        with open(kittymux_agentsnap.path_for(sdir), encoding="utf-8") as f:
            rows = json.load(f).get("agents") or []
    except (OSError, ValueError, AttributeError):
        rows = []
    row = next((r for r in rows if isinstance(r, dict) and r.get("key") == argv[0]), None)
    if row is None:
        print(f"kirx answer: no agent {argv[0]} in agents.json", file=sys.stderr)
        return 1
    sock = _inbox_socket(pid)
    if sock is None:
        print("kirx answer: that kitty is no longer running (or has no control socket)", file=sys.stderr)
        return 1
    deadline = time.monotonic() + kittymux_answer.READ_S   # both reads within this, or nothing is typed (the Inbox waits kittymux_answer.WAIT_S)
    cols = None                                   # the pane's width now: a bound answer refuses a resized pane
    if prompt_id is not None:                     # read before the screen: the screen read is the last thing before the keys
        rc, listing = _run(["kitty", "@", "--to", sock, "ls"], max(0.1, deadline - time.monotonic()))   # found by id: no --match
        cols = kittymux_answer.window_columns(listing, wid) if rc == 0 else None
    rc, screen = _run(["kitty", "@", "--to", sock, "get-text", "--match", f"id:{wid}"], max(0.1, deadline - time.monotonic()))
    if rc != 0:
        print("kirx answer: that pane is gone", file=sys.stderr)
        return 1
    keys, why = kittymux_answer.plan(how, row, screen, expect=expect, text=" ".join(argv[2:]), prompt_id=prompt_id, cols=cols)
    if keys is not None and time.monotonic() > deadline:
        keys, why = None, "the pane took too long to read; nothing was typed"
    if keys is None:
        print(f"kirx answer: not sent: {why}", file=sys.stderr)
        return 3
    if dry:
        print(f"would type {keys!r} into {argv[0]} ({how})")
        return 0
    print(f"sending {how} to {argv[0]}", flush=True)  # the keys may land from here on, even if the caller stops waiting
    started, status = _run_input(["kitty", "@", "--to", sock, "send-text", "--match", f"id:{wid}", "--stdin"], keys.encode(),
                                 kittymux_answer.SEND_S)
    if not started:
        print("kirx answer: kitty did not take the keys", file=sys.stderr)
        return 1
    if status != 0:                                # it started: the keys may be in, whatever it says, however it ends or hangs
        print("kirx answer: sent, unconfirmed: check its pane", file=sys.stderr)
        return 4
    kittymux_inbox.ack(sdir, time.time(), window=wid, pid=pid)
    print(f"{OK} answered {argv[0]}: {how}")
    return 0
