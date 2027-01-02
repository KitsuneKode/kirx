import os
import sys

import kittymux_launcher
import kittymux_layout
import kittymux_pack

from .common import c

USAGE = "usage: kirx continue --dry-run [DIR]"
SHOWN = 12                     # of each kind; a secret is always shown, however many there are
STAYS = {
    "secret": "holds a secret, by its name", "secret changes": "holds a secret: the committed version goes, your changes stay", "looks like a key": "has a key inside",
    "key in the changes": "has a key inside: an older version goes, your changes stay", "key in the staged version": "its staged version has a key inside and stays",
    "the same as a secret": "the same as a file that holds a secret", "git overlooks its changes": "git is told to overlook your changes",
    "ignored": "ignored by git", "submodule": "a submodule", "another project": "a project of its own", "changed by a git filter": "encrypted or changed by a git filter",
    "cannot be read": "cannot be read"}
GOES = {
    "committed": "committed before, named like a secret", "in the history": "deleted, but still in the history, named like a secret", "looks like a key": "has a key inside, committed before",
    "too large to search": "too large to search for keys to the end",
    "link to outside": "a link to something outside the project", "only the last version": "only the last version goes: the older ones are not on this computer"}
MAY_CUT = ("ignored", "link to outside", "submodule", "too large to search")


def size(n: int) -> str:
    for unit in ("bytes", "KB", "MB"):
        if n < 1000:
            return f"{n:.0f} {unit}" if n >= 10 or unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} GB"


def _rows(entries: list, words: dict) -> list[str]:
    rows, count = [], {}
    for path, why in sorted(entries, key=lambda e: (list(words).index(e[1]), e[0])):
        count[why] = count.get(why, 0) + 1
        if why not in MAY_CUT or count[why] <= SHOWN:
            name = kittymux_launcher.clean_text(path, 60)
            rows.append(f"  {name:<28} {words[why]}" if name else f"  {words[why]}")
    return rows + [f"  and {n - SHOWN} more: {words[why]}" for why, n in count.items() if why in MAY_CUT and n > SHOWN]


def report(p: kittymux_pack.Pack, name: str) -> list[str]:
    files = "no changed files" if not p.changes else f"{p.changes} changed file{'s' * (p.changes != 1)}"
    out = [c("1", f"{name}, {'branch ' + kittymux_launcher.clean_text(p.branch) if p.branch else 'no branch'}"), f"  {files}, {size(p.bytes)} to send"]
    if p.stays:
        out += ["", c("1", "Stays on this computer"), *_rows(p.stays, STAYS)]
    if p.goes:
        out += ["", c("1", "Goes, and you may want to know"), *_rows(p.goes, GOES)]
    if p.moving:
        out += ["", c("1", "Still being written to, so an older version would go"), *(f"  {kittymux_launcher.clean_text(x, 60)}" for x in p.moving)]
    return [*out, "", "What was committed before was searched by file name only, not for keys inside.", "Other branches, stashes and git settings stay too. Nothing was sent, and nothing in the project changed."]


def continue_cmd(argv: list[str]) -> int:
    """`kirx continue --dry-run [DIR]`: pack the project as if to go on with it on another computer, say what goes and what stays, and throw the copy away."""
    folders = [a for a in argv if not a.startswith("-")]
    if argv in (["--help"], ["-h"]):
        print(USAGE)
        return 0
    if set(argv) - {*folders, "--dry-run"} or len(folders) > 1 or "--dry-run" not in argv:
        print(USAGE if "--dry-run" in argv else f"kirx continue: only the dry run exists so far. {USAGE}", file=sys.stderr)
        return 2
    folder, state = os.path.abspath(folders[0] if folders else "."), str(kittymux_layout.state_dir())
    try:
        with kittymux_pack.private(state) as tmp:
            p = kittymux_pack.pack(folder, os.path.join(tmp, "copy"), state)
    except kittymux_pack.CannotPack as e:
        print(f"kirx continue: {e}", file=sys.stderr)
        return 1
    print("\n".join(report(p, kittymux_launcher.clean_text(os.path.basename(p.top), 60))))
    return 0
