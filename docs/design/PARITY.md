# The look: level with Rex for Mac

This is the only page about how kirX should look. It names the target, says what is built, and gives the sizes. It replaces every earlier design page, plan and audit; those are in git history (last at `5bde60c`) and no longer decide anything.

**Most of this is a target.** The "Today" column says what the code does now. Change it in the same commit as the code.

Rex is closed source. We learn from its public pictures and videos how it behaves. Its artwork, icons and words are not used, and third-party pictures of it never enter this repository.

## The idea

The terminal is the content. Every pane is a card with a name you can read and buttons you can press. The sidebar answers "where am I, and does anything need me?", and shows at a glance how many panes a tab holds and what runs in them.

## Target and today

| Element | Target | Today |
| --- | --- | --- |
| Pane surface | A card for every pane, with a gap between cards | The active pane keeps its outline when a menu or card opens, including on narrow panes with no header buttons. With `cards` on (experimental, kitty 0.51.1), both left sidebar widths keep the same header height and gaps when the atlas fits. |
| Rex pane content | Show the saved terminal, then live output, with no idle redraw | Native Linux client when built, Python fallback. Both keep the same pane and detach keys. |
| Pane header | 36 px, drawn in the UI font: icon, program, then the folder, dimmed and fading out | One terminal row in the terminal's font. With `cards` on (experimental, kitty 0.51.1): built |
| Header buttons | Split right, split down, float, minimise, maximise or restore, close | With `cards` on, visible on focus and on header hover when space allows. A maximised split shows a count. A drag highlights the half or full card, including its text area. The sidebar marks a target without moving rows. |
| Focus | The focused card is at full strength with a brighter border. The others are dimmed | At 128 DPI the focused card gets two device pixels of the theme’s foreground and the others get one quieter pixel. `card-focus-color` opts into the configured border colour. Dimming preserves at least 3:1 contrast for readable text and leaves fainter text unchanged. Inactive ink never gets stronger. |
| Pane names | Program and folder; an agent shows its task; two panes of one tab never share a label | A plain shell is named after its project |
| A tab with several panes | Stacked tiles, one per pane, up to five, the focused pane in front. The ones behind are plain sheets in their app's colour: a cut-off piece of a logo reads as dirt | Built in the drawn sidebar and palette/activity card (up to five, capped by bar width so names keep room, 1.5 pt gap ring in the row's background) |
| Icons | Coloured rounded tile per program, our own artwork | Built in the drawn sidebar and palette/activity card (`assets/logos/`, `kittymux_logos.py`, single-colour SVG marks sampled at twice the device resolution and mixed in linear light, cached per size and theme; shell tile fallback, refreshed when the foreground tool changes, even without a title change; pane headers keep monochrome marks; text sidebar and icon font unchanged) |
| Sidebar rows | A full pill, under session headings | A soft fill with radius 10 under project or Rex session names. Project rows keep their height when attention changes. One title column for one or two tiles. The drawn sidebar shares the panes’ background opacity, including with cards on. Header buttons have a soft hover and a stronger press with shaders on |
| Sidebar with one tab | Can stay open | Stays open in both left layouts with the cards pipeline. Otherwise follows kitty’s tab threshold. |
| Compact sidebar | Keep panes identifiable and actions reachable | Nine cells wide. A 28 px tile, a 10 px title and a pane count. If the full title does not fit, show the first word and fade only if that word is too long. The first agent in pane order leads even when focus moves. Project dividers, corner badges and a bottom toolbar for search, activity and a new tab. |
| Palette | 330 px wide, rows of 28, a footer with key hints, centred on the window | 330 px wide, rows of 28 (44 px two-line rows for "Since you last looked"), radius 16, scaled by `ui_scale`, plain line action icons with live keymap shortcuts, hairline footer, centred on the window at 45% height with a fixed top on kitty 0.51.1 with the pixel bar. Projects, its folder picker and Port forwards use the same card. Other pages use up to 520 px. Cards narrow to keep the pane header source strips clear. Search waits for tabs and picker rows together. Other pages keep the previous page visible for up to a second while loading. Its rows stop accepting clicks immediately. Other versions and text mode use the largest pane |
| Tab menu | At the pointer, with keyboard and mouse | Nine 28 px rows plus any minimised panes with hover and press feedback at the pointer on kitty 0.51.1 with the pixel bar. Kept inside the window with a second copy of the header ink wherever a menu can cover it |
| Port forwards | Open a localhost link in the remote pane | Both Rex viewers open remote web links through a loopback listener. Slow and failed opens use a quiet desktop notice with the port. Reported ports follow the folder in the header and appear in the palette. Port forwards uses the 330 px card with Enter to open and Delete to stop. |
| Projects | Folder list beside tabs, earlier conversations and Start | Two 330 px palette pages with stacked app tiles, a folder and branch beside the project name, local dates, pane positions and Put away for local Rex |
| Find | Small field over the pane, count, Pane / Tab / All and highlights | Ctrl+Shift+/ opens a rounded pixel field or a text row over a styled snapshot. Click Pane, Tab or All to switch. Tab uses the first marker colour. All groups clickable lines under tab names with coloured app tiles. The current match uses high-contrast ink. |
| Session switcher | Its own small menu: filter or create, hosts, sessions with keys | A group in the palette under This computer or a remote name. Empty sessions appear in search only. The drawn sidebar lists windows once under each session and dims offline groups |
| Floating pane | Keep the pane controls and minimise under its tab | A separate OS window. With cards it has no sidebar and four buttons for Put back, Minimise, Maximise or Restore and Close. A minimised pane has a restore row with its current state, including in the text sidebar when a line fits. Waiting panes come first there and their tab keeps its attention mark. Drop previews use the theme text colour at 5.3% inside the outline. |
| Motion | Focus and openings fade. Show where a pane lands | With pane cards on, pointer focus fades in 120 ms and previews in 80 ms. Only a pointer reader ready within 100 ms fades at the edge. Keyboard openings are instant. A 200 ms rim leaves the text clear. Pane actions are neutral. The first agent in a burst lights its row in the accent for a request, green for done or red for failure. The active tab stays quiet. |
| Clipped titles | Read the full name without moving the mark | On Linux with kitty 0.51.1, hover a clipped drawn row for 600 ms. Its title slides once at 40 device px/s with fading edges. Leaving resets it. Reduced motion skips sliding, opening and landing. Motion off is instant. |
| Tabs at the top | A second layout, after the sidebar is right | One text line per tab |

## Sizes

Logical pixels. They follow the font size and the screen's scale (`kittymux_pxbar.ui_scale`). The values come from the measurements of Rex 1.0.0 in `docs/mac-parity.md` of the MIT project rex-gnome; we have not measured the Mac app ourselves.

| Token | Value | Token | Value |
| --- | --- | --- | --- |
| Card radius | 10 | Sidebar width | 240 |
| Gap between cards | 8 | Sidebar row | 30 |
| Card to window edge | 8 | Palette width | 330 |
| Pane header | 36 | Palette row | 28 |
| Text inset, left | 10 | Palette radius | 16 |
| Text inset, below the header | 2 | Top toolbar, pill | 46, 30 |
| App tile, radius, rim | 20, 5.5, 0.5 | Tile stack step, gap ring | 7, 1.5 (max 5) |

A size is a named constant in the module that draws it, never a number in a draw function. Until a surface is rebuilt, the constants at the top of `kittymux_barpx.py` and `kittymux_cardpx.py` are the truth for it.

## Colour and marks

- Every colour is a token of the live kitty theme with a checked contrast (`kittymux_theme`). Nothing is a fixed palette. Icon tiles are the exception: a tile carries its program's colour (`assets/logos/`, provenance and brand guideline links in `assets/logos/sources.json`). Programs without a logo wear the neutral shell tile; pane headers keep plain monochrome marks.
- Text has three strengths: text, muted, faint.
- The accent means one thing: something needs you. Red means a failure. A tile's colour never says anything about state, and a tile never moves on hover, press, or state change.
- A state can be read without colour, because each has its own shape:

| State | Mark | In text |
| --- | --- | --- |
| Needs you, or out of quota | accent dot | `●` |
| Working | three small dots | `⋯` |
| Finished, not looked at yet | plain dot, green on the rail | `•` |
| Failed | red cross | `✕` |
| Idle | nothing | |

- Words are plain and short: "Needs you", "Working", "Finished".
- Text that does not fit fades out where it is drawn and is cut at a word where it is text.

## How it is built

kitty shows a window's background picture through cells in the default background and through pane padding. The sidebar uses this now (`kittymux_pxbar`). With pane cards on, the shader draws across the window and the padding above each pane leaves room for its header.

The compiled cards encoder writes the sidebar as a lossless RGBA PNG. Header coverage occupies the side margins so the tab list can reach the footer. The shader reads the geometry and pane map from the same picture. The main window uses the sidebar width. A standalone float stores the masks in the outside inset of a transparent picture spanning its window. The ordinary sidebar keeps its own PNG path.

**Quiet at rest.** A picture is made again only when what it shows, its colours or its size changed. Shaders handle finite colour transitions. Only a clipped title under the pointer schedules steps, ending at its last pixel or on leave. Nothing repaints the window while nothing happens.

**Text twins.** The sidebar and the card have a version in text cells for when cairo is missing or the drawing is off. It has to stay complete and correct. It does not have to have tiles, cards or buttons, and it never holds the drawn version back.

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
