"""What the vertical bar writes on a tab, as pure decisions (no kitty imports)."""
from __future__ import annotations

import os
import re
import shlex

import kittymux_agents
import kittymux_place
import kittymux_titles


_PROJECT_SEPS = (":", " - ", " — ", " · ")


def strip_project_suffix(title: str, project: str) -> str:
    """`nvim:kitsunesnipe` under the group kitsunesnipe reads `nvim`: the separator is found in the title as it is and the rest
    compared case-insensitively, never sliced by a lowercased length ("İ".lower() is two code points). Unchanged otherwise."""
    if not title or not project:
        return title
    for sep in _PROJECT_SEPS:
        i = title.rfind(sep)
        if i > 0 and title[i + len(sep):].casefold() == project.casefold():
            head = title[:i].strip()
            if head:
                return head
    return title


def display_title(title: str) -> str:
    """The title the bar draws for a tidied string. A bare `~` (the home folder) is Home."""
    return "Home" if (title or "").strip() == "~" else (title or "")


_GENERIC_TITLES = {"kitty", "zsh", "bash", "fish", "sh", "node"}
_EDITOR_NAMES = {"nvim", "vim", "vi", "hx", "helix", "micro"}
_APP_LABELS = {
    "claude": "Claude",
    "codex": "Codex",
    "nvim": "nvim",
    "vim": "vim",
    "hx": "hx",
    "helix": "hx",
    "lazygit": "lazygit",
    "git": "git",
    "ssh": "ssh",
    "python": "python",
    "python3": "python",
    "node": "node",
    "bun": "bun",
}


def _basename(value: str) -> str:
    return os.path.basename(value) or value


def _title_from_cmdline(cmdline: list[str]) -> str:
    """The program's label. A script this bar does not know shows as its runtime (`python app.py` is python)."""
    names = kittymux_agents.program_names(cmdline)
    return next((_APP_LABELS[n] for n in names if n in _APP_LABELS), names[-1] if names else "")


def _best_process_label(foreground: list[list[str]], last_cmd: str) -> str:
    labels = [_title_from_cmdline(cmdline) for cmdline in foreground]
    labels = [label for label in labels if label]

    # Editors and agent CLIs are the user-facing app, even when wrapped by trmw,
    # node, shell integration, or helper processes.
    for preferred in ("nvim", "vim", "hx", "Claude", "Codex"):
        if preferred in labels:
            return preferred

    if last_cmd:
        try:
            last_label = _title_from_cmdline(shlex.split(last_cmd))
            if last_label and last_label not in _GENERIC_TITLES:
                return last_label
        except ValueError:
            pass

    for label in labels:
        if label not in _GENERIC_TITLES:
            return label

    return labels[-1] if labels else ""


def _clean_visible_title(title: str) -> str:
    title = kittymux_place.clean(title)         # whatever the program in the window set: no control characters reach the screen
    if title.startswith("[") and "] " in title:
        title = title.split("] ", 1)[1]

    if title.startswith("!scratch"):
        return "scratch"

    title = kittymux_agents.strip_title_prefix(title)
    title = title.replace("$HOME", "~")
    if "/" in title:
        title = title.rstrip("/").split("/")[-1] or title
    return title


_APP_TITLES = frozenset(_APP_LABELS) | _EDITOR_NAMES


def agent_label(name: str) -> str:
    """An agent's name on a row: the bar's short label where it has one ("Claude"), else the product's own ("Antigravity")."""
    return _APP_LABELS.get(name) or kittymux_agents.product_label(name)


def project_name(facts) -> str:
    """A group's label: the project, or "home" for tabs in your home folder (a lone "~" reads as a glitch), "other" without a folder."""
    if not facts:
        return "other"
    return "home" if facts.project in ("~", "") else facts.project


def shown_title(raw, cwd, foreground, agent, facts, enabled, limit, cells, last_cmd=""):
    """Clean the full title before making a single cut at a word boundary."""
    title = _clean_visible_title(raw)
    process_label = _best_process_label(foreground, last_cmd)
    if agent and kittymux_agents.is_default_title(title, agent):
        title = ""        # only the agent's own product name ("Claude Code" on a freshly resumed session): nothing about THIS conversation

    if process_label in _EDITOR_NAMES and not title.startswith(process_label + " "):
        cwd_name = _basename(cwd.rstrip("/")) if cwd else ""
        title = f"{process_label}:{cwd_name}" if cwd_name else process_label
    elif process_label in {"Claude", "Codex"}:
        if not title or title.lower() in _GENERIC_TITLES:
            cwd_name = _basename(cwd.rstrip("/")) if cwd else ""
            title = f"{process_label}:{cwd_name}" if cwd_name else process_label
        elif not title.lower().startswith(process_label.lower()):
            title = f"{process_label}: {title}"
    elif title:
        # Stale title: names an app that no longer owns the foreground.
        head = re.split(r"[:\s]", title.strip(), maxsplit=1)[0].lower()
        if head in _APP_TITLES and process_label.lower() != head:
            if process_label and process_label not in _GENERIC_TITLES:
                title = process_label
            elif cwd:
                title = _basename(cwd.rstrip("/"))
    if not title or title.lower() in _GENERIC_TITLES:
        cwd_name = _basename(cwd.rstrip("/")) if cwd else ""
        if agent and process_label and cwd_name:
            title = f"{process_label}:{cwd_name}"          # the logo says which agent; the title says where (the draw strips the prefix)
        else:
            title = process_label or cwd_name or "~"

    if title.lower() in {"zsh", "bash", "fish", "sh"}:
        title = _basename(cwd.rstrip("/")) if cwd else "~"

    title = kittymux_agents.strip_agent_prefix(title, agent)
    if not enabled:
        return title if len(title) <= limit else title[:max(0, limit - 1)] + "…"
    clean = kittymux_titles.tidy(title, agent, facts.project if facts else "").text
    return kittymux_titles.shorten(clean or title, limit, cells)


FOOT_GLYPH = {"cup": "\uf0f4", "laptop": "\uf109", "battery": "\uf243"}


def draw_foot(screen, last, x, cols, bg, fg, fit) -> None:
    """The lines at the foot of the drawn sidebar (kittymux_awake), in cells: the glyph alone when the bar is narrow. They give
    way to the tabs, and have no click: the switch is in Settings."""
    import kittymux_awake
    lines = kittymux_awake.lines()
    if last + 1 + len(lines) >= screen.lines:
        return
    for y, line in enumerate(lines, screen.lines - len(lines)):
        screen.cursor.x, screen.cursor.y, screen.cursor.bg, screen.cursor.fg, screen.cursor.bold = x, y, bg, fg, False
        words = fit(line.text, cols - x - 3) if x > 1 else ""
        screen.draw(f"{FOOT_GLYPH[line.icon]} {words}".rstrip())


def unnamed_viewer(raw, foreground) -> bool:
    """A pane that shows a Rex block, titled with nothing but Rex's generated window label."""
    import kittymux_rex
    return (not raw or kittymux_rex.generated_window(raw)) and any(
        len(cmd) > i + 2 and _basename(cmd[i]) in ("kirx", "kittymux") and cmd[i + 1] == "rex" and cmd[i + 2] == "attach"
        for cmd in foreground for i in (0, 1))


def tab_name(raw, cwd, foreground, agent, facts, enabled, cells):
    """The same title, group and path for the sidebar and the palette."""
    project = project_name(facts)
    if unnamed_viewer(raw, foreground):
        # A viewer's command ends in a block id. Neither that id nor Rex's
        # generated window label names a task.
        return agent_label(agent) if agent else "shell", project, ""
    title = display_title(shown_title(raw, cwd, foreground, agent, facts, enabled, 80, cells))
    folder = os.path.basename(cwd.rstrip("/")) if cwd else ""
    path = ""
    redundant = not title or title == folder or (facts and title.casefold() == facts.project.casefold())
    if agent:
        if redundant or title == "Home":
            title = agent_label(agent)
    elif kittymux_agents.tool_in(foreground):
        if enabled:
            title = strip_project_suffix(strip_project_suffix(title, project), folder)
    else:
        if redundant or title in ("~", "Home"):
            title = next((_basename(c[0]).lstrip("-") for c in foreground if c), "") or "shell"
        if facts:
            path = "/".join(p for p in (facts.worktree, facts.inner) if p)
    return kittymux_place.clean(title), project, path
