"""Projects. Save only a launch plan or the identities of live Rex terminals."""
from __future__ import annotations

from datetime import date
import fcntl
import json
from itertools import islice
import os
from pathlib import Path
import re
import tempfile
import time

import kittymux_agents as agents
import kittymux_files as files
import kittymux_journal as journal
import kittymux_palette as palette
import kittymux_place as place

MAX_BYTES = 512 * 1024
MAX_PROJECTS = 128
MAX_PANES = 64
HISTORY_BYTES = 8 * 1024 * 1024
HISTORY_ROWS = 4096
LAYOUTS = ("splits", "stack", "tall", "fat", "grid", "horizontal", "vertical")


def valid_path(path):
    if not isinstance(path, str) or not path.startswith("/") or len(path) > 4096 or not path.isprintable():
        return False
    parts = re.split(r"[/\s=:]", path)
    return os.path.normpath(path) == path and journal.redact_argv(parts) == parts and "<redacted>" not in path


def _program(argv):
    """Never replay arbitrary arguments. The few script verbs here carry no user input."""
    args, _ = agents.command_argv(argv)
    if not args:
        raise ValueError("Unknown program")
    exe = args[0]
    if exe in ("-bash", "-zsh", "-sh", "-fish"):
        exe = exe[1:]
    name = os.path.basename(exe)
    if (not re.fullmatch(r"[\w][\w.+-]*", name) or not valid_path(exe if exe.startswith("/") else "/" + name)
            or "/" in exe and not os.path.isabs(exe)):
        raise ValueError("Cannot save this program")
    # A packaged agent may appear as node /path/to/codex. Save the known CLI name,
    # never the runtime's script path or the prompt and options after it.
    if name in ("node", "nodejs", "bun", "python", "python3") and len(args) > 1:
        script = os.path.basename(args[1])
        if script in agents.AGENTS:
            return [script]
    safe = [exe]
    if name in ("pnpm", "bun", "yarn", "npm") and args[1:] in (["dev"], ["run", "dev"], ["start"]):
        safe += args[1:]
    if journal.redact_argv(safe) != safe:
        raise ValueError("Cannot save this program")
    return safe


def shell(path):
    return {"layout": "splits", "panes": [{"where": "tab", "anchor": 0, "bias": 50, "cwd": path, "argv": []}]}


def capture(tab, *, away=False):
    """Walk kitty's pairs outside in. Split each subtree's first pane before filling its children."""
    wins = {w["id"]: w for w in tab["windows"]}
    layout = tab.get("layout", "splits")
    panes = []

    def add(wid, where="tab", anchor=0, bias=50):
        w = wins.pop(wid)
        pane = dict(where=where, anchor=anchor, bias=bias)
        if away:
            pane["target"] = w["target"]
        else:
            fg = w.get("foreground_processes") or [w]
            cmd = w.get("program") or fg[0].get("cmdline") or w.get("cmdline")
            pane.update(cwd=w["cwd"], argv=_program(cmd or []))
        panes.append(pane)
        return len(panes) - 1

    if layout == "splits" and len(wins) > 1:
        state = tab["layout_state"]
        groups = {g["id"]: g["window_ids"][0] for g in state["all_windows"]["window_groups"]}

        def head(pair):
            while isinstance(pair, dict):
                pair = pair["one"]
            return groups[pair]

        def fill(pair, first):
            if isinstance(pair, dict) and "two" in pair:
                bias = max(1, min(99, round(100 * (1 - pair.get("bias", .5)))))
                second = add(head(pair["two"]), "vsplit" if pair.get("horizontal", True) else "hsplit", first, bias)
                fill(pair["one"], first)
                fill(pair["two"], second)

        tree = state["pairs"]
        fill(tree, add(head(tree)))
    else:
        for wid in list(wins):
            add(wid, "split" if panes else "tab")
    plan = dict(layout=layout, panes=panes)
    if wins or not _valid_plan(plan, away):
        raise ValueError("Cannot save this layout")
    return plan


def _valid_plan(plan, away):
    if set(plan) != {"layout", "panes"} or plan["layout"] not in LAYOUTS:
        return False
    panes = plan["panes"]
    if not isinstance(panes, list) or not 1 <= len(panes) <= MAX_PANES:
        return False
    for i, p in enumerate(panes):
        if set(p) != {"where", "anchor", "bias"} | ({"target"} if away else {"cwd", "argv"}):
            return False
        if type(p["anchor"]) is not int or not 0 <= p["anchor"] < max(1, i):
            return False
        if type(p["bias"]) is not int or not 1 <= p["bias"] <= 99:
            return False
        if p["where"] not in (("vsplit", "hsplit", "split") if i else ("tab",)):
            return False
        if away:
            import kittymux_rex as rex
            if not rex.valid_target(*p["target"], allow_unplaced=True):
                return False
        elif not valid_path(p["cwd"]) or (p["argv"] != [] and p["argv"] != _program(p["argv"])):
            return False
    return True


def _validate(data):
    if not isinstance(data, dict) or len(data) > MAX_PROJECTS:
        raise ValueError("Too many projects")
    try:
        for path, entry in data.items():
            if not valid_path(path) or not isinstance(entry, dict) or not entry or set(entry) - {"start", "away"}:
                raise ValueError
            if "start" in entry and not _valid_plan(entry["start"], False):
                raise ValueError
            if "away" in entry:
                tabs = entry["away"]
                if not isinstance(tabs, list) or not 1 <= len(tabs) <= MAX_PANES or not all(_valid_plan(t, True) for t in tabs):
                    raise ValueError
    except (TypeError, AttributeError, KeyError, IndexError, ValueError) as err:
        raise ValueError("Invalid project") from err
    return data


def load(state):
    path = Path(state, "projects.json")
    return _validate(files.read_json(path, limit=MAX_BYTES)) if path.exists() else {}


def update(state, folder, *, remove=False, **changes):
    """Lock the read/modify/write, including removals. Preserve the other kind of plan.
    `away` may be a function of the tabs away right now: another kitty can change them while this one opens its own."""
    root = Path(state)
    root.mkdir(mode=0o700, parents=True, exist_ok=True)
    with os.fdopen(os.open(root / "projects.lock", os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        data = load(root)
        entry = data.setdefault(folder, {})
        if callable(changes.get("away")):
            changes["away"] = changes["away"](entry.get("away") or [])
        entry.update(changes)
        if remove or not any(entry.values()):
            del data[folder]
        elif not entry.get("away"):
            entry.pop("away", None)
        raw = json.dumps(_validate(data), separators=(",", ":")).encode()
        if len(raw) > MAX_BYTES:
            raise ValueError("Projects file full")
        with tempfile.NamedTemporaryFile(dir=root, delete=False) as tmp:
            try:
                tmp.write(raw)
                tmp.flush()
                os.replace(tmp.name, root / "projects.json")
            finally:
                Path(tmp.name).unlink(missing_ok=True)


def plain_date(timestamp, now):
    """Local calendar days, including days when the clocks move."""
    day, today = date.fromtimestamp(timestamp), date.fromtimestamp(now)
    days = (today - day).days
    if days <= 1:
        return "Today" if days <= 0 else "Yesterday"
    if days < 7:
        return day.strftime("%A")
    return f"{day.day} " + day.strftime("%B" if today.year == day.year else "%B %Y")


def history(state, folder, now=None):
    """Only the journal, never a transcript. Called on a worker after choosing a project."""
    records = files.read_json(journal.path_for(state), {}, limit=HISTORY_BYTES).get("records")
    if not isinstance(records, dict):
        return []
    now = time.time() if now is None else now
    rows, roots = [], {}
    for key, rec in islice(records.items(), HISTORY_ROWS):
        if not isinstance(rec, dict) or not isinstance(rec.get("argv"), list) or not rec["argv"] or journal.is_running(rec):
            continue
        cwd, last = rec.get("cwd"), rec.get("last")
        action = palette.validate_action({"op": "reopen", "key": key})
        if not action or not valid_path(cwd) or type(last) not in (float, int) or not now - journal.MAX_AGE_S <= last <= now + 1:
            continue
        if cwd not in roots:
            roots[cwd] = place.project(cwd)[0] if os.path.isdir(cwd) else ""
        if roots[cwd] == folder:
            agent = key.split(":")[0]
            label = plain_date(last, now)
            rows.append((last, palette._item("Pick up again", rec.get("tab") or agent, agent, agent=agent, right=label, action=action)))
    return [item for _, item in sorted(rows, key=lambda r: -r[0])]
