"""The Ideas pane: kitty's TUI loop, and the files and keys that change what it shows."""
from __future__ import annotations

import json
import os
from contextlib import suppress
from pathlib import Path

import kittymux_place
from kittymux_board import AGENTS, Ideas, Snapshot, Target, cells, draw, image, location, project, recovered, selection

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


def roster(path, pid, board):
    """The agents' panes, and apart from them their tabs' titles: a title or another kitty changing does not change where a paste can go."""
    import kittymux_tabsnap
    rows, titles, visible = [], {}, False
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
                visible = visible or (wid == board and bool(tab.get("active")))
                if agent in AGENTS and isinstance(wid, int):
                    title = tab.get("title")
                    # A tab with no explicit name follows its active pane, including Ideas itself.
                    titles[wid] = kittymux_place.clean(str((member.get("title") if title in (None, "", "Ideas") else title) or ""))
                    rows.append((wid, agent, tab.get("cwd")))
    return (tuple(rows), titles) if visible else (None, {})


def run():
    from kittens.tui.handler import Handler
    from kittens.tui.loop import Loop, MouseButton
    from kittens.tui.operations import MouseTracking
    from kitty.fast_data_types import wcswidth
    from kitty.key_encoding import EventType
    from kirx_cli.sockets import _own_kitty_socket, _run
    import kittymux_layout
    import kittymux_switches
    import kittymux_theme

    root = project(os.getcwd())
    state = kittymux_layout.state_dir()
    path = location(state, root)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    model = Ideas(path, Snapshot((), (), ()))
    sock, win = _own_kitty_socket(), os.environ["KITTY_WINDOW_ID"]
    kit = str(Path(__file__).with_name("board-kit.py"))

    def remote(*args):
        rc, value = _run(["kitty", "@", "--to", sock, *args]) if sock else (1, "")
        return "" if rc else value.strip()

    def request(action, *args):
        return remote("kitten", "--match", "id:" + win, kit, action, root, *args)

    class Pane(Handler):
        mouse_tracking = MouseTracking.buttons_only
        pending = last = discovery = previous = fd = folder = None
        hits = ()
        pixels = False
        unread = ""
        stale = False       # which agents or ideas a press means has changed, and that is not painted yet
        enter = False       # Enter is down

        def initialize(self):
            self.write("\033[?25l\033[?7l")     # no cursor, and a line too long is cut: one that wraps would move every row under it
            self.tabs = None
            self.follow()
            self.refresh()
            with suppress(OSError, ValueError):
                if left := recovered(path):
                    model.note = f"A save was cut short. Look for lost ideas in {left[-1]}"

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
                self.stale |= chosen != selection(model.snapshot, model.current)
                if self.unread:
                    model.note = self.unread = ""
            except ValueError as exc:
                model.note = self.unread = str(exc)

        def send(self, dest, *what):
            """Paste `what` and stay, or go there. A press means what was on screen, not what the panel learned about since."""
            word = "changed" if what and self.stale else request("put" if what else "go", json.dumps(dest), *map(str, what))
            if word == "gone":
                self.agents()
            model.answer(dest, word)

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
            current, titles = roster(tabs_path, os.getppid(), int(win))
            if current is not None and titles != model.titles:
                model.titles = titles
                self.schedule()
            if not force and (current is None or current == self.previous):
                if current is None:
                    self.previous = None
                return
            try:
                targets = tuple(Target(*t) for t in json.loads(request("targets")))
                self.previous = current
            except ValueError:
                self.previous = None
                targets = ()
                model.note = "Cannot read agent panes"
                self.schedule()
            if targets != model.targets:
                model.targets, model.button, self.stale = targets, -1, True
                self.schedule()

        def schedule(self):
            if self.pending is None:
                self.pending = self.asyncio_loop.call_later(1 / 60, self.paint)

        def paint(self):
            self.pending, self.stale = None, False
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
                        png, self.hits = draw(view, size.width, size.height, scale, self.pal)
                        out += "".join(image(png))
                        self.pixels = True
                except (ImportError, ValueError):
                    pass
            if not self.pixels:
                text, self.hits = cells(view, size.cols, size.rows, wcswidth)
                out += text
            self.write(out + "\033[?2026l")

        def action(self, key, index=None):
            if not model.editing and key in ("q", "escape"):
                self.quit_loop()
            elif not model.editing and key == "r":
                self.refresh()
            else:
                model.act(key, self.send, index)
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
            key, up = event.key.lower(), event.type == EventType.RELEASE
            if key in ("enter", "kp_enter", "m", "j"):      # with ctrl, m and j are Enter too
                self.enter = not up
            elif event.type == EventType.PRESS:             # only the last key pressed repeats
                self.enter = False
            if key == "g" and not model.editing:            # on the way up, so that a held g is not typed in the agent's pane
                if up:
                    self.action(key)
                return
            if up:
                return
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
                    if self.enter and model.offer and hit.key == "send":
                        model.note = "Press g to go there"          # a click while Enter is down would take its repeats along
                        self.schedule()
                    else:
                        self.action(hit.key, hit.index)
                    break

        def on_resize(self, new_size):
            self.screen_size = new_size
            self.schedule()

        def on_interrupt(self):
            self.quit_loop()

        def finalize(self):
            model.keep()
            for fd in (self.fd, self.tabs):
                if fd is not None:
                    self.asyncio_loop.remove_reader(fd)
                    os.close(fd)
            for timer in (self.discovery, self.pending):
                if timer:
                    timer.cancel()

    Loop().loop(Pane())
