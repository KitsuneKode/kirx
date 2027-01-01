"""Small, inert action index shared by both menus. Never open an action here."""
import json
import os
import re
import stat

NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,47}")
KEY = re.compile(r"(?:(?:ctrl|alt|super|shift)\+){1,4}(?:[a-z0-9]|f[1-9]|f1[0-2])")


def read(path, limit=512 * 1024):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as src:
        if not stat.S_ISREG(os.fstat(src.fileno()).st_mode):
            raise ValueError("use a regular file")
        data = src.read(limit + 1)
        if len(data) > limit:
            raise ValueError(f"reduce the file to {limit} bytes")
        return data


def index(state):
    """(the folder the menus belong to, its rows)."""
    got = json.loads(read(os.path.join(state, "actions.json")))
    return got["folder"], got["actions"]


def valid_name(name):
    return isinstance(name, str) and NAME.fullmatch(name) is not None


def items(state, tab=0):
    import kittymux_palette as P
    where = "tab-menu" if tab else "palette"
    try:
        _folder, rows = index(state)
        out = []
        for row in rows:
            name = row["name"]
            if not valid_name(name) or where not in row["where"]:
                continue
            why = row.get("reason", "")
            if not all(isinstance(s, str) and s.isprintable() for s in (row["title"], why, row.get("key", ""))):
                continue
            action = {} if why else dict(op="custom", name=name, tab=tab)
            it = P._item("Your actions", row["title"], right=why or ("" if tab else row.get("key", "")), action=action)
            if not tab:
                it["icon"] = "gear"
            out.append(dict(it, words=name, disabled=bool(why), extra=not tab))
        return out
    except (OSError, ValueError, TypeError, KeyError, AttributeError, RecursionError):
        return []


def search(card, state):
    # Like other extra rows these appear only in search. Opening the palette
    # without a query does no index I/O, regardless of folder count.
    if not card.cur.query.strip():
        return []
    if "custom" not in card.data:
        card.data["custom"] = items(state)
    return card.data["custom"]
