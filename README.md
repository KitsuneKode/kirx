<p align="center">
  <img src="assets/brand/mascot-256.png" alt="the kirX mark: a split cat face on a rounded damson tile" width="140">
</p>

# kirX

**kirX turns [kitty](https://sw.kovidgoyal.net/kitty/) into a Linux workspace for coding agents.** The sidebar shows who needs you. Press **`ctrl+alt+shift+space`** or run **`kirx palette`** to jump to a tab, start an agent, reopen a session or find an action. Search for **Settings** to change the workspace.

kirX (formerly kittymux) runs inside kitty. Ordinary tabs need no server. For shells that survive closing kitty, you can opt into a Rex server.

## Try it without installing

```sh
git clone https://github.com/KitsuneKode/kirx ~/kirx
~/kirx/tools/try-trial.sh
```

The trial opens a kitty of its own with its own config, state and folder. Your `~/.config/kitty` and your running kitties are never touched, and everything it wrote is removed when you close it. It starts on a short guide beside a stand-in agent (a `sleep` named claude: no real agent runs).

<p align="center">
  <img src="assets/demo.gif" alt="kirX demo: a quiet sidebar shows which agents work and which need you, with their questions; one key goes to the agent that asks, and the card finds a tab by typing" width="720">
</p>

## Install

From a checkout, run `~/kirx/install.sh`. Add `--leader` for a tmux-style prefix on `ctrl+space`. Cargo builds the optional native helpers when available.

Once a Linux release with archives is published, use this command on x86_64 or aarch64:

```sh
curl --proto '=https' --proto-redir '=https' -fsSL https://raw.githubusercontent.com/KitsuneKode/kirx/main/get-kirx.sh | bash
```

The installer checks SHA256SUMS for download errors. With a signed-in GitHub CLI that supports attestations, it also verifies the release workflow. A verification failure stops setup. Otherwise, if verification is unavailable, setup warns that it checked the checksum only. It asks before installing system packages and puts kirX in `~/.local/share/kirx`. Rerun the installer to finish an interrupted setup or repair a damaged download. It backs up edited generated configs and prints the backup paths. Open a new kitty and run `kirx doctor`. Use `kirx doctor --full` for live checks. If your shell cannot find kirX, add `~/.local/bin` to PATH.

You need kitty 0.48+ (tested range 0.49.1–0.51.1) and Python 3. Git adds worktrees and change tracking. Install fzf for the terminal pickers. The sidebar and card use kirX’s Rust painter when built, else Cairo, then text. New installs request pane cards on kitty 0.51.1+ with the drawn sidebar, native encoder and working shaders. Releases include shaders for 0.51.1. Other versions need `slangc`. Use `kirx settings off cards` to keep regular headers.

Coming from another multiplexer? **[What maps to what: tmux, zellij and Rex](https://kittymux.kitsunekode.in/docs/users/coming-from-tmux-zellij-or-rex)**. All docs: **[kittymux.kitsunekode.in](https://kittymux.kitsunekode.in)**.

## What you get

- **A sidebar that knows who needs you.** Tabs under their project, each a mark and a title. One colour in the whole window: the dot of an agent that needs you, with its question under the title. Three dots mean working, a green tick means finished, a red exclamation mark means failed. Colours come from your kitty theme.
- **Command palette (shipped)**, one for everything (`ctrl+alt+shift+space`). What needs you first, then every tab, your sessions, conversations to reopen, a new agent and actions. Activity, usage, settings, keys, themes and folders are pages of the same card. Type to filter, Enter does it, one Esc closes it.
- **Quiet panes.** A soft outline around the pane you are in, a header with its name and place when a tab is split, and panes numbered on screen (`ctrl+alt+e`) so you can jump or swap by digit.
- **Named setups.** Choose **Save tab as setup** in the palette. Search for its name or run `kirx setup morning` to reopen the programs, folders and splits. Review edits before running them.
- **Fork conversation** in the palette opens a separate Claude Code or Codex conversation beside the original. Files are shared. Choose **Fork in new worktree** for separate files.
- **Worktrees.** One branch and folder per agent. `kirx worktree new fix-login codex` makes one, with the ignored files you chose once (`kirx worktree files .env.local`). `kirx worktree put-away fix-login` moves the whole folder to your desktop's Trash, and `kirx worktree restore fix-login` brings it back. Neither deletes a file, and the branch stays.
- **Ideas.** Search for **Ideas** in the palette or run `kirx board ideas` to open a checklist beside your work. **Put in Claude's prompt** pastes the highlighted idea, or the ticked ones as one line, and **Go there** takes you to it. You read it and press Enter yourself. The checklist lives in kirX state and works without Rex.
- **Projects.** Run `kirx projects` to find tabs and earlier conversations by folder. Save a tab for **Start**. **Put away** leaves a project running when every pane is on local Rex.
- **Sessions with names.** `kirx sessions start` or New session in the palette gives a fresh name like `quiet-harbor`. Switching hides a session while this kitty runs. Saving records its layout and can offer to resume agent conversations.
- **Usage and settings.** How much of each plan is used and when it resets, and every switch in one list. Real local numbers or "unavailable", never made up; live quotas are opt-in.
- **Notifications that never steal focus.** A desktop notification when an agent you are not looking at starts waiting, an inbox of every question and finished run, and `ctrl+alt+y` to jump to whoever has waited longest.
- **The agents you run.** Claude Code, Codex, Devin, Gemini, Cursor, OpenCode, Amp, Antigravity and Factory Droid with no setup; grok, qwen, kimi, goose and others through hooks or their window title.
- **Local by default.** Live quotas and persistent Rex workspaces are opt-in. See the [feature status table](docs/users/what-you-can-do.mdx#status-at-a-glance) for beta and planned work.

## How it compares

|  | kirX | tmux | zellij |
|---|---|---|--- |
| What it is | a config layer inside kitty | a terminal multiplexer | a terminal multiplexer |
| A window to look at on Linux | yes, kitty | inside any terminal | inside any terminal |
| Knows which AI agent needs you | yes: state per tab, its question, limits | no | no |
| Command palette | yes | no | no |
| Sessions survive closing the terminal | yes for Rex-backed workspaces, save and restore for ordinary tabs | yes, server-owned | yes, server-owned |
| Floating panes | yes, in separate OS windows | popups | yes |
| Remote hosts | Rex servers behind SSH, or plain SSH | yes | yes |
| Rendering | kitty's GPU renderer, images, ligatures | your terminal's | your terminal's |
| Licence | MIT, open source | ISC, open source | MIT, open source |

Pick the one that fits. kirX is for people who want kitty's renderer and an agent-aware workspace on Linux today. Keep tmux for remote boxes; kirX passes tmux's keys through when tmux has focus.

## Floating panes and persistent workspaces

Use `ctrl+alt+shift+equal` to move a pane into its own floating OS window and back. `ctrl+alt+shift+minus` minimizes or restores all floats. Placement depends on the window manager.

**Work outlives kitty.** With a [Rex](https://www.superlogical.com/rex) server running on this computer, kirX asks once whether to keep tabs running. Say yes and every new shell and agent lives in that server. Close the window, update kitty or lose it to a crash: the programs go on, and the next kitty opens with the same tabs and splits. Closing a tab still ends what runs in it, after the usual question, which says for each program whether it is lost, can be resumed or keeps running. Search **Still running** in the palette, or run `kirx left`, for what runs without a window; Enter opens it and Delete ends it; kirX ends none of it for you. A reboot ends everything: then the layout, folders and agent conversations come back. Without Rex, tabs are ordinary kitty tabs. kirX never installs or starts Rex. Change your answer with **Keep tabs running** in Settings. See [Sessions and restore](https://kittymux.kitsunekode.in/docs/users/sessions-and-restore).

To share one workspace with other Rex clients, open it with `kirx rex workspace --new`. Use `kirx rex detach` to close the view and `kirx rex restore` to return to the last Rex pane while the server is still running. Use `kirx rex running` or search **Still running** in the palette to find Rex panes without a view in this kitty. Press Enter to open one. Opening the last workspace at startup (`kirx settings on rex-autoreattach`) is a separate opt-in.

- **Linux only.** Agent detection reads `/proc`; macOS and Windows are not supported.

The [roadmap](https://kittymux.kitsunekode.in/docs/developer/roadmap) says what is being worked on.

## The mental model

```
OS window ──┬── session: quiet-harbor  (visible: the sidebar shows these tabs)
            ├── session: amber-ridge   (parked: alive and hidden in this kitty)
            └── session: misc          (parked)
```

- **Session** = a named group of tabs for one project.
- Switching sessions hides the current one while this kitty runs. If it has a saved file, kirX tries to update it.
- `ctrl+shift+space` opens **Kitty Home**, the picker for local kitty sessions. Use **Still running** in the palette to find Rex panes.

## Install (details)

The installer checks kitty and Python, backs up
`kitty.conf`, adds the `include` lines, and links kitty’s Python entry points. A checkout also links its helper modules.
It preserves a symlinked kitty.conf and stops on conflicting files. Re-running is safe. Reload with
`ctrl+shift+alt+r`; a *new* kitty window picks up the tab bar (kitty caches a running
instance's `tab_bar.py`). The name changed, the internals did not: Python modules, `KITTYMUX_*` variables and
`~/.local/state/kittymux` keep their names, and `kittymux` stays a command.

An empty config gets these settings. Check them if you have a config already:

```conf
allow_remote_control socket-only
listen_on unix:${XDG_RUNTIME_DIR}/mykitty
```

Both lines are deliberate: `socket-only` stops programs *inside* a terminal (an agent's tool output, a file you `cat`) from controlling kitty with an escape sequence — plain `yes` allows
that — and the runtime directory is private to you, unlike `/tmp`. kirX works fully with this setting (every smoke test runs under it); `kirx doctor` flags `yes` and a `/tmp` socket.
See [SECURITY.md](SECURITY.md).

Arch: `packaging/PKGBUILD` builds `kittymux-git`. A look-only demo with fake agents: `kirx demo`.

## Keymap spine

On install or upgrade, kirX skips any of the five new shortcuts you already mapped in your kitty config. See [Shortcuts](docs/users/shortcuts.mdx#kitty-defaults) for the kitty actions they replace.

| Keys | Action |
|---|---|
| `ctrl+shift+n` | **New session** opens a named shell session in this pane’s folder |
| `ctrl+shift+space` | Kitty Home — manage local kitty sessions |
| In `kirx board ideas` | `a` add, `e` edit, Space tick, `d` delete, `u` undo the last deletion, `K`/`J` move up/down, arrows or Tab select, `c` put in Claude's prompt, `x` in Codex's, Enter on a button does the same, `g` go there afterwards, `r` refresh, Esc cancel or close |
| `ctrl+alt+shift+p` | open Projects on the card, press again to close |
| `ctrl+alt+,` / `ctrl+alt+.` | prev / next session |
| `ctrl+alt+shift+a` | last session |
| `ctrl+alt+t` / `+shift` | new tab beside / at end |
| `shift+←` / `shift+→` | prev / next tab (session-scoped) |
| `ctrl+tab` / `ctrl+shift+tab` | next / prev tab in the order the bar draws (skips folded groups) |
| `ctrl+shift+comma` · `ctrl+shift+period` | move the tab earlier or later |
| `alt+1..9` · `alt+0` | jump to tab N (session-scoped) · `alt+0` = the last tab (not the scratch tab) |
| `ctrl+alt+\`` | flip to previously active tab (MRU) |
| `ctrl+alt+h j k l` | pane nav (`shift+alt+arrows`) · `ctrl+alt+o` last pane |
| `ctrl+alt+1..9` · `ctrl+alt+0` | focus pane **N** of this tab straight away (the digit `ctrl+alt+e` draws on each pane) · `ctrl+alt+0` = the last pane |
| `ctrl+,` | open Settings, press again to close |
| Optional action key | No default. Set `key` in the action’s `action.toml`, run `kirx actions check`, approve and reload the config. A key that is taken, or that kirX cannot check, is refused with the reason. |
| `ctrl+shift+p`, `ctrl+alt+shift+space` or `ctrl+alt+v` | **palette**: one searchable list of what needs you, every tab, conversations to reopen, a new agent and a few actions, on a card over your panes. `⏎` or a click does it, one `esc` (or a click beside it) closes it, Ctrl+U clears the text. A different page shortcut switches pages. The same shortcut closes the page. Search **Projects** to open a folder, find a tab or resume a conversation. Backspace with an empty search goes back. Search **Still running** for Rex panes without a view here or **End shell** to stop the current Rex program everywhere. With Rex running, bare `1`–`9` opens a numbered Rex session while the search field is empty. Type an empty session’s name and press Enter to start its first local shell (`kirx palette` from a shell) |
| `ctrl+alt+shift+j` | **join**: move this tab's panes into another tab as splits, keeping their shape — you pick the tab in a list (its keys are in its footer; `kirx join` from a shell) |
| `ctrl+alt+shift+semicolon` | pane controls: `h/j/k/l` swap neighbours · `r` rotate · `s` swap split sides · `e` equalize · `a` choose a pane; Escape cancels |
| `ctrl+alt+e` · `ctrl+alt+shift+y` | number every pane on screen, press its digit to **focus** it · to **swap** with it (tmux's display-panes) |
| `ctrl+alt+shift+o` then `c` `x` `d` `u` `o` `a` `g` | **spawn** claude · codex · devin · cursor · opencode · agy · grok in a new tab (`shift` + letter: split right) in the current directory |
| `ctrl+alt+shift+u` | reopen the agent conversation you closed last (it asks before resuming) |
| Ctrl+Shift+click a localhost web link | Open a site from a remote pane launched with `kirx rex open`. Search **Port forwards** in the palette to open it again with Enter or stop it with Delete. |
| Ctrl+backslash twice | detach from a Rex terminal inside `kirx rex attach` |
| `ctrl+alt+shift+backspace` | bring back the tab or pane you closed last. For 30 seconds it is the same program, still running, in the same place (**Undo** at the foot of the sidebar does the same; `kirx settings set undo-close 1m`, `5m` or `off`). Later it is a new shell in its folder, beside the pane it was next to (an agent's conversation comes back with `ctrl+alt+shift+u`). The last tab of a window is not kept: it closes for good |
| `ctrl+alt+shift+,` / `ctrl+alt+shift+.` | back / forward through the panes you were in, across tabs, like a browser's history |
| `ctrl+alt+shift+equal` · `ctrl+alt+shift+minus` | float this pane over the kitty window (again: back in its tab) · minimize every floating pane, or bring them back (they keep running) |
| `ctrl+shift+d` | split in the same folder, right for a wide pane or below for a tall one |
| `ctrl+alt+enter` · `ctrl+shift+enter` | split below · split to the right. The new pane stays local or in the same Rex session and folder, including leader splits |
| `ctrl+alt+space` | cycle layout — splits ↔ stack |
| `ctrl+alt+d` / `+shift` | pane → new tab / chooser · `ctrl+alt+shift+c` shows/hides pane title bars (the drag handles) |
| `ctrl+alt+z` / `alt+shift+=` | zoom pane (fills the whole tab on both axes; press again to restore; on stack it already does) / equalize |
| `ctrl+alt+i` (×2) | cwd pill → detail card (copy path/branch) |
| `ctrl+alt+u` | usage: how much of each plan is used and when it resets |
| `ctrl+alt+g` | **activity**: every agent in every kitty, what needs you first, with what it asks. On Linux, memory and CPU per agent, where there is room. For all panes use `kirx activity --json --all-panes`. `⏎` goes there, `tab` reads the whole request |
| `ctrl+alt+y` | jump to the next agent waiting on you (round-robin, longest-waiting first) |
| `ctrl+alt+shift+g` | new agent in its own git worktree + tab |
| `ctrl+alt+b` · `ctrl+alt+shift+b` | show or hide the sidebar · order it by project or by activity |
| `ctrl+alt+;` | send a prompt to a background agent pane |
| `ctrl+alt+shift+e` | move the tab bar: left → bottom → top → right (this kitty only) |
| `ctrl+alt+\` | bar mode: full → slim rail → hidden ("zen") |
| `ctrl+alt+shift+[` / `]` | narrower / wider sidebar |
| `ctrl+alt+shift+l` | pick a layout preset (sidebar, rail, right-sidebar, bottom, top, zen) |
| *drag the bar's inner edge* | resize the vertical bar with the mouse |
| `ctrl+alt+/` | every key, searchable, read live from your conf |
| `ctrl+alt+shift+/` | last command output in pager |
| `ctrl+shift+f` or `ctrl+shift+/` | **Find in terminals** (`kirx find`). Tab cycles Pane, Tab and All. Enter and Shift+Enter step through hits. Click a scope to switch. In All, click a result or press Enter to jump. Esc or a click outside restores the view. |
| `ctrl+alt+[` / `]` | jump between shell prompts in scrollback |
| `ctrl+alt+PgUp` / `PgDn` · `ctrl+alt+Home` / `End` | scroll the scrollback a page · to the oldest output / back to the live screen |
| *kitty's own, still on* | `ctrl+shift+↑↓` or `j k` a line · `ctrl+shift+z` / `x` prompts · `ctrl+shift+h` scrollback in a pager (`/` searches) · `ctrl+shift+g` last command's output · `ctrl+shift+e` open a URL by letter · `ctrl+shift+f3` command palette (search every action) |
| `alt+shift+hjkl` | resize pane (about 3 columns a press) |
| `ctrl+alt+q` | close pane (asks about local programs, keeps Rex work running) |
| `ctrl+shift+w` · `ctrl+shift+q` | close pane · close tab. Rex work keeps running. A verified idle Rex shell closes with undo. If something would be lost, a small card asks first and says why: an agent that is **working or needs you**, a running program ("nvim is still running."), or a run that finished or failed and you have not looked at. Automatic leaves an idle shell alone. Cancel is selected first. Press `y` or repeat the shortcut to close. Escape keeps it. Holding the key does not answer. Without the drawn sidebar on kitty 0.51.1 its row in the bar asks ("Close? Press again") and the same key within 4 s closes. If the row is hidden, kitty can show a dialog. `ctrl+alt+q` and the leader's `x` / `X` ask the same way. `kirx settings set closeguard always` asks every time, `never` stops asking. The question shows how long you can undo. After that, foreground jobs get one second to exit. `kirx left` lists detached work. |
| `ctrl+alt+shift+s` | save session now |
| `ctrl+space` then a key | **leader mode** (opt-in: `install.sh --leader`) — `?` shows the card |

When tmux is focused, only the keys tmux actually binds pass through
(`shift+←/→`, `ctrl+alt+←/→`, `ctrl+alt+z`) — everything else stays kitty's.
On Hyprland's scrolling layout the `ctrl+alt+` layer is WM-owned — kirX
uses `ctrl+alt+g` (not `+a`), `shift+alt+arrows`, `ctrl+alt+0`, `ctrl+alt+q` so
nothing gets silently swallowed.

## Give several agents one task

To start the same task in separate worktrees, run `kirx fanout "fix the login bug" claude,codex --name fix`. Each agent finds the task in a private file in its own worktree. Use `kirx fanout - claude,codex < task.txt` for a task with anything secret in it. See [fanout](docs/launcher.md).

## Attach a Rex terminal

With a Rex server already running, use `kirx rex attach work` in a pane to attach to the focused terminal of the Rex session named `work`.

For a Rex server on another machine, add it to Rex as `ssh://HOST` and open its sessions from the palette, or run `kirx rex open work -S ssh://HOST`. A machine you paired with `rex pair` opens without ssh, through Rex's own encrypted connection. kirX shares your own `ssh` connection and settings. If the machine refuses Unix socket forwarding, kirX uses Rex over SSH commands and can open extra connections for many panes. Both clients also accept Unix sockets and ports of this computer, such as the local end of a tunnel, and nothing else.

On Linux, `./install.sh` builds a small Rust client for Rex panes when Cargo is available. New panes use it automatically. Open panes keep running. If the client is missing or cannot start, kirX uses Python. Run `KIRX_REX_ATTACH=python kirx rex attach work` to use Python for one attachment.

Use `kirx rex open work --split` to keep your shell and open the block beside it.
Use `kirx phone` to open the same terminals in the Rex app on an iPhone or iPad.
You can also use a block ID or pass `-S` to select a server. Closing the pane leaves the block running.
If the connection drops, the pane keeps its last screen and reconnects by itself. Keys typed meanwhile are not sent.
Workspace and restore commands report opened, reused and failed panes. A partial failure exits nonzero. Retry to reuse panes already open.

If the server is on another machine, open a localhost web link as usual. kirX uses `rex forward open` to listen on this computer's loopback interface until the pane or connection closes. A `localhost` link keeps its hostname when the IPv6 port is free. Slow or failed opens use a quiet desktop notice. Search **localhost** for ports Rex has reported, or type a port in **Port forwards**. Use `kirx settings off rex-links` to leave clicks to kitty.

See the [Rex CLI reference](docs/users/cli-reference.mdx#kirx-rex).

## Your own actions

In kitty, run `kirx actions new sample`, `kirx actions check sample` and `kirx actions try sample --json`. Read the command, then click **Approve and run** or press Tab and Enter. Search for **sample** in the palette or right-click a tab. Edit the program and manifest under `~/.config/kirx/actions/sample`. Any language works. Actions run as you, without a sandbox. Changes to its files or to the program it starts need fresh approval.

From a script, `kirx ask "Branch name"` reads text and `printf 'short\nfull\n' | kirx pick` reads a choice. See [the guide and examples](docs/users/actions.mdx).

## Spawn, pick, reopen, mute

`ctrl+alt+shift+o` then `c`/`x`/`d`/`u`/`o`/`a`/`g` starts claude/codex/devin/cursor/opencode/agy/grok in a new tab (with `shift`: a split) in the current directory — `kirx spawn claude,codex,devin` opens several.
`ctrl+alt+v` (or `kirx pick --menu rofi` bound in your window manager) is one searchable list of what needs you (longest-waiting first), every running agent, conversations you closed and a new agent;
`ctrl+alt+shift+u` reopens the one you closed last. `kirx notify mute 1h` / `kirx snooze 1h` quiet popups and bells without losing anything (the inbox keeps it all). `alt+p` pins a conversation to the top of the list (never aged out), `alt+s` settles it away (old closed ones settle after 3 days). The bar shows how long a tab has been waiting/working (`1m !`) and flags agents started with approvals off (`⚠`). [docs/launcher.md](docs/launcher.md)

## Agent status

Every tab with an agent in it shows exactly one of these, and the sidebar, the activity page, the pane
headers and the `ctrl+alt+y` jump queue all show the *same* one:

| Mark | State | Meaning |
|---|---|---|
| a dot in your accent colour, bold title | **needs you** | it is asking something, or it hit a usage limit. The question or the reset time stands under the title |
| three quiet dots | **working** | the agent is busy. The mark stands still |
| a red exclamation mark | **error** | the agent reported an error; the message stays, and it is not a finished run |
| a green tick | **done** | it finished while you were looking elsewhere; clears the moment you focus it |
| *(nothing)* | idle | an agent is running but not doing anything |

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

**Splits.** A split tab shows the most important state of all its panes and how many more there are (`+1`); each pane's own header
says what runs there and wears the same mark. Jumping to a tab that needs you lands on the pane that is asking.

### Where is this tab?

The sidebar groups local tabs by project. The drawn sidebar lists Rex windows under their session name. A window open here appears once. Only remote sessions show a machine name. `ctrl+alt+shift+b` switches the full drawn sidebar to one row per agent. Click a heading to fold Needs you, Failed, Working, Done or Other tabs. Click a question or failure for its request card. Drag across the message to select text. Mark all as read clears Done in this window.

**Across the window.** Run `kirx layout preset top` or `kirx layout preset bottom`. On kitty 0.49.1 and 0.51.1, `./install.sh --cards` supplies the optional encoder. With a painter, slangc and `pxbar` on, each tab shows its app and status. Agent tabs share one width and shrink together, dropping to icons together when tight. Hover over a tile to read a hidden name. Use the arrows to page through a crowded strip. Click the sidebar button to move the tabs back. The strip stays up with one tab unless you run `kirx settings on hide-single-tab`. Other builds keep the single text row.

In the text sidebar (neither painter available or `kirx settings off pxbar`), a row has a second line that says where it is:
`project[:worktree]/inner  branch`. In a narrow bar the branch goes first, then the path; a long name is cut in the middle, never dropped.
**Pane headers** carry the same line after the name (`nvim src/main.rs  alpha/src/ui  ⑂ main`). They show when a tab is split;
`kirx headers always|splits|never` changes that, `ctrl+alt+shift+c` shows them for now, and `kirx settings off panetitle` hands them back to
kitty's own title.

### Settings

Choose **Settings** in the palette or run `kirx settings`. The ones that change what you see:

| Switch | What it does | Default |
|---|---|---|
| `pxbar` | draw the sidebar and the palette as a picture (off: plain text) | on |
| `folder` | the project and branch line under each tab of the plain-text bar | on |
| `panetitle` | name, place and state in each pane's header (kitty ≥ 0.49.2) | on |
| `titles` | a tab is called by its task, or by its project when the title is only a product name or an agent's reply; titles are cut at a word | on |
| `sudo` | a notification when `sudo`/`doas`/`su`/`pkexec` waits for your password in a pane you are not looking at (fixed text; the line on screen is never stored) | on |
| `loginprompt` | the same for `ssh` and `git` asking for a passphrase, a password or to trust a host | on |
| `pkgprompt` | the same for `pacman`/`paru`/`yay`/`apt`/`dnf` waiting for a yes or a no | on |
| `socketlink` | a link at `/tmp/mykitty-<pid>` to kitty's real control socket, so scripts written for `listen_on unix:/tmp/mykitty` still find it | on |

A setting from an older kirX that no longer exists (`hue`, `density`, `motion`, …) still answers, with one line that says why.

```bash
kirx settings                 # what is on, and where each setting comes from
kirx settings off titles      # one piece off (flag file in ~/.local/state/kittymux)
KITTYMUX_TITLES=off kitty     # or per process, by environment — the environment wins
```

### When you are elsewhere

Everything below only fires for an agent **you are not looking at**; focusing it clears it.

| Cue | When | Turn it off |
|---|---|---|
| the dot on its row | any tab, any pane of it (a question in a split you are not in still lights the tab) | — |
| a dot on the sidebar's activity button | an agent in **any** tab of the window needs you | — |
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

`ctrl+alt+shift+s` (or `kirx sessions save NAME`) saves with kitty's own `save_as_session` and then rewrites eligible agent windows to resume commands — `claude … --resume <id>`,
`codex resume <id>`, `grok --resume`, `droid -r`, `agy --conversation`, … — review the proposed arguments with `i`. By default a rewritten agent window **asks** first (Enter resume · n new · s shell · a all; `KITTYMUX_RESUME=auto` skips the question). kirX **autosaves** too. `kirx sessions restore last` opens the newest session file, including manual saves and recovery files. Confirmed application quit also captures the latest layout natively before teardown, then publishes it through an offline worker; cancellation leaves it alone. `kirx sessions new api --template agent` makes a ready project session (templates: plain, agent, duo, review). Nothing is guessed: each CLI's own `--help` is probed first, ambiguous
cases (two windows, no exposed id) are restored as saved rather than opening one conversation twice, and `kirx sessions list` shows what would happen and why. Details, the per-agent table and how
to add an agent: [docs/sessions.md](docs/sessions.md). The **journal** keeps a limited record of recent agent activity (`kirx sessions history` for the numbers, `kirx sessions recover`
after a crash).

### The inbox — questions, permissions, usage limits, finished runs

Everything that wants your attention is a typed event in one private store — what the agent announced **itself** (its own OSC 9/99 notification, captured natively from kitty's notification
pipeline), its hooks, and what the screen shows — de-duplicated into one event and one popup per occurrence. `kirx inbox` lists them (`●` needs you, `!` failed, `✓` finished, `⊘` a limit with its reset countdown),
`kirx inbox jump` focuses the one that needs you, `ack`/`clear` tidy up, focusing a window acknowledges it. A completion is a popup only if the agent said it finished itself (or the run was
long); a finish inferred from a quiet screen is in the inbox and the bar but does not interrupt you. `~/.local/state/kittymux/inbox-snapshot.json` is the stable file a shell panel watches:
see [docs/inbox.md](docs/inbox.md) and the Quickshell sample in [`addons/quickshell/`](addons/quickshell/README.md) (a sample against the documented contract; untested here).

Press `Tab` on an agent in the Activity page to read its request and answer it. **Allow** and **Deny** go to the permission hook of Claude Code, Codex or Devin, for exactly the request on the card. If the hook is missing, **Allow and deny from here** shows which file changes and asks once. Until then **Deny** cancels a Claude Code or Codex request with Escape. **Reply** puts your words in the prompt of Claude Code, Codex or Antigravity, and you press Enter. Everything else opens the pane. `kirx answer KEY` does the same from a kitty pane. An agent cannot allow its own request by accident or with one command, but [a program that runs as you can](SECURITY.md#known-limits). See [what works with each agent](docs/users/notifications-and-inbox.mdx#what-works-with-each-agent).

Use `kirx-mcp` as a local stdio server to list tabs and unread events, read a redacted screen tail and wait for the next change in any pane. In a kirX pane it can also open, type in and close panes of its own once you run `kirx grant`. `kirx events` prints the same changes for a script, one JSON object per line. If you set `KIRX_MCP_ALLOW_ANSWER=1` for the server, you must still confirm each decision in a local Zenity dialog. See the [MCP setup and tool limits](docs/developer/attention-protocol.mdx#connect-an-mcp-client).

### `kirx explain` — why is it in that state?

A "finished" or "needs you" you did not expect is now diagnosable instead of a guess:

```
$ kirx explain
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

## Work with coding agents

Run `kirx skill show` for a review handoff, tests beside you and a dev server. Use `kirx grant TARGET` to let the agent in a pane start commands as you, until that agent ends. `kirx grant --list` shows who may and `kirx revoke TARGET` or `kirx revoke --all` takes it back at once. From that pane, `kirx open --split --json -- python3 -m unittest` keeps focus where it is. Save the returned ID for `kirx wait ID --exit`, `kirx read ID` and `kirx close ID`. Use `kirx send ID TEXT` only with plain programs.

## Drive a terminal app without a display

On Linux with Rex and Bubblewrap installed, try a private terminal in a temporary home with no network.

```sh
kirx app open --size 80x24 -- cat
kirx app type hello
kirx app check hello
kirx app close
```

Use `kirx app press --time down` to measure a response. Use `kirx app shot menu.png --rows 4-9` for a crop or `kirx app record start` followed by `kirx app record stop demo.gif` for motion. Pictures require Pillow and may contain private text. Add `--json` for scripts. Use `kirx app fuzz --for 60s --forbid q -- CMD` for a long session that skips a quit key. Print the short skill with `kirx skill app --print`. See the [agent guide](docs/developer/app-driver.mdx) for mouse input, snapshots, sandbox limits, seeded fuzzing, replays and the optional MCP tool.

## Agent status hooks (optional)

Hooks add what the screen cannot say — the exact message an agent is waiting on and instant
transitions — and are used as an input alongside the screen.

```sh
kirx skill setup          # teach agents to run kirx skill show for the current guide
kirx hooks --install      # merges the Claude Code hooks into ~/.claude/settings.json (backup first, idempotent)
kirx hooks --devin --install  # Devin CLI permission hook for exec
kirx hooks --codex --install  # Codex permission hook
kirx hooks --install --ask  # also allow and deny Claude's requests from the card (opt-in; the card offers it too)
kirx hooks --remove       # takes exactly those entries back out (backup first; every other hook untouched)
kirx hooks                # or just print the snippet
```

`bin/mux-status <working|waiting|done|error|idle>` is what the hooks call. It sets two window
variables — `kittymux_status` and `kittymux_msg` — that the watcher records and the bar
redraws on instantly. The message comes from `--msg`, from the hook's JSON on stdin
(Claude Code `Notification` → `.message`) or from a JSON last argument (Codex `notify` →
`.last-assistant-message`). It writes the OSC 1337 `SetUserVar` escape to the tty (works
over ssh, no socket needed) and falls back to kitty remote control. A stalled hook times out and returns success. Incorrect arguments exit with code 2.

On Linux, `./install.sh` also tries to build Rust helpers for `bin/mux-status` and `kirx tabs --json`. If Cargo is unavailable, the build fails or a helper is missing or incompatible, the shell hook and Python tab reader still work. Set `KIRX_NATIVE_HOOKS=python` to use both fallbacks or `KIRX_NATIVE_HOOKS=native` to select compatible helpers. Plain `kirx tabs` stays in Python.

Notifications and the "elsewhere" cues are covered under [Agent status → When you are elsewhere](#when-you-are-elsewhere).

Claude Code hooks, by hand:

```json
{
  "hooks": {
    "UserPromptSubmit": [{ "hooks": [{ "type": "command", "command": "~/kirx/bin/mux-status working" }] }],
    "PostToolUse":      [{ "hooks": [{ "type": "command", "command": "~/kirx/bin/mux-status working" }] }],
    "Notification":     [{ "hooks": [{ "type": "command", "command": "~/kirx/bin/mux-status waiting" }] }],
    "Stop":             [{ "hooks": [{ "type": "command", "command": "~/kirx/bin/mux-status done" }] }],
    "SessionStart":     [{ "hooks": [{ "type": "command", "command": "~/kirx/bin/mux-context || true" }] }],
    "SessionEnd":       [{ "hooks": [{ "type": "command", "command": "~/kirx/bin/mux-status idle" }] }]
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
| `s` `P` | Kitty Home · Projects page |
| `a` `w` `g` `v` `;` | activity · **next waiting agent** · new worktree agent · palette · send prompt |
| `b` `B` `u` `i` `e` | show or hide the sidebar · its order · usage · location pill · bar edge |
| `f` `,` `.` | pixel bar: open every folded group (again: fold back) · page the tab list up · down |
| `?` | every key |

The default leader is `ctrl+space`. If you use nvim-cmp (which binds `<C-Space>`), pick another
with `--leader=ctrl+a`.

## Theme & colours

Nothing is hardcoded to a palette. `python/kittymux_theme.py` derives every
colour from your live kitty theme — pane, sidebar tint, active row, separator,
status colours (from the ANSI slots, contrast-checked) — so it follows theme
switches. Set `KITTYMUX_ACCENT=#rrggbb` to pin the accent (default: your
theme's `active_border_color`).

## Agent usage collectors

`ctrl+alt+u` lists each plan with how much is used and when it resets; `kirx usage --print` prints the same as text. A recent rice T3 cache
supplies separate accounts without another provider connection.

`python/collectors/*.py` — one file per provider, auto-discovered:

```python
def collect() -> dict:       # pure local reads, no spawns
def live(cached) -> dict:    # optional, only when KITTYMUX_USAGE_LIVE=1
```

Ships with codex (rollout rate-limit snapshots), claude (reconstructed
5h billing window + weekly burn), cursor (plan + AI-lines share), devin
(session/token activity). Add your own by dropping a file in — a broken
collector never breaks the page.

With `KITTYMUX_USAGE_LIVE=1`, collectors that expose `live()` also fetch
real quotas, cached ≥5min: claude via the OAuth usage endpoint, cursor via
`DashboardService/GetCurrentPeriodUsage` (monthly auto/api model pools +
spend), devin via `SeatManagementService/GetUserStatus` (daily/weekly
quota + overage balance). Network is strictly opt-in — everything works
offline. Failed requests also back off for five minutes; previous quota rows remain visible
with an unavailable/stale diagnostic. Authentication is sent through curl's stdin, not its
process arguments.

The local five-hour Claude bar is **elapsed time, not quota consumed**. Devin's local activity shows
cumulative totals for sessions modified today, not exact daily consumption.

## Tab bar layout & resizing

Layout is **per kitty instance** (all OS windows of one kitty share it), takes effect
instantly and survives config reloads: `kirx layout <mode|edge|width|preset|pick|default|show>`.
A new kitty starts the way you last left one (and with your own kitty.conf if you never chose a layout); `kirx layout default` pins a layout as the start instead, `kirx layout default clear` goes back to following your last choice.

**Layout shortcuts** apply to every window in the same kitty process.

| | |
|---|---|
| `ctrl+alt+b` | show or hide the sidebar |
| `ctrl+alt+\` | full sidebar → compact rail → hidden → back |
| the button at the top left | switch between the full sidebar and rail without reloading the config |
| `ctrl+alt+shift+e` | move the bar: left → bottom → top → right (vertical sidebar or horizontal bar, top included) |
| `ctrl+alt+shift+l` | pick a preset: sidebar, rail, right-sidebar, bottom, top, zen |
| `ctrl+alt+shift+[` / `]` · drag the edge | narrower / wider sidebar |
| `kirx layout …` | the same from a shell: `mode`, `edge top`, `width 30`, `preset rail`, `show` |

**Compact rail.** On Linux with kitty 0.51.1 the drawn rail aims for 48 logical pixels, rounded to your font’s cells. A corner badge shows what needs you, what failed or what finished. Three dots mean working. Hover to see the full title, project, app, latest message and panes. With shaders on, the badge becomes a close button. Middle-click also closes a tab through the same busy-agent check.

**Drag to resize.** Pull the sidebar's right edge. In a tab with splits the pointer turns into kitty's own resize arrow there; in a
single-pane tab kitty has no border to hit-test, so the cursor stays kitty's hand. The pointer is captured for the drag, so it works even
outside the bar; release saves the width for this kitty.

- never narrower than 16 columns (a drag from the rail promotes it to the full sidebar);
- never wider than a third of the window — kitty's own cap for vertical bars — or 60 columns;
- a drag that goes silent for 2.5 s is abandoned, so the mouse can never stay captured.

A long title fades out at the edge. Click a tab to open it. **Right-click a tab** to rename or split it, open it in its own window, mark it read, mute it, copy its folder path or close tabs. With the drawn sidebar on kitty 0.51.1, right-click a project, an empty spot or a pane card’s header for its own menu. Arrows wrap, letters jump and Escape closes the menu. Menu closes follow the same close setting as the keyboard. One question covers the whole batch and counts agents who need you before those still working. A desktop notice explains any tabs left open after a change. Search and its pages open a little above
the centre of the whole window. The panes keep drawing behind them. Esc or a click outside returns to the original pane.
Set `KITTYMUX_DEBUG=1` to log drag errors to `barsize-debug.log`.

In activity order, Close and the cross on an agent row close only its pane. Drag the row to move the tab. Folded requests and failures keep their coloured counts across config reloads.

### Reordering tabs, and moving splits ↔ tabs

Kitty has native drag and drop; kirX makes it work in the vertical bar:

- **Reorder tabs** — press and drag a tab in the bar. A tab swaps once you pass the middle of the one you're crossing, so the order follows your hand instead of jumping (kitty's own drag teleported the grabbed tab to the top and cascaded swaps between tabs of different heights; both are fixed and covered by a real-pointer test). (Kitty used to treat the blank line between
  vertical tabs as "no tab", so dragging over it threw the tab to the end of the list; the gap now
  belongs to the nearer tab, and clicking it selects that tab.)
- **Split → tab** — fastest: `ctrl+alt+d` (focused pane → new tab). By mouse: press `ctrl+alt+shift+c` to show a thin title bar on every pane (they are hidden
  otherwise, so splits stay clean), drag one onto **"+"** or empty bar space to turn that split into its
  own tab, then press the key again to hide the bars.
- **Tab ← split** — drag a pane's title bar onto **a tab in the bar** to move the split into that tab.
- **Re-split** — drop it on another pane's edge to insert it there, or on that pane's title bar to swap.
- **Keyboard** — `ctrl+alt+d` pane → new tab · `ctrl+alt+shift+d` pane → a tab you pick (a one-pane tab
  moved this way *is* "tab → split") · `ctrl+alt+shift+j` this whole tab → a tab you pick, as splits, keeping its shape (type to filter, ↑/↓ or hover to choose, `⏎` or a click joins, `Tab` picks the side, `Ctrl+T` flips whole tab / only this pane, `Esc` clears the filter, then closes) · `ctrl+shift+comma` or `ctrl+shift+period` move the tab itself.

### Click a `file:line`, take a screenshot (kitty ≥ 0.49.2)

- **`src/app.py:42` is a link.** `ctrl+shift+click` it (in an agent's output, a compiler error, a stack trace) and it opens in `$VISUAL`/`$EDITOR`
  at that line (`nvim`/`vim`/`nano`: `+42`; `hx`/`micro`/`zed`: `file:42:7`; `code`/`cursor`: `--goto`). Relative paths resolve against the pane's folder,
  then its git root. The text is validated and never run by a shell; a missing file opens nothing. `install.sh` links `open-actions.conf` for you only
  if you have none (yours is never touched; otherwise it prints the two lines to add).
- **`kirx screenshot [--tab|--window] [file]`** — a PNG rendered by kitty itself (default `~/Pictures/kittymux-<time>.png`, mode 0600: it can show anything that was on screen).

On kitty 0.49.1 none of these options are written to your config at all (they would be config errors there); `kirx doctor` suggests updating — 0.49.2 also fixes a
file-transfer confirmation bypass.

## Every key (`ctrl+alt+/`)

Every key, mouse gesture and `kirx` command on one page of the palette, read live from your generated conf so it cannot drift. **Just type to
search**: all words must match, any of section, key or description. `kirx keys` lists the chords your own config and kirX both define.

**Panes by number:** `ctrl+alt+e` draws a digit on every pane of the tab (tmux's display-panes) and the digit focuses it; `ctrl+alt+1..9` jumps straight to pane N (`ctrl+alt+0` to the last). Want letters instead? `visual_window_select_characters asdfghjkl` in your kitty.conf; the direct keys stay numeric.

## Upgrading

```sh
kirx upgrade                 # downloaded release, then open a new kitty
kirx upgrade --rollback      # switch back to the previous download
git pull && kirx upgrade     # checkout, refresh links and reload twice
```

Reloading is enough for the tab bar, scanner and helpers — your sessions and processes are untouched.
(`pane-state.py` itself is cached by kitty for the life of the process; it now only holds hook state, so
nothing user-visible depends on restarting.)

## Layout

```
kirx/
├── kittymux.conf          # options (path-free)
├── kittymux-keys.conf.tpl # keybinds → rendered by install.sh
├── install.sh
├── lib/mux.sh             # session model + remote-control plumbing
├── bin/mux-*              # sessionizer, nav, cycle, agents, save…
├── bin/mux-status         # agent hooks → window status (working/waiting/done)
├── tests/                 # python3 -m unittest discover -s tests
└── python/
    ├── tab_bar.py          # what kitty loads: the bar's rows, drawn or as text
    ├── kittymux_barpx.py   # the sidebar as a picture (pure, tested)
    ├── kittymux_cardpx.py  # the palette's card as a picture (pure, tested)
    ├── kittymux_paint.py   # text, icons and shapes for both
    ├── palette-kit.py      # the palette kitten; modal-kit.py opens it on a page
    ├── kittymux_pages.py   # activity, usage, settings, keys… as plain lists (pure, tested)
    ├── pane-state.py       # watcher: per-window activity + agent status
    ├── kittymux_theme.py   # colour tokens derived from your kitty theme
    ├── kittymux_agents.py  # agent table, marks, status lookup
    ├── kittymux_state.py   # screen markers + the ordered state resolver (pure, tested)
    ├── kittymux_scan.py    # in-kitty scanner and notifier (timers never stack)
    ├── kittymux_layout.py  # per-instance bar layout (geninclude) + drag maths
    ├── kittymux_barsize.py # drag to resize, clicks on the sidebar
    ├── kittymux_git.py     # branch/worktree reader (no subprocess)
    ├── kittymux_meters.py  # one model (quota, counter, state, spend) for every provider (pure, tested)
    └── collectors/         # usage plugins (_common.py shared helpers)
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
kirx uninstall            # dry run: lists exactly what install.sh added
kirx uninstall --yes      # removes the include lines (kitty.conf is backed up first), symlinks,
                              # generated files, icon font and the Claude Code hooks
kirx uninstall --yes --purge   # …and the state dir (saved layouts, caches)
```

The installer keeps downloaded versions for reuse. Remove the version folders after closing any kitty using them if you need the space. Running kitties keep working until
you reload or restart them.

## Support

kirX is free and MIT-licensed. If it helps, a [star](https://github.com/KitsuneKode/kirx) tells other kitty users it is worth a look, [sponsoring](https://github.com/sponsors/KitsuneKode) pays for the slow work of testing new agent CLIs against real sessions, and an [issue](https://github.com/KitsuneKode/kirx/issues/new) with what was on an agent's screen is how its markers get verified.

## Brand

The kirX mark is a split cat face on a damson tile (`assets/brand/`; vector sources and colours in `assets/brand/colours.json`, sizes and the 1280×640 social card built by `tools/build-brand.py`, notification icons by `tools/build-notify-icons.py`). The icon font's existing glyph (U+E0F9) stays unchanged for running kitties. Original artwork, MIT-licensed with the rest of the repo.
The logos of Claude, Codex, Devin, Droid, Antigravity, Gemini and the other agents are **trademarks of their owners**, shown only
to identify those tools (`assets/logos/sources.json` lists their sources and brand guideline links).


### Agents and usage from anywhere

`kirx activity`, `kirx usage` and `kirx settings` open the same pages in the kitty you used last. Outside kitty, bind `kirx pick --menu rofi`
in your window manager to reach any agent. `kirx usage --window` opens a window of its own and `kirx usage --print` prints text.
Quotas marked elapsed describe time, not consumed tokens. Live provider requests remain opt-in (`KITTYMUX_USAGE_LIVE=1`).

### Support tools

`kirx changes --diff` displays a bounded patch from the run's private baseline. `kirx doctor --bundle [DIRECTORY]` creates a private local archive of generated versions, feature switches and counts, excluding logs, paths, commands, titles and agent identities. Nav/newtab/scratch and selected session helpers now delegate to validated Python workflows while retaining their shell entry points.
