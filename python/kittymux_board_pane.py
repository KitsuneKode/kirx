"""The Ideas pane: kitty's TUI loop, and the files and keys that change what it shows."""
from __future__ import annotations

import json
import os
import time
from pathlib import Path

import kittymux_place
from kittymux_board import Ideas, Snapshot, Target, cells, draw, image, location, project, selection

CHECKLIST = 0x008 | 0x080 | 0x100 | 0x200 | 0x400 | 0x800  # closed after writing, moved in, created, deleted, itself deleted or moved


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


def identity(folder):
    try:
        info = os.stat(folder)
        return info.st_dev, info.st_ino
    except OSError:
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

    mount(model, state, remote, win, request)


QUIET, HELD = .25, 1  # seconds without a key, and how long a key may take to start repeating
ANSWER = 2.5  # seconds kitty has to act on a press: less than the panel waits for its answer


def mount(model, state, remote, win, request, picture=draw, text_view=cells):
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
        pending = last = discovery = previous = fd = folder = settling = going = None
        hits = shown = ()
        pixels = False
        unread = ""
        unseen = False      # another program changed which ideas a press means, and that is not painted yet

        def initialize(self):
            self.write("\033[?25l\033[?7l")     # no cursor, and a line too long is cut: one that wraps would move every row under it
            self.tabs = None
            self.follow()
            self.refresh()

        def follow(self):
            """Watch the checklist's folder. While it is gone, watch the nearest one above, where it will come back."""
            while True:
                if self.fd is not None:
                    self.asyncio_loop.remove_reader(self.fd)
                    os.close(self.fd)
                folder = next(p for p in path.parents if p.is_dir())
                self.fd = watch(folder, CHECKLIST)
                if self.fd is not None:
                    self.asyncio_loop.add_reader(self.fd, self.changed)
                self.folder = identity(path.parent)
                if folder == next(p for p in path.parents if p.is_dir()):
                    return

        def changed(self):
            changes = os.read(self.fd, 65536)
            moved = self.folder is None or self.folder != identity(path.parent)
            if moved:
                self.follow()
            if moved or os.fsencode(path.name) + b"\0" in changes:
                self.reload()
                self.schedule()

        def reload(self):
            chosen = selection(model.snapshot, model.current)
            try:
                model.reload()
                self.unseen |= chosen != selection(model.snapshot, model.current)
                if self.unread:
                    model.note = self.unread = ""
            except ValueError as exc:
                model.note = self.unread = str(exc)

        # The paste goes at the press. Only the move to the agent waits, until the key is up and quiet: there, a held or
        # doubled Enter would send the text. Until then keys are the same press, and Escape or leaving the panel cancels the move.
        def put(self, dest, *what):
            # A press means the agent and the ideas that were on screen, not what the panel learned about since.
            word = ("gone" if what and dest not in self.shown else "changed" if what and self.unseen else
                    self.deliver("put", dest, *what))
            if word == "gone":
                self.agents()
            model.answer(dest, word)
            self.going = dest if word in ("put", "already", "look", "went") else None
            self.settle(HELD)

        def deliver(self, action, dest, *what):
            return request(action, json.dumps(dest), str(time.monotonic() + ANSWER), *map(str, what))

        def settle(self, delay):
            if self.settling:
                self.settling.cancel()
            self.settling = self.asyncio_loop.call_later(delay, self.settled)

        def settled(self):
            self.settling = None
            dest, self.going = self.going, None
            if dest and self.deliver("go", dest) == "closed":
                self.agents()
                model.answer(dest, "closed")
                self.schedule()

        def on_kitty_cmd_response(self, response):
            if response.get("colors"):
                self.colors()
            self.schedule()

        def colors(self):
            colors = remote("get-colors", "--match", "id:" + win)
            self.pal = kittymux_theme.from_colors(kittymux_theme.parse_kitty_colors(colors))

        def refresh(self):
            self.colors()
            model.button, model.note, model.offer = -1, "", None
            self.agents()
            self.reload()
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
            self.pending, self.shown, self.unseen = None, model.targets, False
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
            if not model.editing and not model.offer and key in ("q", "escape"):
                self.quit_loop()
            elif not model.editing and key == "r":
                self.refresh()
            else:
                model.act(key, self.put, index)
                self.schedule()

        def on_text(self, text, in_bracketed_paste=False):
            if self.settling:
                self.settle(QUIET)
            elif model.editing:
                model.draft += kittymux_place.clean_line(text)
                self.schedule()
            elif not in_bracketed_paste and len(text) == 1:
                self.action(text)

        def on_key(self, event):
            self.on_key_event(event)

        def on_key_event(self, event, in_bracketed_paste=False):
            if self.settling:
                if event.type == EventType.PRESS and event.key.lower() == "escape":
                    self.going = None
                self.settle(QUIET if event.type == EventType.RELEASE else HELD)
                return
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
            if self.settling:
                self.settle(QUIET)
            if ev.buttons != MouseButton.LEFT or model.editing or self.pending or self.settling:
                return
            point = (ev.pixel_x, ev.pixel_y) if self.pixels else (ev.cell_x, ev.cell_y)
            for hit in self.hits:
                if hit.contains(*point):
                    self.action(hit.key, hit.index)
                    if self.settling:       # a button is up already
                        self.settle(QUIET)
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
            for timer in (self.discovery, self.pending, self.settling):
                if timer:
                    timer.cancel()

    Loop().loop(Pane())
