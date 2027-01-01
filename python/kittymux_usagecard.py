"""Usage reader. Each instance belongs to one palette, including its pending frame."""
import os
import subprocess
import time

import kittymux_files
import kittymux_pages as PG
import kittymux_switches as SW
import kittymux_usagebridge
from kittymux_redraw import image_chunks

USAGE_FRESH_S = 60.0
USAGE_WAIT_S = 45.0
MAX_FRAME_GAP = 1/15  # a stalled reader should show the finished state immediately


class Usage:
    def __init__(self, card, state, root):
        self.card, self.state, self.root = card, state, root
        self.opened = self.motion = self.tick = None
        self.pointer = self.opening = self.slow = False
        self.tip = None
        self.pending = False

    def read(self):
        data = kittymux_files.read_json(os.path.join(self.state, "agent-usage.json"), {})
        return kittymux_usagebridge.shared(self.state, data)

    def reset(self, pointer):
        self.stop()
        self.pointer = self.opening = pointer
        self.slow = False
        self.tip = None

    def items(self, got):
        # Each rebuild gets a new reading. Animation patches use the rendered
        # rows directly, so their marker stays fixed without an idle timer.
        now = time.time()
        if self.opened is None:
            rows = PG.usage(got, now=now, opened=set())
            if not rows:
                return []
            self.opened = {rows[0]["agent"]} if self.card.px else {r["agent"] for r in rows}
        self.tip = None
        if self.motion and self.motion.bands:
            self.stop()
        return PG.usage(got, now=now, opened=self.opened)

    def hover(self, point, index):
        if not self.card.px:
            return
        from kittymux_usagepx import tip_at
        tip = None
        if point and 0 <= index < len(self.card.shown):
            top = next(y for y, _, i in self.card.hits if i == index)
            text = tip_at(self.card.shown[index], point[0], point[1]-top, self.card.rect[2], self.card._scale())
            if text:
                tip = index, text
        if tip != self.tip:
            self.stop()
            self.tip = tip
            self.card.redraw()

    def fold(self, name, pointer):
        closing = name in self.opened
        self.opened.symmetric_difference_update({name})
        self.card.moved = True
        self.pointer = pointer
        if closing:
            self.stop()
        else:
            self.animate(name)
        self.card._rebuild()

    def stop(self):
        if self.tick:
            self.tick.cancel()
        self.motion = self.tick = None
        self.pending = False

    def animate(self, name=""):
        self.stop()
        if not self.card.px or not self.pointer or self.slow or os.environ.get("REDUCE_MOTION", "").lower() in ("1", "true", "on", "yes"):
            return
        if "motion" in SW.IDS:
            import kittymux_motion
            if not SW.enabled("motion", self.state) or kittymux_motion.reduced():
                return
        from kittymux_usagepx import Animation
        self.motion = Animation(name)

    def frame(self):
        if self.opening and self.card.items:
            self.opening = False
            self.animate()
        elif self.motion and self.motion.bands:
            # A new layout or user action supersedes any outstanding animation.
            self.stop()
        return self.motion

    def presented(self):
        if self.motion and self.motion.bands:
            self.started = self.last_frame = time.monotonic()
            self.selected = self.card.cur.index
            self.tick = self.card.asyncio_loop.call_later(1/60, self.next_frame)
        else:
            self.stop()

    def next_frame(self):
        self.tick = None
        self.pending = True
        self.card.redraw()

    def patch(self):
        if not self.pending or not self.motion:
            return False
        if self.selected != self.card.cur.index or self.card.pressed is not None:
            self.stop()
            return False
        self.pending = False
        now = time.monotonic()
        self.slow = now - self.last_frame > MAX_FRAME_GAP
        self.last_frame = now
        # Edit the root frame of the existing transient image in device pixels.
        # The placement, bounds and hit bands never move during the fill.
        parts = []
        for x, y, png in self.motion.patches(float("inf") if self.slow else now-self.started):
            parts.extend(image_chunks(png, f"a=f,i=1,r=1,N=1,f=100,X=1,x={x},y={y},q=2", "a=f,q=2"))
        if parts:
            self.card.write("".join(parts))
        if self.motion.bands:
            self.tick = self.card.asyncio_loop.call_later(1/60, self.next_frame)
        else:
            self.stop()
        return True

    def collect(self) -> None:
        """Ask the collector for fresh numbers when the last ones are old, and show them when it is done."""
        try:
            old = time.time() - os.stat(os.path.join(self.state, "agent-usage.json")).st_mtime > USAGE_FRESH_S
        except OSError:
            old = True
        if old and not self.card.busy:
            self.card.busy = True

            def collect():
                try:
                    subprocess.run(["python3", str(self.root / "python/kittymux_usagecollect.py"), "--collect-only"], timeout=USAGE_WAIT_S, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ, KITTYMUX_HOME=str(self.root)))
                except (OSError, subprocess.SubprocessError):
                    pass
                return self.read()

            def got(data):
                self.card.data["usage"], self.card.busy = data, False
                if self.card.page == "usage":
                    self.stop()
                    previous = self.card.items
                    self.card._relist(self.card.shown[self.card.cur.index]["action"] if self.card.cur.index < len(self.card.shown) else None)
                    if not self.motion and PG.changed_values(previous, self.card.items):
                        self.animate(None)
                    self.card.draw_screen()
            self.card._bg(collect, got)
