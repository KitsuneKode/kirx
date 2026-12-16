<p align="center">
  <img src="assets/brand/mascot-256.png" alt="the kirX mascot: a kitten whose face is split into two colours, like two panes" width="140">
</p>

# kirX

**The agent-aware terminal workspace for Linux: a sidebar that knows which AI coding agent needs you, a command palette, Rex-style panes and named sessions, all inside [kitty](https://sw.kovidgoyal.net/kitty/).**

kirX (formerly kittymux) is a config layer for kitty, not another terminal and not a daemon. If you came from tmux or zellij, or you have been watching [Rex](https://www.superlogical.com/rex) and you run Linux, this is for you.

## Try it without installing

```sh
git clone https://github.com/KitsuneKode/kirx ~/kirx
~/kirx/tools/try-trial.sh
```

The trial opens a kitty of its own with its own config, state and folder. Your `~/.config/kitty` and your running kitties are never touched, and everything it wrote is removed when you close it. It starts on a short guide beside a stand-in agent (a `sleep` named claude: no real agent runs).

<p align="center">
  <img src="assets/demo.gif" alt="kirX demo: the pixel sidebar shows which agents are working and which need you, with their questions; one key jumps to the agent that is asking, and ctrl+tab walks the rows in the order the bar draws them" width="720">
</p>

## Install in 30 seconds

```sh
~/kirx/install.sh                    # links `kirx` (and `kittymux`, the same command) into ~/.local/bin
kirx doctor                          # says exactly what, if anything, is off
kirx settings preset rex             # the look in the screenshots: pixel sidebar, the card beside it, split focus
```

Needs kitty 0.48 or newer (tested range 0.49.1–0.51.1), `jq`, `python3`, `fzf` and `git`. The installer backs up `kitty.conf`, adds a few `include` lines and never overwrites a key of yours. Add `--leader` for a tmux-style prefix on `ctrl+space` (or `--leader=ctrl+a`). Split focus in the `rex` preset needs the `shader-slang` package.

If `kirx` is "not found", `~/.local/bin` is not on your `PATH`. Already installed from `~/kittymux`? Update in place with `git -C ~/kittymux pull && kirx upgrade` (or re-run `~/kirx/install.sh` — it replaces the old checkout's include lines automatically). `kirx uninstall --yes` removes what the installer added.

Coming from another multiplexer? **[What maps to what: tmux, zellij and Rex](https://kittymux.kitsunekode.in/docs/users/coming-from-tmux-zellij-or-rex)**. All docs: **[kittymux.kitsunekode.in](https://kittymux.kitsunekode.in)**.

## What you get

- **A sidebar that knows who needs you.** Every tab is a row: agent logo, task, folder and branch, and one state: **◐ working**, **! needs you** (with its question), **⊘ limited** (with when it resets), **✓ done**. Shape and colour both carry it. Colours come from your kitty theme.
- **A command palette** (`ctrl+alt+shift+space`). What needs you first, then every tab, your sessions, conversations to reopen, a new agent and actions. Type to filter, Enter does it, one Esc closes it.
- **Rex-style panes.** Rounded highlight on the focused pane, pane title bars you can drag, split focus that dims the panes you are not in, and panes numbered on screen (`ctrl+alt+e`) so you can jump or swap by digit.
- **Sessions with names.** `kirx sessions start` or New session in the palette gives a fresh name like `quiet-harbor`. Switching parks a session with its processes alive; saving brings back the layout and each agent's conversation, asking before it resumes.
- **Usage and Settings cards.** Each provider's limits as gauges with a pace notch and a reset countdown, and every switch in one list. Real local numbers or "unavailable", never made up; live quotas are opt-in.
- **Notifications that never steal focus.** A desktop notification when an agent you are not looking at starts waiting, an inbox of every question and finished run, and `ctrl+alt+y` to jump to whoever has waited longest.
- **The agents you run.** Claude Code, Codex, Devin, Gemini, Cursor, OpenCode, Amp, Antigravity and Factory Droid with no setup; grok, qwen, kimi, goose and others through hooks or their window title.
- **Nothing leaves your machine.** No server, no network listener, no always-on daemon.

## How it compares

|  | kirX | tmux | zellij | Rex on Linux |
|---|---|---|---|---|
| What it is | a config layer inside kitty | a terminal multiplexer | a terminal multiplexer | a terminal app and server (macOS app; Linux runs the server only) |
| A window to look at on Linux | yes, kitty | inside any terminal | inside any terminal | no client yet |
| Knows which AI agent needs you | yes: state per tab, its question, limits | no | no | agent states, in the macOS app |
| Command palette | yes | no | no | yes |
| Sessions survive closing the terminal | yes for Rex-backed workspaces, save and restore for ordinary tabs | yes, server-owned | yes, server-owned | yes, server-owned |
| Floating panes | yes, in separate OS windows | popups | yes | not in its docs |
| Remote hosts | attach to a reachable Rex server or use SSH | yes | yes | remote servers |
| Rendering | kitty's GPU renderer, images, ligatures | your terminal's | your terminal's | its own app |
| Licence | MIT, open source | ISC, open source | MIT, open source | a beta for testers |

Pick the one that fits. kirX is for people who want kitty's renderer and an agent-aware workspace on Linux today. Keep tmux for remote boxes; kirX passes tmux's keys through when tmux has focus.

## Floating panes and persistent workspaces

Use `ctrl+alt+shift+equal` to move a pane into its own floating OS window and back. `ctrl+alt+shift+minus` minimizes or restores all floats. Placement depends on the window manager.

Ordinary tabs run under kitty. Saving a session restores the layout and can resume conversations after kitty closes. For processes that stay alive, start a workspace on a running local Rex server with `kirx rex workspace --new`. Use `kirx rex detach` to close the view and `kirx rex restore` to reconnect while the server is still running. Persistent launches (`kirx rex mode on`) and startup restore (`kirx settings on rex-autoreattach`) are separate opt-ins.

- **Linux only.** Agent detection reads `/proc`; macOS and Windows are not supported.

The [roadmap](https://kittymux.kitsunekode.in/docs/developer/roadmap) says what is being worked on.

## The mental model

```
OS window ──┬── session: quiet-harbor  (visible: the sidebar shows these tabs)
            ├── session: amber-ridge   (parked: alive, hidden, auto-saved)
            └── session: misc          (parked)
```

- **Session** = a named group of tabs for one project.
- Switching sessions *parks* the current one (tabs and processes stay alive) and **auto-checkpoints** it if it was saved before.
- `ctrl+shift+space` opens **Kitty Home**, one picker for every session operation; the palette's Sessions group does the same.

## Install (details)

The installer verifies deps (`kitty ≥ 0.48`, `jq`, `python3`, `fzf`, `git`), backs up
`kitty.conf`, adds the `include` lines, and symlinks `tab_bar.py` plus the helper modules.
Nothing is overwritten (existing files are backed up). Re-running is safe. Reload with
`ctrl+shift+alt+r`; a *new* kitty window picks up the tab bar (kitty caches a running
instance's `tab_bar.py`). The name changed, the internals did not: Python modules, `KITTYMUX_*` variables and
`~/.local/state/kittymux` keep their names, and `kittymux` stays a command.

Add a remote-control socket if you don't have one:

```conf
allow_remote_control socket-only
listen_on unix:${XDG_RUNTIME_DIR}/mykitty
```

Both lines are deliberate: `socket-only` stops programs *inside* a terminal (an agent's tool output, a file you `cat`) from controlling kitty with an escape sequence — plain `yes` allows
that — and the runtime directory is private to you, unlike `/tmp`. kirX works fully with this setting (every smoke test runs under it); `kirx doctor` flags `yes` and a `/tmp` socket.
See [SECURITY.md](SECURITY.md).

Arch: `packaging/PKGBUILD` builds `kittymux-git`. A look-only demo with fake agents: `kirx demo`.

## Keymap spine

| Keys | Action |
|---|---|
| `ctrl+shift+space` | Kitty Home — all session ops |
| `ctrl+alt+,` / `ctrl+alt+.` | prev / next session |
| `ctrl+alt+shift+a` | last session |
| `ctrl+alt+t` / `+shift` | new tab beside / at end |
| `shift+←` / `shift+→` | prev / next tab (session-scoped) |
| `ctrl+tab` / `ctrl+shift+tab` | next / prev tab in the order the bar draws (skips folded groups) |
| `ctrl+alt+shift+←/→` · `↑/↓` | move the tab — arrows follow the bar: ←/→ on a horizontal bar, ↑/↓ on a vertical one (both always work) |
| `alt+1..9` · `alt+0` | jump to tab N (session-scoped) · `alt+0` = the last tab (not the scratch tab) |
| `ctrl+alt+\`` | flip to previously active tab (MRU) |
| `ctrl+alt+h j k l` | pane nav (`shift+alt+arrows`) · `ctrl+alt+o` last pane |
| `ctrl+alt+1..9` · `ctrl+alt+0` | focus pane **N** of this tab straight away (the digit `ctrl+alt+e` draws on each pane) · `ctrl+alt+0` = the last pane |
| `ctrl+alt+shift+space` | **command palette**: one searchable list of what needs you, every tab, conversations to reopen, a new agent (with its provider's quota headroom) and a few actions — a card high over your pane, sized to what it lists; `⏎` does it, a click does it, one `esc` (or a click beside it) closes even with text in the filter (Ctrl+U clears the filter). With Rex running, bare `1`–`9` opens a numbered Rex session while the search field is empty (`kittymux palette` from a shell) |
| `ctrl+alt+shift+j` | **join**: move this tab's panes into another tab as splits, keeping their shape — you pick the tab in a list (its keys are in its footer; `kittymux join` from a shell) |
| `ctrl+alt+shift+semicolon` | pane controls: `h/j/k/l` swap neighbours · `r` rotate · `s` swap split sides · `e` equalize · `a` choose a pane; Escape cancels |
| `ctrl+alt+e` · `ctrl+alt+shift+y` | number every pane on screen, press its digit to **focus** it · to **swap** with it (tmux's display-panes) |
| `ctrl+alt+v` | **pick**: what needs you (longest-waiting first), every running agent, conversations you closed, a new agent — one searchable list (`kittymux pick --menu rofi` from your window manager) |
| `ctrl+alt+shift+o` then `c` `x` `d` `u` `o` `a` `g` | **spawn** claude · codex · devin · cursor · opencode · agy · grok in a new tab (`shift` + letter: split right) in the current directory |
| `ctrl+alt+shift+u` | reopen the agent conversation you closed last (it asks before resuming) |
| Ctrl+backslash twice | detach from a Rex terminal inside `kittymux rex attach` |
| `ctrl+alt+shift+backspace` | reopen the pane you closed last: a shell in its folder, beside the pane it was next to (an agent's conversation comes back with `ctrl+alt+shift+u`) |
| `ctrl+alt+shift+,` / `ctrl+alt+shift+.` | back / forward through the panes you were in, across tabs, like a browser's history |
| `ctrl+alt+shift+equal` · `ctrl+alt+shift+minus` | float this pane over the kitty window (again: back in its tab) · minimize every floating pane, or bring them back (they keep running) |
| `ctrl+alt+enter` · `ctrl+shift+enter` | split below · split to the right |
| `ctrl+alt+space` | cycle layout — splits ↔ stack |
| `ctrl+alt+d` / `+shift` | pane → new tab / chooser · `ctrl+alt+shift+c` shows/hides pane title bars (the drag handles) |
| `ctrl+alt+z` / `alt+shift+=` | zoom pane (fills the whole tab on both axes; press again to restore; on stack it already does) / equalize |
| `ctrl+alt+i` (×2) | cwd pill → detail card (copy path/branch) |
| `ctrl+alt+u` | agent usage, as a card over the pane (esc or a click beside it closes) |
| `ctrl+alt+g` | agent picker — every agent pane, live preview + status + message |
| `ctrl+alt+y` | jump to the next agent waiting on you (round-robin, longest-waiting first) |
| `ctrl+alt+shift+q` | **quick look**: the peek card of the agent that has waited longest, without leaving this tab (`⏎` goes there, `esc` stays; `kittymux peek [TAB_ID]` for any tab) |
| `ctrl+alt+shift+g` | new agent in its own git worktree + tab |
| `ctrl+alt+b` | sidebar deck — tabs grouped by session, hover/click, live pane preview (`J`/`K` jump sessions · `/` search by title, branch, folder, agent, state or message · `a` pulls the selected tab's panes into this tab · `t` turns the hovered/focused pane into its own tab) |
| Panel Inbox: `d` / Space · Page Up/Down | expand/collapse details · scroll; Enter jumps, `x` dismisses, `z` undoes |
| `ctrl+alt+shift+b` | **docked sidebar panel** — every live kitty in an always-visible left column that reserves screen space (Wayland/Hyprland) |
| `ctrl+alt+;` | send a prompt to a background agent pane |
| `ctrl+alt+shift+e` | move the tab bar: left → bottom → top → right (this kitty only) |
| `ctrl+alt+\` | bar mode: full → slim rail → hidden ("zen") |
| `ctrl+alt+shift+[` / `]` | narrower / wider sidebar |
| `ctrl+alt+shift+l` | pick a layout preset (sidebar, rail, right-sidebar, bottom, top, zen) |
| *drag the bar's inner edge* | resize the vertical bar with the mouse |
| `ctrl+alt+/` | keymap overlay — this table, parsed live from your conf |
| `ctrl+alt+shift+/` | last command output in pager |
| `ctrl+alt+[` / `]` | jump between shell prompts in scrollback |
| `ctrl+alt+PgUp` / `PgDn` · `ctrl+alt+Home` / `End` | scroll the scrollback a page · to the oldest output / back to the live screen |
| *kitty's own, still on* | `ctrl+shift+↑↓` or `j k` a line · `ctrl+shift+z` / `x` prompts · `ctrl+shift+h` scrollback in a pager (`/` searches) · `ctrl+shift+g` last command's output · `ctrl+shift+e` open a URL by letter · `ctrl+shift+p` then `n` pick a `file:line` · `ctrl+shift+f3` command palette (search every action) |
| `alt+shift+hjkl` | resize pane (about 3 columns a press) |
| `ctrl+alt+q` | close pane (confirms if a process runs) |
| `ctrl+shift+w` · `ctrl+shift+q` / `ctrl+alt+shift+w` | close pane · close tab, as kitty does. If the agent in it is **working or needs you**, its row in the bar asks first ("Close? Press again"; a pane title bar, when shown, says "Close Claude Code? It is working · ctrl+shift+w again") and the same key within 4 s closes. No dialog. `ctrl+alt+q` and the leader's `x` / `X` ask the same way. `kittymux settings off closeguard` stops asking |
| `ctrl+alt+shift+s` | save session now |
| `ctrl+space` then a key | **leader mode** (opt-in: `install.sh --leader`) — `?` shows the card |

When tmux is focused, only the keys tmux actually binds pass through
(`shift+←/→`, `ctrl+alt+←/→`, `ctrl+alt+z`) — everything else stays kitty's.
On Hyprland's scrolling layout the `ctrl+alt+` layer is WM-owned — kirX
uses `ctrl+alt+g` (not `+a`), `shift+alt+arrows`, `ctrl+alt+0`, `ctrl+alt+q` so
nothing gets silently swallowed.

## Attach a Rex terminal

With a Rex server already running, use `kittymux rex attach work` in a pane to attach to the focused terminal of the Rex session named `work`.
Use `kittymux rex open work --split` to keep your shell and open the block beside it.
You can also use a block ID or pass `-S` to select a server. Closing the pane leaves the block running.
Workspace and restore commands report opened, reused and failed panes. A partial failure exits nonzero. Retry to reuse panes already open.

See the [Rex CLI reference](docs/users/cli-reference.mdx#kittymux-rex).

## Spawn, pick, reopen, mute

`ctrl+alt+shift+o` then `c`/`x`/`d`/`u`/`o`/`a`/`g` starts claude/codex/devin/cursor/opencode/agy/grok in a new tab (with `shift`: a split) in the current directory — `kittymux spawn claude,codex,devin` opens several.
`ctrl+alt+v` (or `kittymux pick --menu rofi` bound in your window manager) is one searchable list of what needs you (longest-waiting first), every running agent, conversations you closed and a new agent;
`ctrl+alt+shift+u` reopens the one you closed last. `kittymux notify mute 1h` / `kittymux snooze 1h` quiet popups and bells without losing anything (the inbox keeps it all). `alt+p` pins a conversation to the top of the list (never aged out), `alt+s` settles it away (old closed ones settle after 3 days). The bar shows how long a tab has been waiting/working (`1m !`) and flags agents started with approvals off (`⚠`). [docs/launcher.md](docs/launcher.md)

## Agent status

<img src="assets/status.png" alt="vertical tab bar: Claude and a split tab waiting with their questions, Codex and Antigravity working, Factory droid out of quota (⊘), header badges" width="640">

Every tab with an agent in it shows exactly one of these, and the tab bar, the deck, the docked
panel and the `ctrl+alt+y` jump queue all show the *same* one:

| Glyph | State | Meaning |
|---|---|---|
| ◐◓◑◒ (steps) | **working** | the agent is busy — the circle fills a quarter turn every 3 s, on any window (calm: it never spins) |
| **!** | **waiting** | it is asking you something (a permission prompt, a question) — the question is shown as the reason |
| **⊘** | **limited** | usage limit / quota exhausted — nothing will happen until you act |
| **✕** | **error** | the agent reported an error; the message stays, and it is not a finished run |
| ✓ | **done** | it finished while you were looking elsewhere; clears the moment you focus it |
| *(nothing)* | idle | an agent is running but not doing anything |
| • | unread | output arrived in a tab that has no agent |

**How it knows.** Twice a second (every 2 s when no agent is running) kirX looks at the
bottom of each *agent* pane's screen for the markers real agents print — `esc to interrupt`,
`Do you want to proceed?`, `usage limit reached` — and combines that with hook status when you have
hooks. A state needs positive evidence: a quiet title is **never** read as "waiting", an agent you
interrupted does not spin forever, and a "waiting for your input" idle notification is not a request.
Works for Claude, Codex, Devin, Gemini, Cursor, OpenCode, Amp, Antigravity (`agy`) and Factory `droid`
with no setup; the others with a logo (grok, qwen, kimi, goose, kilo, vibe, junie, auggie) and aider/crush
use hooks or title activity. Logos are the real brand marks, compiled into the bundled icon font.
The design follows how t3code's sidebar resolves thread status: one ordered
resolver (limited › waiting › error › working › done › idle), "done" only while unseen. An error the agent reports is not a completion.

**Splits.** A split tab shows a to-scale **mini-map** of its panes under its title (a row of quadrant blocks: left/right and top/bottom splits at their real proportions, each pane tinted by its state — amber waiting and limited, blue working — the focused one brighter), and lists each agent pane on its own: in the deck/panel as indented child lines
(`├ ◆ claude !`, `└ ◐ codex`) you can hover (live preview of *that* pane) and click (focus it); in the bar as
`logo + state` chips under the tab. The tab itself shows the most important state of all its panes, and
jumping to a tab that needs you lands on the pane that is asking. kitty rings a waiting split with its bell border.

### Where is this tab?

![The bar says where each tab is, on a dark and a light theme: two tabs both titled "app", a worktree, a split, two agents](assets/where-is-this-tab.png)

Under each tab the bar says **where it is**: `project[:worktree]/inner  branch`. The project name is the one bright thing on the line (in the
project's own colour on the active tab); the path and branch step down. The colour is a calm tint turned from your theme's accent and kept
clear of the state colours (needs you, running, done), so a project never looks like a state — and the name is always written, the colour is
never the only cue.

- Two tabs that show the same title (`app` and `app`) get their project emphasised, so you can tell them apart at a glance.
- A tab whose title already says the project (a shell titled by its folder, an agent titled `Claude:web`) shows its branch, path or worktree
  instead of repeating the name.
- Narrow bar? The branch goes first, then the path; a long name is cut in the middle (`kit…ux:hue`), never dropped.
- The slim rail has no room for a line, so it tints the tab number with the project's colour.
- **Pane title bars** (`ctrl+alt+shift+c` shows them on every pane) lead with the program and then the same place as the tab: `nvim src/main.rs  alpha/src/ui  ⑂ main`, the project in its own colour. A plain shell is named by the project, so the name is not repeated (`alpha  ⑂ main`, and `src/ui` rather than a leading slash). The state mark and any progress percent sit on the right. A focused pane is bright; the others recede. `kittymux features off panetitle` hands the bars back to kitty's own title. Renaming a tab never changes them (a tab name and a pane title are different things).

### Pick what you want

Every optional piece is its own switch — use all of it, some of it, or none (the last two are planned: the switch is saved, nothing reads it yet):

| Switch | What it does | Default |
|---|---|---|
| `folder` | the project/branch line under each tab (off: just the branch, as before) | on |
| `hue` | a stable colour per project, derived from your theme's accent | on |
| `collide` | emphasise the project of tabs that show the same title | on |
| `sheet` | the side sheet — **planned, no effect yet** | planned |
| `hover` | open the sheet on hover — **planned, no effect yet**; kitty sends the bar no idle mouse motion, so it can only live inside the sheet | planned |
| `panetitle` | icon, bold name, the folder line (project colour and branch), state and progress in each pane's title bar (`ctrl+alt+shift+c` shows the bars; kitty ≥ 0.49.2) | on |
| `titles` | a tab is called by its task, or by its project when the title is only a product name or an agent's reply; titles are cut at a word | on |
| `motion` | the working spinner turns (off: one still frame in the bar and the panel, and no timer redraws a bar just to animate it) | on |
| `sudo` | a notification when `sudo`/`doas`/`su`/`pkexec` waits for your password in a pane you are not looking at (fixed text; the line on screen is never stored) | on |
| `loginprompt` | the same for `ssh` and `git` asking for a passphrase, a password or to trust a host | on |
| `pkgprompt` | the same for `pacman`/`paru`/`yay`/`apt`/`dnf` waiting for a yes or a no | on |
| `socketlink` | a link at `/tmp/mykitty-<pid>` to kitty's real control socket, so scripts written for `listen_on unix:/tmp/mykitty` still find it | on |

```bash
kittymux features                 # what is on, and where each setting comes from
kittymux features off hue         # one piece off (flag file in ~/.local/state/kittymux)
kittymux features preset minimal  # folder line only   (presets: minimal · default · full)
KITTYMUX_HUE=off kitty            # or per process, by environment — the environment wins
```

### When you are elsewhere

Everything below only fires for an agent **you are not looking at**; focusing it clears it.

| Cue | When | Turn it off |
|---|---|---|
| tab glyph + rail stripe | any tab, any pane of it (a question in a split you are not in still lights the tab) | — |
| header badges `! 2  ✓ 1` | agents that need you / finished unseen, across **all** tabs of the window (vertical header and horizontal prefix) | — |
| desktop notification, "needs you" / "hit a limit" | an agent starts waiting or hits its limit; shows the question | `touch ~/.local/state/kittymux/notify-off` or `KITTYMUX_NOTIFY=0` (everything) |
| desktop notification, "finished" | a run of ≥ 15 s ends unseen (quick replies stay quiet; a window seen for the first time never notifies) | `touch ~/.local/state/kittymux/notify-done-off` or `KITTYMUX_NOTIFY_DONE=0` |
| window-manager urgency (taskbar flash / urgent border) | an agent starts waiting or hits its limit — kitty's own bell path, so it follows your `window_alert_on_bell` / `enable_audio_bell` | `touch ~/.local/state/kittymux/bell-off` or `KITTYMUX_BELL=0` |
| `ctrl+alt+y` | jump to the next agent that needs you, longest-waiting first | — |

kirX owns notifications: the agents' own desktop notifications (Claude Code's "waiting for your input", Codex's,
Devin's…) are dropped with a `filter_notification` rule in `kittymux.conf`, so each event notifies **once**. Delete that
line to let them through again; kitty's own "command finished" notice is untouched.

Every notification wears **its agent's own mark** (Claude, Codex, Devin, Droid, Antigravity…; `assets/notify/`), with the
kitty icon as the fallback. They are rate-limited (one per window per 10 s, five in total per 10 s). Because they show a line
of your screen ("Approve: rm -rf x?"), `touch ~/.local/state/kittymux/notify-private` reduces them to "<agent> needs you".
How native, agent and kirX notifications interact — and the security model and known limits — is in
[docs/notifications.md](docs/notifications.md).

Notifications carry a **Jump to it** action (`bin/mux-notify`): with a daemon that supports actions
(dunst: middle-click or `dunstctl action`; mako, swaync: click) it focuses that window — through kitty's
remote control, then `hyprctl` on Hyprland. A daemon without actions still shows the text. Each
notification process lives at most 30 s.

*Privacy:* only the matched marker and one short line of context (≤ 100 chars, control characters
stripped) are kept, in `scan-<pid>.json` (mode 0600, inside the 0700 state dir). Nothing leaves your machine.

> **A notification never takes your focus.** If your compositor focuses windows that request attention (Hyprland `misc:focus_on_activate`), a bell would jump you to that window and workspace;
> kirX detects this and turns the bell request off (see [docs/notifications.md](docs/notifications.md)). Override with `touch ~/.local/state/kittymux/attention-on`.

### Sessions that come back — with their conversations

`ctrl+alt+shift+s` (or `kittymux sessions save NAME`) saves with kitty's own `save_as_session` and then rewrites every agent window to its resume command — `claude … --resume <id>`,
`codex resume <id>`, `grok --resume`, `droid -r`, `agy --conversation`, … — keeping the flags it was started with — and a restored agent window **asks** first (Enter resume · n new · s shell · a all; `KITTYMUX_RESUME=auto` skips the question). kirX **autosaves** too (`kittymux sessions restore last` after a crash or a
reboot). Confirmed application quit also captures the latest layout natively before teardown, then publishes it through an offline worker; cancellation leaves it alone. `kittymux sessions new api --template agent` makes a ready project session (templates: plain, agent, duo, review). Nothing is guessed: each CLI's own `--help` is probed first, ambiguous
cases (two windows, no exposed id) are restored as saved rather than opening one conversation twice, and `kittymux sessions list` shows what would happen and why. Details, the per-agent table and how
to add an agent: [docs/sessions.md](docs/sessions.md). Every agent session is also **journaled** as it runs (`kittymux sessions history` for the numbers, `kittymux sessions recover`
after a crash).

### The inbox — questions, permissions, usage limits, finished runs

Everything that wants your attention is a typed event in one private store — what the agent announced **itself** (its own OSC 9/99 notification, captured natively from kitty's notification
pipeline), its hooks, and what the screen shows — de-duplicated into one event and one popup per occurrence. `kittymux inbox` lists them (`!` needs you, `⊘` a limit with its reset countdown),
`kittymux inbox jump` focuses the one that needs you, `ack`/`clear` tidy up, focusing a window acknowledges it. A completion is a popup only if the agent said it finished itself (or the run was
long); a finish inferred from a quiet screen is in the inbox and the bar but does not interrupt you. `~/.local/state/kittymux/inbox-snapshot.json` is the stable file a shell panel watches:
see [docs/inbox.md](docs/inbox.md) and the Quickshell sample in [`addons/quickshell/`](addons/quickshell/README.md) (a sample against the documented contract; untested here).

For a local MCP client, set the stdio command to the absolute path of `bin/kirx-mcp` in your checkout. It lists live tabs and unread events, reads a redacted screen tail, waits for state changes and submits permission decisions tied to a specific request. Keep confirmation enabled for answers. See the [MCP setup and tool limits](docs/developer/attention-protocol.mdx#connect-an-mcp-client).

### `kittymux explain` — why is it in that state?

A "finished" or "needs you" you did not expect is now diagnosable instead of a guess:

```
$ kittymux explain
kitty 4062
  win 77    claude       working  Kitty lightweight tm         the screen shows a busy marker
  win 192   codex        limited  Audit codebase securit       the screen shows a usage-limit message

  recent decisions (oldest first):
  23:58:31  win 77    claude     idle → working       the screen shows a busy marker
  00:03:02  win 77    claude     working → done       its Stop hook fired
  00:03:07  win 77    claude     notify done          sent (worked 271 s)
  00:09:40  win 18    claude     notify done          suppressed: worked only 4 s (< 15 s)
```

Every state change and every notification decision — sent, or the reason it was held back (you were looking at it, switched off, rate limit, too short, duration unknown) — is recorded. `--window ID` filters,
`--last N` sets how many, `--all` covers every running kitty, `--json` is for scripts. The log is a bounded in-memory ring (300 events) plus a private (0600) file per kitty that rotates at 192 KB; it holds
reason codes and window ids, never screen text.

## Agent status hooks (optional)

Hooks add what the screen cannot say — the exact message an agent is waiting on and instant
transitions — and are used as an input alongside the screen.

```sh
kittymux hooks --install      # merges the Claude Code hooks into ~/.claude/settings.json (backup first, idempotent)
kittymux hooks --install --ask  # also answer permission prompts from a desktop shell (opt-in; see docs/inbox.md)
kittymux hooks --remove       # takes exactly those entries back out (backup first; every other hook untouched)
kittymux hooks                # or just print the snippet
```

`bin/mux-status <working|waiting|done|idle>` is what the hooks call. It sets two window
variables — `kittymux_status` and `kittymux_msg` — that the watcher records and the bar
redraws on instantly. The message comes from `--msg`, from the hook's JSON on stdin
(Claude Code `Notification` → `.message`) or from a JSON last argument (Codex `notify` →
`.last-assistant-message`). It writes the OSC 1337 `SetUserVar` escape to the tty (works
over ssh, no socket needed) and falls back to kitty remote control. It never blocks or
fails the agent.

Notifications and the "elsewhere" cues are covered under [Agent status → When you are elsewhere](#when-you-are-elsewhere).

Claude Code hooks, by hand:

```json
{
  "hooks": {
    "UserPromptSubmit": [{ "hooks": [{ "type": "command", "command": "~/kittymux/bin/mux-status working" }] }],
    "PostToolUse":      [{ "hooks": [{ "type": "command", "command": "~/kittymux/bin/mux-status working" }] }],
    "Notification":     [{ "hooks": [{ "type": "command", "command": "~/kittymux/bin/mux-status waiting" }] }],
    "Stop":             [{ "hooks": [{ "type": "command", "command": "~/kittymux/bin/mux-status done" }] }],
    "SessionEnd":       [{ "hooks": [{ "type": "command", "command": "~/kittymux/bin/mux-status idle" }] }]
  }
}
```

Other agents: call `mux-status` from whatever hook/notify command they offer (extra arguments
are ignored). Inside tmux the escape needs passthrough; kirX then falls back to remote
control (`listen_on` required).

## Leader mode

`install.sh --leader` (or `--leader=ctrl+a`) adds a tmux-style prefix built on kitty's modal
mappings: tap the leader, then **one** key. Unmapped keys or 2 s of silence cancel it, and the
tab bar shows a LEADER badge while it is armed.

| after leader | |
|---|---|
| `h j k l` `o` | focus pane · last pane |
| `\` `-` `z` `=` `x` `d` `space` | split right/down · zoom (fills the tab; already full on stack) · equalize · close pane · pane → tab · cycle layout |
| `c` `n` `p` `1…9` `r` `X` | new / next / prev / Nth tab · rename · close tab |
| `s` `P` | Kitty Home · project picker |
| `a` `w` `g` `;` | agent picker · **next waiting agent** · new worktree agent · send prompt |
| `b` `B` `u` `i` `e` | sidebar deck · docked panel · usage HUD · location pill · bar edge |
| `f` `,` `.` | pixel bar: open every folded group (again: fold back) · page the tab list up · down |
| `?` | the full card, generated from your leader config |

The default leader is `ctrl+space`. If you use nvim-cmp (which binds `<C-Space>`), pick another
with `--leader=ctrl+a`.

## Theme & colours

Nothing is hardcoded to a palette. `python/kittymux_theme.py` derives every
colour from your live kitty theme — pane, sidebar tint, active row, separator,
status colours (from the ANSI slots, contrast-checked) — so it follows theme
switches. Set `KITTYMUX_ACCENT=#rrggbb` to pin the accent (default: your
theme's `active_border_color`).

## Agent usage collectors

The panel's **Pixel panel views** setting (`kittymux features on deckpx`) gives Agents, Usage and Inbox a consistent graphical view. Usage shows quota remaining, resets, pace and freshness. A recent rice T3 cache supplies separate account segments without another provider connection. In Inbox, `d` or Space expands a message without marking it read; Page Up/Down scrolls, Enter jumps, `x` dismisses and `z` undoes.

For controls beside a pane, run `kittymux pane-controls` on a running Kitty 0.50 or newer. Its optional top strip offers split, zoom, move-to-tab and guarded close; `kittymux pane-controls --help` lists the keyboard-equivalent commands. No new global chord is installed.

`python/collectors/*.py` — one file per provider, auto-discovered:

```python
def collect() -> dict:       # pure local reads, no spawns
def live(cached) -> dict:    # optional, only when KITTYMUX_USAGE_LIVE=1
```

Ships with codex (rollout rate-limit snapshots), claude (reconstructed
5h billing window + weekly burn), cursor (plan + AI-lines share), devin
(session/token activity). Add your own by dropping a file in — a broken
collector can never kill the HUD.

With `KITTYMUX_USAGE_LIVE=1`, collectors that expose `live()` also fetch
real quotas, cached ≥5min: claude via the OAuth usage endpoint, cursor via
`DashboardService/GetCurrentPeriodUsage` (monthly auto/api model pools +
spend), devin via `SeatManagementService/GetUserStatus` (daily/weekly
quota + overage balance). Network is strictly opt-in — everything works
offline. Failed requests also back off for five minutes; previous quota rows remain visible
with an unavailable/stale diagnostic. Authentication is sent through curl's stdin, not its
process arguments.

The local five-hour Claude bar is **elapsed time, not quota consumed**. Daily token charts use
exact, dated Claude log counters; old rolling-week totals are excluded rather than relabeled
as daily burn. Devin's local activity shows cumulative totals for sessions modified today,
not exact daily consumption, so it is not recorded in the daily-burn chart.

## Tab bar layout & resizing

Layout is **per kitty instance** (all OS windows of one kitty share it), takes effect
instantly and survives config reloads: `kittymux layout <mode|edge|width|preset|pick|default|show>`.
A new kitty starts the way you last left one (and with your own kitty.conf if you never chose a layout); `kittymux layout default` pins a layout as the start instead, `kittymux layout default clear` goes back to following your last choice.

**Layout shortcuts** (all act on this kitty only):

| | |
|---|---|
| `ctrl+alt+\` | full sidebar → slim icon rail → hidden ("zen") → back |
| the `«` / `»` button | full sidebar ⇄ rail (the glyph is bare, but the click area around it is two rows tall and a few cells wide) |
| `ctrl+alt+shift+e` | move the bar: left → bottom → top → right (vertical sidebar or horizontal bar, top included) |
| `ctrl+alt+shift+l` | pick a preset: sidebar, rail, right-sidebar, bottom, top, zen |
| `ctrl+alt+shift+[` / `]` · drag the edge | narrower / wider sidebar |
| `kittymux layout …` | the same from a shell: `mode`, `edge top`, `width 30`, `preset rail`, `show` |

**Collapse button.** The header row of the vertical bar ends in a `«` button: click it and the sidebar
shrinks to the 9-column icon rail (just each tab's logo, number and state mark, plus the `!2 ⊘1` badges) (like shadcn's collapsible sidebar); the rail's header row is a `»`
that brings the full sidebar back at the width it had. It acts on mouse-up, like a button, and never
activates a tab. `ctrl+alt+\` still cycles full → rail → hidden from the keyboard.

**Drag to resize.** On kitty ≥ 0.49.2 the divider is drawn by kitty's own border renderer (two pixel-exact hairlines in the pane padding beside the bar) and in any tab with split panes the pointer over it is kitty's **native resize arrow** and the drag is kitty's own divider drag (the panes' programs get the final size once, not every step). A single-pane tab has no borders for kitty to hit-test, so there the bar's last column is the grab zone and the cursor stays kitty's hand. Older kittys draw the divider with cells. The vertical bar is divided from your panes by a two-tone edge — a firm tone-700 hairline and, right beside it, a near-black tone-950 one (~7 px in all), both derived from your theme (`kittymux_theme.shade`) — with a thin hairline between tabs. Grab the divider (the hit area is centred on the two hairlines and spans the bar's last two columns, ~30 px at a 15 px cell — it never reaches into the tab content, so clicking a tab number still just switches tabs; the divider lights up while you
drag) and pull. The pointer is captured for the drag, so it works even outside the bar; release
saves the width for this kitty. Constraints:

- never narrower than 16 columns (a drag from the 9-column rail promotes it to the full sidebar);
- never wider than a third of the window — kitty's own cap for vertical bars — or 60 columns;
- a drag that goes silent for 2.5 s is abandoned, so the mouse can never stay captured.

Tab titles show only what fits. kitty does not deliver hover events to its tab bar (tested), so the
preview gesture is a **right-click on a tab**: a peek card opens over the active window with the tab's
state and the question it is asking, branch, folder, its panes, and the tail of its screen. `⏎` jumps there
(to the pane that is asking, if one is), and the action row under it renames (`r`), splits (`s`), mutes (`m`) or closes (`x`)
that tab, by key or by click (close asks first while an agent is busy); `esc` or a click elsewhere closes it. The deck (`ctrl+alt+b`) and the docked
panel (`ctrl+alt+shift+b`, also drag-resizable) do get real hover: moving over a tab or pane previews its screen (beside the list in the wide deck, in a drawer under the list in the narrow panel). Set `KITTYMUX_DEBUG=1` to log drag errors to `barsize-debug.log`.

### Reordering tabs, and moving splits ↔ tabs

Kitty has native drag and drop; kirX makes it work in the vertical bar:

- **Reorder tabs** — press and drag a tab in the bar. A tab swaps once you pass the middle of the one you're crossing, so the order follows your hand instead of jumping (kitty's own drag teleported the grabbed tab to the top and cascaded swaps between tabs of different heights; both are fixed and covered by a real-pointer test). (Kitty used to treat the blank line between
  vertical tabs as "no tab", so dragging over it threw the tab to the end of the list; the gap now
  belongs to the nearer tab, and clicking it selects that tab.)
- **Split → tab** — fastest: `ctrl+alt+d` (focused pane → new tab), or `t` in the deck. By mouse: press `ctrl+alt+shift+c` to show a thin title bar on every pane (they are hidden
  otherwise, so splits stay clean), drag one onto **"+"** or empty bar space to turn that split into its
  own tab, then press the key again to hide the bars.
- **Tab ← split** — drag a pane's title bar onto **a tab in the bar** to move the split into that tab.
- **Re-split** — drop it on another pane's edge to insert it there, or on that pane's title bar to swap.
- **Keyboard** — `ctrl+alt+d` pane → new tab · `ctrl+alt+shift+d` pane → a tab you pick (a one-pane tab
  moved this way *is* "tab → split") · `ctrl+alt+shift+j` this whole tab → a tab you pick, as splits, keeping its shape (type to filter, ↑/↓ or hover to choose, `⏎` or a click joins, `Tab` picks the side, `Ctrl+T` flips whole tab / only this pane, `Esc` clears the filter, then closes) · `ctrl+alt+shift+←/→` or `↑/↓` move the tab itself.

- **Tab → split (pull it in)** — open the deck (`ctrl+alt+b`, or the docked panel), select a tab and press
  **`a`**: all of its panes become splits of the tab you are in, and the emptied tab closes. Undo with
  `ctrl+alt+shift+d` on a pane. (kitty has no gesture for dropping a whole *tab* onto a pane.)

### Click a `file:line`, split focus, take a screenshot (kitty ≥ 0.49.2)

- **`src/app.py:42` is a link.** `ctrl+shift+click` it (in an agent's output, a compiler error, a stack trace) and it opens in `$VISUAL`/`$EDITOR`
  at that line (`nvim`/`vim`/`nano`: `+42`; `hx`/`micro`/`zed`: `file:42:7`; `code`/`cursor`: `--goto`). Relative paths resolve against the pane's folder,
  then its git root. The text is validated and never run by a shell; a missing file opens nothing. `install.sh` links `open-actions.conf` for you only
  if you have none (yours is never touched; otherwise it prints the two lines to add).
- **`kittymux dim on|off|toggle`** — split focus. In a tab with splits, the panes you are not in step back and the one you are in gets a thin rim on the edges it shares with them, the way Rex marks the focused pane. Only while the window has focus: leave the window and every pane renders plain again, and a pane alone in its tab is never dimmed. Off by default;
  needs the `shader-slang` package (kitty compiles shaders with `slangc`) — without it the command says so instead of failing on every reload.
  It costs nothing at rest: the shader redraws only when the screen does.
- **`kittymux screenshot [--tab|--window] [file]`** — a PNG rendered by kitty itself (default `~/Pictures/kittymux-<time>.png`, mode 0600: it can show anything that was on screen).

On kitty 0.49.1 none of these options are written to your config at all (they would be config errors there); `kittymux doctor` suggests updating — 0.49.2 also fixes a
file-transfer confirmation bypass.

## The keymap overlay (`ctrl+alt+/`)

Every key, mouse gesture and `kittymux` command in one place, read live from your generated conf so it cannot drift. **Just type to search** (all words must match, any of
section / key / description), `↑↓ j k` or the wheel scroll, `PgUp/PgDn`/space/`b` page, `g`/`G` ends, **`esc` clears the search first and then closes**, as do `q` and pressing
`ctrl+alt+/` again. 1, 2 or 3 columns by width. kitty can only bind a *chord*, never a held modifier, so there is no "hold ctrl+alt to show it" — the overlay is one chord away.

**Panes by number:** `ctrl+alt+e` draws a digit on every pane of the tab (tmux's display-panes) and the digit focuses it; `ctrl+alt+1..9` jumps straight to pane N (`ctrl+alt+0` to the last) without the
overlay (same numbers). Want letters instead? `visual_window_select_characters asdfghjkl` in your kitty.conf; the direct keys stay numeric.

## Upgrading

```sh
git pull && kittymux upgrade     # refreshes the links, reloads every running kitty twice, runs doctor
```

Reloading is enough for the tab bar, scanner and helpers — your sessions and processes are untouched.
(`pane-state.py` itself is cached by kitty for the life of the process; it now only holds hook state, so
nothing user-visible depends on restarting.)

## Layout

```
kittymux/
├── kittymux.conf          # options (path-free)
├── kittymux-keys.conf.tpl # keybinds → rendered by install.sh
├── install.sh
├── lib/mux.sh             # session model + remote-control plumbing
├── bin/mux-*              # sessionizer, nav, cycle, agents, save, HUDs…
├── bin/mux-status         # agent hooks → window status (working/waiting/done)
├── tests/                 # python3 -m unittest discover -s tests
└── python/
    ├── tab_bar.py         # custom tab bar (horizontal + vertical rows)
    ├── sidebar-kit.py     # ctrl+alt+b deck kitten (hover/click/preview)
    ├── pane-state.py      # watcher: per-window activity + agent status
    ├── kittymux_theme.py  # colour tokens derived from your kitty theme
    ├── kittymux_agents.py # agent table, glyphs, status lookup
    ├── kittymux_state.py  # screen markers + the ordered state resolver (pure, tested)
    ├── kittymux_scan.py   # in-kitty scanner, spinner clock, notifier (timers never stack)
    ├── kittymux_layout.py # per-instance bar layout (geninclude) + drag maths
    ├── kittymux_barsize.py# drag-to-resize the vertical bar
    ├── kittymux_git.py    # branch/worktree reader (no subprocess)
    ├── kittymux_deck.py   # deck grouping/layout logic (pure, tested)
    ├── kittymux_ui.py     # the shared look: cards, gauges, chips, tabs, charts (pure, tested)
    ├── kittymux_meters.py # one model (quota, counter, state, spend) for every provider (pure, tested)
    ├── kittymux_usageview.py  # the panel's Usage view (pure, tested)
    ├── kittymux_inboxview.py  # the panel's Inbox view (pure, tested)
    └── collectors/        # usage plugins (_common.py shared helpers)
```

State lives in `${XDG_STATE_HOME}/kittymux` (`0700`, files `0600`).
Override with `KITTYMUX_STATE`. Optional vars: `KITTYMUX_PROJECTS`
(picker root), `KITTYMUX_USAGE_LIVE=1` (opt-in network quota fetch).

## Testing and known limits

See [the testing guide](docs/testing.md) for regression commands, isolated real-kitty smoke rigs,
and the edge cases that still require manual checks. [Compatibility](docs/compatibility.md)
separates live-verified agent markers from expected support. Never run an installer, upgrade,
or UI smoke test against your everyday config to test a change.

## Uninstall

```sh
kittymux uninstall            # dry run: lists exactly what install.sh added
kittymux uninstall --yes      # removes the include lines (kitty.conf is backed up first), symlinks,
                              # generated files, icon font and the Claude Code hooks
kittymux uninstall --yes --purge   # …and the state dir (saved layouts, caches)
```

Only the exact lines and links `install.sh` created are touched. Running kitties keep working until
you reload or restart them.

## Support

kirX is free and MIT-licensed. If it helps, a [star](https://github.com/KitsuneKode/kirx) tells other kitty users it is worth a look, [sponsoring](https://github.com/sponsors/KitsuneKode) pays for the slow work of testing new agent CLIs against real sessions, and an [issue](https://github.com/KitsuneKode/kirx/issues/new) with what was on an agent's screen is how its markers get verified.

## Brand

The mascot is a kitten whose face is split in two colours — two panes. It is also a one-colour glyph in the icon font (traced by `tools/trace-mascot.py`) that the bar header draws next to its title — once that kitty has been restarted after an upgrade, because kitty loads fonts only at start (until then the header simply omits it, never a box). It is original artwork, MIT-licensed with the
rest of the repo (`assets/brand/`; sizes and the 1280×640 social card are built by `tools/build-brand.py`, the notification
badge by `tools/build-notify-icons.py`; how it was made is in [docs/brand/](docs/brand/mascot-prompts.md)).
The logos of Claude, Codex, Devin, Droid, Antigravity, Gemini and the other agents are **trademarks of their owners**, shown only
to identify those tools.


### Persistent agents and usage

`kittymux panel toggle` opens the native kitty Wayland panel from any app. Its Agents view lists every live kitty and acts on the row's own kitty. Bind it to Mod+N in your window manager (a Hyprland snippet, with an optional slide-in rule, is in [Peek, deck and panel](docs/users/peek-deck-and-panel.mdx)). It stays open after jumping, merging or detaching panes. Click **Agents / Usage** or press `u` to switch views; Usage shows provider limits, local activity and reset times, with `↑/↓` to scroll and `r` to refresh. Escape returns to Agents; `q` or the global toggle closes the panel. Its colours follow kitty's theme; quotas marked elapsed describe time, not consumed tokens. Live provider requests remain opt-in (`KITTYMUX_USAGE_LIVE=1`).

`kittymux pick` keeps the searchable agent menu and adds a **Usage** entry. `kittymux usage` opens an overlay inside kitty, or its own window from another app; `--window` always opens a separate window.

The bar keeps the folder line when an alert arrives and gives the alert its own row when the height cap permits. A split count survives narrow bars; the tiny layout map is drawn only when it represents every visible pane. Peek and the deck show a numbered native layout; digit/click selection in Peek changes the preview without focusing the target. Full titles and folders wrap in Peek; arrows scroll.

Hover previews work in the deck and panel. Kitty 0.49.2 sends no idle motion to the native tab bar: right-click or the keyboard Peek is its detail gesture. Kitty's C mouse handler also requires **two visible windows** for native border hit-testing, so a single/zoomed pane uses the bar-side resize grip with the hand pointer; the docked panel has its own resize cursor. We do not modify kitty's C binary.


### Usage dashboard and support tools

Mod+N's persistent Agents and Usage panel uses theme-derived provider cards, distinct quota segments, reset times and recorded history. Press `u` for Usage, `d` for source details, `r` to refresh and Escape to return to Agents. Graph gaps are unrecorded samples; elapsed windows are not quota percentages. Usage skips agent/PR/port scans while visible. Live requests stay opt-in.

`kittymux changes --diff` displays a bounded patch from the run's private baseline. `kittymux doctor --bundle [DIRECTORY]` creates a private local archive of generated versions, feature switches and counts, excluding logs, paths, commands, titles and agent identities. Nav/newtab/scratch and selected session helpers now delegate to validated Python workflows while retaining their shell entry points.
