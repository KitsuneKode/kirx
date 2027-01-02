"""Local pane boards. Ideas owns its actions and data. The renderer and loop take rows and hits."""
from __future__ import annotations

import argparse
import base64
import ctypes
import errno
import fcntl
import hashlib
import io
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile
import time
from contextlib import contextmanager, suppress
from dataclasses import dataclass, field
from typing import NamedTuple

import kittymux_place
from kittymux_board_send import AGENTS, Target, project
from kittymux_board_send import target as target

MAX_FILE = 1024 * 1024
MAX_PASTE = 32768
DONE = " <!-- done -->"
CHECK = re.compile(r"^- \[([ xX])\] (.*)$")
SPARE = "ideas-recovered-"
BEFORE = SPARE + "before-"      # the list as it was before a save, kept where nobody can tell whether it is still open
BAD_LOCK = "Its lock file is a link or not a file"
START = ("import sys,os;sys.path.insert(0,sys.argv[1]);from kittymux_board_pane import run;"
         "run();sys.stdout.flush();os._exit(0)")


def is_board(argv):
    return len(argv) == 5 and os.path.basename(argv[0]) == "kitty" and tuple(argv[1:3]) == ("+runpy", START) and argv[-1] == "ideas"


def location(state, root):
    return Path(state, "boards", hashlib.sha256(os.fsencode(root)).hexdigest(), "ideas.md")


class Idea(NamedTuple):
    text: str
    ticked: bool = False
    done: bool = False

    def line(self):
        return f"- [{'x' if self.ticked or self.done else ' '}] {self.text}" + (DONE if self.done else "")


@dataclass(frozen=True)
class Snapshot:
    lines: tuple[bytes, ...]
    indices: tuple[int, ...]
    ideas: tuple[Idea, ...]

    def revision(self):
        return hashlib.sha256(b"".join(self.lines)).hexdigest()


def checked(text):
    """The one gate before the file and before the paste: nothing in an idea can act as a key."""
    try:
        text.encode()
        plain = text.splitlines() == [text] and text == kittymux_place.clean_line(text)
    except UnicodeEncodeError:
        plain = False
    if not plain or not text.strip() or text.rstrip().endswith(DONE):
        raise ValueError("An idea must be one line of plain text")
    return text.strip()


def read(path):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
            if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
                raise ValueError("Ideas must be a regular file, not a folder or a link")
            raw = src.read(MAX_FILE + 1)
    except FileNotFoundError:
        raw = b""
    except OSError as exc:
        raise ValueError("Ideas must be a regular file, not a folder or a link" if exc.errno == errno.ELOOP else
                         "You cannot read this Ideas file" if isinstance(exc, PermissionError) else
                         "Could not read Ideas") from None
    if len(raw) > MAX_FILE:
        raise ValueError("Ideas file is too large")
    lines = tuple(io.BytesIO(raw))  # Only LF delimits a record. Retain every original byte.
    indices, items = [], []
    for i, line in enumerate(lines):
        try:
            if match := CHECK.fullmatch(line.removesuffix(ending(line)).decode()):
                value = match[2].rstrip(" ")
                done = value.endswith(DONE)
                items.append(Idea(checked(value.removesuffix(DONE)), match[1] != " " and not done, done))
                indices.append(i)
        except ValueError:  # malformed UTF-8 or an invalid idea is an opaque note
            continue
    return Snapshot(lines, tuple(indices), tuple(items))


def ending(line):
    return b"\r\n" if line.endswith(b"\r\n") else b"\n" if line.endswith(b"\n") else b""


class Changed(ValueError):
    pass


def follow(old, new, index):
    """Where the idea at `index` is now, by its text. None when it is gone or its twins are no longer the same number."""
    here = [[i for i, item in enumerate(s.ideas) if item.text == old.ideas[index].text] for s in (old, new)]
    return here[1][here[0].index(index)] if len(here[0]) == len(here[1]) else None


@contextmanager
def locked(path):
    """One kirX at a time. The lock goes with the process, also when that is killed. Never through a link, and nothing in it is touched."""
    try:
        fd = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.EISDIR):
            raise ValueError(BAD_LOCK) from None
        raise
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise ValueError(BAD_LOCK)
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        os.close(fd)


def swap(a, b):
    """The two files change places in one step that no other program fits into (Linux renameat2)."""
    call = getattr(ctypes.CDLL(None, use_errno=True), "renameat2", None)
    if call and not call(-100, os.fsencode(a), -100, os.fsencode(b), 2):
        return
    if call and ctypes.get_errno() not in (errno.ENOSYS, errno.EINVAL):
        raise OSError(ctypes.get_errno(), "")
    # No such step here (macOS, some network drives). Take what is there now, then put ours only where nothing is. Killed in between,
    # `b` is gone and `hold` is it: a name `recovered` finds.
    hold = f"{a}~"
    os.link(a, hold)            # a disk without hard links fails here, with nothing changed
    try:
        os.rename(b, hold)
    except OSError:
        os.unlink(hold)
        raise
    try:
        os.link(a, b)
    except OSError:             # an editor has saved meanwhile
        raise ValueError(f"Another program changed Ideas too. One version is in {os.path.basename(hold)}") from None
    os.replace(hold, a)


def settle(path, raw):
    """Whether the file is exactly `raw` and no program has it open to write more. Then it goes. Where the system cannot say who has it open,
    it stays beside the list, and only the newest five do."""
    if path.is_symlink():
        return False
    sure = True
    with path.open("rb") as f:
        try:
            fcntl.fcntl(f, fcntl.F_SETLEASE, fcntl.F_RDLCK)
        except (AttributeError, OSError) as exc:
            if getattr(exc, "errno", 0) == errno.EAGAIN:
                return False
            sure = False
        if f.read() != raw:
            return False
    if sure:
        path.unlink()
        return True
    path.rename(path.with_name(f"{BEFORE}{time.time_ns()}.md"))
    for old in sorted(path.parent.glob(BEFORE + "*"))[:-5]:
        old.unlink()
    return True


def replace(path, before, raw):
    """True when `raw` took the place of exactly `before`. The new file is whole before the two change places. What was really there is then in our
    hands: if it is not `before` it goes back. Only a version that was compared is deleted. A crash leaves one under the spare's name."""
    # Replacing a file needs only its folder. Ask for the file's own permission, and keep it.
    if not os.access(path, os.W_OK):
        raise PermissionError(errno.EACCES, "")
    fd, name = tempfile.mkstemp(prefix=SPARE, suffix=".md", dir=path.parent)
    spare = Path(name)
    try:
        with os.fdopen(fd, "wb") as out:
            out.write(raw)
            os.fchmod(out.fileno(), stat.S_IMODE(os.stat(path).st_mode))
        swap(spare, path)
    except OSError:
        spare.unlink()          # ours: nothing has changed places
        raise
    if settle(spare, before):
        return True
    with suppress(OSError):
        swap(spare, path)
        if settle(spare, raw):
            return False
    raise ValueError(f"Another program changed Ideas too. One version is in {spare.name}")


def beside(path, text):
    """A line that the list did not take, in a file of its own: `recovered` names it when Ideas opens next."""
    with suppress(OSError):
        fd, name = tempfile.mkstemp(prefix=SPARE, suffix=".md", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as out:
                out.write(text.encode(errors="replace") + b"\n")
        except OSError:
            os.unlink(name)
            raise


def recovered(path):
    """What a save that was killed left beside the file. Our lock says that no save is under way."""
    with locked(path.with_suffix(".lock")):
        return sorted(p.name for p in path.parent.glob(SPARE + "*") if not p.name.startswith(BEFORE))


def change(*args, **kwargs):
    try:
        return _change(*args, **kwargs)
    except OSError as exc:
        why = {errno.EACCES: "Ideas is read-only", errno.EPERM: "Ideas is read-only", errno.EROFS: "Ideas is read-only",
               errno.ENOSPC: "The disk is full", errno.EDQUOT: "The disk is full"}.get(exc.errno, "Could not save Ideas")
        raise ValueError(why + ". Nothing was saved") from None


def _change(path, action, index=0, text="", expected=None):
    """Our own lock keeps kirX writers apart. Another program does not know it: when one wrote meanwhile, make the same one change to its text."""
    path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with locked(path.with_suffix(".lock")):
        old = read(path)
        if action != "add" and expected is not None and old != expected:
            raise Changed("List changed. Review and try again")
        for _ in range(3):
            raw = changed(old, action, index, text)
            if len(raw) > MAX_FILE:
                raise ValueError("Ideas file is full")
            if not old.lines:
                path.touch(0o600)
            if replace(path, b"".join(old.lines), raw):
                return read(path)
            time.sleep(.05)
            new = read(path)
            if action not in ("add", "restore"):
                index = follow(old, new, index)
            if index is None:
                raise Changed("List changed. Review and try again")
            old = new
        raise ValueError("Another program is writing to Ideas. Nothing was saved")


def changed(old, action, index, text):
    """The file's bytes after one change. Lines kirX cannot read stay as they are."""
    lines = list(old.lines)
    if action in ("add", "restore"):
        sep = next((ending(line) for line in lines if ending(line)), b"\n")
        at = len(lines) if action == "add" else min(index, len(lines))
        record = Idea(checked(text)).line().encode() + sep if action == "add" else text
        if at and not ending(lines[at - 1]):
            lines[at - 1] += sep
        if at < len(lines) and not ending(record):
            record += sep
        lines.insert(at, record)
        return b"".join(lines)
    if not 0 <= index < len(old.ideas):
        raise ValueError("Choose an idea by its list number")
    item, at = old.ideas[index], old.indices[index]
    sep = ending(lines[at])
    if action == "delete":
        del lines[at]
    elif action in ("up", "down"):
        other = index + (1 if action == "down" else -1)
        if 0 <= other < len(old.ideas):
            to = old.indices[other]
            other_sep = ending(lines[to])
            lines[to], lines[at] = (lines[at].removesuffix(sep) + other_sep,
                                    lines[to].removesuffix(other_sep) + sep)
    elif action == "edit":
        lines[at] = item._replace(text=checked(text)).line().encode() + sep
    elif action == "tick":
        lines[at] = Idea(item.text, not item.ticked and not item.done).line().encode() + sep
    elif action == "done":
        lines[at] = Idea(item.text, done=True).line().encode() + sep
    else:
        raise ValueError("Unknown action")
    return b"".join(lines)


def selection(snapshot, current):
    items = snapshot.ideas
    chosen = [i for i in items if i.ticked and not i.done]
    if not chosen and 0 <= current < len(items) and not items[current].done:
        chosen.append(items[current])
    return chosen


def paste(snapshot, current=-1):
    items = [checked(i.text) for i in selection(snapshot, current)]
    if len(items) == 1 and (len(items[0]) < 2 or items[0].isdigit()):
        raise ValueError("Write a few words. One letter or a number could answer a menu")
    body = items[0] if len(items) == 1 else " ".join(f"{n}) {t}" for n, t in enumerate(items, 1))
    if len(body.encode()) > MAX_PASTE:
        raise ValueError("Tick fewer ideas")
    return body


def open_panel():
    """One process at a time looks for the panel and opens it."""
    from kirx_cli.common import STATE
    from kirx_cli.sockets import _own_kitty_socket, _run
    win, sock = os.environ.get("KITTY_WINDOW_ID", ""), _own_kitty_socket()
    if not win.isdecimal() or not sock:
        print("open Ideas from a kirX pane", file=sys.stderr)
        return 2
    root = project(os.getcwd())
    kit = str(Path(__file__).with_name("board-kit.py"))
    folder = location(STATE, root).parent
    folder.mkdir(mode=0o700, exist_ok=True, parents=True)
    with locked(folder / "open.lock"):
        rc, found = _run(["kitty", "@", "--to", sock, "kitten", "--match", "id:" + win, kit, "find", root])
        if rc:
            print("Could not check for an open Ideas pane", file=sys.stderr)
            return rc
        if found.strip().isdecimal():
            return _run(["kitty", "@", "--to", sock, "focus-window", "--match", "id:" + found.strip()])[0]
        label = kittymux_place.clean(os.path.basename(root)) or "/"
        rc, _ = _run(["kitty", "@", "--to", sock, "launch", "--match", "window_id:" + win, "--next-to", "id:" + win, "--location=vsplit",
                      "--keep-focus", "--cwd", os.getcwd(), "--title", "Ideas", "--env", "KITTYMUX_STATE=" + STATE,
                      "--var", "kittymux_ideas_project=" + label, "kitty", "+runpy", START, str(Path(__file__).parent), "ideas"])
        if rc:
            print("Could not open Ideas beside this pane", file=sys.stderr)
        return rc


def command(argv):
    from kirx_cli.common import STATE
    parser = argparse.ArgumentParser(prog="kirx board")
    parser.add_argument("board", choices=["ideas"])
    parser.add_argument("action", nargs="?", choices=["list", "add", "tick", "done"])
    parser.add_argument("value", nargs="?")
    parser.add_argument("--json", action="store_true")
    opt = parser.parse_args(argv)
    if opt.action is None:
        if opt.json:
            parser.error("choose list, add, tick or done")
        try:
            return open_panel()
        except ValueError as exc:
            print(f"Could not open Ideas. {exc}", file=sys.stderr)
            return 1
        except OSError:
            print("Could not open Ideas. kirX cannot write to its state folder", file=sys.stderr)
            return 1
    if (opt.action == "list") != (opt.value is None):
        parser.error("add takes text, tick and done take a number, list takes no arguments")
    path = location(STATE, project(os.getcwd()))
    try:
        if opt.action == "list":
            snapshot = read(path)
        elif opt.action == "add":
            snapshot = change(path, "add", text=opt.value)
        else:
            if not opt.value.isdecimal():
                parser.error("choose an idea by number")
            snapshot = change(path, opt.action, int(opt.value) - 1)
    except ValueError as exc:
        print(f"kirx board: {exc}", file=sys.stderr)
        return 1
    if opt.json:
        print(json.dumps(dict(path=str(path), ideas=[dict(number=i, **item._asdict())
                                                    for i, item in enumerate(snapshot.ideas, 1)])))
    else:
        for i, item in enumerate(snapshot.ideas, 1):
            print(i, item.line())
    return 0


class Row(NamedTuple):
    label: str
    key: str = ""
    mark: str = ""
    icon: str = ""
    detail: str = ""


NO_AGENT = "No agent is open in this project"
HELP = "↑↓ Select    Space Tick    e Edit    d Delete    K/J Move up/down"
# What kitty answered, in the panel's words: first the ones that change the agent's row, then the sentence under it.
PUT = "Put in {0}'s prompt"      # no other row is wider, and its width decides the layout, so that a row that changes its words stays where it is
ROWS = {"put": "In {0}'s prompt", "waiting": "{0} is asking you", "limited": "{0} is at its limit", "look": "{0} shows no prompt"}
SAYS = {"put": "Press Enter there to send", "went": "", "gone": "That {0} has closed",
        **dict.fromkeys(("waiting", "limited", "look"), "Nothing was pasted"),
        "changed": "The list changed. Nothing was pasted",
        "": "kitty did not answer. Look at {0}'s prompt before you try again"}


class View(NamedTuple):
    caption: str
    count: str
    rows: tuple[Row, ...]
    current: int
    buttons: tuple[Row, ...]
    button: int
    footer: str
    field: str = ""


@dataclass
class Ideas:
    path: Path
    snapshot: Snapshot
    targets: tuple[Target, ...] = ()
    current: int = 0
    button: int = -1
    editing: str = ""
    draft: str = ""
    note: str = ""
    titles: dict = field(default_factory=dict)
    deleted: tuple[int, bytes] | None = None
    lost: bool = False                  # the idea being edited is gone: the next Enter adds the draft
    offer: tuple[Target, str] | None = None     # what the last press did: this agent's row says so and offers to go there

    def reload(self):
        if self.editing:
            return
        before, i = self.snapshot, self.current
        old, chosen = before.ideas, selection(before, i)
        self.snapshot = read(self.path)
        items = self.snapshot.ideas
        if 0 <= i < len(old):
            at = follow(before, self.snapshot, i)
            self.current = -1 if at is None else at
        elif not old:
            self.current = 0
        now = selection(self.snapshot, self.current)
        if self.offer and now != chosen:        # what was sent is not what is chosen now
            self.offer, self.note = None, ""
        if self.current < 0 or not now:
            self.button = -1

    def destinations(self):
        from collections import Counter
        labels = [(t.label(), self.titles.get(t.window, "")) for t in self.targets]
        counts = Counter(labels)
        agents = Counter(t.agent for t in self.targets)
        for t, (name, title) in zip(self.targets, labels):
            if counts[name, title] > 1:
                title = f"{t.window} · {title}"
            key = AGENTS[t.agent][1] if agents[t.agent] == 1 else ""
            if self.offer and self.offer[0] == t:
                yield Row(ROWS[self.offer[1]].format(name), "g", icon=t.agent, detail="Go there")
                continue
            yield Row(PUT.format(name), key, icon=t.agent, detail=title)

    def view(self):
        items = self.snapshot.ideas
        selected = sum(i.ticked for i in items)
        # Figure spaces and tabular numerals keep the following word anchored.
        number = str(selected).rjust(len(str(len(items))), "\u2007")
        count = f"{number} selected" if selected else ""
        rows = tuple(Row(i.text, " ", "done" if i.done else "tick" if i.ticked else "box") for i in items)
        available = bool(selection(self.snapshot, self.current))
        buttons = tuple(self.destinations()) if available else ()
        caption = ""
        if available:
            caption = "This idea" if not selected else "The ticked idea" if selected == 1 else f"{number} ticked ideas on one line"
        help_text = HELP if items else "a Add    Esc Close"
        if self.button >= 0:
            help_text = "Enter Put in prompt    ← → Agent    ↑ Ideas"
        if self.editing:
            help_text = "Enter Save    Esc Cancel    Ctrl+U Clear"
        return View(caption, count, rows, self.current, buttons, self.button,
                    self.note or help_text, (self.draft + "│") if self.editing else "")

    def answer(self, dest, word):
        """What became of a press. The agent's row says it, and offers to go there, until the next key."""
        self.offer = (dest, word) if word in ROWS else None
        self.note = SAYS.get(word, SAYS[""]).format(dest.label())

    def act(self, key, send, index=None):
        """`send(dest, revision, index)` asks for a paste, `send(dest)` to go there. Only its own key or a click goes: a held key or a second
        Enter would otherwise be typed in the agent's pane, and send the text."""
        self.note, offer, self.offer = "", self.offer, None
        if offer and (key == "g" or (key == "send" and self.targets[index] == offer[0])):
            send(offer[0])
            return
        try:
            self._act(key, send, index, offer)
        except ValueError as exc:
            self.note = str(exc)
            if isinstance(exc, Changed):
                with suppress(ValueError):
                    self.reload()

    def save(self):
        """An edit follows its own idea through other writers' changes, so it never turns into a second copy."""
        while self.editing == "edit":
            latest = read(self.path)
            at = follow(self.snapshot, latest, self.current)
            if at is None and not self.lost:
                self.lost = True
                raise ValueError("That idea changed elsewhere. Enter adds yours as new")
            if at is None:
                break
            try:
                self.snapshot = change(self.path, "edit", at, self.draft, latest)
                self.current = self.find(self.draft.strip(), at)
                return
            except Changed:
                continue
        self.snapshot = change(self.path, "add", text=self.draft)
        self.current = len(self.snapshot.ideas) - 1

    def keep(self):
        """The panel ends with a line not saved yet. Only Esc throws it away."""
        items = self.snapshot.ideas
        if not self.editing or not self.draft.strip() or self.editing == "edit" and items[self.current].text == self.draft:
            return
        self.lost = True                    # when its idea is gone, it is added as a new one
        with suppress(ValueError, OSError):
            self.save()
            return
        with suppress(ValueError, OSError):     # a save can fail after the list was written
            if any(item.text == self.draft.strip() for item in read(self.path).ideas):
                return
        beside(self.path, self.draft)

    def find(self, text, at):
        """Where that idea is now: at `at`, unless another program's lines moved it."""
        items = self.snapshot.ideas
        if at < len(items) and items[at].text == text:
            return at
        return next((i for i, item in enumerate(items) if item.text == text), min(at, max(0, len(items) - 1)))

    def _act(self, key, send, index, offer):
        items = self.snapshot.ideas
        if self.editing:
            if key == "escape":
                self.editing = ""
                self.reload()
            elif key == "enter":
                self.save()
                self.editing = ""
            elif key == "backspace":
                self.draft = self.draft[:-1]
            elif key == "clear":
                self.draft = ""
            return
        if index is not None:
            if key == "send":
                self.button, key = index, "enter"
            else:
                self.current, self.button = index, -1
        if key in ("c", "x", "enter"):
            if not selection(self.snapshot, self.current):
                self.note = "Choose an unfinished idea" if items else "Press a to add an idea"
                return
            if key == "enter" and self.button < 0:
                if offer:
                    self.answer(*offer)
                return
            matches = ([self.targets[self.button]] if key == "enter" else
                       [a for a in self.targets if AGENTS[a.agent][1] == key])
            if len(matches) != 1:
                self.note = "Choose a pane with Tab" if matches else "No matching agent in this project"
            elif offer == (matches[0], "put"):      # the same press again
                self.answer(*offer)
            else:
                paste(self.snapshot, self.current)  # check the size before asking kitty
                send(matches[0], self.snapshot.revision(), self.current)
        elif key in ("left", "right", "tab") and self.targets and selection(self.snapshot, self.current):
            self.button = (self.button + (-1 if key == "left" else 1)) % len(self.targets)
        elif key == "up":
            if self.button >= 0:
                self.button -= 1
            else:
                self.current = max(0, self.current - 1)
        elif key == "down":
            if self.button >= 0 or self.current >= len(items) - 1:
                if selection(self.snapshot, self.current):
                    self.button = min(self.button + 1, len(self.targets) - 1)
            else:
                self.current += 1
        elif key == "u" and self.deleted:
            at, record = self.deleted
            self.snapshot = change(self.path, "restore", at, record)
            self.current = self.snapshot.indices.index(min(at, len(self.snapshot.lines) - 1))
            self.button, self.deleted = -1, None
            self.note = "Restored"
        elif key == "a" or (key == "e" and items and self.current >= 0 and self.button < 0):
            self.button = -1
            self.editing, self.lost = "add" if key == "a" else "edit", False
            self.draft = "" if key == "a" else items[self.current].text
        elif items and self.current >= 0 and self.button < 0 and key in (" ", "d", "K", "J"):
            action = {" ": "tick", "d": "delete", "K": "up", "J": "down"}[key]
            before = self.snapshot
            self.snapshot = change(self.path, action, self.current, expected=before)
            if action == "delete":
                at = before.indices[self.current]
                self.deleted = (at, before.lines[at])
                self.note = "Deleted. u to undo"
            to = min(max(0, len(self.snapshot.ideas) - 1), max(0, self.current + (key == "J") - (key == "K")))
            self.current = to if key == "d" else self.find(items[self.current].text, to)


class Hit(NamedTuple):
    x: int
    y: int
    width: int
    height: int
    key: str
    index: int | None = None

    def contains(self, x, y):
        return self.x <= x < self.x + self.width and self.y <= y < self.y + self.height


def visible(rows, at, room):
    start = min(max(0, at - room // 2), max(0, len(rows) - room))
    return enumerate(rows[start:start + room], start)


def position(view, room):
    return f"{view.current + 1}/{len(view.rows)}" if len(view.rows) > room and view.current >= 0 else ""


def wrap(text, limit, width, rows=2):
    """Prefer a word boundary, falling back to the longest prefix that fits."""
    result = []
    for i in range(rows):
        if width(text) <= limit:
            result.append(text)
            break
        more = i == rows - 1
        room = limit - (width("…") if more else 0)
        lo, hi = 0, len(text)
        while lo < hi:
            mid = (lo + hi + 1) // 2
            if width(text[:mid]) <= room:
                lo = mid
            else:
                hi = mid - 1
        at = text.rfind(" ", 0, lo + 1)
        if at <= 0 or more:
            at = lo
        result.append(text[:at] + ("…" if more else ""))
        text = text[at:].lstrip()
    return result


def footer(view, limit, width):
    """A narrow pane gets more rows, and a key wider than the pane wraps between words. No row is wider than `limit`. The list of keys sets the least
    height, so that a button stays where it is when a sentence takes the place of the keys."""
    def rows(text):
        keys = text.split("    ")
        if len(keys) == 1 or width(text) <= limit:
            return wrap(text, limit, width, 3)
        out = wrap(keys[0], limit, width)
        for key in keys[1:]:
            if width(out[-1] + "  " + key) <= limit:
                out[-1] += "  " + key
            else:
                out.extend(wrap(key, limit, width))
        return out
    notes = rows(view.footer)
    return notes + [""] * (len(rows(HELP)) - len(notes))


def cells(view, cols, lines, width):
    """Cell fallback uses the same model, keys and action targets."""
    out, hits = [], []

    def row(label, key="", index=None):
        if key:
            hits.append(Hit(0, len(out), cols, 1, key, index))
        out.append(wrap(label, cols, width, 1)[0])

    # The name of the action and its key come first. A title that has no room beside them gets its own row.
    beside = cols - max((width(PUT.format(AGENTS[b.icon][0])) for b in view.buttons), default=0) - 8
    tall = 1 if beside >= 12 else 2
    n = max(1, min(len(view.buttons), lines // 3 // tall)) if view.caption else 0
    # Count every row before any is given out. What does not fit here is left out: a screen that scrolls puts each click on the wrong row.
    notes = footer(view, cols, width)[:max(1, lines - n*tall - 3 - bool(view.field))]
    room = max(1, lines - n * (tall if view.buttons else 1) - 1 - len(notes) - bool(view.buttons) - bool(view.field))
    # Grow the viewport around the selection in physical rows. All lines
    # belonging to an idea have the same click target.
    showing = {}
    remaining = room
    current = max(0, view.current)
    for offset in range(room):
        for i in ([current] if not offset else [current + offset, current - offset]):
            if not remaining or not 0 <= i < len(view.rows):
                continue
            item = view.rows[i]
            prefix = "› " if i == view.current else "  "
            box = {"done": "✓ Done", "tick": "[x]", "box": "[ ]"}.get(item.mark, "")
            prefix += box + " "
            indent = width(prefix)
            parts = wrap(item.label, max(1, cols - indent), width, min(remaining, 3))
            showing[i] = [prefix + parts[0], *(" " * indent + part for part in parts[1:])]
            remaining -= len(parts)
    right = (position(view, len(showing)) + "  [a Add]").lstrip()
    if len(right) > cols:
        right = "[a Add]"
    count = view.count if width(view.count) + len(right) < cols else ""
    row(count.ljust(max(0, cols - len(right))) + right, "a")
    for i in sorted(showing):
        for part in showing[i]:
            row(part, view.rows[i].key, i)
    if not view.rows and not view.field:
        row("Press a to add your first idea", "a")
    if view.field:
        field = view.field
        if width(field) > cols:
            field = field[-cols:]
            while field and width("…" + field) > cols:
                field = field[1:]
            field = "…" + field
        row(field)
    if view.buttons:
        row(view.caption)
        for i, btn in visible(view.buttons, view.button, n):
            name = btn.label if 3 + width(btn.label) + width(btn.key) <= cols else AGENTS[btn.icon][0]
            label = ("› " if i == view.button else "  ") + name
            title = wrap(btn.detail, beside if tall == 1 else cols - 4, width, 1)[0]
            if tall == 1:
                label += "  " + title
            row(label + " " * (cols - 1 - width(label) - width(btn.key)) + btn.key, "send", i)
            if tall == 2:
                row("    " + title, "send", i)
    elif view.caption:
        row(NO_AGENT, "r")
    out.extend(notes)
    return "\r\n".join(out[:lines]), [h for h in hits if h.y < lines]


PAD, INSET, CHECKBOX, GAP, RADIUS = 16, 8, 14, 10, 10
BODY, META = 14, 12
ADD_WIDTH, LABEL, BUTTON, EDIT = 88, 26, 36, 38
TITLE_ROOM = 90


def draw(view, width, height, scale, pal):
    import kittymux_cardpx as card
    import kittymux_paint as paint
    from kittymux_barpx import _faded, _png

    surface = paint.Surface(width, height)
    pt = paint.Painter(paint.Canvas(surface), scale, pal)
    hits = []
    w, h = width / scale, height / scale
    head, step, foot = card.HEAD_H, card.PALETTE_ROW_H, card.PALETTE_FOOT_H
    bold = paint.SEMIBOLD
    notes = footer(view, w-2*PAD, lambda text: pt.text_w(text, META))
    beside = w - 2*PAD - paint.TILE_SIZE - 5*GAP - max((pt.text_w(PUT.format(AGENTS[b.icon][0]), BODY, weight=bold) for b in view.buttons), default=0)
    second = 0 if beside >= TITLE_ROOM else META + 4    # a title with no room beside the action gets its own line
    pitch, high = BUTTON + second, step + second
    foot += (len(notes) - 1) * (META + 4)

    def hit(x, y, wide, high, key, index=None):
        hits.append(Hit(*(round(v * scale) for v in (x, y, wide, high)), key, index))

    def rule(y):
        pt.fill_rrect(PAD, y, w - 2 * PAD, card.HAIRLINE_W, 0, pal.text, card.HAIRLINE_DARK_ALPHA)

    def button(x, y, wide, high, selected=False):
        # On light glass a solid surface is brighter than the terminal.
        # On dark glass kitty blends white alpha in linear light, washing out muted text.
        if pt.dark:
            pt.fill_rrect(x, y, wide, high, RADIUS, pal.surface_hi if selected else pal.surface)
        else:
            pt.fill_rrect(x, y, wide, high, RADIUS, pal.text, 0.13 if selected else 0.055)
        if selected:
            pt.stroke_rrect(x, y, wide, high, RADIUS, pal.muted, width=card.BORDER_W)

    count = max(1, min(len(view.buttons), int((h - head - foot - LABEL - 2*step) / pitch), 4))
    if not view.caption:
        count = 0
    base = h - foot - count * pitch - INSET
    bottom = base - (LABEL if view.buttons else 0) - (EDIT if view.field else 0)
    room = max(1, int((bottom - head - 2*INSET) / step))
    right = w - PAD - ADD_WIDTH
    pos = position(view, room)
    pos_x = right - PAD - pt.text_w(pos, META, tnum=True)
    if pos:
        pt.text(pos_x, head/2, pos, META, pal.muted, tnum=True)
    if view.count:
        _faded(pt, PAD, head/2, view.count, META, pal.muted, pos_x - PAD - GAP, tnum=True)
    button(right, (head-step)/2, ADD_WIDTH, step)
    pt.text(right + GAP, head/2, "+ Add", BODY, pal.text, weight=bold)
    pt.stroke_rrect(w-PAD-3*GAP, (head-2*GAP)/2, 2*GAP, 2*GAP, GAP/2, pal.faint, width=1)
    pt.text(w-PAD-2*GAP-3, head/2, "a", META, pal.muted)
    hit(right, (head-step)/2, ADD_WIDTH, step, "a")
    rule(head)
    y = head + INSET
    for i, item in visible(view.rows, view.current, room):
        mid = y + step/2
        if i == view.current:
            if pt.dark:
                pt.fill_rrect(INSET, y, w-2*INSET, step, RADIUS, pal.surface_hi)
            else:
                pt.fill_rrect(INSET, y, w-2*INSET, step, RADIUS, pal.text, 0.13)
        if item.mark == "tick":
            pt.fill_rrect(PAD, mid-CHECKBOX/2, CHECKBOX, CHECKBOX, CHECKBOX/4, pal.text)
            pt.text(PAD+1, mid, "✓", META, pal.bg, weight=bold)
        elif item.mark == "box":
            pt.stroke_rrect(PAD, mid-CHECKBOX/2, CHECKBOX, CHECKBOX, CHECKBOX/4, pal.faint, width=1)
        elif item.mark == "done":
            pt.text(PAD, mid, "✓", BODY, pal.ok)
            pt.text(w-PAD-3*GAP, mid, "Done", META, pal.muted)
        x = PAD + CHECKBOX + GAP
        _faded(pt, x, mid, item.label, BODY, pal.muted if item.mark == "done" else pal.text,
               w - x - PAD - (4*GAP if item.mark == "done" else 0))
        hit(INSET, y, w-2*INSET, step, item.key, i)
        y += step
    if not view.rows and not view.field:
        mid = (head + bottom) / 2
        message = "Press a to add your first idea"
        pt.text(max(PAD, (w-pt.text_w(message, BODY))/2), mid, message, BODY, pal.muted)
        hit(PAD, mid-step/2, w-2*PAD, step, "a")
    if view.field:
        button(INSET, bottom, w - 2*INSET, step, True)
        pt.text(PAD, bottom+step/2, view.field, BODY, pal.text, width=w-2*PAD, mid=True)
    if view.buttons:
        pt.text(PAD, base-LABEL/2, view.caption, META, pal.muted, weight=bold, tnum=True)
    elif view.caption:
        _faded(pt, PAD, base+step/2, NO_AGENT, BODY, pal.muted, w-2*PAD)
        hit(PAD, base, w-2*PAD, step, "r")
    for pos, (i, btn) in enumerate(visible(view.buttons, view.button, count)):
        y = base + pos*pitch
        mid = y + step/2
        button(INSET, y, w-2*INSET, high, i == view.button)
        pt.tile(PAD, y+(high-paint.TILE_SIZE)/2, btn.icon)
        x = PAD + paint.TILE_SIZE + GAP
        wide = pt.text(x, mid, btn.label, BODY, pal.text, weight=bold, tnum=True)
        if second:
            _faded(pt, x, mid + second, btn.detail, META, pal.muted, w-x-PAD-3*GAP)
        else:
            _faded(pt, x + wide + GAP, mid, btn.detail, BODY, pal.muted, w-x-wide-GAP-PAD-3*GAP)
        pt.text(w-PAD-2*GAP, y+high/2, btn.key or "↵", META, pal.muted)
        hit(INSET, y, w-2*INSET, high, "send", i)
    rule(h-foot)
    for i, note in enumerate(notes):
        pt.text(PAD, h-foot/2 + (i - (len(notes)-1)/2) * (META+4), note, META, pal.muted)
    return _png(surface), hits


def picture(view, size, pal):
    """The pane as (PNG, hits), or None when it is too small for one or nothing here can draw it: then it is text."""
    try:
        import kittymux_cardpx as card
    except (ImportError, ValueError):
        return None
    scale = card.scale_for(size.cell_height)
    if size.width < 260*scale or size.height < 240*scale:
        return None
    try:
        return draw(view, size.width, size.height, scale, pal)
    except card.dp.Error:
        return None


def image(png):
    data = base64.b64encode(png).decode()
    head = "a=T,N=1,f=100,q=2,C=1,i=1,p=1,z=1"
    for offset in range(0, len(data), 4096):
        yield f"\033_G{head},m={int(offset+4096 < len(data))};{data[offset:offset+4096]}\033\\"
        head = "q=2"
