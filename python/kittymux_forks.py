"""Branch only a live, unambiguous conversation. Never reuse a parent id from argv."""
from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import subprocess

import kittymux_resume as resume


@dataclass
class Fork:
    agent: str
    args: list
    stamp: str


def supported(agent, probe):
    exe = shutil.which(agent)
    if not exe:
        return False
    try:
        out = subprocess.run([exe, *probe["args"]], stdin=subprocess.DEVNULL, capture_output=True, timeout=2, cwd="/")
    except (OSError, subprocess.SubprocessError):
        return False
    text = out.stdout + out.stderr
    return out.returncode == 0 and all(word.encode() in text for word in probe["expect"])


def resolve(window):
    fg = window.get("foreground_processes") or []
    if not fg:
        return None
    definitions = resume.load_agents(Path(__file__).resolve().parents[1] / "assets/resume-agents.json")
    hits = [(p["pid"], hit[0]) for p in fg if p.get("pid") and (hit := resume.agent_of(definitions, p.get("cmdline")))]
    if not hits or len({name for _, name in hits}) != 1:
        return None
    agent = hits[0][1]
    if agent == "claude":
        home = os.getenv("KITTYMUX_CLAUDE_HOME") or os.getenv("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")
        ids = [info["id"] for pid, _ in hits if (info := resume.claude_session(home, pid))]
    elif agent == "codex":
        ids = resume.open_session_ids([pid for pid, _ in hits], definitions[agent]["open_file_pattern"] + "$")
    else:
        return None
    if len(ids) != 1 or not resume._UUID.fullmatch(ids[0]) or not supported(agent, definitions[agent]["fork_probe"]):
        return None
    args = [ids[0] if word == "{id}" else word for word in definitions[agent]["fork"]]
    stamp = hashlib.sha256(repr((hits, window["id"], window["cwd"], ids[0])).encode()).hexdigest()
    return Fork(agent, args, stamp)
