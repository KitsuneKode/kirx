import sys

import kittymux_diag
import kittymux_layout

from .sockets import _ls, _no_socket, _run, _target_socket


def workflow_cmd(argv: list[str]) -> int:
    """Internal shared entry point for nav/newtab/scratch and session shell shims."""
    if not argv or argv == ["--help"]:
        print("usage: kirx workflow nav|newtab|scratch|find-session|save-session|session-names|session-current|session-active|session-cycle|session-last [ARGS]")
        return 0 if argv else 2
    sock = _target_socket()
    if not sock:
        return _no_socket("workflow " + argv[0])
    import kittymux_workflows
    try:
        return kittymux_workflows.run(argv, sock, _run, _ls(sock), kittymux_layout.state_dir())
    except (OSError, ValueError, TypeError, KeyError) as e:
        print("kirx workflow: source context unavailable or invalid; no other kitty was selected", file=sys.stderr)
        if not sys.stderr.isatty():
            kittymux_diag.log_failure(kittymux_layout.state_dir(), "workflow " + argv[0], f"{type(e).__name__}: {e}")
        return 1
