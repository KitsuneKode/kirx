"""Named Projects launch plans. Editable data and approval receipts live separately."""
from dataclasses import dataclass
import hashlib
from itertools import islice
import json
import os
from pathlib import Path
import re
import stat
import tempfile

import kittymux_launcher as launcher
import kittymux_projects as projects


def valid_name(name):
    return (isinstance(name, str) and bool(re.fullmatch("[A-Za-z0-9][A-Za-z0-9._-]{0,63}", name))
            and projects.valid_path("/" + name))


def names(state):
    folder = Path(state, "setups")
    if folder.is_symlink():
        return []
    try:
        with os.scandir(folder) as entries:
            return sorted(e.name[:-5] for e in islice(entries, projects.MAX_PROJECTS)
                          if e.name.endswith(".json") and valid_name(e.name[:-5]) and e.is_file(follow_symlinks=False))
    except OSError:
        return []


def _path(state, name):
    folder = Path(state, "setups")
    if not valid_name(name) or folder.is_symlink():
        raise ValueError("Use a short name with letters, digits, dot, dash or underscore")
    return folder / (name + ".json")


def _decode(raw):
    def unique(pairs):
        obj = dict(pairs)
        if len(obj) != len(pairs):
            raise ValueError
        return obj

    try:
        plan = json.loads(raw, object_pairs_hook=unique)
        prompts = {i: p.pop("prompt") for i, p in enumerate(plan["panes"]) if "prompt" in p}
        if not projects._valid_plan(plan, False):
            raise ValueError
        forms = launcher.load_prompt_forms(Path(__file__).resolve().parents[1] / "assets/agent-prompt.json")
        for i, prompt in prompts.items():
            argv = plan["panes"][i]["argv"]
            args = launcher.prompt_args(forms, os.path.basename(argv[0]), prompt)
            if not args or not prompt.isprintable() or prompt.startswith("@") or len(argv) != 1:
                raise ValueError
            argv.extend(args)
        return plan
    except (ValueError, TypeError, AttributeError, KeyError, IndexError, RecursionError) as e:
        raise ValueError("This setup is not valid. Each pane needs a folder that exists in full, one program without options and, for an agent, a one-line prompt. Fix the file, or save the tab again under another name") from e


@dataclass
class Review:
    plan: dict
    receipt: Path
    stamp: bytes

    @property
    def approved(self):
        try:
            with os.fdopen(os.open(self.receipt, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
                return stat.S_ISREG(os.fstat(f.fileno()).st_mode) and f.read(65) == self.stamp
        except OSError:
            return False

    def approve(self):
        with tempfile.NamedTemporaryFile(dir=self.receipt.parent, delete=False) as tmp:
            try:
                tmp.write(self.stamp)
                tmp.flush()
                os.replace(tmp.name, self.receipt)
            finally:
                Path(tmp.name).unlink(missing_ok=True)


def _review(state, name, raw):
    if len(raw) > projects.MAX_BYTES:
        raise ValueError(f"This setup is over {projects.MAX_BYTES // 1024} KB. Shorten it, or save the tab again under another name")
    plan = _decode(raw)
    stamp = hashlib.sha256(raw + b"\0" + json.dumps(plan).encode()).hexdigest().encode()
    return Review(plan, Path(state, "approved-setup-" + name), stamp)


def read(state, name):
    path = _path(state, name)
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        raise ValueError(f"No setup is called {name}. Save this tab as one with: kirx setup --save {name}") from None
    with os.fdopen(fd, "rb") as f:
        if not stat.S_ISREG(os.fstat(f.fileno()).st_mode):
            raise ValueError(f"{path} is not a file. Move it aside and save the setup again")
        return _review(state, name, f.read(projects.MAX_BYTES + 1))


def save(state, name, plan):
    path = _path(state, name)
    raw = (json.dumps(plan, ensure_ascii=False, indent=2) + "\n").encode()
    review = _review(state, name, raw)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Publish without overwriting another save, even when two kitties choose the same name.
    with tempfile.NamedTemporaryFile(dir=path.parent) as tmp:
        tmp.write(raw)
        tmp.flush()
        try:
            os.link(tmp.name, path)
        except FileExistsError:
            raise ValueError(f"Setup {name} already exists. Choose another name") from None
    review.approve()
    return path
