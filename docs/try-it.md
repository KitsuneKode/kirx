# Trying the new features

Run `kirx palette` in a kirX window, or try the palette with `ctrl+alt+shift+space` inside the isolated demo.

## 1. The isolated demo

```sh
kirx demo          # an isolated window: its own config and state, your kitty.conf is never touched
```

It opens ten tabs. What to do in each:

| Tab | Try | You should see |
|---|---|---|
| **panes** (4 panes) | `ctrl+alt+e` | a digit drawn on every pane; press one and that pane takes focus |
| | `ctrl+alt+1` … `4` | focus jumps straight to pane N (same numbers as the overlay) |
| | `ctrl+alt+shift+y`, then a digit | swap the focused pane with that one |
| | `ctrl+alt+d` | the focused pane becomes its own tab |
| | `ctrl+alt+shift+c`, then drag a pane's title bar onto the bar | the split moves into that tab (or onto empty space → its own tab); press the key again to hide titles |
| **file-refs** | `ctrl+shift+click` on `src/app.py:42:7` | your editor opens at line 42 (`$VISUAL`/`$EDITOR`); a made-up path opens nothing |
| **scrollback** (500 lines) | `ctrl+alt+PgUp` / `PgDn` | the view moves a page back / forward |
| | `ctrl+alt+Home` / `End` | oldest output / back to the live screen |
| | `ctrl+alt+[` / `]` | jump between shell prompts |
| **claude / codex / antigravity / droid / review** | look at the sidebar | a coloured dot: needs you, with its question; three small dots: working; a green tick: finished; a red exclamation mark: failed |
| any | `ctrl+alt+/` | every key: **just type** to search (`pane`, `scroll`, `agent`…); **one** `esc`, or the same key again, closes |
| any | `ctrl+alt+g` | Activity: every agent, what needs you first; `Tab` shows a whole request |
| any | `ctrl+alt+shift+space` | search for anything: tabs, agents, actions, settings |
| any | `ctrl+alt+b` | the sidebar goes, and comes back |

The bar itself:

- **Resize:** drag the bar's right edge. Try a fast flick and stop: the edge must land exactly under the pointer, not trail behind it. Drag with the pointer far outside the bar too — it stays captured.
- **Divider:** one quiet hairline. It takes the accent while you drag it.
- **Clicks:** a click on a tab activates it even if your hand drifts up to ~14 px or you hold the button up to 1.5 s (kitty alone needs < 5 px and 0.5 s). A middle-click closes a tab by the same rule as the cross: a busy agent or program asks first. Double-click a tab to rename it (kitty's own).
- **Collapse:** click the left button in the header for the slim rail; click the rail's top to open it again. `ctrl+alt+backslash` goes wide, slim, hidden.
- **What you can do with a tab:** right-click it.
- **Cursor:** in a tab with **split panes** (the `panes` tab) hover the divider — it is kitty's native resize arrow, and the drag is kitty's own. In a single-pane tab kitty does not hit-test borders, so the cursor stays a hand there (over the bar kitty always shows a hand); the bar's last column is the grab zone.

From a shell pane **inside the demo** (so the commands target the demo, not your real kitty):

```sh
kirx screenshot            # → ~/Pictures/kittymux-<time>.png (mode 0600)
kirx layout pick           # fzf list of bar layouts
kirx doctor                # install check, incl. window-manager key conflicts
kirx explain               # why each agent pane is in its state, and every recent decision (incl. notifications held back, and why)
```

Close the window and the demo is gone.

## 2. Your real kitties

Your running kitties keep the binary they started with. For example, after an update from 0.49.1 to 0.49.2, a running 0.49.1 process cannot use the newer options until you restart it.

| Feature | In a running (old-binary) kitty | After you restart it |
|---|---|---|
| No false "finished" notifications, answered-permission fix | works (the scanner reloaded) | works |
| `ctrl+alt+e`, `ctrl+alt+1..9`, scroll keys, keymap overlay | works (keys are re-read on reload) | works |
| Bar resize catching up with the pointer, the divider, the header | works (modules reload) | works |
| `kirx` on your PATH | works | works |
| Clickable `file:line`, `kirx screenshot` | **off** (needs the 0.49.2 process) | works |
| Native tab-insertion drag + drop marker | **off** | works |

To restart safely: save sessions (`ctrl+alt+shift+s`), quit that kitty, start it again. Then `kirx doctor` should have no "was updated while it was running" warning.

One thing only you can do: `kirx hooks --install` adds `PostToolUse`/`SessionEnd` to `~/.claude/settings.json` (backup first). It makes Claude itself report "tool finished, still working" and "session ended", which is what stops a quiet screen being mistaken for "finished". `kirx doctor` tells you when it is missing.

## Sessions that resume agents

1. In a kitty with a Claude/Codex/… tab running: `kirx sessions list` — each agent window with `exact session` / `latest in dir` / `new session` and the command it would come back as.
2. `kirx sessions check` — each installed agent CLI's `--help` probed for the resume flags.
3. `kirx sessions save mytest` (or `ctrl+alt+shift+s`), close that kitty, then `kirx sessions restore mytest`: the agents should reopen **in their conversations** (Claude shows the previous transcript).
4. `kirx sessions new demo --template agent --agent claude --cwd ~/some/project` then `kirx sessions restore demo`: a ready project session.
5. After a crash or reboot: `kirx sessions restore last` (kirX autosaves).

## If something does not work

`kirx doctor` first. Then, for the bar: `KITTYMUX_DEBUG=1` writes drag errors to `~/.local/state/kittymux/barsize-debug.log`. A missing key is almost always the window manager: `kirx doctor` lists chords Hyprland binds that kirX also uses.
