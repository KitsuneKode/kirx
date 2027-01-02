"""Request card identity and text selection. Only display data changes, never the bound answer."""
from __future__ import annotations

import kittymux_agents
from kittymux_place import clean


def identity(event, doc):
    """Match the asking member within its own kitty. A tab title can belong to its focused sibling."""
    import kittymux_bartext
    import kittymux_features
    import kittymux_palette
    from kittymux_place import Facts
    if not isinstance(doc, dict):
        return event
    for osw in doc.get("windows") or ():
        if not isinstance(osw, dict) or str(osw.get("kitty_pid")) != str(event.get("pid")):
            continue
        for tab in osw.get("tabs") or ():
            if not isinstance(tab, dict):
                continue
            members = [m for m in tab.get("members") or () if isinstance(m, dict) and m.get("kind", "pane") == "pane"]
            for pane in members:
                if str(pane.get("window_id")) != str(event.get("w")):
                    continue
                project = clean(str(tab.get("project") or ""))
                agent = event.get("agent") or pane.get("agent") or ""
                raw = pane.get("full_title") or pane.get("title")
                if len(members) == 1:
                    raw = tab.get("title") or raw
                facts = Facts(project, "", "", "", tab.get("branch") or "") if project else None
                name, project, _ = kittymux_bartext.tab_name(str(raw or event.get("tab") or ""), tab.get("cwd") or "",
                                                              [[agent]], agent, facts, kittymux_features.enabled("titles"),
                                                              kittymux_palette.wide)
                return dict(event, tab=name, project=project, agent=agent)
    return event


def open_request(event, state_dir):
    import kittymux_tabsnap as tabs
    result = identity(event or {}, tabs._load(tabs.path_for(state_dir)))
    return dict(result, tab=clean(result.get("tab") or kittymux_agents.product_label(result.get("agent") or "") or "Agent"))


def selected(rows, anchor, cursor):
    """Recover the source, including hard line breaks and indentation, without the card's soft wraps."""
    (first, start), (last, end) = sorted((anchor, cursor))
    parts = []
    for i in range(first, last + 1):
        row = rows[i]
        if i > first and not row["continued"]:
            parts.append("\n")
        parts.append(row["title"][start if i == first else 0:end if i == last else None])
    return "".join(parts)


def select(ui, ev):
    """Dragging request text owns the release, even when the pointer crosses an answer button."""
    drag = getattr(ui, "request_drag", None)
    kind = ev.type.name
    if not drag and (kind != "PRESS" or ev.buttons != 1):
        return False
    at, i = ui._at(ev)
    if i < 0 or not ui.shown[i].get("mono"):
        if not drag:
            return False
        point = drag[1]
    else:
        edges = ui.shown[i].get("edges")
        if not edges:
            ui.request_drag = None
            return bool(drag)
        point = i, min(range(len(edges)), key=lambda j: abs(edges[j] - at[0]))
    if kind == "PRESS":
        ui.pressed = None
        drag = point, point
    if not drag or drag[0][0] >= len(ui.shown) or not ui.shown[drag[0][0]].get("mono"):
        ui.request_drag = None
        return True
    anchor = drag[0]
    ui.request_drag = None if kind == "RELEASE" else (anchor, point)
    (first, start), (last, end) = sorted((anchor, point))
    for n, row in enumerate(ui.shown):
        if not row.get("mono"):
            continue
        row["selection"] = ((start if n == first else 0, end if n == last else len(row["title"]))
                            if first <= n <= last else None)
    if kind == "RELEASE" and point != anchor:
        ui.cmd.write_to_clipboard(selected(ui.shown, anchor, point), use_primary=True)
    ui.redraw()
    return True


def room(ui) -> tuple:
    """(characters a request's line may take, rows the card has for it)."""
    if ui.px:
        import kittymux_cardpx as CP
        s = ui._scale()
        w, h = ui._pixel_room(s)
        return CP.mono_columns(w / s), CP.list_room(h / s, None if ui.fixed_top is None else ui.fixed_top / s)
    import kittymux_modal as M
    _x, _y, width, height = M.palette_rect(ui.screen_size.cols, ui.screen_size.rows, 999)
    return width - 4, height - M.PALETTE_CHROME_ROWS - 2
