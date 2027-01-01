"""The card's pages for one agent: what it asks, Allow and Deny, a reply, and turning answers from here on. What is possible comes from
kittymux_requests.offer, which the CLI and MCP use too; this module reads it beside the card and turns a pick into one call."""
from __future__ import annotations

import json
from pathlib import Path
import subprocess
import time

import kittymux_answer as answer
import kittymux_inbox
import kittymux_pages as PG
import kittymux_reply
import kittymux_requests as requests

POLL_S = 0.5
SETTLE_S = 0.6              # a request that only just replaced another on the card takes no answer yet: your Enter was for the one before
PAGES = ("request", "answers", "reply")


def _cli(card, *args, text=None, timeout=10):
    try:
        r = subprocess.run([str(card.root / "bin" / "kittymux"), *args], input=text, capture_output=True, text=True, timeout=timeout,
                           **({} if text is not None else {"stdin": subprocess.DEVNULL}))
        return r.returncode, r.stdout, r.stderr
    except (OSError, subprocess.SubprocessError):
        return 1, "", ""


def _hook_matters(offer, ev) -> bool:
    """Whether a missing hook can be why there is no Allow here: a permission waits now (the inbox or the screen says so), from an agent that has such a hook."""
    return not offer["request"] and bool(offer["menu"] or ev.get("kind") == "permission" and offer["state"] == "waiting") and offer["agent"] in requests.AGENTS


def _plan(card, key):
    try:
        plan = json.loads(_cli(card, "hooks", "--for", key, "--json")[1])
        return plan if isinstance(plan, dict) else None
    except ValueError:
        return None


def read(card, state_dir) -> None:
    """Read what this agent waits for, and keep it current while the page is open: a request ends when it is answered elsewhere."""
    ev = card.arg
    key = answer.event_key(ev)
    if card.data.get("about") != key:
        card.data.pop("request", None)
    card.data["about"] = key

    def again():
        if card.alive and card.page == "request" and card.arg is ev:
            card._bg(lambda: requests.offer(state_dir, key), got)

    def got(offer):
        if not (card.alive and card.page == "request" and card.arg is ev):
            return
        old = card.data.get("request") or {}
        ask = _hook_matters(offer, ev) and not old.get("asked")           # once, and not before the request is there: it can appear while the page is open
        new = {"offer": offer, "plan": old.get("plan"), "since": old.get("since", 0.0), "asked": ask or old.get("asked", False)}
        if _request_id(offer) != _request_id(old.get("offer")):
            new["since"] = time.monotonic() if old else 0.0
        if new != old:
            card.data["request"] = new
            card._rebuild()
        if ask:
            card._bg(lambda: _plan(card, key), planned)
        card.asyncio_loop.call_later(POLL_S, again)

    def planned(plan):
        if card.data.get("about") == key and "request" in card.data and plan:
            card.data["request"]["plan"] = plan
            if card.page == "request":
                card._rebuild()

    card._bg(lambda: requests.offer(state_dir, key) if key else {"agent": "", "request": None, "menu": "", "reply": "", "state": "", "question": ""}, got)


def _request_id(offer):
    return ((offer or {}).get("request") or {}).get("id") or (offer or {}).get("menu")


def items(card) -> list:
    got = card.data.get("request") or {}
    offer, plan = got.get("offer"), got.get("plan")
    if card.page == "answers":
        return PG.answers(plan, card.room[0]) if plan else []
    if card.page == "reply":
        return PG.reply(card.cur.query, card.room[0])
    return PG.request(card.arg, *card.room, offer, plan)


def title(card) -> str:
    agent = kittymux_reply.name(((card.data.get("request") or {}).get("offer") or {}).get("agent") or "")
    return {"answers": "Allow and deny from here", "reply": f"Reply to {agent}"}.get(card.page) or str((card.arg or {}).get("tab") or PG.PAGES["request"].title)


def choose(card, action, state_dir) -> bool:
    """Do one pick of these pages. False: not ours."""
    op, got = action.get("op"), card.data.get("request") or {}
    offer, key = got.get("offer") or {}, answer.event_key(card.arg) if card.page == "request" else card.data.get("about")
    if op == "answers":
        card.data["opened"] = time.monotonic()
        card._push("answers", card.arg)
    elif op == "reply":
        card._push("reply", card.arg)
    elif op == "answer":
        if card.busy or time.monotonic() - got.get("since", 0.0) < SETTLE_S:
            return True
        card.busy = True

        def done(sent):
            card.busy = False
            if sent:
                who = kittymux_reply.name(offer["agent"])
                _leave(card, f"Cancelled with Escape in {who}'s menu." if offer.get("menu") else
                       f"{'Allowed' if action['how'] == 'allow' else 'Denied'}. Sent to {who}'s permission hook.")
            else:
                card._say("Not sent. The request changed or ended.")
        card._bg(lambda: _submit(card, state_dir, key, action, offer), done)
    elif op == "hook":
        if card.busy or time.monotonic() - card.data.get("opened", 0.0) < SETTLE_S:      # an Enter held down is not a yes to a page just opened
            return True
        card.busy = True

        def changed(result):
            card.busy = False
            code, _out, err = result
            if code:
                card._say((err.strip().removeprefix("kirx hooks: ") or "Could not change the file")[:160])
                return
            card.data.pop("request", None)
            _leave(card, got["plan"]["starts"] if action["do"] == "--install" else "Not added. The card will not ask again.")
        card._bg(lambda: _cli(card, "hooks", "--for", key, action["do"], "--json"), changed)
    else:
        return False
    return True


def _submit(card, state_dir, key, action, offer) -> bool:
    ev = card.arg
    try:
        if offer.get("menu"):
            sent = _cli(card, "answer", key, action["how"], "--request-id", action["id"])[0] == 0
        else:
            sent = requests.submit(Path(state_dir) / "asks", key, action["how"], action["id"])
    except (OSError, ValueError, RecursionError, OverflowError):
        return False
    if sent and ev.get("id"):
        kittymux_inbox.ack(state_dir, time.time(), ids=[str(ev["id"])], wait=False)
    return sent


def _leave(card, note) -> None:
    card._pop()
    card._say(note)


def send(card) -> None:
    """Enter on the reply page: the words go in the agent's prompt, and the card closes onto that pane. What was not placed stays here to edit."""
    got, text = card.data.get("request") or {}, card.cur.query
    if card.busy:
        return
    if kittymux_reply.clean(text) is None:
        card._say(kittymux_reply.BAD_TEXT[:1].upper() + kittymux_reply.BAD_TEXT[1:])
        return
    card.busy, key, ev = True, card.data["about"], card.arg

    def placed(result):
        card.busy = False
        code, _out, err = result
        if code:
            card._say(err.strip().removeprefix("kirx answer: ")[:160] or "Nothing was typed")
            return
        pid, wid = key[1:].split(".")
        card.result = json.dumps({"op": "jump", "pid": int(pid), "w": wid, **({"ack": ev["id"]} if ev.get("id") else {})})
        card.quit_loop()
    card._bg(lambda: _cli(card, "answer", key, "text", "-", "--reply-id", got["offer"]["reply"] or "0" * 16, "--stay", text=text), placed)


def about(row) -> dict | None:
    """What Tab on an activity row opens: its inbox event, or the agent itself when nothing is unread."""
    if row.get("event"):
        return row["event"]
    action = row.get("action") or {}
    return {"pid": action["pid"], "w": action["w"], "agent": row.get("agent", ""), "tab": row.get("title", ""), "body": row.get("detail", "")} if action.get("op") == "jump" else None
