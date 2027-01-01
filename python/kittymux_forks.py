"""Branch only a live, unambiguous conversation. Never reuse a parent id from argv."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile

import kittymux_files as files

import kittymux_resume as resume


@dataclass
class Fork:
    agent: str
    args: list
    stamp: str
    busy: bool = False


def supported(agent, probe, state=None, *, inspect_only=False):
    exe = shutil.which(agent)
    if not exe:
        return False
    try:
        key = [exe, os.stat(exe).st_mtime_ns, probe]
    except OSError:
        return False
    cache = Path(state, f"fork-check-{agent}.json") if state else None
    if cache:
        record = files.read_json(cache, {}, limit=4096)
        if record.get("key") == key and record.get("ok") is True:
            return record["ok"]
    if inspect_only:
        # Installed, known CLI. Verify its version when selected, before launch.
        return True
    try:
        out = subprocess.run([exe, *probe["args"]], stdin=subprocess.DEVNULL, capture_output=True, timeout=2, cwd="/")
    except (OSError, subprocess.SubprocessError):
        return False
    text = out.stdout + out.stderr
    ok = out.returncode == 0 and all(word.encode() in text for word in probe["expect"])
    if cache and ok:
        try:
            cache.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with tempfile.NamedTemporaryFile(dir=cache.parent, mode="w", delete=False) as f:
                try:
                    json.dump(dict(key=key, ok=ok), f)
                    f.flush()
                    os.replace(f.name, cache)
                finally:
                    Path(f.name).unlink(missing_ok=True)
        except OSError:
            pass
    return ok


def resolve(window, state=None, *, inspect_only=False):
    fg = window.get("foreground_processes") or []
    if not fg:
        return None
    definitions = resume.load_agents(Path(__file__).resolve().parents[1] / "assets/resume-agents.json")
    hits = [(p["pid"], hit[0]) for p in fg if p.get("pid") and (hit := resume.agent_of(definitions, p.get("cmdline")))]
    if not hits or len({name for _, name in hits}) != 1:
        return None
    agent = hits[0][1]
    busy = False
    if agent == "claude":
        home = os.getenv("KITTYMUX_CLAUDE_HOME") or os.getenv("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
        records = [info for pid, _ in hits if (info := resume.claude_session(home, pid))]
        ids = [info["id"] for info in records]
        busy = any(info.get("status") in ("busy", "working") for info in records)
    elif agent == "codex":
        ids = resume.open_session_ids([pid for pid, _ in hits], definitions[agent]["open_file_pattern"] + "$")
    else:
        return None
    if len(ids) != 1 or not resume._UUID.fullmatch(ids[0]) or not supported(agent, definitions[agent]["fork_probe"], state, inspect_only=inspect_only):
        return None
    args = [ids[0] if word == "{id}" else word for word in definitions[agent]["fork"]]
    stamp = hashlib.sha256(repr((hits, window["id"], window["cwd"], ids[0])).encode()).hexdigest()
    return Fork(agent, args, stamp, busy)
