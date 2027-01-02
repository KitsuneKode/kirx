"""What runs in a pane, without reading every process of the machine for every question. kitty answers "which processes are in this
pane's foreground group" by opening /proc/<pid>/stat of each process there is: 5 to 7 ms on its main thread, each time it is asked."""
import functools
import os

import kittymux_kept


def once(fn):
    """Inside one call of `fn` kitty reads the process table at most once, however many panes ask, and not at all when none does."""
    @functools.wraps(fn)
    def run(*args, **kw):
        try:
            from kitty.child import cached_process_data
        except ImportError:
            return fn(*args, **kw)
        with cached_process_data():
            return fn(*args, **kw)
    return run


def cwd(child) -> str:
    """The folder a pane is in: the foreground program's (the leader of its group answers in two system calls), else where the
    pane started."""
    try:
        pgrp = kittymux_kept.front(child)
        if pgrp > 0:
            return os.readlink(f"/proc/{pgrp}/cwd").removesuffix(" (deleted)")
    except (OSError, AttributeError, TypeError):
        pass
    return getattr(child, "current_cwd", None) or getattr(child, "cwd", None) or ""
