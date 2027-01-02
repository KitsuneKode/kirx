"""Opt-in MCP adapter. Confine files and sessions to this server's lifetime."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile


def enabled():
    return bool(os.environ.get("KIRX_MCP_APP_DIR"))


def restrict(req, root, fixture):
    if any(req.get(k) is not None for k in ("socket", "block", "session", "font", "crop")):
        raise ValueError("MCP captures use private sessions and the bundled font only")
    if req.get("unsafe") or req.get("ro") or req.get("out", ".") != ".":
        raise ValueError("MCP uses only the configured read-only fixture")
    if "argv" in req:
        name = req["argv"][0]
        if "/" in name or not shutil.which(name, path=os.defpath):
            raise ValueError("use a system command name")
        req["ro"] = str(fixture)
    if req.get("file") is not None:
        if not re.fullmatch(r"[a-zA-Z0-9_-][a-zA-Z0-9_.-]{0,95}", req["file"]):
            raise ValueError("use a simple filename")
        req["file"] = str(root / req["file"])
    if req["op"] == "fuzz":
        req["duration"] = min(req["duration"], 60)
        req["out"] = str(root)
    return req


class Workspace:
    def __init__(self):
        self.temp = tempfile.TemporaryDirectory(prefix="kx-mcp-")
        self.root = Path(self.temp.name)

    def invoke(self, argv):
        env = dict(TMPDIR=str(self.root), PATH=os.defpath, HOME=str(self.root),
                   REX_AUTOSTART="0", LANG="C.UTF-8")
        child = subprocess.run([sys.executable, "-I", __file__], env=env,
                               input=json.dumps([argv, str(self.root), os.environ["KIRX_MCP_APP_DIR"]]),
                               capture_output=True, text=True)
        data = json.loads(child.stdout)
        if "path" in data:
            data["path"] = Path(data["path"]).name
        if isinstance(data.get("faults"), dict):
            for fault in data["faults"].values():
                fault["file"] = Path(fault["file"]).name
        return data

    def close(self):
        try:
            for name in self.invoke(["list"])["apps"]:
                self.invoke(["close", "--name", name])
        finally:
            self.temp.cleanup()


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from kirx_app import cli
    from kittymux_rexattach import ProtocolError

    argv, root, fixture = json.load(sys.stdin)
    try:
        request = restrict(cli.parse(argv), Path(root), fixture)
        result = cli.execute(request)
    except (OSError, ValueError, ProtocolError) as exc:
        result = {"error": str(exc)}
    print(json.dumps(result))
