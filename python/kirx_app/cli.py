"""Command line for private headless app sessions."""
import argparse
import json
import math
import os
from pathlib import Path
import signal
import sys

from . import session, screen, runtime, capture, media
from kittymux_rexattach import ProtocolError


def dimensions(value):
    try:
        x, y = map(int, value.lower().split("x"))
        if 1 <= x <= 500 and 1 <= y <= 200:
            return [x, y]
    except (ValueError, AttributeError):
        pass
    raise ValueError("expected COLSxROWS between 1x1 and 500x200")


def seconds(value):
    n = float(value.removesuffix("s"))
    if not math.isfinite(n) or not 0 < n <= 3600:
        raise ValueError("duration must be between 0 and 3600 seconds")
    return n


class Parser(argparse.ArgumentParser):
    def error(self, message):
        raise ValueError(message)


def parse(argv):
    p = Parser(prog="kirx app", description="Drive a sandboxed terminal app. Add --json to any action.",
               epilog="open, fuzz and replay require -- COMMAND [ARG ...]. Use --name NAME after the action.")
    split = argv.index("--") if "--" in argv else len(argv)
    args = [a for a in argv[:split] if a != "--json"]
    cmds = p.add_subparsers(dest="op", required=True)
    for op in ("open", "see", "press", "type", "paste", "click", "scroll", "size", "wait", "check",
               "shot", "record", "snapshot", "compare", "list", "close", "fuzz", "replay"):
        sub = cmds.add_parser(op, allow_abbrev=False)
        if op in ("open", "fuzz", "replay"):
            sub.add_argument("--ro", metavar="DIR", help="mount a fixture directory read-only at /work")
            sub.add_argument("--unsafe", action="store_true", help="disable bwrap, filesystem and network isolation")
            if op in ("fuzz", "replay"):
                sub.add_argument("--ready", metavar="TEXT", help="wait up to 10s for this text before each trial")
            if op != "replay":
                sub.add_argument("--size", default="100x30")
        if op not in ("list", "fuzz", "replay"):
            sub.add_argument("--name", default="default")
        if op == "see":
            sub.add_argument("--full", action="store_true")
            sub.add_argument("--colors", action="store_true", help="include Rex HTML styles")
        if op == "press":
            sub.add_argument("--time", action="store_true")
            sub.add_argument("keys", nargs="+")
        if op in ("type", "paste", "check"):
            sub.add_argument("text")
        if op in ("click", "scroll"):
            if op == "click":
                sub.add_argument("--text", dest="label")
            else:
                sub.add_argument("direction", choices=["up", "down"])
            sub.add_argument("position", nargs="*", type=int, metavar="N")
        if op == "size":
            sub.add_argument("dimensions", nargs="+")
        if op == "wait":
            mode = sub.add_mutually_exclusive_group()
            mode.add_argument("--idle", action="store_true")
            mode.add_argument("--gone", action="store_true")
            sub.add_argument("text", nargs="?")
            sub.add_argument("--timeout", default="10s")
        if op in ("shot", "compare", "record"):
            for flag in ("rows", "font", "block", "session", "socket"):
                sub.add_argument("--" + flag)
        if op == "compare":
            sub.add_argument("--crop")
        if op == "record":
            sub.add_argument("mode", choices=["start", "stop"])
            sub.add_argument("file", nargs="?")
        if op in ("snapshot", "shot", "compare", "replay"):
            sub.add_argument("file")
        if op == "fuzz":
            sub.add_argument("--forbid", metavar="KEY", action="append", default=[], help="skip a key (repeatable)")
            sub.add_argument("--seed", type=int, default=1)
            sub.add_argument("--for", dest="duration", default="60s")
            sub.add_argument("--out", default=".")
    if args and args[0] in ("open", "fuzz", "replay"):
        config = vars(p.parse_args(args))
        config["argv"] = argv[split+1:]
        if not config["argv"]:
            raise ValueError("supply -- COMMAND [ARG ...]")
        if "size" in config:
            config["size"] = dimensions(config["size"])
        if config["op"] == "fuzz":
            config["duration"] = seconds(config["duration"])
        return config
    req = vars(p.parse_args(args + argv[split:]))
    op = req["op"]
    if op in ("shot", "compare", "record"):
        capture.validate(req)
        if op == "shot" and not req["file"].endswith(".png"):
            raise ValueError("shot requires FILE.png")
        if op == "record" and req["file"] and not req["file"].endswith((".gif", ".cast")):
            raise ValueError("use record stop FILE.gif or FILE.cast")
        if op == "record" and req["mode"] == "start":
            if req["rows"] or req["font"]:
                raise ValueError("give the font and rows to record stop")

    if op == "press":
        req["step"] = [op, *req["keys"]]
    if op in ("type", "paste"):
        req["step"] = [op, req["text"]]
    if op in ("click", "scroll"):
        if not req["position"] and (op == "scroll" or req.get("label")):
            req["position"] = [1, 1]
        elif len(req["position"]) != 2 or req.get("label") is not None:
            raise ValueError("use X Y or --text LABEL")
        req["button"] = 0 if op == "click" else (64 if req["direction"] == "up" else 65)
    if op == "size":
        req["step"] = [op, *dimensions("x".join(req["dimensions"]))]
    if op == "wait":
        if bool(req["text"]) == req["idle"]:
            raise ValueError("wait TEXT, wait --gone TEXT or wait --idle")
        req["timeout"] = min(60, seconds(req["timeout"]))
    return req


def save(path, data):
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w") as f:
        json.dump(data, f, ensure_ascii=False)


def picture(name, req):
    observer = bool(req.get("block"))
    if observer:
        name = capture.observer_name(req)
    if req["op"] == "record":
        if req["file"]:
            req["file"] = str(Path(req["file"]).absolute())
        if observer and req["mode"] == "start":
            data = session.open_app(name, req)
        else:
            data = session.request(name, req)
    elif observer:
        with capture.observe(req) as term:
            data = {"frames": [capture.cells(term)]}
    else:
        data = session.request(name, {"op": "shot"})
    if "frames" in data:
        frames = data.pop("frames")
        if req["op"] == "record":
            req["file"] = data.pop("destination")
        data.update(media.export(req, frames))
        data["omits"] = "inline pictures"
    if observer:
        data["warning"] = capture.WARNING
    return data


def execute(req):
    op = req["op"]
    if op == "list":
        return {"apps": list(session.sessions())}
    if op in ("fuzz", "replay"):
        from . import fuzz
        runtime.supervise()
        return fuzz.run(req)
    name = req.pop("name")
    if name.startswith("_ro_"):
        raise ValueError("reserved capture name")
    if op in ("shot", "record") or (op == "compare" and req["file"].endswith(".png")):
        return picture(name, req)
    if op == "open":
        return session.open_app(name, req)
    data = session.request(name, req)
    if "frame" in data:
        frame = data.pop("frame")
        path = Path(req["file"])
        if op == "snapshot":
            save(path, frame)
            data["saved"] = True
        else:
            saved = json.loads(path.read_text())
            if not isinstance(saved, dict) or not all(isinstance(saved.get(k), list) for k in ("lines", "styles", "focus")):
                raise ValueError("invalid snapshot")
            boxes = screen.regions(saved) + screen.regions(frame)
            old, new = (screen.comparable(f, boxes) for f in (saved, frame))
            data.update(screen.diff(old, new, data["moving"]), matched=old == new)
            if boxes:
                data.update(pictures=frame.get("pictures", 0), placements=screen.regions(frame),
                            omits="inline pictures")
    return data


def render(data):
    if "changes" in data:
        yield from screen.display(data)
        for key in ("exit", "matched", "saved"):
            if key in data:
                yield f"{key} {data[key]}"
    elif "apps" in data:
        yield from data["apps"]
    elif "closed" in data:
        yield "closed"
    elif "error" in data:
        yield data["error"]
    else:
        yield json.dumps(data, ensure_ascii=False)


def main(argv):
    signal.signal(signal.SIGTERM, session.interrupt)
    req = {}
    try:
        req = parse(argv)
        data = execute(req.copy())
    except KeyboardInterrupt:
        if "name" in req and req["op"] != "open" and not req.get("block"):
            try:
                session.request(req["name"], {"op": "close"})
            except (OSError, ValueError):
                pass
        data = {"error": "interrupted"}
    except (ValueError, OSError, ProtocolError, RecursionError) as exc:
        data = {"error": str(exc)}
    if "--json" in argv[:argv.index("--") if "--" in argv else len(argv)]:
        print(json.dumps(data, ensure_ascii=False))
    else:
        print(*render(data), sep="\n")
    if "error" in data:
        return 2
    return int("exit" in data or data.get("matched") is False or bool(data.get("faults")))
