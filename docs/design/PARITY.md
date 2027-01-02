# The look: level with Rex for Mac

This is the only page about how kirX should look. It names the target, says what is built, and gives the sizes. It replaces every earlier design page, plan and audit; those are in git history (last at `5bde60c`) and no longer decide anything.

**Most of this is a target.** The "Today" column says what the code does now. Change it in the same commit as the code.

Rex is closed source. We learn from its public pictures and videos how it behaves. Its artwork, icons and words are not used, and third-party pictures of it never enter this repository.

## The idea

The terminal is the content. Every pane is a card with a name you can read and buttons you can press. The sidebar answers "where am I, and does anything need me?", and shows at a glance how many panes a tab holds and what runs in them.

## Target and today

New installs select the left sidebar and request cards. Kitty keeps regular headers when graphics or shader support is missing.

| Element | Target | Today |
| --- | --- | --- |
| Pane surface | A card for every pane, with a gap between cards | The active pane keeps its outline when a menu or card opens, including on narrow panes with no header buttons. With `cards` on (experimental, kitty 0.51.1), both left sidebar widths keep the same header height and gaps when the atlas fits. |
| Rex pane content | Show the saved terminal, then live output, with no idle redraw | Native Linux client when built, Python fallback. Both keep the same pane and detach keys. In a narrow pane the lost-key warning shortens to “Check keys” before action labels take its space. |
| Pane header | 36 px, drawn in the UI font: icon, program, then the folder, dimmed and fading out | One terminal row in the terminal's font, or 36 px with experimental `cards` on kitty 0.51.1. The focused name uses active ink. Other panes in the tab use current-project ink. Paths use detail ink. |
| Header buttons | Split right, split down, float, zoom, close, on the focused pane, with hover | None. With `cards` on (experimental, kitty 0.51.1): built |
| Focus | The focused card is at full strength with a brighter border. The others are dimmed | At 128 DPI the focused card gets two device pixels of the theme’s foreground and the others get one quieter pixel. `card-focus-color` opts into the configured border colour. Dimming preserves at least 3:1 contrast for readable text and leaves fainter text unchanged. Inactive ink never gets stronger. |
| Pane names | Program and folder; an agent shows its task; two panes of one tab never share a label | A plain shell is named after its project |
| A tab with several panes | Stacked tiles, one per pane, up to five, the focused pane in front. The ones behind are plain sheets in their app's colour: a cut-off piece of a logo reads as dirt | Built in the drawn sidebar and palette/activity card (up to five, capped by bar width so names keep room, 1.5 pt gap ring in the row's background) |
| Icons | Coloured rounded tile per program, our own artwork | Built in the drawn sidebar and palette/activity card (`assets/logos/`, `kittymux_logos.py`, single-colour SVG marks sampled at twice the device resolution and mixed in linear light, cached per size and theme; shell tile fallback, refreshed when the foreground tool changes, even without a title change; pane headers keep monochrome marks; text sidebar and icon font unchanged) |
| Sidebar rows | A full pill, under session headings | A soft fill with radius 10 under project or Rex session names. The fill and hover mask share the tile and pane corner curve. A tab sits under the project of its first agent, or its first pane, even when focus moves. Project rows keep a fixed 46 px two-line height so attention changes never shift rows: a waiting question, limit or error reads on the second line (faded at the end, never cut in the middle), while other tabs show their path or static state. At both widths, folded headings count requests and failures, each number behind the mark of its state, so the two differ by shape and not by colour alone. The same marks sit clear of the header icon. One title column for one or two tiles. The drawn sidebar shares the panes’ background opacity, including with cards on. Header buttons have a soft hover and a stronger press with shaders on |
| Request card | Identify the asking agent and keep its words selectable | Agent tile, the asking row’s name and a quieter project. The text uses 19 px lines, with soft wraps and no added characters. Drag to select. |
| Activity order | One row per agent, grouped by urgency | The drawn sidebar separates Needs you, Failed, Working, Done and Other tabs. Project and age sit under the title. Working steps get a capsule. Requests and errors keep up to two lines with the known wait type above when it fits. Other tabs use one line. The Done action has quiet ink that brightens on hover. Click a heading to fold or mark Done as read. Working rows reserve one line for the step. Requests, failures, removals and focus changes redraw immediately. Other reorders wait at most 450 ms from the first change. |
| Sidebar with one tab | Can stay open | Stays open in both left layouts with the cards pipeline. Otherwise follows kitty’s tab threshold. |
| Compact sidebar | Keep panes identifiable and actions reachable | 48 logical px rounded to cells on kitty 0.51.1 and newer (checked by `kittymux_kitty`), with a 56 px ceiling when two cells fit. Rows are 40 px with a 26 px tile, pane count, project dividers and one corner badge. Hover replaces the badge with a cross and opens a passive detail card after 350 ms on Linux. Middle-click uses the same close action. The first agent in pane order leads. Search, activity and new tab sit at the bottom. |
| Palette | 330 px wide, rows of 28, a footer with key hints, centred on the window | 330 px wide, rows of 28 (44 px two-line rows for "Since you last looked"), radius 16, scaled by `ui_scale`, plain line action icons with live keymap shortcuts, hairline footer, centred in the central area beside the sidebar at 45% height with a fixed top on kitty 0.51.1 and newer (checked by `kittymux_kitty`) with the pixel bar, whether pane cards are on or off. Projects, its folder picker and Port forwards use the same card. Other pages use up to 520 px. Cards narrow to stay inside the central area. Search waits for tabs and picker rows together. Other pages keep the previous page visible for up to a second while loading. Its rows stop accepting clicks immediately. Other versions and text mode use the largest pane |
| Tab menu | At the pointer, with keyboard and mouse | On kitty 0.51.1 and newer (checked by `kittymux_kitty`) with the drawn sidebar, menus at the pointer fit the longest label and key, with a 160 px minimum and an 8 px gap from window edges. They group 28 px rows with shortcuts and put destructive actions last in red. A tick marks Group by activity and Compact when on. Tab rows, project headings, empty space and pane card headers have separate menus. Kept inside the window with a second copy of the header ink wherever a menu can cover it |
| Activity | See pane resource use on demand | Live Linux agent rows show memory, and CPU from 1%, (or the honest client label for nested kitty, tmux, screen, zellij or Rex) left of the wait age in faint ink, inside a fixed-width tabular-digit slot so changing numbers never shift the row. Drawn only in room that neither the title nor what the agent asks needs. Missing readings leave the row unchanged. |
| Custom actions | Same search card for scripts and actions | Search a checked title, or choose it from the tab menu, where your actions are a group of their own above Close. Unavailable actions use faint ink and give a reason. |
| Approval and script questions | One question, the command in full, two buttons | The close question’s card, 330 px wide and narrower in a small pane: “Run Deploy preview?”, one line of what it will do, the command in the terminal’s font without ligatures, then plain facts. Cancel is chosen first and there is no colour, since nothing here waits on an agent. A long command scrolls in its own box, with “Lines 1 to 8 of 30” under it, and its end has to be shown before it can be approved. `kirx ask` is its title and one field. `kirx pick` is its title over the palette’s field and rows |
| Hover on rows that close, approve or end something | Never changes what Enter does | The row under the pointer gets a soft fill and shows its help. The chosen one keeps its own fill. Everywhere else the pointer moves the selection |
| Port forwards | Open a localhost link in the remote pane | Both Rex viewers open remote web links through a loopback listener. Slow and failed opens use a quiet desktop notice with the port. Reported ports follow the folder in the header and appear in the palette. Port forwards uses the 330 px card with Enter to open and Delete to stop. |
| Long permission request | Every character before Allow | Page Down and Page Up turn pages. The final page offers Allow. A changed request returns to the first page. A character that would not show is written out, such as ⟨U+202E⟩. |
| One agent's page | The whole request, then what you can do, the harmless choice first | On the 520 pt card: the request and its folder in the code font, then **Go to its pane**, and below it **Allow** and **Deny**, **Deny** and **Allow and deny from here**, or **Reply**, only when they work. The line at the foot says what the picked row does, or why there is no Allow. After a pick it says what happened, alone. The reply page shows all you typed, wrapped, with the caret at the end |
| Named setups and forks | Search the palette | Search by setup name or save a tab from Projects. Identified conversations show separate rows for shared files and a new worktree. |
| Ideas | A checklist beside the current pane with clickable agent destinations | Palette action and local pane with 28 px rows, live theme colours, agent tiles and a text fallback. The palette and pane header share a list icon. The pane header names Ideas and its project. The board shows nonzero selections and adds a position only for scrolling lists. Each agent button says **Put in Claude's prompt** with the tab title beside it, or under it when the pane is narrow. After a press that row says **In Claude's prompt**, or why nothing was pasted, with **Go there** under it, and no row moves. The footer shows what happened or the keys, on two lines when narrow. Long text fades in the picture and ends in an ellipsis in text. No Rex dependency. |
| Projects | Folder list beside tabs, earlier conversations and Start | Two 330 px palette pages with stacked app tiles, a folder and branch beside the project name, local dates, pane positions and Put away for local Rex |
| Find | Small field over the pane, count, Pane / Tab / All and highlights | Ctrl+Shift+/ opens a rounded pixel field or a text row over a styled snapshot. Click Pane, Tab or All to switch. Tab uses the first marker colour. All groups clickable lines under tab names with coloured app tiles. The current match uses high-contrast ink. |
| Session switcher | Its own small menu: filter or create, hosts, sessions with keys | A group in the palette under This computer or a remote name. Empty sessions appear in search only. The drawn sidebar lists windows once under each session and dims offline groups |
| Still running | Sessions without a window | A group **Kept running** in the palette page Still running: program, age, folder, the oldest first. Enter opens, Delete asks in the small card and names the jobs in the background |
| Floating pane | The same header as a docked pane; minimises to a chip | A separate window, no chip |
| Close question | A small popover at the tab's row: what closes, why it asks, Cancel and a red Close | The same, 296 px wide: what would close, why it asks ("Claude Code is working."), a line for what becomes of it ("It will be lost.", "Its conversation can be resumed.", "The rest keeps running."), Cancel and Close. It opens under the tab's row (full and compact), under the pane's close button, or over the pane when a shortcut closes one pane. Every drawn close question starts on Cancel. In a pane too narrow for both buttons they stand one above the other, Cancel first. When undo is available, the time before the job ends takes the place of "It will be lost.". This keeps a stray Enter from stopping a running agent. A batch question opens beside its menu and names the sole tab or counts the other tabs and working agents. Drawn in kitty, so it is there at the next frame. On older kitty or with the text sidebar, the row's one line or kitty's own question |
| Undo close | A quiet way back for a few seconds | One 32 px row at the foot of the sidebar, only while something can come back: "Closed api" in the muted ink, **Undo** in the text ink, no accent. The whole row is the button. The compact bar has a turned arrow above the magnifier, or in its place in a window too short for both. Not in the text sidebar. |
| Motion | Borders and focus fade; a new card fades in | None |
| Tabs at the top and bottom | A 36–40 px strip with shared app tiles, badges, close and overflow | On 0.49.1 and 0.51.1 with the encoder and shaders, one cell plus two margins, a 30 px pill, 18 px tiles and 42–240 px tabs. Agent tabs share one equal width and shrink together, dropping to 42 px icons together below 72 px; plain programs may drop to icons earlier. Equal gaps; icon-only titles appear on hover. State changes and drag previews preserve widths. Arrows page through overflow because kitty drops wheel events. Activity uses the button position on 0.51.1 and the largest pane on 0.49.1. Other builds keep the text strip. |

## Sizes

Logical pixels. They follow the font size and the screen's scale (`kittymux_pxbar.ui_scale`). Display scale follows the 36 px pane header rounded to a device pixel. At 120, 128 and 144 DPI the header is 45, 48 and 54 pixels tall. The sidebar, palette and menu use the same unit for drawing and hits, with the existing font adjustment. The compact rail follows the kirX mock and scales with the display. The other values come from the measurements of Rex 1.0.0 in `docs/mac-parity.md` of the MIT project rex-gnome; we have not measured the Mac app ourselves.

| Token | Value | Token | Value |
| --- | --- | --- | --- |
| Card radius | 10 | Sidebar width | 240 |
| Gap between cards | 8 | Sidebar row | 30 |
| Card to window edge | 8 | Palette width | 330 |
| Pane header | 36 | Palette row | 28 |
| Text inset, left | 10 | Palette radius | 16 |
| Text inset, below the header | 2 | Top toolbar, pill | 46, 30 |
| App tile, radius, rim | 20, 5.5, 0.5 | Tile stack step, gap ring | 7, 1.5 (max 5; sidebar and palette fit 2–5 tiles into one fixed title column by overlapping left and stepping tile size 18–16 px) |

Tiles, active rows, menus, cards and pane outlines ease into the straight edge with a fourth-power superellipse. The curve extends 1.55 radii along each edge, capped at half the shorter side. Pills, dots and radii smaller than the 5.5 px app tile corner stay round. For a nested rim or gap, pass its inset to `kittymux_paint.rrect` so the two corners keep the same centre.

A size is a named constant in the module that draws it, never a number in a draw function. Until a surface is rebuilt, the constants at the top of `kittymux_barpx.py` and `kittymux_cardpx.py` are the truth for it.

## Colour and marks

- Every colour is a token of the live kitty theme with a checked contrast (`kittymux_theme`). Nothing is a fixed palette. Icon tiles are the exception: a tile carries its program's colour (`assets/logos/`, provenance and brand guideline links in `assets/logos/sources.json`). Missing or damaged logos use the neutral shell tile. The Rust painter uses an empty box when no font has a character. Both painters use the same interface font list for the sidebar and card. Pane headers keep plain monochrome marks.
- The full drawn sidebar resolves `kittymux_theme.row_ink` once for the background and once for the selected surface. The active title leads, followed by its project, other projects, then quieter headings and paths. A tab that needs you or failed always gets at least current-project strength unless muted. A machine name shares the path colour. The compact and top views can use the same helpers.
- Requests and failures retain their colour everywhere. Working and finished marks step down outside the current project. A Rex viewer belongs to its machine and session even if a local project has the same name. In the palette and menus, names retain full ink. Shortcuts and details are quieter.
- The accent means one thing: something needs you. Red means a failure, green that something finished. A tile's colour never says anything about state, and a tile never moves on hover, press, or state change.
- A state can be read without colour, because each has its own shape:

| State | Mark | In text |
| --- | --- | --- |
| Needs you, or out of quota | accent dot | `●` |
| Working | three small dots | `⋯` |
| Finished, not looked at yet | green tick | `✓` |
| New output, no agent | small grey dot, a ring on the rail | `•` |
| Failed | red exclamation mark; a cross only ever means close | `!` |
| Idle | nothing | |

- Words are plain and short: "Needs you", "Working", "Finished".
- Text that does not fit fades out where it is drawn and is cut at a word where it is text.

## How it is built

kitty shows a window's background picture through cells in the default background and through pane padding. The sidebar uses this now (`kittymux_pxbar`). With pane cards on, the shader draws across the window and the padding above each pane leaves room for its header.

The compiled cards encoder writes the sidebar as a lossless RGBA PNG. Header coverage occupies the side margins so the tab list can reach the footer. The shader reads the geometry and the map of the panes from the same picture. Its width is the sidebar width even when the panes fill a large window. The ordinary sidebar and palette use the same lossless encoder when installed and keep their existing PNG writers as fallbacks.

**Quiet at rest.** A picture is made again only when what it shows, its colours or its size changed. Motion belongs to a shader, starts from something you did, is short, and ends. Nothing repaints the window while nothing happens.

**Text twins.** The sidebar and the card have a version in text cells for when nothing can draw (no cairo, and no library of kirX's own) or the drawing is off. It has to stay complete and correct. It does not have to have tiles, cards or buttons, and it never holds the drawn version back.

## Limits of stock kitty

- A pane jumps to its new size, because kitty resizes the text grid at once. Its card may fade; its text cannot slide.
- A floating pane is a second window, placed by the compositor.
- A program that paints its own background shows a square inside the card.
- After a resize the picture can arrive a frame after the text.

## What stays out

- Avatars, people, sharing and a phone app: they need Rex's own service.
- Window traffic lights: the window manager owns those on Linux.
- Commands and settings that were removed stay removed. `python/kittymux_retired.py` lists them with what to use instead.

## When a visual change is done

1. `bash tests/look.sh dark OUT eight two four palette`, and the same with `light`. Also `eight-26` and `rail`, and `KMX_DPI=128` for a scale of 1.33.
2. Put the pictures beside the Rex reference at the same size and look at them at full size. Passing tests are not enough.
3. Somebody other than the author does step 2.
4. Say which pictures were looked at, and what still differs.
