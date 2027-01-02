"""JSON at the shell hook boundary. Never put input into executable code."""
import json
import sys


def field(data, *names):
    for name in names:
        value = data.get(name)
        if value is not None and value is not False:
            return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return ""


def main(mode):
    # Like the old jq | head path, use the first complete hook object.
    payload = sys.stdin.buffer.read().decode("utf-8-sig", "surrogateescape").lstrip()
    data, end = json.JSONDecoder().raw_decode(payload)
    payload[:end].encode()                 # only what follows it may be broken, as in the native helper
    if mode == "ending":
        if data.get("hook_event_name") == "SubagentStop" or any(field(data, key) for key in ("agent_id", "parent_session_id")):
            print("child")
        elif (status := field(data, "status", "stop_reason")) in ("cancelled", "canceled", "interrupted", "aborted"):
            print("cancelled")
        elif status in ("failed", "error"):
            print("error")
    else:
        print(field(data, mode, "last-assistant-message"))


if __name__ == "__main__":
    try:
        main(*sys.argv[1:])
    except (KeyError, ValueError, TypeError, AttributeError, RecursionError):
        sys.exit(1)
