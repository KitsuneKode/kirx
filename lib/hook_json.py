"""JSON at the shell hook boundary. Never put input into executable code."""
import json
import sys


def field(data, *names):
    for name in names:
        value = data.get(name)
        if value is not None and value is not False:
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return ""


def main(mode, *args):
    if mode == "request":
        key, agent, tool, what, cwd, now, wait, nonce = args
        print(json.dumps(dict(version=2, id=nonce, key=key, agent=agent, tool=tool, what=what,
                              cwd=cwd, at=int(now), until=int(now) + int(wait))))
        return
    # Like the old jq | head path, use the first complete hook object.
    payload = sys.stdin.buffer.read().decode("utf-8-sig", "surrogateescape").lstrip()
    data, end = json.JSONDecoder().raw_decode(payload)
    payload[:end].encode()                 # only what follows it may be broken, as in the native helper
    if mode == "prompt":
        tool = data["tool_name"]
        item = data["tool_input"]
        if tool in ("Bash", "shell", "shell_command", "exec_command", "local_shell"):
            value = item["command"]
            if isinstance(value, list):
                value = " ".join(value)
        else:
            value = item.get("file_path") or item.get("notebook_path") or item.get("path")
        if all(isinstance(s, str) and s.isprintable() for s in (tool, value)):
            print(tool, value, sep="\n")
    elif mode == "ending":
        if data.get("hook_event_name") == "SubagentStop" or any(field(data, key) for key in ("agent_id", "parent_session_id")):
            print("child")
        elif (status := field(data, "status", "stop_reason")) in ("cancelled", "canceled", "interrupted", "aborted"):
            print("cancelled")
        elif status in ("failed", "error"):
            print("error")
    elif mode == "pid":
        print(data["pid"])
    else:
        print(field(data, mode, "last-assistant-message"))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
        sys.exit(1)
