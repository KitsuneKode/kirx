# kittymux close guard: kitty's close keys, but what is still running or not yet seen asks first (kittymux_closerule): the small card, or
# one line in its own pane title bar. A held key counts once (kittymux_held).
#   map ctrl+shift+w kitten close-kit.py window ctrl+shift+w          (kitty's close_window)
#   map ctrl+alt+q   kitten close-kit.py window ctrl+alt+q confirm    (close_window_with_confirmation: kitty's dialog for a running program stays)
#   map ctrl+shift+q kitten close-kit.py tab ctrl+shift+q             (close_tab)
# The `closeguard` switch off: every key does what kitty's own action does, without asking.
# A no-UI kitten: it runs inside kitty, reads the scanner's verdicts from the same process (as the pane title bar does), and closes the way
# kitty's own `close_window` / `close_tab` do when nothing is busy. The rules are in kittymux_closeguard (pure, unit-tested).
import os
import sys

from kittens.tui.handler import result_handler


def main(args):
    return ""


def _paths() -> None:
    here = os.path.dirname(os.path.realpath(_paths.__code__.co_filename))   # kitty runs a kitten without __file__
    for d in (os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.expanduser("~/.config/kitty"), here):
        if d and d not in sys.path:
            sys.path.insert(0, d)


def _states(windows) -> dict:
    import kittymux_closeguard
    return kittymux_closeguard.window_states(windows, closing=True)


def _held() -> bool:
    try:
        _paths()
        import kittymux_held
        return kittymux_held.held()
    except Exception:
        return False


def _can_ask_inline(boss, ids) -> bool:
    """The question shows on the tab's row in the bar, and on a pane title bar when kitty draws one with kittymux's hook. With neither on
    screen (bar hidden, title bars off) there is nowhere to ask in a line."""
    try:
        import kittymux_features
        import kittymux_pxbar
        for wid in ids:
            w = boss.window_id_map.get(int(wid))
            if w is None:
                continue
            tab = w.tabref()
            tm = tab.tab_manager_ref() if tab is not None else None
            if tm is not None and tm.tab_bar_should_be_visible and not kittymux_pxbar.rail(tm.os_window_id):
                return True
            if getattr(w, "_title_bar_screen", None) is not None and kittymux_features.enabled("panetitle"):
                return True
    except Exception:
        pass
    return False


def _rex_undoable_close_many(windows) -> None:
    """Snapshot prompt evidence in kitty, then check the actual jobs off the main thread."""
    try:
        by_server: dict[str | None, list[tuple[str, str]]] = {}
        states = _states(windows)
        for window in windows:
            state, agent = states.get(str(window.id), ("", ""))
            if not getattr(window, "at_prompt", False) or agent or state not in ("", "idle"):
                continue
            uv = getattr(window, "user_vars", None) or {}
            sid = str(uv.get("kittymux_rex_session") or "")
            bid = str(uv.get("kittymux_rex_block") or "")
            srv = str(uv.get("kittymux_rex_server") or "") or None
            if sid and bid and not uv.get("kittymux_rex_agent"):
                by_server.setdefault(srv, []).append((sid, bid))
        if not by_server:
            return
        import threading

        def _work():
            try:
                _paths()
                import kittymux_rexattach as RA
                import kittymux_rexclient as RC
                for srv, pairs in by_server.items():
                    try:
                        ctrl, resolved = RC.connect_client(srv, use_token=True)
                        closed_ok = 0
                        try:
                            for sid, bid in pairs:
                                try:
                                    if RC.close_idle_shell(ctrl, sid, bid):
                                        closed_ok += 1
                                except RA.ProtocolError:
                                    continue
                                except OSError:
                                    break
                            if closed_ok > 0:
                                RC.mark_undo_close(resolved, count=closed_ok)
                        finally:
                            ctrl.ws.close(graceful=(closed_ok == 0 and not RC.undo_close_available(resolved)))
                    except Exception:
                        pass
            except Exception:
                pass

        threading.Thread(target=_work, daemon=True).start()
    except Exception:
        pass


def _is_rex_pane(window) -> bool:
    uv = getattr(window, "user_vars", None) or {}
    return bool(uv.get("kittymux_rex_session") and uv.get("kittymux_rex_block"))


def _close(boss, what, window, tab, confirm=False, answered=False) -> None:
    """Close as kitty's own action would. `answered`: the user already said yes to our question, so kitty does not ask again."""
    if what == "tab" and tab is not None:
        wins = list(tab)
        local = [w for w in wins if not _is_rex_pane(w)]
        if len(local) == len(wins):
            if answered:
                import kittymux_undo
                kittymux_undo.close_tab(boss, tab)
            else:
                boss.close_tab(tab)
            return

        def finish(ok, *_):
            if ok:
                _rex_undoable_close_many([w for w in wins if _is_rex_pane(w)])
                boss.close_tab_no_confirm(tab)

        if local and not answered:
            # Apply kitty's threshold only to the panes that will actually stop.
            from kitty.fast_data_types import get_options
            threshold = get_options().confirm_os_window_close
            if isinstance(threshold, tuple):
                threshold = threshold[0]
            count = len(local)
            if threshold < 0:
                if hasattr(boss, "close_windows_with_confirmation_msg"):
                    _, count = boss.close_windows_with_confirmation_msg(local, window)
                else:
                    count = sum(w.has_running_program for w in local)
            if threshold and count >= abs(threshold):
                from kittymux_ask import Ask, describe, words
                said = words(describe(wins, tab.active_window))
                boss.confirm(Ask(f"Close this tab and stop {len(local)} local pane(s)?", *said, tab=tab.id), finish, window=window, title="Close tab?")
                return
        finish(True)
    elif _is_rex_pane(window):
        _rex_undoable_close_many([window])
        boss.mark_window_for_close(window)
    elif confirm and not answered:
        boss.close_window_with_confirmation()
    else:
        import kittymux_undo
        kittymux_undo.close_pane(boss, window)


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    what = args[1] if len(args) > 1 and args[1] in ("window", "tab") else "window"
    chord = args[2] if len(args) > 2 else ("ctrl+shift+q" if what == "tab" else "ctrl+shift+w")
    confirm = "confirm" in args[3:]
    window = boss.window_id_map.get(target_window_id) or boss.active_window
    if window is None or _held():
        return
    tab = window.tabref()
    try:
        _paths()
        import kittymux_closeguard as guard
        import kittymux_closerule as rule
        mode = rule.mode()
        if mode == "never":
            _close(boss, what, window, tab, confirm)
            return
        wins = list(tab) if (what == "tab" and tab is not None) else [window]
        states, busy = rule.check(wins, mode)
        target = tab.id if (what == "tab" and tab is not None) else window.id
        if guard.decide(what, target, busy) == "close":
            _close(boss, what, window, tab, confirm, answered=bool(busy) or what == "tab" and mode == "auto" and not rule.kittys_word(len(wins)))
            return
        import kittymux_ask
        if kittymux_ask.busy(boss, list(tab) if what == "tab" and tab is not None else [window], window, tab.id if what == "tab" and tab is not None else 0, states, busy, chord,
                             lambda: _close(boss, what, window, tab, answered=True)):
            guard.clear()
            return
        first = str(busy[0])
        state, who = states[first]
        line = guard.question(who, state, chord, what, len(busy) - 1)
        delay = kittymux_ask.deadline(boss, [tab]) if what == "tab" else kittymux_ask.deadline(boss, pane=window)
        if not _can_ask_inline(boss, busy):
            guard.clear()                        # no title bar to ask on: kitty's own confirmation is the honest fallback (kittymux_ask)
            from kittymux_ask import Ask
            plain = line.split(" · ")[0]
            title, _, doing = plain.partition("? ")
            boss.confirm(Ask(kittymux_ask.explain(plain, delay), title + "?", kittymux_ask.explain(doing.capitalize() + ".", delay)), lambda ok, *_: ok and _close(boss, what, window, tab, answered=True), window=window,
                         title="Close a busy agent?")
            return
        guard.set_text(f"{line} · {delay}" if delay else line, guard.short(chord))
        guard.refresh(boss, busy)
        import kittymux_timers
        kittymux_timers.add("kittymux_closeguard", "lapse", guard.CONFIRM_S + 0.05, False)   # the question lapses on its own
    except Exception:
        import traceback
        sys.stderr.write("kittymux close guard: " + traceback.format_exc())
        _close(boss, what, window, tab, confirm)  # never trap a close behind a bug
