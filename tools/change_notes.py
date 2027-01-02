#!/usr/bin/env python3
"""Change notes: one file per change in changes/, so two branches never edit the same lines of CHANGELOG.md.

  tools/change_notes.py check [FILE...]                    each note is well formed, and nobody added an entry to CHANGELOG.md by hand
  tools/change_notes.py show                               print the unreleased notes
  tools/change_notes.py preview                            print CHANGELOG.md with the notes in it (the site is built from this)
  tools/change_notes.py convert [--base REF] [--kind K]    turn the entries this branch added to CHANGELOG.md into notes
  tools/change_notes.py release VERSION [--date D]         move everything unreleased under VERSION and delete the notes

The format is in changes/README.md."""
import argparse
import datetime
import difflib
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
KINDS = ("Added", "Changed", "Deprecated", "Removed", "Fixed", "Security")
LONGEST = 1200
# The entries written under [Unreleased] before changes/ existed. The first release moves them, and then none are allowed.
OLD_ENTRIES = 267
UNRELEASED = re.compile(r"^## \[Unreleased\][ \t]*\n(.*?)(?=^## |\Z)", re.M | re.S)


class Malformed(ValueError):
    pass


def parse(name, text):
    """(kind, entry) of one note, or Malformed with what to fix."""
    if not re.fullmatch(r"[a-z0-9]+(?:-[a-z0-9]+)*\.md", name):
        raise Malformed("name it in lower case with hyphens, such as faster-find.md")
    head, _, rest = text.partition("\n")
    if head.removeprefix("### ") not in KINDS or not head.startswith("### "):
        raise Malformed("the first line must be one of " + ", ".join(f"'### {k}'" for k in KINDS))
    if not rest.startswith("\n") or not text.endswith("\n"):
        raise Malformed("leave one empty line after the heading and end the file with a newline")
    lines = rest.strip("\n").split("\n")
    if not re.match(r"- \S", lines[0]):
        raise Malformed("write the entry as a list item that starts with '- '")
    for line in lines[1:]:
        if line.startswith("- "):
            raise Malformed("one entry per file: put the second one in its own file")
        if not re.match(r"  +\S", line):
            raise Malformed(f"indent a wrapped line by two spaces, with no empty lines: {line[:60]!r}")
    entry = "\n".join(line.rstrip() for line in lines)
    if len(entry) > LONGEST:
        raise Malformed(f"{len(entry)} characters: say it in {LONGEST} or fewer")
    if entry.count("`") % 2 or re.sub(r"`[^`]*`", "", entry).count("**") % 2:
        raise Malformed("a ` or ** is opened and never closed")
    return head[4:], entry


def note_files(root=ROOT):
    """Every file in changes/ except its README, whatever it is called, so that a misnamed note is reported and not lost."""
    return sorted(p for p in (root / "changes").rglob("*") if p.is_file() and p.name != "README.md")


def problems(root=ROOT, files=None):
    out = []
    for path in files or note_files(root):
        try:
            if files is None and path.parent != root / "changes":
                raise Malformed("put it directly in changes/")
            parse(path.name, path.read_text(encoding="utf-8"))
        except (Malformed, OSError, UnicodeDecodeError) as e:
            out.append(f"{path}: {e}")
    if files is None:
        text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
        found = UNRELEASED.search(text)
        count = len(items(found[1])) if found else 0
        allowed = 0 if re.search(r"^## \[\d", text, re.M) else OLD_ENTRIES
        if not found:
            out.append("CHANGELOG.md has no '## [Unreleased]' heading")
        elif count > allowed:
            out.append(f"CHANGELOG.md: unreleased entries added by hand: {count - allowed}. "
                       "Run: python3 tools/change_notes.py convert --base origin/main")
    return out


def notes_text(root=ROOT):
    """The notes as changelog groups, '' when there are none."""
    bad = problems(root)
    if bad:
        raise Malformed("\n".join(bad))
    groups = {}
    for path in note_files(root):
        kind, entry = parse(path.name, path.read_text(encoding="utf-8"))
        groups.setdefault(kind, []).append(entry)
    return "\n\n".join(f"### {k}\n\n" + "\n".join(groups[k]) for k in KINDS if k in groups)


def merged(root=ROOT, heading="## [Unreleased]"):
    """CHANGELOG.md with the notes in its unreleased section. They go before the first group there: entries above it have no group,
    and would join ours if ours came first."""
    text = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    notes = notes_text(root)
    found = UNRELEASED.search(text)
    body = found[1]
    at = re.search(r"^### ", body, re.M)
    loose, groups = (body[:at.start()], body[at.start():]) if at else (body, "")
    parts = [p.strip("\n") for p in (loose, notes, groups)]
    if heading != "## [Unreleased]" and not any(parts):
        raise Malformed("there is nothing unreleased")
    tail = text[found.end():]
    return text[:found.start()] + "\n\n".join([heading, *filter(None, parts)]) + "\n" + ("\n" + tail if tail else "")


def release(version, date, root=ROOT):
    if not re.fullmatch(r"\d+\.\d+\.\d+(?:-[0-9A-Za-z.]+)?", version):
        raise Malformed(f"{version!r} is not a version such as 0.3.0")
    if re.search(rf"^## \[{re.escape(version)}\]", (root / "CHANGELOG.md").read_text(encoding="utf-8"), re.M):
        raise Malformed(f"CHANGELOG.md already has {version}")
    date = datetime.date.fromisoformat(date) if date else datetime.date.today()
    text = merged(root, f"## [Unreleased]\n\n## [{version}] - {date}")
    log = root / "CHANGELOG.md"
    before, notes = log.read_bytes(), {path: path.read_bytes() for path in note_files(root)}
    try:
        log.write_text(text, encoding="utf-8")
        for path in notes:
            path.unlink()
    except OSError:                                    # all of it or nothing: half a release lists every entry twice
        log.write_bytes(before)
        for path, body in notes.items():
            if not path.exists():
                path.write_bytes(body)
        raise
    return len(notes)


ENTRY = re.compile(r"^- .*(?:\n[ \t]+\S.*)*", re.M)


def items(text):
    """The list entries of a changelog, in order, each with its wrapped lines."""
    return [m[0].rstrip() for m in ENTRY.finditer(text)]


def rewrite(text, was, now):
    """`was` as a whole entry becomes `now`; another entry that only begins the same stays. Without `now` its line goes too."""
    text = ENTRY.sub(lambda m: (now if now is not None else "\0") if m[0].rstrip() == was else m[0], text)
    return text.replace("\0\n", "").replace("\0", "")


def title(entry):
    bold = re.match(r"- \*\*(.+?)\*\*", entry)
    return bold[1] if bold else None


def split(base, ours):
    """(edited, dropped, added): entries of `base` that `ours` rewrote, as {old: new}, removed, and brought in."""
    before, after = items(base), items(ours)
    added = [i for i in after if i not in before]
    edited, dropped = {}, []
    for old in [i for i in before if i not in after]:
        same = [n for n in added if title(old) and title(n) == title(old)]
        close = same or [n for n in added if difflib.SequenceMatcher(None, old, n, autojunk=False).ratio() > 0.6]
        if close:
            edited[old] = max(close, key=lambda n: difflib.SequenceMatcher(None, old, n, autojunk=False).ratio())
            added.remove(edited[old])
        else:
            dropped.append(old)
    return edited, dropped, added


def guess_kind(entry):
    if re.search(r"(?i)^- (?:\*\*)?fixed\b|\bno longer\b|\bused to\b", entry):
        return "Fixed"
    return "Changed" if re.search(r"(?i)\b(?:faster|fewer|calmer|safer|sharper|now)\b", entry) else "Added"


def file_name(entry):
    """Named after the entry, not the branch: a stacked branch that converts its parent's entry too writes the same file."""
    words = re.findall(r"[a-z0-9]+", (title(entry) or entry).lower().replace("’", "").replace("'", ""))
    return "-".join(words[:7]) + ".md"


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True, encoding="utf-8").stdout


def convert(base, kind=None, root=ROOT):
    """Move the entries this branch added to CHANGELOG.md into notes, and put the rest of the file back. Returns what was done."""
    fork = git(root, "merge-base", "HEAD", base).strip()
    old = git(root, "show", f"{fork}:CHANGELOG.md")
    ours = (root / "CHANGELOG.md").read_text(encoding="utf-8")
    if re.search(r"^(?:<{7}|={7}|>{7})", ours, re.M):
        raise Malformed("CHANGELOG.md has conflict markers: abort the merge, convert, commit, then merge again")
    was, now = UNRELEASED.search(old), UNRELEASED.search(ours)
    if not was or not now:
        raise Malformed("CHANGELOG.md has no '## [Unreleased]' heading")
    before, after = ours[:now.start()], ours[now.end():]             # released sections are corrected in place and never become notes
    old, ours = was[0], now[0]
    edited, dropped, added = split(old, ours)
    said = []
    notes = {}
    for entry in added:
        name = file_name(entry)
        k = kind or guess_kind(entry)
        text = f"### {k}\n\n{entry}\n"
        path = root / "changes" / name
        if name in notes or path.exists() and path.read_text(encoding="utf-8") != text:
            raise Malformed(f"changes/{name} already exists and says something else")
        notes[name] = text
        said.append(f"changes/{name}: {k}" + ("" if kind else " (a guess: check it)"))
        try:
            parse(name, text)
        except Malformed as e:
            said.append(f"  fix this one: {e}")
    text = old
    for was, now in edited.items():
        text = rewrite(text, was, now)
        said.append(f"CHANGELOG.md: kept your edit of {was[:60]!r}")
    for was in dropped:
        text = rewrite(text, was, None)
        said.append(f"CHANGELOG.md: still removes {was[:60]!r}")
    kept = set(old.split("\n")) | {line for e in (*added, *edited.values()) for line in e.split("\n")}
    said += [f"left out, not part of an entry: {line[:80]!r}" for line in ours.split("\n") if line.strip() and line.rstrip() not in kept and line not in kept]
    for name, note in notes.items():
        (root / "changes").mkdir(exist_ok=True)
        (root / "changes" / name).write_text(note, encoding="utf-8")
    (root / "CHANGELOG.md").write_text(before + text + after, encoding="utf-8")
    return said


def main(argv=None, root=ROOT):
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="do", required=True)
    sub.add_parser("check").add_argument("files", nargs="*", type=Path)
    sub.add_parser("show")
    sub.add_parser("preview")
    c = sub.add_parser("convert")
    c.add_argument("--base", default="origin/main", help="the branch this one will merge into (default: origin/main)")
    c.add_argument("--kind", choices=KINDS, help="the heading for every note (default: a guess for each)")
    r = sub.add_parser("release")
    r.add_argument("version")
    r.add_argument("--date", help="YYYY-MM-DD (default: today)")
    a = p.parse_args(argv)
    try:
        if a.do == "check":
            bad = problems(root, a.files or None)
            if bad:
                raise Malformed("\n".join(bad))
            print("changes: all notes are well formed")
        elif a.do == "show":
            print(notes_text(root) or "No unreleased notes.")
        elif a.do == "preview":
            sys.stdout.write(merged(root))
        elif a.do == "convert":
            print("\n".join(convert(a.base, a.kind, root)) or "Nothing to convert.")
        else:
            print(f"CHANGELOG.md: {a.version}, {release(a.version, a.date, root)} notes moved in")
    except subprocess.CalledProcessError as e:
        sys.exit(f"changes: {e.stderr.strip()}")
    except ValueError as e:
        sys.exit(f"changes: {e}")


if __name__ == "__main__":
    main()
