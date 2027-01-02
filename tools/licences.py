#!/usr/bin/env python3
"""The crates inside native/paint's library, and their licences. `python3 tools/licences.py` writes native/paint/THIRD-PARTY.txt, which
has to be shipped beside the library; `--check` (CI) fails when a crate came, went or changed version since, or has a licence not in ALLOWED."""
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "native/paint/THIRD-PARTY.txt"
# All allow shipping them in a program under another licence, when their text goes along.
ALLOWED = {"MIT", "Apache-2.0", "BSD-2-Clause", "BSD-3-Clause", "Zlib", "Unicode-3.0", "0BSD", "ISC"}


def crates():
    """Everything linked in on Linux: not what only builds it, not a procedural macro."""
    meta = json.loads(subprocess.check_output(
        ["cargo", "metadata", "--format-version=1", "--locked", "--filter-platform=x86_64-unknown-linux-gnu", "--manifest-path", ROOT / "native/Cargo.toml"]))
    packages, nodes = {p["id"]: p for p in meta["packages"]}, {n["id"]: n for n in meta["resolve"]["nodes"]}
    todo, seen = [i for i, p in packages.items() if p["name"] == "kirx-paint"], set()
    while todo:
        at = todo.pop()
        if at in seen or any("proc-macro" in t["kind"] for t in packages[at]["targets"]):
            continue
        seen.add(at)
        todo += [d["pkg"] for d in nodes[at]["deps"] if any(k["kind"] is None for k in d["dep_kinds"])]
    return sorted((packages[i] for i in seen if packages[i]["source"]), key=lambda p: (p["name"], p["version"]))


def chosen(expression: str) -> set:
    """Of "A OR B" the first allowed one, MIT before the others; of "A AND B" both."""
    picked = set()
    for part in re.split(r"\s+AND\s+", expression.replace("/", " OR ").replace("(", "").replace(")", "")):
        choices = [c for c in re.split(r"\s+OR\s+", part) if c in ALLOWED]
        if not choices:
            sys.exit(f"{expression}: not in the list of licences kirX ships")
        picked.add("MIT" if "MIT" in choices else choices[0])
    return picked


def main() -> None:
    table = [(p, chosen(p["license"] or "none")) for p in crates()]
    head = "".join(f"{p['name']} {p['version']}: {' and '.join(sorted(names))}\n" for p, names in table)
    if sys.argv[1:] == ["--check"]:
        if not OUT.is_file() or not OUT.read_text(encoding="utf-8").split("\n\n")[1] + "\n" == head:
            sys.exit(f"{OUT.relative_to(ROOT)} does not list the crates that are built in: run python3 tools/licences.py")
        print(f"{len(table)} crates, licences as listed")
        return
    texts = {}
    for p, names in table:
        files = sorted(f for f in Path(p["manifest_path"]).parent.iterdir() if re.match(r"(?i)(licen[cs]e|copying|copyright|notice)", f.name) and f.is_file())
        mine = [f for f in files if any(n.split("-")[0].lower() in f.name.lower() for n in names)]
        for f in mine or files or sys.exit(f"{p['name']}: no licence text"):
            text = "\n".join(line.rstrip() for line in f.read_text(encoding="utf-8").strip().splitlines())
            texts.setdefault(text, []).append(f"{p['name']} {p['version']}")
    body = "".join(f"\n{'-' * 78}\n{', '.join(names)}\n\n{text}\n" for text, names in texts.items())
    OUT.write_text(f"kirX's painter (libkirx_paint.so) has these Rust crates built in, each under the licence named here. Their texts follow.\n\n{head}{body}", encoding="utf-8")
    print(f"{len(table)} crates, {len(texts)} texts, {OUT.stat().st_size // 1024} KB")


if __name__ == "__main__":
    main()
