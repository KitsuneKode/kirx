import json
import os
import sys
from concurrent.futures import ThreadPoolExecutor

import kittymux_awake
import kittymux_layout
import kittymux_lid
import kittymux_rex
import kittymux_working

from . import HOME_DIR
from .common import c
from .modal import modal_cmd
from .sockets import _own_kitty_socket, _run, _sockets


def _look(sock: str) -> dict | None:
    code, out = _run(["kitty", "@", "--to", sock, "kitten", os.path.join(HOME_DIR, "python", "modal-kit.py"), "--lid"])
    try:
        got = json.loads(out) if code == 0 else None
    except ValueError:
        return None
    return got if isinstance(got, dict) and "agents" in got else None


def read() -> dict:
    """Every kitty and this computer's Rex, asked at the same time. One that does not answer is named, not left out."""
    with ThreadPoolExecutor(8) as pool:
        rex = pool.submit(kittymux_rex.inventory, kittymux_rex.Client.discover())
        looks = list(pool.map(_look, _sockets()))
        plugged = kittymux_awake.plugged_in()
        return kittymux_lid.merge(looks, kittymux_working.others(str(kittymux_layout.state_dir())), rex.result(), kittymux_lid.ask_now(plugged), plugged)


def lid_cmd(argv: list[str]) -> int:
    """`kirx lid [--print|--json]`: what stops if the lid closes. Without an option, inside kitty, the card."""
    if argv not in ([], ["--print"], ["--json"]):
        print("usage: kirx lid [--print|--json]", file=sys.stderr)
        return 2
    if not argv and _own_kitty_socket():
        return modal_cmd(["lid"])
    d = read()
    if argv == ["--json"]:
        print(json.dumps(d))
        return 0
    print(c("1", kittymux_lid.headline(d)))
    group = ""
    for it in kittymux_lid.items(d):
        if it["group"] == "This computer":
            continue
        if it["group"] != group:
            group = it["group"]
            print(f"\n{group}")
        print(f"  {it['title']:<36} {it['detail']}".rstrip())
    return 0
