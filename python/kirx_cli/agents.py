import os
import shutil
import subprocess

import kittymux_launcher
import kittymux_resume

from . import HOME_DIR


def _resume_agents() -> dict:
    user = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kittymux", "resume.json")
    return kittymux_resume.load_agents(os.path.join(HOME_DIR, "assets", "resume-agents.json"), user)


def probe_agent(name: str, d: dict, which=shutil.which, run=subprocess.run) -> tuple[bool, str, str]:
    """(ok, detail, exe): does the installed CLI's own --help mention what the definition needs? Nothing is enabled on a guess."""
    exe = which(name) or next((which(a) for a in d.get("names", []) if which(a)), None)
    if not exe:
        return False, "not installed", ""
    probe = d.get("probe") or {}
    try:
        out = run([exe, *probe.get("args", ["--help"])], capture_output=True, text=True, timeout=8, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.SubprocessError):
        return False, "could not run it", exe
    text = (out.stdout or "") + (out.stderr or "")
    missing = [t for t in probe.get("expect", []) if t not in text]
    return (not missing), ("its --help has the resume flags" if not missing else "its --help does not mention: " + ", ".join(missing)), exe


def prompt_wrapper() -> list[str]:
    return [os.path.join(HOME_DIR, "bin", "kittymux"), "resume-prompt"]


def _installed_agents() -> list[str]:
    return [a for a in kittymux_launcher.SPAWN_ORDER if shutil.which(a)]
