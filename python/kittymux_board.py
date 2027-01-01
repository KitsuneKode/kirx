"""Local pane boards. Ideas owns its actions and data. The renderer and loop take rows and hits."""
from __future__ import annotations

import argparse
import base64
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
from dataclasses import dataclass, field
from typing import NamedTuple

import kittymux_place
from kittymux_board_send import AGENTS, Target, project
from kittymux_board_send import program as program, refusal as refusal, target as target, deliver as deliver

MAX_FILE = 1024 * 1024
MAX_PASTE = 32768
DONE = " <!-- done -->"
CHECK = re.compile(r"^- \[([ xX])\] (.*)$")
START = ("import sys,os;sys.path.insert(0,sys.argv[1]);from kittymux_board import run;"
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
    if not text.strip() or text.splitlines() != [text] or text != kittymux_place.clean_line(text) or text.rstrip().endswith(DONE):
        raise ValueError("Use one plain line per idea")
    return text.strip()


def read(path):
    try:
        with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as src:
            if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
                raise ValueError("Ideas must be a regular file")
            raw = src.read(MAX_FILE + 1)
    except FileNotFoundError:
        raw = b""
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


def change(path, action, index=0, text="", expected=None):
    """A stable side lock covers reread through replace. Never replay a displayed index after a reorder."""
    path.parent.mkdir(mode=0o700, exist_ok=True, parents=True)
    with os.fdopen(os.open(path.with_suffix(".lock"), os.O_WRONLY | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        old = read(path)
        if action != "add" and expected is not None and old != expected:
            raise ValueError("List changed. Review and try again")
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
        elif not 0 <= index < len(old.ideas):
            raise ValueError("Choose an idea by its list number")
        else:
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
        raw = b"".join(lines)
        if len(raw) > MAX_FILE:
            raise ValueError("Ideas file is full")
        # Only our private namespace, under the writer lock. A killed writer
        # cannot run its finally block.
        for orphan in path.parent.glob(".ideas.md.*.tmp"):
            if orphan.is_file():
                orphan.unlink(missing_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".ideas.md.", suffix=".tmp", delete=False) as tmp:
            try:
                tmp.write(raw)
                tmp.flush()
                os.replace(tmp.name, path)
            finally:
                Path(tmp.name).unlink(missing_ok=True)
        return read(path)


def selection(snapshot, current):
    items = snapshot.ideas
    chosen = [i for i in items if i.ticked and not i.done]
    if not chosen and 0 <= current < len(items) and not items[current].done:
        chosen.append(items[current])
    return chosen


def paste(snapshot, current=-1):
    items = [checked(i.text) for i in selection(snapshot, current)]
    body = (items[0] if len(items) == 1 else " ".join(f"{n}) {t}" for n, t in enumerate(items, 1))).encode()
    if len(body) > MAX_PASTE:
        raise ValueError("Select fewer ideas")
    return b"\033[200~" + body + b"\033[201~" if body else b""


def command(argv):
    from kirx_cli.common import STATE
    from kirx_cli.sockets import _own_kitty_socket, _run
    parser = argparse.ArgumentParser(prog="kirx board")
    parser.add_argument("board", choices=["ideas"])
    parser.add_argument("action", nargs="?", choices=["list", "add", "tick", "done"])
    parser.add_argument("value", nargs="?")
    parser.add_argument("--json", action="store_true")
    opt = parser.parse_args(argv)
    if opt.action is None:
        if opt.json:
            parser.error("choose list, add, tick or done")
        win, sock = os.environ.get("KITTY_WINDOW_ID", ""), _own_kitty_socket()
        if not win.isdecimal() or not sock:
            parser.error("open Ideas from a kirX pane")
        root = project(os.getcwd())
        kit = str(Path(__file__).with_name("board-kit.py"))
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
    except (ValueError, OSError) as exc:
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
COMPACT_HELP = "Space Tick  e Edit  d Delete  K/J Move"


class View(NamedTuple):
    send_to: str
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

    def reload(self):
        if self.editing:
            return
        old, i = self.snapshot.ideas, self.current
        self.snapshot = read(self.path)
        items = self.snapshot.ideas
        if self.note == "Cannot read Ideas":
            self.note = ""
        if 0 <= i < len(old):
            text = old[i].text
            occurrence = sum(item.text == text for item in old[:i])
            matches = [j for j, item in enumerate(items) if item.text == text]
            self.current = matches[occurrence] if occurrence < len(matches) else -1
        elif not old:
            self.current = 0
        if self.current < 0 or not selection(self.snapshot, self.current):
            self.button = -1

    def destinations(self):
        from collections import Counter
        labels = [(t.label(), self.titles.get(t.window, "")) for t in self.targets]
        counts = Counter(labels)
        agents = Counter(t.agent for t in self.targets)
        for t, (name, title) in zip(self.targets, labels):
            if counts[name, title] > 1:
                name += f" · {t.window}"
            key = AGENTS[t.agent][1] if agents[t.agent] == 1 else ""
            yield Row(name, key, icon=t.agent, detail=title)

    def view(self):
        items = self.snapshot.ideas
        selected = sum(i.ticked for i in items)
        # Figure spaces and tabular numerals keep the following word anchored.
        number = str(selected).rjust(len(str(len(items))), "\u2007")
        count = f"{number} selected" if selected else ""
        rows = tuple(Row(i.text, " ", "done" if i.done else "tick" if i.ticked else "box") for i in items)
        available = bool(selection(self.snapshot, self.current))
        buttons = tuple(self.destinations()) if available else ()
        send_to = ""
        if available:
            what = "this idea"
            if selected:
                what = f"{number} idea" + ("s" if selected > 1 else "")
            send_to = f"Send {what} to"
        help_text = HELP if items else "a Add    Esc Close"
        if self.button >= 0:
            help_text = "← → Agent    Enter Send    ↑ Ideas"
        if self.editing:
            help_text = "Enter Save    Esc Cancel    Ctrl+U Clear"
        return View(send_to, count, rows, self.current, buttons, self.button,
                    self.note or help_text, (self.draft + "│") if self.editing else "")

    def act(self, key, send, index=None):
        self.note = ""
        try:
            self._act(key, send, index)
        except (ValueError, OSError) as exc:
            self.note = kittymux_place.clean(str(exc))
            if str(exc).startswith("List changed"):
                editing, self.editing = self.editing, ""
                self.reload()
                if editing:
                    self.editing = "add"
                    self.note = "List changed. Enter saves draft as new"

    def _act(self, key, send, index):
        items = self.snapshot.ideas
        if self.editing:
            if key == "escape":
                self.editing = ""
                self.reload()
            elif key == "enter":
                self.snapshot = change(self.path, self.editing, self.current, self.draft, self.snapshot)
                if self.editing == "add":
                    self.current = len(self.snapshot.ideas) - 1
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
                return
            matches = ([self.targets[self.button]] if key == "enter" else
                       [a for a in self.targets if AGENTS[a.agent][1] == key])
            if len(matches) != 1:
                self.note = "Choose a pane with Tab" if matches else "No matching agent in this project"
            else:
                paste(self.snapshot, self.current)  # check the size before asking kitty to send
                self.note = send(matches[0], self.snapshot.revision(), self.current)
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
            self.editing = "add" if key == "a" else "edit"
            self.draft = "" if key == "a" else items[self.current].text
        elif items and self.current >= 0 and self.button < 0 and key in (" ", "d", "K", "J"):
            action = {" ": "tick", "d": "delete", "K": "up", "J": "down"}[key]
            before = self.snapshot
            self.snapshot = change(self.path, action, self.current, expected=before)
            if action == "delete":
                at = before.indices[self.current]
                self.deleted = (at, before.lines[at])
                self.note = "Deleted. u to undo"
            self.current = min(max(0, len(self.snapshot.ideas) - 1),
                               max(0, self.current + (key == "J") - (key == "K")))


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


def cells(view, cols, lines, width):
    """Cell fallback uses the same model, keys and action targets."""
    out, hits = [], []

    def row(label, key="", index=None):
        if key:
            hits.append(Hit(0, len(out), cols, 1, key, index))
        out.append(wrap(label, cols, width, 1)[0])

    footer = COMPACT_HELP if view.footer == HELP and width(HELP) > cols else view.footer
    notes = wrap(footer, cols, width, 1 if footer == COMPACT_HELP else 2)
    n = max(1, min(len(view.buttons), lines // 3)) if view.send_to else 0
    room = max(1, lines - n - 1 - len(notes) - bool(view.buttons) - bool(view.field))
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
    row(view.count.ljust(max(0, cols - len(right))) + right, "a")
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
        row(view.send_to)
        for i, btn in visible(view.buttons, view.button, n):
            prefix = "› " if i == view.button else "  "
            row(f"{prefix}{btn.label}  {btn.detail}  {btn.key}".rstrip(), "send", i)
    elif view.send_to:
        row(NO_AGENT, "r")
    out.extend(notes)
    return "\r\n".join(out[:lines]), hits


PAD, INSET, CHECKBOX, GAP, RADIUS = 16, 8, 14, 10, 10
BODY, META = 14, 12
ADD_WIDTH, LABEL, BUTTON, EDIT = 88, 26, 36, 38


def draw(view, width, height, scale, pal):
    import cairo
    import kittymux_cardpx as card
    import kittymux_paint as paint
    from kittymux_barpx import _faded

    surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
    pt = paint.Painter(cairo.Context(surface), scale, pal)
    hits = []
    w, h = width / scale, height / scale
    head, step, foot = card.HEAD_H, card.PALETTE_ROW_H, card.PALETTE_FOOT_H
    bold = paint.Pango.Weight.SEMIBOLD
    footer = COMPACT_HELP if view.footer == HELP and pt.text_w(HELP, META) > w-2*PAD else view.footer
    notes = wrap(footer, w-2*PAD, lambda text: pt.text_w(text, META))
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

    count = max(1, min(len(view.buttons), int((h - head - foot - LABEL - 2*step) / BUTTON), 4))
    if not view.send_to:
        count = 0
    base = h - foot - count * BUTTON - INSET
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
        pt.text(PAD, base-LABEL/2, view.send_to, META, pal.muted, weight=bold, tnum=True)
    elif view.send_to:
        _faded(pt, PAD, base+step/2, NO_AGENT, BODY, pal.muted, w-2*PAD)
        hit(PAD, base, w-2*PAD, step, "r")
    for pos, (i, btn) in enumerate(visible(view.buttons, view.button, count)):
        y = base + pos*BUTTON
        button(INSET, y, w-2*INSET, step, i == view.button)
        pt.tile(PAD, y+(step-paint.TILE_SIZE)/2, btn.icon)
        x = PAD + paint.TILE_SIZE + GAP
        x += pt.text(x, y+step/2, btn.label, BODY, pal.text, weight=bold, tnum=True) + GAP
        _faded(pt, x, y+step/2, btn.detail, BODY, pal.muted, w-x-PAD-3*GAP)
        pt.text(w-PAD-2*GAP, y+step/2, btn.key or "↵", META, pal.muted)
        hit(INSET, y, w-2*INSET, step, "send", i)
    rule(h-foot)
    for i, note in enumerate(notes):
        pt.text(PAD, h-foot/2 + (i - (len(notes)-1)/2) * (META+4), note, META, pal.muted)
    out = io.BytesIO()
    surface.write_to_png(out)
    return out.getvalue(), hits


def image(png):
    data = base64.b64encode(png).decode()
    head = "a=T,N=1,f=100,q=2,C=1,i=1,p=1,z=1"
    for offset in range(0, len(data), 4096):
        yield f"\033_G{head},m={int(offset+4096 < len(data))};{data[offset:offset+4096]}\033\\"
        head = "q=2"


def watch(path, mask):
    """No polling. Watch the checklist directory, but only the tabs inode in the busy state folder."""
    import ctypes
    libc = ctypes.CDLL(None)
    if hasattr(libc, "inotify_init1"):
        fd = libc.inotify_init1(os.O_NONBLOCK | os.O_CLOEXEC)
        if fd >= 0:
            if libc.inotify_add_watch(fd, os.fsencode(path), mask) >= 0:
                return fd
            os.close(fd)
    return None


def roster(path, pid, board, titles=None):
    """A title, activity or another kitty changing cannot change the list of destinations."""
    import kittymux_tabsnap
    rows = []
    visible = False
    for os_window in kittymux_tabsnap._read(path):
        if os_window.get("kitty_pid") != pid or not isinstance(os_window.get("tabs"), list):
            continue
        for tab in os_window["tabs"]:
            if not isinstance(tab, dict) or not isinstance(tab.get("members"), list):
                continue
            for member in tab["members"]:
                if not isinstance(member, dict):
                    continue
                wid, agent = member.get("window_id"), member.get("agent")
                if wid == board and tab.get("active"):
                    visible = True
                if agent in ("claude", "codex"):
                    if titles is not None and isinstance(wid, int):
                        title = tab.get("title")
                        # A tab with no explicit name follows its active pane, including Ideas itself.
                        if not title or title == "Ideas":
                            title = member.get("title")
                        titles[wid] = kittymux_place.clean(str(title or ""))
                    rows.append((wid, agent, tab.get("cwd")))
    return tuple(rows) if visible else None


def run():
    import kittymux_layout
    from kirx_cli.sockets import _own_kitty_socket, _run

    root = project(os.getcwd())
    state = kittymux_layout.state_dir()
    path = location(state, root)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    model = Ideas(path, Snapshot((), (), ()))
    sock = _own_kitty_socket()
    win = os.environ["KITTY_WINDOW_ID"]
    kit = str(Path(__file__).with_name("board-kit.py"))

    def remote(*args):
        if sock:
            rc, value = _run(["kitty", "@", "--to", sock, *args])
            if not rc:
                return value.strip()
        return ""

    def request(action, *args):
        return remote("kitten", "--match", "id:" + win, kit, action, root, *args)

    def send(dest, revision, current):
        return request("send", json.dumps(dest), revision, str(current)) or "Delivery unknown. Check the agent"

    mount(model, state, remote, win, request, send)


def mount(model, state, remote, win, request, send, picture=draw, text_view=cells):
    """A pane needs a model with view, reload and act. Both painters return the same kind of hit."""
    from kittens.tui.handler import Handler
    from kittens.tui.loop import Loop, MouseButton
    from kittens.tui.operations import MouseTracking
    from kitty.fast_data_types import wcswidth
    from kitty.key_encoding import EventType
    import kittymux_switches
    import kittymux_theme

    path = model.path

    class Pane(Handler):
        mouse_tracking = MouseTracking.buttons_only
        pending = last = discovery = previous = None
        hits = ()
        pixels = False

        def initialize(self):
            self.write("\033[?25l")
            self.tabs = None
            self.fd = watch(path.parent, 0x008 | 0x080 | 0x200)  # close-write, moved-to, delete
            if self.fd is not None:
                self.asyncio_loop.add_reader(self.fd, self.changed)
            self.refresh()

        def changed(self):
            changes = os.read(self.fd, 65536)
            if os.fsencode(path.name) + b"\0" in changes:
                try:
                    model.reload()
                except (OSError, ValueError):
                    model.note = "Cannot read Ideas"
                self.schedule()

        def on_kitty_cmd_response(self, response):
            if response.get("colors"):
                self.colors()
            if response.get("delivery"):
                model.note = response["delivery"]
            self.schedule()

        def colors(self):
            colors = remote("get-colors", "--match", "id:" + win)
            self.pal = kittymux_theme.from_colors(kittymux_theme.parse_kitty_colors(colors))

        def refresh(self):
            self.colors()
            model.button = -1
            model.note = ""
            self.agents()
            try:
                model.reload()
            except (OSError, ValueError):
                model.note = "Cannot read Ideas"
            self.schedule()

        def tabs_changed(self):
            if self.waiting_for_tabs and b"tabs.json\0" not in os.read(self.tabs, 65536):
                return
            self.asyncio_loop.remove_reader(self.tabs)
            os.close(self.tabs)
            self.tabs = None
            # Leave the inode unwatched during the burst. Re-arm on the latest
            # replacement before sampling, so continuous updates cannot starve us.
            self.discovery = self.asyncio_loop.call_later(1, self.agents, False)

        def agents(self, force=True):
            if self.discovery:
                self.discovery.cancel()
                self.discovery = None
            tabs_path = Path(state, "tabs.json")
            if self.tabs is None:
                self.tabs = watch(tabs_path, 0x400 | 0x800)  # replaced or moved
                self.waiting_for_tabs = self.tabs is None
                if self.waiting_for_tabs:  # board opened before the scanner's first publish
                    self.tabs = watch(tabs_path.parent, 0x080 | 0x100)
                    if self.tabs is not None and tabs_path.exists():
                        os.close(self.tabs)
                        self.tabs = watch(tabs_path, 0x400 | 0x800)
                        self.waiting_for_tabs = False
                if self.tabs is not None:
                    self.asyncio_loop.add_reader(self.tabs, self.tabs_changed)
            titles = {}
            current = roster(tabs_path, os.getppid(), int(win), titles)
            if current is not None and titles != model.titles:
                model.titles = titles
                self.schedule()
            if not force and (current is None or current == self.previous):
                if current is None:
                    self.previous = None
                return
            try:
                found = json.loads(request("targets"))
                targets = tuple(Target(*t) for t, _ in found)
                if current is None:
                    model.titles = {t[0]: title for t, title in found}
                self.previous = current
            except ValueError:
                self.previous = None
                targets = ()
                model.note = "Cannot read agent panes"
                self.schedule()
            if targets != model.targets:
                model.targets, model.button = targets, -1
                self.schedule()

        def schedule(self):
            if self.pending is None:
                self.pending = self.asyncio_loop.call_later(1 / 60, self.paint)

        def paint(self):
            self.pending = None
            size, view = self.screen_size, model.view()
            pictures = os.environ.get("KITTYMUX_NO_PIXELS") != "1" and kittymux_switches.enabled("pxbar", state)
            signature = (size, view, self.pal, pictures)
            if self.last == signature:
                return
            self.last = signature
            out = "\033[?2026h\033[H\033_Ga=d,d=A,q=2;\033\\\033[2J"
            self.pixels = False
            if pictures:
                try:
                    import kittymux_cardpx as card
                    scale = card.scale_for(size.cell_height)
                    if size.width >= 260*scale and size.height >= 240*scale:
                        png, self.hits = picture(view, size.width, size.height, scale, self.pal)
                        out += "".join(image(png))
                        self.pixels = True
                except (ImportError, ValueError):
                    pass
            if not self.pixels:
                text, self.hits = text_view(view, size.cols, size.rows, wcswidth)
                out += text
            self.write(out + "\033[?2026l")

        def action(self, key, index=None):
            if not model.editing and key in ("q", "escape"):
                self.quit_loop()
            elif not model.editing and key == "r":
                self.refresh()
            else:
                model.act(key, send, index)
                self.schedule()

        def on_text(self, text, in_bracketed_paste=False):
            if model.editing:
                model.draft += kittymux_place.clean_line(text)
                self.schedule()
            elif not in_bracketed_paste and len(text) == 1:
                self.action(text)

        def on_key(self, event):
            self.on_key_event(event)

        def on_key_event(self, event, in_bracketed_paste=False):
            if event.type == EventType.RELEASE:
                return
            key = event.key.lower()
            if event.type == EventType.REPEAT and not model.editing and key not in ("up", "down"):
                return
            if event.matches("ctrl+u"):
                self.action("clear")
            elif key in ("escape", "backspace", "enter", "tab", "up", "down", "left", "right"):
                self.action(key)
            elif event.text or (len(key) == 1 and not (event.mods & ~1)):
                self.on_text(event.text or (key.upper() if event.mods & 1 else key), in_bracketed_paste)

        def on_mouse_event(self, ev):
            if ev.type.name == "PRESS" and ev.buttons in (MouseButton.WHEEL_UP, MouseButton.WHEEL_DOWN):
                self.action("up" if ev.buttons == MouseButton.WHEEL_UP else "down")
            else:
                super().on_mouse_event(ev)

        def on_click(self, ev):
            if ev.buttons != MouseButton.LEFT or model.editing or self.pending:
                return
            point = (ev.pixel_x, ev.pixel_y) if self.pixels else (ev.cell_x, ev.cell_y)
            for hit in self.hits:
                if hit.contains(*point):
                    self.action(hit.key, hit.index)
                    break

        def on_resize(self, new_size):
            self.screen_size = new_size
            self.schedule()

        def on_interrupt(self):
            self.quit_loop()

        def finalize(self):
            for fd in (self.fd, self.tabs):
                if fd is not None:
                    self.asyncio_loop.remove_reader(fd)
                    os.close(fd)
            if self.discovery:
                self.discovery.cancel()
            if self.pending:
                self.pending.cancel()

    Loop().loop(Pane())
