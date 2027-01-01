import json
from pathlib import Path
import re
import sys
import time

import kittymux_requests
import kittymux_layout
import kittymux_files

from . import inbox
from .sockets import _inbox_socket, _run


def answer_cmd(argv: list[str]) -> int:
    """A decision requires the original blocking hook ID. Legacy screen calls can only jump."""
    import kittymux_agentsnap
    import kittymux_answer
    dry = "--dry-run" in argv
    argv = [a for a in argv if a != "--dry-run"]
    if "--request-id" in argv:
        if (len(argv) != 4 or argv[2] != "--request-id" or argv[1] not in ("allow", "deny")
                or not re.fullmatch(kittymux_requests.PANE, argv[0]) or not re.fullmatch(kittymux_requests.ID, argv[3])):
            print("usage: kirx answer KEY allow|deny --request-id ID [--dry-run]", file=sys.stderr)
            return 2
        try:
            kittymux_requests.submit(Path(kittymux_layout.state_dir()) / "asks", argv[0], argv[1], argv[3], dry=dry)
        except (OSError, ValueError, RecursionError, OverflowError):
            print("kirx answer: not sent. Request changed, expired, already answered or unavailable.", file=sys.stderr)
            return 3
        print("Request is pending. Nothing sent." if dry else "Decision submitted to the permission hook.")
        return 0
    expect = None
    if "--expect" in argv:
        i = argv.index("--expect")
        if i + 1 >= len(argv):
            print("kirx answer: --expect needs the question", file=sys.stderr)
            return 2
        expect, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    prompt_id = None
    if "--prompt-id" in argv:
        i = argv.index("--prompt-id")
        if i + 1 >= len(argv):
            print("kirx answer: --prompt-id needs the event's request pin (FINGERPRINT:COLUMNS)", file=sys.stderr)
            return 2
        prompt_id, argv = argv[i + 1], argv[:i] + argv[i + 2:]
    m = re.fullmatch(r"w(\d+)\.(\d+)", argv[0]) if argv else None
    if m is None or len(argv) < 2 or argv[1] not in ("allow", "deny", "text") or (argv[1] != "text" and len(argv) != 2):
        print("usage: kirx answer KEY allow|deny --request-id ID [--dry-run]", file=sys.stderr)
        return 2
    pid, wid, how = m.group(1), m.group(2), argv[1]
    sdir = kittymux_layout.state_dir()
    try:
        with kittymux_files.open_state(kittymux_agentsnap.path_for(sdir)) as f:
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
    deadline = time.monotonic() + kittymux_answer.READ_S
    cols = None                                   # the pane's width now: a bound answer refuses a resized pane
    if prompt_id is not None:
        rc, listing = _run(["kitty", "@", "--to", sock, "ls"], max(0.1, deadline - time.monotonic()))   # found by id: no --match
        cols = kittymux_answer.window_columns(listing, wid) if rc == 0 else None
    rc, screen = _run(["kitty", "@", "--to", sock, "get-text", "--match", f"id:{wid}"], max(0.1, deadline - time.monotonic()))
    if rc != 0:
        print("kirx answer: that pane is gone", file=sys.stderr)
        return 1
    _, why = kittymux_answer.plan(how, row, screen, expect=expect, prompt_id=prompt_id, cols=cols)
    if time.monotonic() > deadline:
        why = "the pane took too long to read"
    if why == kittymux_answer.IN_PANE and not dry:
        if inbox.inbox_jump({"pid": pid, "w": wid}) == 0:
            why = "answer in the pane"
    print(f"kirx answer: not sent. {why}", file=sys.stderr)
    return 3
