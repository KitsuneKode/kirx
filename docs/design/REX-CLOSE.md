# KirX close to Rex, and smaller

Rex is a terminal workspace for macOS and iOS; its Linux client does not exist yet. KirX gives the same calm way of working inside kitty. This page says which ideas we take, which we leave, how the one look is built, and what went away. Rex is closed source: we learned from its public pictures and videos how it behaves. Its artwork, icons, name and words are not used.

## The idea in one paragraph

The terminal is the content. Around it there is one quiet sidebar that answers "where am I, and does anything need me?", and one card that answers everything else. Colour means one thing: something needs you.

## What we take

| Idea | How it looks here |
| --- | --- |
| A sidebar that is a list, not a dashboard | One line per tab: rounded 20 pt brand tile (or stacked tiles for multi-pane tabs), title, at most one state mark |
| Rows grouped under a plain label | The project's name in small grey type, no box, no count |
| The row you are on is a soft fill | One surface, radius 10, no outline |
| Two orders of the same list | By project, or by what needs you first; one button, one key |
| A row says more only when it has to | A second line only while an agent asks, is limited or failed |
| One card for search and commands | `ctrl+alt+shift+space`; Activity, Usage, Settings, Shortcuts, Themes, folders and forwards are pages of it |
| The request where you can answer it | The Activity page shows the agent's question, with Allow and Deny when both are safe |
| A narrow sidebar of marks | The rail: one mark per tab, its state in the corner |
| A thin, quiet pane header | Name and, when a split mixes folders, the folder |
| Work goes on when the window closes | Opt-in Rex server sessions, unchanged |

## What we leave

- **A row for every pane.** kitty already shows the panes; the sidebar lists tabs.
- **Avatars, people, sharing, a phone app.** They need Rex's own service.
- **Window traffic lights and a title strip.** The window manager owns those on Linux.
- **Moving marks.** A spinner in a sidebar redraws the whole window ten times a second. The working mark is three still dots.
- **Drag to rearrange inside the picture.** kitty's own tab drag keeps working.

## One visual system

Every distance is 8 or half of it. There is one radius for a row (10) and one for the card (14).

| Token | Value | Token | Value |
| --- | --- | --- | --- |
| Inset of a row | 8 | One line of text | 18 |
| Inside of a row | 16 | A one-line row | 32 |
| Tile | 20 (radius 5.5, rim 0.5) | Header | 44 |
| Stack step, gap ring | 7, 1.5 (max 5) | Label with its space | 32 |
| Text starts at | 46 (single tile) | Everything else | 11.5 |
| Title | 13 | Pane header mark | 16 (plain one-colour) |

These are logical pixels. The picture follows the terminal's font size and the screen's scale (`kittymux_pxbar.ui_scale`), so the sidebar never looks smaller than the text beside it.

**Ink and tiles.** Three strengths of the theme's own foreground: text, muted, faint. All of them keep a readable contrast on the bar (`kittymux_theme.ensure_contrast`). Program icons in the drawn sidebar and card are rounded 20 pt brand tiles (`assets/logos/`, `kittymux_logos.py`), cached once per size and theme; programs without a logo wear the neutral shell tile. Multi-pane tabs stack tiles front-one-first with a 1.5 pt gap ring in the row's current background, capped so tab names keep their room. Tiles never carry state and never move; pane headers keep plain one-colour marks.

**The accent** is kitty's active-tab colour. It marks one thing: a dot that says "needs you" (waiting or out of quota). Red is for a failure. Nothing else has colour.

**State marks**

| State | Mark | In text |
| --- | --- | --- |
| Needs you, or out of quota | accent dot | `●` |
| Working | three small still dots | `⋯` |
| Finished, not looked at yet | plain dot | `•` |
| Failed | red cross | `✕` |
| Idle | nothing | |

**Words.** Plain and short: "Needs you", "Working", "Finished". A setting is one name and one sentence. A time shows once a minute has passed.

**Text that does not fit** fades out in the drawn sidebar and is cut at a word in the text one. The dots at the end of every row were noise.

## The surfaces that stay

1. **Sidebar**: drawn (cairo and Pango, shown as kitty's window background) or in text. Full, rail, or hidden.
2. **Card**: drawn (kitty's graphics protocol) or in text. All pages share one search field and one key line.
3. **Pane header**: one line, only in splits.
4. **Command line**: `kirx …`, for scripts and for pickers outside kitty.

Both pictures have a text twin that shows the same rows. It is used when cairo is missing, when `pxbar` is off, or when the bar is not on the left. One limit: kitty owns the order of tabs in a text bar, so a project's label can appear twice there.

## What is removed, and where it went

| Gone | Instead |
| --- | --- |
| Docked panel (a second window on the screen edge) | Activity page; `kirx activity --json` and `tabs.json` for a desktop shell |
| Sidebar deck (`ctrl+alt+b` overlay with previews) | The card's search; the key now shows or hides the sidebar |
| Peek card | Activity page, or a right click on the row |
| Pane dock (buttons under a pane) | The keys for split, zoom, move and close |
| Cards view, dimmed inactive panes, terminal cards | A soft outline around the pane you are in |
| Density, project hue, twin colours, folder line, motion | One look |
| Chips, pills, badges, count circles, the footer, dividers | Nothing |
| Look presets | Nothing |

Old commands, keys and setting names still answer. They open the replacement or say in one line where the thing went (`python/kittymux_retired.py`). Settings files in the state folder are neither moved nor deleted, so going back to an older version finds them as they were.

## How it stays light

- **Nothing moves, so nothing redraws.** The picture is made again only when its rows, colours or size change (`kittymux_pxbar.publish` compares a signature).
- **kitty tells us.** Native program status (OSC 7501), working directory and tab bar changes arrive as watcher events. Reading the screen twice a second stays only for agents that report nothing.
- **The start does not wait.** Shaders are added a moment after the first window shows, because kitty runs its shader compiler before it opens one (`python/kittymux_start.py`).
- **The picture is packed here.** A line equal to the one above it is written as "the same" (`kittymux_barpx._png`). Cairo's own writer was two thirds of a redraw.

## Checking the look

`bash tests/look.sh dark OUT eight palette activity` draws scenes in a private kitty on a private display, with made-up projects and agents. `KMX_TREE=/other/checkout` draws an older version of the same scene and `KMX_CPU=10` prints processor use, memory and redraw time. Look at every picture at full size, dark and light, before you call a visual change done.

A change fits this page when it removes something, or when it answers "where am I?" or "does anything need me?" better than what is there. A new badge, border, colour or window needs a reason that is written down here.
