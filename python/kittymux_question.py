"""One private exchange per script. Reuse the search card and its input loop."""
import json
from pathlib import Path
import re
import textwrap
import time

import kittymux_custom
import kittymux_pages as PG
import kittymux_palette as P


def dialog(base, state, ident):
    if not re.fullmatch(r"question-[a-z0-9_]{8}", ident):
        raise ValueError("invalid question")
    folder = Path(state) / ident
    request = json.loads(kittymux_custom.read(folder / "request"))
    kind = request["kind"]

    class Question(base):
        def _open(self, page, arg=None, **kwargs):
            self.data[page] = request
            self.asyncio_loop.call_later(max(0, request["until"] - time.monotonic()), self.quit_loop)
            self._rebuild()

        def _list(self):
            if kind == "approve":
                # Scrolling through the entire command is possible even on a
                # narrow card. Filtering must never hide part of the question.
                width = max(1, self._request_room()[0])
                lines = [part for s in request["lines"] for part in textwrap.wrap(s, width, break_on_hyphens=False)]
                return [P._item("", "Cancel", action={"choice": 0})] + [
                    dict(P._item("", line), mono=True) for line in lines
                ] + [P._item("", "Approve and run", action={"choice": 1})]
            if kind == "ask":
                # Keep the fixed question visible as the answer changes.
                return [dict(P._item("", request["title"], action={"choice": 0}), words=self.cur.query)]
            return [P._item("", label, action={"choice": i}) for i, label in enumerate(request["choices"])]

        def on_text(self, text, in_bracketed_paste=False):
            if kind != "approve":
                super().on_text(text, in_bracketed_paste)

        def _choose(self, index=None):
            i = self.cur.index if index is None else index
            if kind == "ask":
                self.answer = self.cur.query
            elif 0 <= i < len(self.shown) and self.shown[i]["action"]:
                self.answer = self.shown[i]["action"]["choice"]
            else:
                return
            self.quit_loop()

        def draw_screen(self):
            self._measure()
            hints = {"ask": "Type your answer", "pick": "Filter choices", "approve": "Review action"}
            page = PG.Page("", hints[kind])
            draw = self._draw_px if self.px else self._draw_cells
            draw(page, "Enter Choose    Esc Cancel" if kind == "pick" else "Enter Confirm    Esc Cancel", "No matches")
            self.flush()

        def finish(self):
            try:
                tmp = folder / "writing"
                tmp.write_text(json.dumps(getattr(self, "answer", None)))
                tmp.replace(folder / "answer")
            except OSError:
                pass  # the caller timed out or left

    return Question("question")
