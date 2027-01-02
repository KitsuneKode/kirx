# The inbox — one place for everything that wants your attention

kirX turns every important thing an agent does into a **typed event** in one shared, private store, decides separately whether it also
pops up, and exposes the result as a stable file + CLI so other tools (a Quickshell panel, waybar, a script) can build on it.

## Where events come from, most authoritative first

| Source | What it is | Confidence |
|---|---|---|
| `agent` | what the agent announced **itself**: its own OSC 9/99/777 desktop notification, captured natively from kitty's notification pipeline (`NotificationManager.is_notification_filtered` receives it with the window it came from, before our `filter_notification` rule drops the agent's own popup), or its Stop/Notification hook | high |
| `hook` | the agent's hooks (`mux-status`: UserPromptSubmit/PostToolUse/Notification/Stop/SessionEnd) | high |
| `screen` | positive evidence read off the pane's screen (a permission prompt, usage-limit text, a busy marker that went quiet) | `low` for a completion (an inference), `high` otherwise |

An agent notification is classified from **what it said** (`kittymux_inbox.classify_text`); anything it does not recognise is `info`, never guessed into a
completion. Claude's "waiting for your input" is its idle notice (it finished a minute ago), kept as `info` with `tag: idle-notice`, not a new completion.

## Event kinds

| kind | severity | meaning | popup |
|---|---|---|---|
| `permission` | needs-you | an approval prompt (Allow this command? Do you want to proceed?) | yes |
| `question` | needs-you | the agent asks you something | yes |
| `limit` | warn | usage/rate limit reached; `reset_at` is parsed from "resets in 2h 30m" / "resets at 5pm" when present | yes, once per agent per reset |
| `done` | info | a run finished | **only if the agent said so itself** (hook / its own notification) after ≥ 15 s of work, or if inferred from the screen alone after ≥ 60 s; shorter screen-only finishes are inbox + bar only |
| `error` | warn | the agent reported a failure | yes when it is an OSC 7501 status report (the message is the body); a failure only mentioned in other text stays inbox only |
| `info` | info | anything else the agent said | inbox only |

The same occurrence reported by several sources inside 45 s is **one** event (`sources: ["agent","screen"]`, `count` > 1) and **one** popup. Focusing a window
acknowledges everything it reported (`status: read`). `kirx explain` shows, per decision, why a popup was or was not shown.

`sources` (plural) is who reported the event: `agent`, `hook` or `screen`. `source` (singular) is what the event is about: `agent` for an agent, `tool` for a
password or yes/no prompt (`sudo`, `ssh`, `git`, `pacman`, `paru`, a login). A sudo prompt is therefore `sources: ["screen"]` and `source: "tool"`, with `agent`
set to the program name. An event written before this field has no `source`; treat that as an agent. Adding the field did not change `version`.

## Files (state dir: `$KITTYMUX_STATE` or `~/.local/state/kittymux`, all mode 0600)

- `inbox.jsonl` — append-only operations, safe for several kitty processes to write at once (`O_APPEND`, plus a lock for compaction): `{"op":"add",…}`, `{"op":"ack",…}` (automatic settlements, dead-kitty retirements, a plain prompt that went away, and news that arrived in a pane already in focus add `"auto":true` → `ack_auto`), `{"op":"away_seen","t":…,"ids":[…]}` (records `away_seen_t` when the "Since you last looked" palette group shows an event, leaving `status` unread so it stays in Activity; older readers ignore the op), `{"op":"clear"}`, `{"op":"restore","ids":[…]}` (undoes a dismissal: the event is unread again and forgets its `ack_t`; events that are not dismissed are left alone; an older reader ignores the op). Compacted past 256 KB.
- **`inbox-snapshot.json`** — the folded view, rewritten atomically after every change. **This is what a widget watches.** Schema version 1:

```json
{"version": 1, "updated": 1790000000.0, "unread": 2, "needs_you": 1,
 "events": [ {"id": "18f3a…-4321-7", "t": 1790000000.0, "pid": 4321, "w": "77", "kind": "permission", "severity": "needs-you",
              "agent": "claude", "tab": "Kitty lightweight tm", "title": "claude needs permission", "body": "Claude needs your permission to use Bash",
              "sources": ["agent", "screen"], "source": "agent", "confidence": "high", "status": "unread", "count": 2},
             {"kind": "limit", "reset_at": 1790009000, "…": "…"} ] }
```

`events` is newest first among the included events (at most 60). Unread needs-you events are retained before other unread events, then read history; recency decides within each priority. Counts cover the retained store, not only this projection. Log compaction keeps up to 200 events using the same priority, always retaining the current added event. At capacity, one new event may therefore replace an older unread event. Notification actions use the retained canonical ID after merging. Compaction preserves replay order and marks stored adds with `_folded: true`: these are already-folded occurrences and must not be merged again when intervening history was discarded. The marker is removed from public events and snapshots. `pid` + `w` identify the kitty process and window. In **private mode** (`notify-private`) `body` is empty.
`id` is stable. New fields may be added; consumers must ignore unknown ones (bumping `version` only for breaking changes). Two optional fields come from folding the log: `t0`, when the
event first appeared (`t` moves to the newest report of a merged event), and `ack_t`, when it first stopped being unread (you focused its window, read or dismissed it). `kirx inbox ledger`
turns them into how long agents waited on you.

## agents.json — who is working, without parsing a menu

`$KITTYMUX_STATE/agents.json` (or `~/.local/state/kittymux/agents.json`) is the live list a shell panel watches when it wants every agent in every running kitty.
The scanner writes it: each kitty replaces only its own rows and keeps rows whose process is still alive. Mode `0600`. Rewritten atomically (a temporary file, then
rename) and only when the document apart from `t` changed, so a poll does not rewrite the file every tick. Schema version **1**.

```json
{"version": 1, "t": 1793780793.0, "agents": [
  {"key": "w4035.20", "kitty_pid": 4035, "window_id": 20, "agent": "codex", "brand": "openai", "source": "agent",
   "state": "limited", "since": 1793780600.0, "title": "Review the parser", "tab_title": "parser",
   "cwd": "~/work/calm-otter", "project": "calm-otter", "session": "calm-otter", "question": null,
   "progress": null, "limit_reset": 1793784393, "error": null, "action": {"op": "jump", "pid": 4035, "w": "20"}, "muted": false, "account": "personal", "published_at": 1793780793.0},
  {"key": "w4035.19", "kitty_pid": 4035, "window_id": 19, "agent": "claude", "brand": "claude", "source": "agent",
   "state": "working", "since": 1793780700.0, "title": "Port the configs", "tab_title": "calm-otter",
   "cwd": "~/work/calm-otter", "project": "calm-otter", "session": "calm-otter", "question": null,
   "progress": 0.42, "limit_reset": null, "error": null, "action": {"op": "jump", "pid": 4035, "w": "19"}, "muted": false, "account": "", "published_at": 1793780793.0}
], "counts": {"working": 1, "waiting": 0, "done": 0, "idle": 0, "limited": 1, "error": 0}, "needs_you": 1}
```

| Field | Meaning |
|---|---|
| `version` | `1`. A new field keeps this number. A rename, a removal, or a change of meaning bumps it. |
| `t` | When this document was built, epoch seconds. Not a reason to reread the rows. |
| `key` | `w<kitty_pid>.<window_id>`. Stable for the life of that window. |
| `kitty_pid`, `window_id` | The kitty process and the window. `window_id` is an integer. |
| `agent` | The CLI name (`claude`, `codex`, …). |
| `brand` | Basename of the SVG in `assets/icons`, from `kittymux_agents.brand_of` (one table). `codex` is `openai`, `gemini` is `googlegemini`, `droid` is `factorydroid`, `vibe` is `mistralvibe`, `agy` is `antigravity`, `cursor-agent` is `cursor`. Empty when we have no mark (`aider`, `crush`). Notify PNGs stay named by the agent. |
| `source` | `agent` on every row. Tool prompts are not rows; they are inbox events with `source: tool`. |
| `state` | A status-contract name: `limited`, `waiting`, `error`, `working`, `done`, `idle`. The usage-limit state is `limited`. An older note called it `limit`; that string is not used here. |
| `since` | Epoch seconds when the row entered this `state`. A title or progress change does not move it. |
| `title`, `tab_title` | The window title, cleaned the way the bar cleans it, and the tab's own title. |
| `cwd` | The window's directory, with the home directory written as `~`. |
| `project` | The git project, or the folder name when the directory is not a repository. Empty when the directory is unknown. |
| `session` | The kitty session name, or `""`. |
| `question` | The prompt, when `state` is `waiting`. Otherwise `null`. |
| `progress` | OSC 9;4 as a fraction from 0 to 1 when the program reported an amount. `null` when it did not, including an indeterminate report. |
| `limit_reset` | Epoch seconds when a `limited` row lifts, when that time is known. Otherwise `null`. |
| `error` | The message when `state` is `error`. Otherwise `null`. |
| `action` | The object `kirx act` accepts: `{"op":"jump","pid":<int>,"w":"<digits>"}`. |
| `muted` | `true` when you muted this agent (`kirx mute`, or a right click on its tab). It is still listed and its `state` is still true, but it sends no popup or bell and does not need you: a shell should show it quietly and leave it out of any "needs you" badge. Added in version 1. |
| `reply_id` | 16 hex characters while the agent waits at its own empty or drafted prompt, else empty. `kirx answer KEY text WORDS --reply-id ID` places words only for that conversation. |
| `account` | Which account the agent runs under: `""` for its default config dir, else a short label from the dir it was started with (`CLAUDE_CONFIG_DIR=~/.claude_personal` → `"personal"`; Codex: `CODEX_HOME`). Read from the agent process's own environment; the path itself is never written. Other agents: `""`. Added in version 1. |
| `published_at` | When the kitty that owns this row last wrote it (epoch seconds). A kitty with rows rewrites at least every 10 s, and kirX drops another kitty's rows once they are 30 s old, even while that kitty runs; a reader should treat a row older than 30 s as gone. Rows from an older kirX have no `published_at`. Added in version 1. |
| `counts` | How many rows are in each state. The keys are always `working`, `waiting`, `done`, `idle`, `limited`, `error`. Muted rows count in their state. |
| `needs_you` | How many rows ask for you: `waiting` or `limited`, and not `muted`. The number for a badge. Added in version 1. |

Rows are ordered by importance (`limited`, `waiting`, `error`, `working`, `done`, `idle`), then by `key`. An empty `agents` array means no known agent is in the foreground of a kitty that is still running. `panes-<pid>.json` and `scan-<pid>.json` are not this list: each is one kitty process, and `{}` means that process currently has nothing to report.

## tabs.json — every tab, for a client drawn outside kitty

`$KITTYMUX_STATE/tabs.json` lists every tab of every running kitty, with or without an agent: what a panel or widget needs to draw the tab strip (kuwai's Agents tab). The scanner writes it beside `agents.json` and the same way: each kitty replaces only its own entries and keeps those of kitties that are still
alive, mode `0600`, atomic, and only when the document apart from `t` changed. Schema version **1**.

```json
{"version": 1, "t": 1793780793.0, "needs_you": 1, "windows": [
  {"key": "o4035.1", "kitty_pid": 4035, "os_window_id": 1, "wm_class": "kitty", "focused": true, "session": "",
   "palette": {"bg": "#101014", "fg": "#e6e6ea", "muted": "#959599", "faint": "#66666a", "accent": "#c792ea",
               "working": "#82aaff", "waiting": "#ffcb6b", "done": "#c3e88d", "alert": "#f07178"},
   "tabs": [
     {"tab_id": 2, "index": 1, "active": true, "title": "Review the parser", "cwd": "~/work/calm-otter", "project": "calm-otter",
      "branch": "main", "hue": "#96cfb8", "panes": 2, "agent": "codex", "agent_window": 12, "brand": "openai", "state": "waiting",
      "since": 1793780600.0, "progress": null, "question": "Allow edit to parser.rs?", "limit_reset": null, "muted": false,
      "needs_you": true, "action": {"op": "jump", "pid": 4035, "w": "11"}}]}]}
```

| Field | Meaning |
|---|---|
| `windows[]` | One kitty OS window each, ordered by `key` (`o<kitty_pid>.<os_window_id>`). `focused`: the OS window kitty last focused. |
| `title` | The OS window's title (what the window manager shows), to tell one kitty's windows apart. |
| `geometry` | Where the bar is: `vw`, `vh` (framebuffer pixels), `width`, `height` (logical), `scale`, `edge` (`left`, `right`, `top`, `bottom`), `bar` [left, top, right, bottom] in framebuffer pixels (`null` when the bar is hidden), `cell` [width, height], `opacity`. `null` when kitty could not say. Republished when a window is resized. |
| `palette` | The kitty theme's tokens (`kittymux_theme.from_colors`, `bar` is the bar's own background) as `#rrggbb`: draw with these, never with typed colours. |
| `tabs[]` | In the bar's order; `index` counts from 1. `active`: the active tab of that OS window. |
| `project`, `branch`, `hue` | The git project (or folder) and branch of the tab's active pane, and a calm colour for the project, taken from the live theme (kirX's own sidebar uses none). |
| `panes` | How many panes the tab has. |
| `agent`, `brand`, `state`, `since`, `progress`, `question`, `limit_reset`, `muted` | From the pane that speaks for the tab: the one that needs you, then one in error, then one working, then the rest; a muted agent speaks only when nothing else in the tab does. Empty `agent` and `state` when no pane runs an agent. Field meanings as in `agents.json`. |
| `agent_window` | That pane's window id: what `kirx mute --pid <kitty_pid> --window <agent_window>` mutes. `null` without an agent. |
| `needs_you` | The tab asks for you (`waiting` or `limited`, not muted). The top-level `needs_you` counts these tabs. |
| `action` | `kirx act` jumps to the tab's active pane. |
| `id` | Current address of the pane a jump opens: `kitty:<pid>:<window>`. It changes when kitty renumbers the window. |
| `kid` | Persistent id `kid:<16 hex>` from the window's `kittymux_id` user variable. Empty until a scan has seen the window. Restore keeps it. |
| `members` | Every pane in the tab: `window_id`, `id`, `kid`, `title`, `kind` (`pane`, `dock`, or `overlay`), `active`, plus that pane's `agent`, `state` and `muted` when it runs an agent. `kirx target` uses these and ignores docks. |

A kitty that exits last leaves its entries behind (no other kitty is left to prune them): a client checks that `kitty_pid` still runs before it draws them.

## asks/ — answering a permission prompt from another pane {#asks}

With the `PermissionRequest` hook installed (opt-in: `kirx hooks --install --ask`, `--codex --install` or `--devin --install`), `bin/mux-ask` publishes each request it can show whole as `$KITTYMUX_STATE/asks/<key>.json` (the directory is 0700) and waits for an answer beside it: up to 570 seconds as `kirx hooks` installs it now, 45 seconds for a hook installed before that. The agent then gets the answer as the hook's decision; nothing is typed into the pane.

| Field | Meaning |
|---|---|
| `version` | `3` |
| `id` | 16 hex characters, new for every request |
| `secret` | 64 hex characters, new for every request: what seals its answer. Never show or copy it |
| `hook_pid` | process waiting to return this decision |
| `key` | `w<kitty pid>.<window id>`: the pane, the same key as `agents.json` |
| `agent` | `claude`, `codex` or `devin` (exec only) |
| `tool`, `what` | the tool and the one line to show: `Run: <command>` or `<tool>: <file>` |
| `cwd`, `at`, `until` | where it runs; when it was asked and when it stops waiting (epoch seconds) |

`kirx answer KEY allow --request-id ID` shows the request and takes a typed yes, only in a kitty pane and never from a command an agent started. `kirx answer KEY deny --request-id ID` needs no yes. The answer file is the decision and an HMAC over the decision and the whole record, keyed with `secret`. The hook removes any other file and keeps waiting. An answer stays until its own hook has read it, also when you look at the pane or the time ends first. A second request from the same pane waits until the first one is gone. It never replaces it. An agent cannot allow its own request by accident or with one command. A program that sets out to do it can: it runs as you, so it can read kirX's files and type into your panes as you do. A screen event can never allow anything. For Claude Code and Codex it can be denied: see `menu_id` under [replying](#asks-menu).

The hook waits only while someone can answer from outside. The scanner writes the window id you look at to `asks/.looking-<kitty pid>` (0 for none), and the hook lets go when that is its own pane or the file is 10 seconds old. Outside kitty, or when the request cannot be shown safely, the agent shows its own prompt. The hook accepts one printable command up to 240 characters or a file operation, with at most 250 characters for the full summary. `MUX_ASK_WAIT` sets the wait, 1–590 seconds. Keep it below the hook's `timeout` in the agent's settings. The hook always exits 0: whatever goes wrong in it, the agent asks in its own pane.

### Denying a menu that no hook holds {#asks-menu}

A row in `agents.json` has a `menu_id` while Claude Code or Codex shows a permission menu that says Escape cancels. `kirx answer KEY deny --request-id MENU_ID` presses Escape there, in the same step in which kitty checks that it is still that showing of that menu: the same process, the same menu, the same words above it. A counter that runs on above it changes nothing. The id works once. The next menu has another one, even with the same words. When kirX is not sure, it presses nothing and opens the pane. The agent stops after the Escape. There is no allow for a `menu_id`. `menu_fp` beside it is the value the inbox event carries as `prompt_fp`.

## Notification hints

`bin/mux-notify` already set `x-kittymux-pid` and `x-kittymux-window`. It also sets these, when the value is a short token:

| Hint | Value |
|---|---|
| `x-kittymux-event` | The inbox event id, so a shell can `kirx inbox jump ID` or `ack` that id. |
| `x-kittymux-agent` | The agent or the tool (`sudo`, `pacman`, …). |
| `x-kittymux-brand` | The `assets/icons` basename. Omitted when we have no mark. |
| `x-kittymux-state` | `working`, `waiting`, `limited`, `error`, `done` or `idle`. |
| `x-kittymux-source` | `agent` or `tool`. |

Invoking the notification's Jump action focuses that window and, when `x-kittymux-event` was set, acknowledges that window's events. That is the same end state as `kirx inbox jump ID` (focus, then ack by window and pid). A notification with no event id only focuses, as before. The click does not shell out to `inbox jump`: a private kitty's socket is not named `mykitty-<pid>`, and the helper was given the socket directly.

## CLI (what an add-on calls)

```
kirx inbox [--all] [--json] [--limit N]    list unread (or all) newest first; --json prints the snapshot
kirx inbox ack ID… | --all                 mark read
kirx inbox clear [--all]                   dismiss unread (or everything)
kirx inbox jump [ID]                       focus the window (kitty remote control + hyprctl); no ID = the most pressing unread one; marks it read
kirx inbox watch                           one JSON line per NEW event (a convenience for scripts)
kirx inbox ledger [--json]                 how long agents waited on you (first appeared → first looked at); today, this week, median, longest
```

## Building an add-on

A shell panel needs only: **watch `inbox-snapshot.json`** for events, **`agents.json`** for who is working and **`tabs.json`** for the tab list, render those, and run `kirx inbox jump ID` / `ack ID` (or the row's `action`) on click. See
[`addons/quickshell/`](../addons/quickshell/README.md) — a minimal Quickshell sample following exactly this contract. It is **not tested here** (Quickshell is not installed on the
author's machine); the contract above is what is tested (`tests/test_inbox.py`, `tests/smoke_inbox.sh`).

## Cost and bounds

Events are rare (a state change, a notification): a few small appends a minute at most, nothing per scanner tick. The log is bounded by bytes (256 KB, compacted to 200 events), the
snapshot by count (60), and the in-kitty "unread windows" set by the number of windows. Nothing here retains screen text.
