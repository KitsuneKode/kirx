"""Seeded short traces. Compare against an independent run born at the final size."""
import itertools
import json
from pathlib import Path
import random
import time

from . import runtime
from .checks import inspect, overlap
from .cli import dimensions, save


def plan(seed, count):
    rng = random.Random(seed)
    keys = "up down left right enter escape tab shift+tab space pageup pagedown home end ctrl+k / ? backspace".split()
    actions = []
    while len(actions) < count:
        kind = rng.choices(["size", "type", "paste", "press", "letter"], [15, 10, 8, 55, 12])[0]
        if kind == "size":
            actions.append([kind, *rng.choice([(8, 3), (16, 5), (24, 8), (40, 12), (80, 24), (120, 32)])])
        elif kind in ("type", "paste"):
            actions.append([kind, rng.choice(["海", "🦊", "ab", "é", "two words", "a\nb" if kind == "paste" else "/"])])
        else:
            actions.append(["press", rng.choice(keys if kind == "press" else "abcdehjlmnorstxyz012345")])
    return actions[:count]


def shrink(steps, fails):
    # Test every shorter subsequence in increasing length. Keep traces short
    # so this can prove minimality within each trace, even for non-monotone bugs.
    for n in range(len(steps)):
        for candidate in itertools.combinations(steps, n):
            if fails(list(candidate)):
                return list(candidate)
    return steps


def frame(term, first=False, resize=False):
    vt, moving, _ = term.settle(.25 if first else .18 if resize else .06, 1.5 if first else .3, first)
    text = term.capture()
    return (vt, text, moving), inspect(term, text, moving)


def play(config, steps, fresh=False):
    size = next((step[1:] for step in reversed(steps) if step[0] == "size"), config["size"])
    if fresh:
        config = dict(config, size=size)
        steps = [s for s in steps if s[0] != "size"]
    with runtime.launch(config) as term:
        if ready := config.get("ready"):
            _, _, seen = term.settle(limit=10, match=lambda txt: ready in txt)
            if not seen and term.exit() is None:
                raise ValueError("startup text did not appear within 10s")
        state, problem = frame(term, True)
        quiet = set()
        used = []
        for step in steps:
            if problem:
                break
            before = state
            resized = step[0] == "size"
            term.act(step)
            used.append(step)
            state, problem = frame(term, resize=resized)
            if resized and not problem and not state[2]:
                if row := overlap(before[1], state[1]):
                    problem = ("overlapping text", row)
            if before[0] != state[0]:
                quiet.clear()
            elif step[0] == "press":
                quiet.add(step[1])
            if not problem and len(quiet) >= 5:
                problem = ("no visible response", len(quiet))
        if not fresh and used and not problem and not state[2] and not any(s[0] == "size" for s in used):
            if term.modes()[0] == "alternate":
                problem = redraw(term, state[1])
        return used, state, problem


def differences(dirty, clean):
    pairs = itertools.zip_longest(dirty.split("\n"), clean.split("\n"), fillvalue="")
    rows = [i for i, (a, b) in enumerate(pairs, 1) if a.rstrip() != b.rstrip()]
    if rows:
        return "redraw mismatch", rows


def redraw(term, dirty):
    # For a key-only trace, request a new layout and return to the same
    # dimensions. Only compare stable screens if the probe itself succeeded.
    cols, rows = term.size
    term.act(["size", cols + 1, rows])
    term.settle(.16)
    if term.exit() is None:
        term.act(["size", cols, rows])
        _, moving, _ = term.settle(.18)
        if not moving and term.exit() is None:
            return differences(dirty, term.capture())


def trial(config, steps):
    used, state, problem = play(config, steps)
    if problem or state[2] or not any(s[0] == "size" for s in used):
        return used, problem
    _, clean, failed = play(config, used, fresh=True)
    if not failed and not clean[2]:
        return used, differences(state[1], clean[1])
    return used, None


def read_trace(path):
    obj = json.loads(Path(path).read_text())
    if not isinstance(obj, dict) or obj.get("version") != 1:
        raise ValueError("invalid replay")
    size = dimensions(obj.get("size"))
    steps = obj.get("steps")
    if not isinstance(steps, list) or len(steps) > 512:
        raise ValueError("invalid replay steps")
    for step in steps:
        if isinstance(step, list) and step:
            if step[0] == "size" and len(step) == 3 and all(type(x) is int for x in step[1:]):
                dimensions(f"{step[1]}x{step[2]}")
                continue
            if step[0] in ("press", "type", "paste") and len(step) == 2 and isinstance(step[1], str):
                continue
        raise ValueError("invalid replay action")
    return size, steps


def traces(seed):
    # Two directed probes alongside the random traces. Keep each trace
    # short enough to search all subsequences of a reproducible failure.
    yield [["press", "/"], ["type", "zzz"], ["size", 40, 12]]
    yield plan(seed, 6)
    yield [["press", key] for key in ("down", "up", "tab", "escape", "space")]
    for index in itertools.count(1):
        yield plan(seed + index, 6)


def record(config, out, problem, used):
    key, detail = problem

    def matches(issue):
        return issue and issue[0] == key and (key != "exit" or issue[1] == detail)

    def same(candidate):
        if key == "no visible response" and len({s[1] for s in candidate if s[0] == "press"}) < 5:
            return False
        if key == "overlapping text" and not any(s[0] == "size" for s in candidate):
            return False
        return matches(trial(config, candidate)[1])

    minimal = shrink(used, same)
    _, verified = trial(config, minimal)
    confirmed = bool(matches(verified))
    if confirmed:
        detail = verified[1]
    else:
        # A timing-dependent crash must still fail CI. Preserve the original
        # trace rather than publishing a reduction we could not reproduce.
        minimal = used
    seed = config["seed"]
    stem = f"app-{seed}-{key.replace(' ', '-')}"
    for suffix in itertools.count(1):
        file = out / (stem + ("" if suffix == 1 else f"-{suffix}") + ".json")
        try:
            save(file, dict(version=1, seed=seed, size="%dx%d" % tuple(config["size"]), steps=minimal))
            break
        except FileExistsError:
            continue
    return dict(file=str(file), steps=minimal, detail=detail, confirmed=confirmed)


def run(config):
    if config["op"] == "replay":
        config["size"], steps = read_trace(config["file"])
        used, problem = trial(config, steps)
        return dict(steps=used, faults=[problem] if problem else [])
    deadline = time.monotonic() + config["duration"]
    out = Path(config["out"])
    out.mkdir(parents=True, exist_ok=True)
    seed = config["seed"]
    faults = {}
    count = 0
    for steps in traces(seed):
        # Check each resize before another event can repair the screen.
        for end in sorted({i for i, s in enumerate(steps, 1) if s[0] == "size"} | {len(steps)}):
            used, problem = trial(config, steps[:end])
            count += len(used)
            if problem and problem[0] not in faults:
                faults[problem[0]] = record(config, out, problem, used)
            if time.monotonic() >= deadline:
                break
        if time.monotonic() >= deadline:
            break
    return dict(seed=seed, actions=count, faults=faults)
