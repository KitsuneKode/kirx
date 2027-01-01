import sys

import kittymux_skill

from .common import OK, WARN


def skill_cmd(argv: list[str]) -> int:
    """`kirx skill [--print|--install|--remove]` — install the kirX agent skill for Claude Code, Codex, and OpenCode."""
    usage = "usage: kirx skill [app] [--print | --install | --remove]"
    app = argv[:1] == ["app"]
    if app:
        argv = argv[1:]
    if argv in (["-h"], ["--help"], ["help"]):
        print(usage)
        return 0
    if not argv or argv == ["--print"]:
        sys.stdout.write(kittymux_skill.APP_SKILL if app else kittymux_skill.SKILL_MD)
        return 0
    if argv == ["--install"]:
        written, skipped = kittymux_skill.install(app=app)
        for p in written:
            print(f"{OK} installed {p}")
        for p in skipped:
            print(f"{WARN} skipped {p} (not kirX-managed)", file=sys.stderr)
        return 1 if skipped and not written else 0
    if argv == ["--remove"]:
        removed, skipped = kittymux_skill.remove(app=app)
        for p in removed:
            print(f"{OK} removed {p}")
        for p in skipped:
            print(f"{WARN} left {p} alone (not kirX-managed)", file=sys.stderr)
        if not removed and not skipped:
            print("kirx skill is not installed")
        return 1 if skipped and not removed else 0
    print(usage, file=sys.stderr)
    return 2
