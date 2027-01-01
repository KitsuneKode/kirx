"""Usage reader. Each instance belongs to one palette, including its pending frame."""
import os
import subprocess
import time

import kittymux_files
import kittymux_pages as PG
import kittymux_switches as SW
import kittymux_usagebridge

USAGE_FRESH_S = 60.0
USAGE_WAIT_S = 45.0
MAX_FRAME_GAP = 1/15  # a stalled reader should show the finished state immediately


class Usage:
    def __init__(self, card, state, root):
        self.card, self.state, self.root = card, state, root
        self.opened = self.motion = self.tick = None
        self.pointer = self.opening = self.slow = False
        self.snapshot = self.sampled_at = None

    def read(self):
        data = kittymux_files.read_json(os.path.join(self.state, "agent-usage.json"), {})
        return kittymux_usagebridge.shared(self.state, data)

    def reset(self, pointer):
        self.stop()
        self.pointer = self.opening = pointer
        self.slow = False

    def items(self, got):
        # Time belongs to the reading. Clicking a row must not change the marker.
        if got is not self.snapshot:
            self.snapshot, self.sampled_at = got, time.time()
        if self.opened is None:
            rows = PG.usage(got, now=self.sampled_at, opened=set())
            if not rows:
                return []
            self.opened = {rows[0]["agent"]} if self.card.px else {r["agent"] for r in rows}
        opened = self.opened
        if self.motion and self.motion[2]:
            opened = opened | {self.motion[0]}
        return PG.usage(got, now=self.sampled_at, opened=opened)

    def fold(self, name, pointer):
        closing = name in self.opened
        self.opened.symmetric_difference_update({name})
        self.card.moved = True
        self.pointer = pointer
        self.animate(name, closing)
        self.card._rebuild()

    def stop(self):
        if self.tick:
            self.tick.cancel()
        self.motion = self.tick = None

    def animate(self, name="", closing=False):
        self.stop()
        if not self.card.px or not self.pointer or self.slow or os.environ.get("REDUCE_MOTION", "").lower() in ("1", "true", "on", "yes"):
            return
        if "motion" in SW.IDS:
            import kittymux_motion
            if not SW.enabled("motion", self.state) or kittymux_motion.reduced():
                return
        self.last_frame = time.monotonic()
        self.motion = name, self.last_frame, closing

    def frame(self):
        if self.opening and self.card.items:
            self.opening = False
            self.animate()
        if not self.motion:
            return
        import kittymux_usagepx as ux
        name, start, closing = self.motion
        now = time.monotonic()
        elapsed = now - start
        self.slow = now - self.last_frame > MAX_FRAME_GAP
        self.last_frame = now
        meters = sum(1 for r in self.card.items if r.get("usage") == "limit" and (not name or r.get("provider") == name))
        if not name:
            meters += sum(len(r["minis"]) for r in self.card.items if r.get("usage") == "provider" and not r["expanded"])
        duration = ux.ROLL if name is None else ux.CLOSE if closing else ux.fill_duration(meters)
        if self.slow or elapsed >= duration:
            self.stop()
            if closing:
                self.card._relist()
            return
        if not self.tick:
            def next_frame():
                self.tick = None
                self.card.redraw()  # coalesced behind pending output, never ahead of input
            self.tick = self.card.asyncio_loop.call_later(1/60, next_frame)
        return name, elapsed, closing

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
                    previous = self.card.items
                    self.card._relist(self.card.shown[self.card.cur.index]["action"] if self.card.cur.index < len(self.card.shown) else None)
                    if not self.motion and PG.changed_values(previous, self.card.items):
                        self.animate(None)
                    self.card.draw_screen()
            self.card._bg(collect, got)
