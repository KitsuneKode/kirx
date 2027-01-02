import json
import os
from pathlib import Path
import re
import sys
import tempfile
import termios

import kittymux_layout
import kittymux_reply
import kittymux_requests

from . import HOME_DIR, inbox
from .sockets import _inbox_socket, _run

USAGE = ("usage: kirx answer KEY                      what this pane's agent waits for, and what you can do from here\n"
         "       kirx answer KEY allow [--request-id ID] [--dry-run]     asks you first, and only in a kitty pane\n"
         "       kirx answer KEY deny [--request-id ID] [--dry-run]\n"
         "       kirx answer KEY text WORDS… [--reply-id ID]      (- reads the words from stdin)")


def _say(why: str, rc: int = 3) -> int:
    print(f"kirx answer: {why}", file=sys.stderr)
    return rc


def put_in_prompt(key: str, agent: str, reply_id: str | None, text: str, stay: bool = False, sock: str | None = None) -> str:
    """Put words in that pane's empty prompt and show it (`stay`: do not). Never an Enter. '' when they are there, else why not (kittymux_reply.place).
    The one way any part of kirX types words for an agent. `sock`: that pane's kitty, when the caller has it already."""
    return _in_pane(key, sock, agent=agent, id=reply_id, text=text, stay=stay)


def cancel_menu(key: str, agent: str, menu_id: str) -> str:
    """Press Escape in that pane's menu while it shows the request `menu_id` names. '' when that was done, else why not (kittymux_reply.cancel)."""
    return _in_pane(key, agent=agent, id=menu_id)


def _in_pane(key: str, sock: str | None = None, **ask) -> str:
    """Run reply-kit.py in that pane's kitty, where the check and the keys are one step. What it types travels in a private file: a command line can be read by
    anyone with `ps`."""
    pid, wid = key[1:].split(".")
    sock = sock or _inbox_socket(pid)
    if sock is None:
        return "that kitty is no longer running (or has no control socket)"
    fd, path = tempfile.mkstemp(dir=kittymux_layout.state_dir(), prefix=".reply-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump({"window": int(wid), **ask}, f)
        rc, out = _run(["kitty", "@", "--to", sock, "kitten", "--match", f"id:{wid}", os.path.join(HOME_DIR, "python", "reply-kit.py"), path], 6)
    finally:
        try:
            os.unlink(path)
        except FileNotFoundError:
            pass
    try:
        got = json.loads(out) if rc == 0 else {}
    except ValueError:
        got = {}
    return "" if got.get("ok") is True else str(got.get("why") or "that pane is gone")


def reply(key: str, offer: dict, text: str, reply_id: str | None, dry: bool, stay: bool = False) -> int:
    """Always the agent's prompt, never an Enter. With `reply_id` only while that conversation is still the one you saw; without one you typed the pane's key
    yourself, and the words wait in front of you before anything is sent."""
    who = kittymux_reply.name(offer["agent"])
    if kittymux_reply.clean(text) is None:
        return _say("not placed. " + kittymux_reply.BAD_TEXT[:1].upper() + kittymux_reply.BAD_TEXT[1:] + ".", 2)
    if offer["request"]:
        why = f"{who} waits for an allow or a deny"
    elif reply_id and offer["reply"] != reply_id:
        why = "the conversation moved on since you saw it"
    elif not offer["reply"]:
        why = kittymux_reply.not_there(offer["agent"]) if offer["agent"] else "no agent there"
    elif dry:
        print(f"{who} is at its prompt. Nothing was typed.")
        return 0
    else:
        why = put_in_prompt(key, offer["agent"], offer["reply"], text, stay)
    pid, wid = key[1:].split(".")
    shown = not dry and not stay and inbox.inbox_jump({"pid": pid, "w": wid}) == 0
    if why:
        return _say(f"nothing was typed: {why}." + (" Its pane is open." if shown else ""))
    print(f"In {who}'s prompt. Press Enter to send.")
    return 0


def _show(key: str, offer: dict, as_json: bool) -> int:
    req = offer["request"]
    if as_json:
        print(json.dumps({"key": key, "agent": offer["agent"], "state": offer["state"], "reply_id": offer["reply"], "menu_id": offer["menu"],
                          "request": {k: req[k] for k in ("id", "agent", "tool", "what", "cwd", "until")} if req else None}))
        return 0
    if not offer["agent"]:
        return _say(f"no agent {key}", 1)
    if req:
        print(f"{kittymux_reply.name(req['agent'])} asks to:\n  {req['what']}\n  in {req['cwd']}\nkirx answer {key} allow|deny --request-id {req['id']}")
    elif offer["menu"]:
        print(f"{kittymux_reply.name(offer['agent'])} asks on its screen: {offer['question']}\nkirx answer {key} deny --request-id {offer['menu']}   (Escape: it cancels)\n"
              "Only its pane can allow it. kirx hooks --for " + key + " shows how to change that.")
    elif offer["reply"]:
        print(f"{kittymux_reply.name(offer['agent'])} is at its prompt.\nkirx answer {key} text WORDS… --reply-id {offer['reply']}")
    else:
        print("Nothing can be answered from here now. Open its pane.")
    return 0


def _confirm(key: str, decision: str, request_id: str, details: dict) -> bool:
    """Show this request at the terminal and ask. What was typed before the question does not count, and neither does a pipe: the yes is a key of yours."""
    print(f"{kittymux_reply.name(details['agent'])} asks to:\n  {details['what']}" + (f"\n  in {details['cwd']}" if details.get("cwd") else ""))
    return ask("", f"{decision.capitalize()} this?")


def ask(words: str, question: str) -> bool:
    """One question at this terminal. Only a yes typed after it counts."""
    if words:
        print(words)
    try:
        with open("/dev/tty", encoding="utf-8", errors="replace") as tty:
            termios.tcflush(tty, termios.TCIFLUSH)
            print(f"{question} [y/N] ", end="", flush=True)
            return tty.readline().strip().lower() in ("y", "yes")
    except (OSError, termios.error):
        return False


def _unnamed(key: str, why: str, dry: bool) -> int:
    """An answer that names no request is not sent; its pane opens instead."""
    pid, wid = key[1:].split(".")
    return _say(f"not sent. {why}" + (" Its pane is open." if not dry and inbox.inbox_jump({"pid": pid, "w": wid}) == 0 else ""))


def _deny_menu(key: str, offer: dict, request_id: str | None, dry: bool, stay: bool = False) -> int:
    """No hook holds this request: Deny is Escape in the menu that shows it, by its one-time id. It can cancel and never approve.
    When that menu cannot be told for sure, nothing is typed and its pane opens."""
    if request_id is None:
        if not (sys.stdin.isatty() or dry):
            return _unnamed(key, f"Name the request: --request-id {offer['menu']}.", dry)
        if not dry and not _confirm(key, "deny", offer["menu"], {"agent": offer["agent"], "what": offer["question"]}):
            return _say("not sent.")
    elif request_id != offer["menu"]:
        return _say("not sent. Another request is on screen now.")
    who = kittymux_reply.name(offer["agent"])
    why = "" if dry else cancel_menu(key, offer["agent"], offer["menu"])
    if why:
        pid, wid = key[1:].split(".")
        return _say(f"not sent: {why}." + (" Its pane is open." if not stay and inbox.inbox_jump({"pid": pid, "w": wid}) == 0 else ""))
    print("Request is on screen. Nothing sent." if dry else f"Cancelled with Escape in {who}'s menu. {who} stops there.")
    return 0


def answer_cmd(argv: list[str]) -> int:
    """Answer an agent from outside its pane. Allow (your typed yes in a kitty pane) and Deny go to the waiting permission hook; without one only Deny is left (Escape in the menu
    that shows that request). Words go in the agent's prompt, unsent.
    What is possible comes from kittymux_requests.offer, the same rule the card and MCP use."""
    dry, as_json, stay = "--dry-run" in argv, "--json" in argv, "--stay" in argv      # --stay: the card asks, and opens the pane itself once it is closed
    argv, ids = [a for a in argv if a not in ("--dry-run", "--json", "--stay")], {}
    for flag in ("--request-id", "--reply-id", "--expect", "--prompt-id"):
        if flag in argv:
            i = argv.index(flag)
            if i + 1 >= len(argv):
                return _say(f"{flag} needs a value", 2)
            ids[flag], argv = argv[i + 1], argv[:i] + argv[i + 2:]
    if not argv or not re.fullmatch(kittymux_requests.PANE, argv[0]) or any(not re.fullmatch(kittymux_requests.ID, ids.get(f, "0" * 16)) for f in ("--request-id", "--reply-id")):
        print(USAGE, file=sys.stderr)
        return 2
    key, how, words = argv[0], argv[1] if len(argv) > 1 else "", argv[2:]
    sdir = kittymux_layout.state_dir()
    if how in ("allow", "deny") and not words:
        rid, offer = ids.get("--request-id"), kittymux_requests.offer(sdir, key)
        if how == "deny" and offer["menu"]:
            return _deny_menu(key, offer, rid, dry, stay)
        held = offer["request"]
        if rid is None and (held is None or not (sys.stdin.isatty() or dry)):
            return _unnamed(key, f"Name the request: --request-id {held['id']}." if held else "No permission hook is waiting there.", dry)
        try:
            if held is None or rid not in (None, held["id"]):
                raise kittymux_requests.Stale
            if not dry and how == "allow":                # a tool that an agent runs can share its terminal, but not its keys and its screen
                why = kittymux_requests.nobody() or ("" if os.isatty(0) and os.isatty(1) else kittymux_requests.OUTSIDE)
                if why:
                    raise kittymux_requests.Refused(why)
            if not dry and (how == "allow" or rid is None) and not _confirm(key, how, held["id"], held):
                return _say("not sent.")
            kittymux_requests.submit(Path(sdir) / "asks", key, how, held, dry=dry)
        except kittymux_requests.Refused as e:
            return _say(f"not sent: {e}.")
        except (OSError, ValueError, RecursionError, OverflowError):
            return _say("not sent. Request changed, expired, already answered or unavailable.")
        print("Request is pending. Nothing sent." if dry else "Sent to the permission hook.")
        return 0
    offer = kittymux_requests.offer(sdir, key)
    if how == "text" and words:
        if old := ids.keys() & {"--expect", "--prompt-id"}:           # what an older kirX bound an answer to: not dropped in silence
            return _unnamed(key, f"{min(old)} is no longer checked. Name what you saw: --reply-id.", dry)
        text = sys.stdin.read(kittymux_reply.TEXT_MAX + 2) if words == ["-"] else " ".join(words)
        return reply(key, offer, text, ids.get("--reply-id"), dry, stay)
    if not how:
        return _show(key, offer, as_json)
    print(USAGE, file=sys.stderr)
    return 2
