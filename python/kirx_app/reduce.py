"""Bounded trace reduction. Keep a private original even if replay is interrupted."""
import itertools
import json
import os
from pathlib import Path
import tempfile
import time

from .cli import dimensions, save


def shrink(steps, fails, deadline=None):
    """Remove halves, then smaller contiguous chunks, then individual steps."""
    if deadline is None:
        deadline = time.monotonic() + 10
    # Try successively shorter suffixes first. Even the first half of a
    # long trace can be too expensive to replay within the budget.
    size = len(steps) // 2
    while size and time.monotonic() < deadline:
        if fails(steps[-size:]):
            steps = steps[-size:]
        size //= 2
    width = max(1, len(steps) // 2)
    while width:
        start = 0
        while start < len(steps):
            if time.monotonic() >= deadline:
                return steps
            candidate = steps[:start] + steps[start+width:]
            if fails(candidate):
                steps = candidate
                start = 0
            else:
                start += width
        width //= 2
    return steps


def read_trace(path, config=None):
    obj = json.loads(Path(path).read_text())
    if not isinstance(obj, dict) or obj.get("version") != 1:
        raise ValueError("invalid replay")
    size = dimensions(obj.get("size"))
    steps = obj.get("steps")
    if not isinstance(steps, list) or len(steps) > 200000:
        raise ValueError("invalid replay steps")
    for step in steps:
        if isinstance(step, list) and step:
            if step[0] == "size" and len(step) == 3 and all(type(x) is int for x in step[1:]):
                dimensions(f"{step[1]}x{step[2]}")
                continue
            if step[0] in ("press", "type", "paste") and len(step) == 2 and isinstance(step[1], str):
                continue
        raise ValueError("invalid replay action")
    if config is not None:
        controls = obj.get("skip_controls", [])
        if not isinstance(controls, list) or any(k not in ("escape", "enter", "down", "tab") for k in controls):
            raise ValueError("invalid replay controls")
        config["forbid"] = controls
    return size, steps


def write(config, out, problem, used):
    seed = config["seed"]
    stem = f"app-{seed}-{problem[0].replace(' ', '-')}"
    trace = dict(version=1, seed=seed, size="%dx%d" % tuple(config["size"]), steps=used)
    if config.get("skip_controls"):
        trace["skip_controls"] = config["skip_controls"]
    for suffix in itertools.count(1):
        file = out / (stem + ("" if suffix == 1 else f"-{suffix}") + ".json")
        try:
            save(file, trace)
            return file, trace
        except FileExistsError:
            continue


def minimize(config, file, trace, problem, trial):
    key, detail = problem
    used = trace["steps"]
    deadline = time.monotonic() + 10
    confirmed = False
    best = used

    def same(candidate):
        nonlocal detail, confirmed, best
        # Reserve time for other candidates. A resize waits for the app's
        # debounce, so its minimum replay cost exceeds a key's.
        minimum = sum(.14 if step[0] == "size" else .034 for step in candidate)
        if minimum > (deadline - time.monotonic()) / 3:
            return False
        if key == "no visible response" and len({s[1] for s in candidate if s[0] == "press"}) < 5:
            return False
        if key in ("overlapping text", "redraw mismatch") and not any(s[0] == "size" for s in candidate):
            return False
        try:
            actual, issue = trial(dict(config, deadline=deadline), candidate)
        except (TimeoutError, ValueError):
            return False
        if not issue or issue[0] != key or (key in ("exit", "signal") and issue[1] != detail):
            return False
        detail = issue[1]
        best = actual
        confirmed = True
        return True

    shrink(used, same, deadline)
    if not confirmed and time.monotonic() < deadline:
        same(used)
    if best != used:
        # Never truncate the original in place on interruption.
        with tempfile.TemporaryDirectory(dir=file.parent) as root:
            tmp = Path(root) / "trace"
            save(tmp, dict(trace, steps=best))
            os.replace(tmp, file)
    result = dict(file=str(file), detail=detail, confirmed=confirmed, length=len(best))
    if len(best) <= 30:
        result["steps"] = best
    return result
