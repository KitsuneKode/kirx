"""Drive one long-lived app per seed, restarting after an exit or finding."""
import itertools
from pathlib import Path
import random
import time

from . import reduce, runtime, screen
from .checks import comparable, inspect, overlap
from .reduce import shrink, read_trace
from kittymux_rexattach import ProtocolError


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
            actions.append(["press", rng.choice(keys if kind == "press" else "abcdehjlmnorstxyz012345q")])
    return actions[:count]


def excluded(forbid):
    forbidden = {key.lower() for key in forbid}
    if forbidden.intersection({"?", "shift+/"}):
        forbidden.update({"?", "shift+/"})
    if "esc" in forbidden:
        forbidden.add("escape")
    if "enter" in forbidden:
        forbidden.add("\n")
    if "space" in forbidden:
        forbidden.add(" ")
    return forbidden


def actions(seed, forbid):
    forbidden = excluded(forbid)
    probe = [["press", "/"], ["type", "zzz"], ["size", 40, 12]]
    for batch in itertools.chain([probe], (plan(i, 256) for i in itertools.count(seed))):
        for step in batch:
            if step[0] == "size":
                yield step
            elif step[0] == "press":
                if step[1] not in forbidden:
                    yield step
            elif not forbidden.intersection(step[1]):
                yield step


def frame(term, first=False, resize=False):
    if first:
        vt, moving, _ = term.settle(.16, 1.5, True)
    else:
        # Bound the cost of an animated background. Give debounced SIGWINCH
        # handlers longer than a key, then take two samples for motion.
        time.sleep(.13 if resize else .022)
        vt, moving, _ = term.settle(.012, .035)
    text = term.capture()
    return (vt, text, moving, screen.regions(term.pictures.info())), inspect(term, text, moving)


def send(term, step):
    try:
        term.act(step)
    except ProtocolError:
        # A PTY can close after the previous frame but before Rex accepts
        # input. The process event sometimes follows the write refusal.
        for _ in range(25):
            if term.exit() is not None:
                return False
            time.sleep(.01)
        raise
    return True


def play(config, steps, fresh=False, sample=None):
    if fresh:
        size = next((s[1:] for s in reversed(steps) if s[0] == "size"), config["size"])
        config = dict(config, size=size)
        steps = [s for s in steps if s[0] != "size"]
    deadline = config.get("deadline", float("inf"))
    with runtime.launch(config) as term:
        if ready := config.get("ready"):
            _, _, seen = term.settle(limit=min(10, deadline-time.monotonic()), match=lambda txt: ready in txt)
            if not seen and term.exit() is None:
                if time.monotonic() >= deadline:
                    raise TimeoutError("trial budget reached")
                raise ValueError("startup text did not appear within 10s")
        state, problem = frame(term, True)
        quiet = set()
        used = []
        it = iter(steps)
        # Many screens ignore printable characters. Require a cross-section
        # of useful navigation keys, and never probe inside a tiny viewport.
        controls = {"down", "tab", "enter", "escape"} - excluded(config.get("forbid", []))
        probes = []
        while not problem and time.monotonic() < deadline:
            step = probes.pop(0) if probes else next(it, None)
            if step is None:
                break
            before = state
            resized = step[0] == "size"
            if not send(term, step):
                state, problem = frame(term)
                break
            used.append(step)
            state, problem = frame(term, resize=resized)
            if resized and not problem and not state[2]:
                if row := overlap(before[1], state[1]):
                    problem = ("overlapping text", row)
                elif sample is not None and not sample:
                    sample.append((used.copy(), state))
            if resized or before[0] != state[0]:
                quiet.clear()
                probes.clear()
            elif step[0] == "press":
                quiet.add(step[1])
            if not problem and len(quiet) >= 5:
                if sample is not None and (term.size[0] < 40 or term.size[1] < 16):
                    probes = [["size", *config["size"]]]
                elif controls.issubset(quiet):
                    problem = ("no visible response", len(quiet))
                elif sample is not None:
                    probes = [["press", k] for k in sorted(controls - quiet)]
        if not problem and used and time.monotonic() < deadline:
            # A replay can end immediately after a key that begins shutdown.
            time.sleep(.12)
            if fresh or used[-1][0] == "size":
                # A placement can arrive after the last text update.
                state, problem = frame(term)
        if not problem and term.exit() is not None:
            state, problem = frame(term)
        return used, state, problem


def differences(dirty, clean, boxes=()):
    pairs = itertools.zip_longest(dirty.split("\n"), clean.split("\n"), fillvalue="")
    rows = [i for i, (a, b) in enumerate(pairs, 1)
            if comparable(screen.mask(a, i, boxes)) != comparable(screen.mask(b, i, boxes))]
    if rows:
        return "redraw mismatch", rows


def compare(config, steps, dirty):
    _, clean, failed = play(config, steps, fresh=True)
    if not failed and not clean[2] and time.monotonic() < config.get("deadline", float("inf")):
        return differences(dirty[1], clean[1], dirty[3] + clean[3])


def trial(config, steps):
    used, state, problem = play(config, steps)
    if not problem and not state[2] and used and used[-1][0] == "size" and len(used) == len(steps):
        problem = compare(config, used, state)
    return used, problem


def record(config, out, problem, used):
    file, trace = reduce.write(config, out, problem, used)
    return reduce.minimize(config, file, trace, problem, trial)


def run(config):
    if config["op"] == "replay":
        config["size"], steps = read_trace(config["file"], config)
        used, problem = trial(config, steps)
        quit_ok = bool(problem and problem[0] == "quit")
        result = dict(length=len(used), quits=int(quit_ok), faults=[problem] if problem and not quit_ok else [])
        if len(used) <= 30:
            result["steps"] = used
        return result
    deadline = time.monotonic() + config["duration"]
    out = Path(config["out"])
    out.mkdir(parents=True, exist_ok=True)
    seed = config["seed"]
    forbidden = config.get("forbid", [])
    config["skip_controls"] = sorted({"down", "tab", "enter", "escape"} & excluded(forbidden))
    stream = actions(seed, forbidden)
    findings = {}
    count = starts = quits = 0
    sample = []

    def remember(problem, used):
        if not problem:
            return
        key = problem[0]
        if key in findings and key in ("signal", "exit") and findings[key][-1] != problem:
            key = f"{key} {problem[1]}"
        if key not in findings:
            findings[key] = (*reduce.write(config, out, problem, used), problem)

    while time.monotonic() < deadline:
        starts += 1
        try:
            used, _, problem = play(dict(config, deadline=deadline), stream, sample=sample)
        except TimeoutError:
            if time.monotonic() >= deadline:
                break
            raise
        count += len(used)
        if problem and problem[0] == "quit":
            quits += 1
        else:
            remember(problem, used)
        if not used:
            break

    # The primary session owns the full exploration budget. Defer a clean
    # copy and minimization until its process tree has been reaped.
    if sample:
        prefix, dirty = sample[0]
        try:
            remember(compare(dict(config, deadline=time.monotonic()+10), prefix, dirty), prefix)
        except (TimeoutError, ValueError):
            pass  # a small initial screen may not reach the same ready prompt
    faults = {key: reduce.minimize(config, *args, trial) for key, args in findings.items()}
    return dict(seed=seed, actions=count, starts=starts, quits=quits, faults=faults)
