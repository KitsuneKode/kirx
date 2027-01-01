import json
import os
import subprocess
import sys

import kittymux_layout
import kittymux_quickterm
import kittymux_themes


def quick_cmd(argv: list[str]) -> int:
    """`kirx quick [toggle|set KEY VALUE|show [--json]|reset]` — drop-down quick terminal backed by `kitten quick-access-terminal`."""
    sdir = kittymux_layout.state_dir()
    sub = argv[0] if argv else "toggle"
    if sub in ("show", "status"):
        want_json = "--json" in argv[1:]
        if [a for a in argv[1:] if a != "--json"]:
            print("usage: kirx quick show [--json]", file=sys.stderr)
            return 2
        cfg = kittymux_quickterm.load(sdir)
        if want_json:
            print(json.dumps(cfg, sort_keys=True))
        else:
            for k, v in sorted(cfg.items()):
                print(f"{k.replace('_', '-')}: {v}")
        return 0
    if sub == "reset":
        if len(argv) != 1:
            print("usage: kirx quick reset", file=sys.stderr)
            return 2
        kittymux_quickterm.reset(sdir)
        print("quick terminal reset to defaults")
        return 0
    if sub == "set":
        if len(argv) != 3:
            print("usage: kirx quick set KEY VALUE", file=sys.stderr)
            return 2
        try:
            cfg = kittymux_quickterm.apply_setting(kittymux_quickterm.load(sdir), argv[1], argv[2])
            kittymux_quickterm.save(sdir, cfg)
        except (OSError, ValueError) as err:
            print(f"kirx quick set: {err}", file=sys.stderr)
            return 2 if isinstance(err, ValueError) else 1
        print(f"quick terminal: {argv[1]} = {argv[2]}")
        return 0
    rest = argv[1:] if sub == "toggle" else argv
    cwd, cmd = None, None
    i = 0
    while i < len(rest):
        if rest[i] == "--":
            cmd = rest[i + 1:]
            break
        if rest[i] == "--cwd" and i + 1 < len(rest):
            cwd = rest[i + 1]
            i += 2
            continue
        print("usage: kirx quick [toggle] [--cwd DIR] [-- CMD…] | set KEY VALUE | show [--json] | reset", file=sys.stderr)
        return 2
    cfg = kittymux_quickterm.load(sdir)
    tconf = kittymux_themes.conf_path(sdir)
    argv_run = kittymux_quickterm.build_argv(cfg, cwd=cwd, cmd=cmd, theme_conf=tconf if os.path.isfile(tconf) else None)
    try:
        rc = subprocess.run(argv_run, stdin=subprocess.DEVNULL, check=False).returncode
    except OSError as err:
        print(f"kirx quick: {err}", file=sys.stderr)
        return 1
    return 0 if rc == 0 else 1
