# Trying the new features

Two ways, depending on whether you want to touch your real sessions.

## 1. The demo — safe, everything works (kitty 0.49.2)

```sh
kittymux demo          # an isolated window: its own config and state, your kitty.conf is never touched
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
| **claude / codex / antigravity / droid / review** | look at the bar | `!` waiting, a spinner while working, `⊘` limited; the split tab shows its layout picture |
| any | `ctrl+alt+/` | the keymap overlay: **just type** to search (`pane`, `scroll`, `deck`…), arrows or wheel to scroll, **one** `esc` closes (the first `esc` clears a search), pressing `ctrl+alt+/` again also closes |
| any | `ctrl+alt+b` | the deck: hover for a live preview, `/` to search, `t` promote a pane to a tab, `a` absorb a tab as splits |

The bar itself:

- **Resize:** drag the bar's right edge. Try a fast flick and stop: the edge must land exactly under the pointer, not trail behind it. Drag with the pointer far outside the bar too — it stays captured.
- **Divider:** two hairlines side by side, a lighter one at the bar and a near-black one beside it (~4 px total).
- **Clicks:** a click on a tab activates it even if your hand drifts up to ~14 px or you hold the button up to 1.5 s (kitty alone needs < 5 px and 0.5 s). A middle-click closes a plain tab but is ignored on a tab running an agent. Double-click a tab to rename it (kitty's own).
- **Collapse:** click `«` (header) → slim rail; `»` expands. `ctrl+alt+backslash` cycles sidebar → rail → hidden.
- **Peek:** right-click a tab.
- **Cursor:** in a tab with **split panes** (the `panes` tab) hover the divider — it is kitty's native resize arrow, and the drag is kitty's own. In a single-pane tab kitty does not hit-test borders, so the cursor stays a hand there (over the bar kitty always shows a hand); the bar's last column is the grab zone. The docked panel (`ctrl+alt+shift+b`) shows a resize cursor on its edge everywhere.

From a shell pane **inside the demo** (so the commands target the demo, not your real kitty):

```sh
kittymux screenshot            # → ~/Pictures/kittymux-<time>.png (mode 0600)
kittymux dim on                # split focus: the panes you are not in step back; needs shader-slang. `dim off` to undo
kittymux layout pick           # fzf list of bar layouts
kittymux doctor                # install check, incl. window-manager key conflicts
kittymux explain               # why each agent pane is in its state, and every recent decision (incl. notifications held back, and why)
```

Close the window and the demo is gone.

## 2. Your real kitties

Your running kitties keep the binary they started with. If kitty was updated while they ran (`kittymux doctor` says so), they still *are* 0.49.1 — and kittymux deliberately does not enable 0.49.2-only options there.

| Feature | In a running (old-binary) kitty | After you restart it |
|---|---|---|
| No false "finished" notifications, answered-permission fix | works (the scanner reloaded) | works |
| `ctrl+alt+e`, `ctrl+alt+1..9`, scroll keys, keymap overlay | works (keys are re-read on reload) | works |
| Bar resize catching up with the pointer, two-tone divider, header fix | works (modules reload) | works |
| `kittymux` on your PATH | works | works |
| Clickable `file:line`, `kittymux dim`, `kittymux screenshot` | **off** (needs the 0.49.2 process) | works |
| Native tab-insertion drag + drop marker | **off** | works |

To restart safely: save sessions (`ctrl+alt+shift+s`), quit that kitty, start it again. Then `kittymux doctor` should have no "was updated while it was running" warning.

One thing only you can do: `kittymux hooks --install` adds `PostToolUse`/`SessionEnd` to `~/.claude/settings.json` (backup first). It makes Claude itself report "tool finished, still working" and "session ended", which is what stops a quiet screen being mistaken for "finished". `kittymux doctor` tells you when it is missing.

## Sessions that resume agents

1. In a kitty with a Claude/Codex/… tab running: `kittymux sessions list` — each agent window with `exact session` / `latest in dir` / `new session` and the command it would come back as.
2. `kittymux sessions check` — each installed agent CLI's `--help` probed for the resume flags.
3. `kittymux sessions save mytest` (or `ctrl+alt+shift+s`), close that kitty, then `kittymux sessions restore mytest`: the agents should reopen **in their conversations** (Claude shows the previous transcript).
4. `kittymux sessions new demo --template agent --agent claude --cwd ~/some/project` then `kittymux sessions restore demo`: a ready project session.
5. After a crash or reboot: `kittymux sessions restore last` (kittymux autosaves).

## If something does not work

`kittymux doctor` first. Then, for the bar: `KITTYMUX_DEBUG=1` writes drag errors to `~/.local/state/kittymux/barsize-debug.log`. A missing key is almost always the window manager: `kittymux doctor` lists chords Hyprland binds that kittymux also uses.
