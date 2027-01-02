"""Acknowledge a tab or the Done section in place, without sending any input to an agent."""
import time


def mark_read(panes, *, done_only=False):
    """Acknowledge without a focus change. Only the completion we saw is read, never a later Stop."""
    import kittymux_scan as scan
    now = time.monotonic()
    changed = False
    for pane in panes:
        wid = str(pane)
        verdict = scan._RT.verdicts.get(wid, {})
        if verdict.get("state") == "done":
            book = scan._RT.book.setdefault(wid, {})
            book.update(unseen=False, ack_ts=book.get("done_status_ts", 0))
            book.pop("done_since", None)
            verdict.update(state="idle", why="marked as read", ts_state=now)
            changed = True
        elif done_only:
            continue
        for key in ("unread", "unread_here"):
            vars(scan._RT).get(key, set()).discard(wid)
        scan._ack_window(wid)
    if changed:
        scan._flush(now, force=True)
