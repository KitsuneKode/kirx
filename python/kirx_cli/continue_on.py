import os
import sys

import kittymux_launcher
import kittymux_layout
import kittymux_pack

from .common import c

USAGE = "usage: kirx continue --dry-run [--all] [DIR]"
SHOWN = 12                     # of each kind; a secret is always shown, however many there are
NEW = 40                       # new files that go
STAYS = {
    "secret": "holds a secret, by its name", "secret changes": "holds a secret: the committed version goes, your changes stay", "looks like a key": "has a key inside",
    "key in the changes": "has a key inside: an older version goes, your changes stay", "key in the staged version": "its staged version has a key inside and stays",
    "the same as a secret": "the same as a file that holds a secret", "git overlooks its changes": "git is told to overlook your changes",
    "ignored": "ignored by git", "submodule": "a submodule", "another project": "a project of its own", "changed by a git filter": "encrypted or changed by a git filter",
    "cannot be read": "cannot be read", "somebody else's": "belongs to another user and cannot be read", "too many files": "the project has too many files to look at all of them", "git refuses its name": "git refuses a file of this name",
    "not compared": "may be a copy of a secret: those changed meanwhile, cannot be read or are too many to compare"}
GOES = {
    "committed": "committed before, named like a secret", "in the history": "deleted, but still in the history, named like a secret", "looks like a key": "has a key inside, committed before",
    "other line ends": "its Windows line ends arrive as Unix ones", "too large to search": "too large to search for keys to the end",
    "link to outside": "a link to something outside the project", "only the last version": "only the last version goes: the older ones are not on this computer"}
MAY_CUT = ("ignored", "link to outside", "submodule", "too large to search", "other line ends", "not compared")


def size(n: int) -> str:
    for unit in ("bytes", "KB", "MB"):
        if n < 1000:
            return f"{n:.0f} {unit}" if n >= 10 or unit == "bytes" else f"{n:.1f} {unit}"
        n /= 1000
    return f"{n:.1f} GB"


def _name(path: str) -> str:
    """Safe to show, and not cut: two long names may differ in the end only."""
    return kittymux_launcher.clean_text(path, 4096)


def _rows(entries: list, words: dict, whole: bool) -> list[str]:
    rows, count = [], {}
    for path, why in sorted(entries, key=lambda e: (list(words).index(e[1]), e[0])):
        count[why] = count.get(why, 0) + 1
        if whole or why not in MAY_CUT or count[why] <= SHOWN:
            rows.append(f"  {_name(path):<28} {words[why]}" if path else f"  {words[why]}")
    return rows + [f"  and {n - SHOWN} more: {words[why]}" for why, n in count.items() if not whole and why in MAY_CUT and n > SHOWN]


def report(p: kittymux_pack.Pack, name: str, whole: bool = False) -> list[str]:
    """What a person reads before anything is sent. `whole`: no list is cut."""
    files = "no changed files" if not p.changes else f"{p.changes} changed file{'s' * (p.changes != 1)}"
    out = [c("1", f"{name}, {'branch ' + _name(p.branch) if p.branch else 'no branch'}"), f"  {files}, {size(p.bytes)} to send"]
    if p.new:
        shown = p.new if whole else p.new[:NEW]
        out += ["", c("1", "New files that go"), *(f"  {_name(x)}" for x in shown)]
        out += [f"  and {len(p.new) - NEW} more. To see all: kirx continue --dry-run --all"] * (len(shown) < len(p.new))
    if p.stays:
        out += ["", c("1", "Stays on this computer"), *_rows(p.stays, STAYS, whole)]
    if p.goes:
        out += ["", c("1", "Goes, and you may want to know"), *_rows(p.goes, GOES, whole)]
    if p.moving:
        out += ["", c("1", "Still being written to, so an older version would go"), *(f"  {_name(x)}" for x in p.moving)]
    out += ["", *["No list of secret names and keys is complete: read the names of the new files."] * bool(p.new), "What was committed before was searched by file name only, not for keys inside.",
            "Other branches, stashes and git settings stay too. Nothing was sent, and nothing in the project changed."]
    return out


def continue_cmd(argv: list[str]) -> int:
    """`kirx continue --dry-run [--all] [DIR]`: pack the project as if to go on with it on another computer, say what goes and what stays, and throw the copy away."""
    folders = [a for a in argv if not a.startswith("-")]
    if argv in (["--help"], ["-h"]):
        print(USAGE)
        return 0
    if set(argv) - {*folders, "--dry-run", "--all"} or len(folders) > 1 or "--dry-run" not in argv:
        print(USAGE if "--dry-run" in argv else f"kirx continue: only the dry run exists so far. {USAGE}", file=sys.stderr)
        return 2
    try:
        p = kittymux_pack.pack(os.path.abspath(folders[0] if folders else "."), "", str(kittymux_layout.state_dir()))
    except kittymux_pack.CannotPack as e:
        print(f"kirx continue: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("kirx continue: Stopped. Nothing was sent.", file=sys.stderr)
        return 130
    print("\n".join(report(p, _name(os.path.basename(p.top)), "--all" in argv)))
    return 0
