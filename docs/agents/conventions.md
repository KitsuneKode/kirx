# Conventions and hard-won mechanics

How kitty behaves underneath us (reload, redraw cost, clicks, the divider, hit-testing, kittens) and the rules that follow. Read it before touching the tab bar, bar sizing, the layout engine, a kitten or anything that runs on a timer.

Part of the agent guide: start at [AGENTS.md](../../AGENTS.md) (the rules and the "read before you change" table); this page is the reference for one area.

- Runtime state under `$KITTYMUX_STATE` else `$XDG_STATE_HOME/kittymux`;
  panes/usage caches are per-kitty-PID (`panes-<pid>.json`).
- Python files run under kitty's bundled interpreter — `kitty.*` and
  `kittens.*` are importable there, not under system python.
- `# key — description` comments in the conf feed `bin/mux-keys.py` (the
  `ctrl+alt+/` overlay). Keep the comment format so docs never drift.
- Ownership: kitty owns tabs/panes/sessions; the WM owns OS-window borders
  and global chords — check `hyprctl binds` before taking a `ctrl+alt+` key.
- **kitty caches watcher modules per path for the life of the process** — `on_load` and `pane-state.py` run once.
  Anything that must pick up an upgrade on `load_config` lives in a `kittymux_*.py` helper: `tab_bar.py` (re-run on every config reload) refreshes EVERY kittymux module the process has imported, dependencies first (`kittymux_reload.reload_all` — a hand-kept list
  missed the helpers imported lazily on first use, so a day-old inbox/sockets module served a new scanner), then restarts what runs on timers: `kittymux_scan.restart()`, `kittymux_barsize.install()`.
- Long-lived state (timer ids etc.) lives in `sys.modules["_kittymux_scan_rt"]`, never in plain module
  globals — a reload re-executes the file and would forget a live timer (→ stacked timers = leak).
- **A look is verified by looking.** Before and after a visual change draw it with `tests/look.sh`, dark and light, 26 columns and the rail, and read the PNG: a narrow bar found three layout bugs unit tests missed.
  palette of four near-identical greens that sat next to the "done" colour. A tint stays quieter than the state colours; the name is the one bright thing on a row.
- **Redraw = three calls**: `tm.update_tab_bar_data()`, `tm.mark_tab_bar_dirty()`, then `mark_os_window_dirty(id)` +
  `wakeup_main_loop()`. The first two only update cells; without the last two kitty does not render until the
  cursor blinks (a 10 fps spinner once ran at ~1 fps on an idle window; the working mark now steps every 3 s, and a missed step shows just as badly). Use `kittymux_scan.refresh_bar`.
- `sys.path`: a module's OWN directory must win over the config dir (insert config first, own last),
  or tests/rigs silently import the installed copy instead of the code under test.
- `kittymux_barsize` keeps its drag/button state in `sys.modules["_kittymux_barsize_rt"]`: calling `apply_options` after a width change can make kitty
  re-run `tab_bar.py` (→ reloads helper modules) in the middle of a drag, and module globals would be wiped (the first
  motion applied a width, the second found no drag). Same rule as the scanner.
- Redraw cost: kitty redraws the whole vertical bar tab by tab (~10×/s while an agent works). Shared lookups (palette, merged pane state, verdict roll-ups, keyboard mode, usage alert, native-edge check)
  are memoised PER PASS (`tab_bar._per_pass`, reset when tab 1 is drawn): 6.0 → 2.1 ms with 23 tabs. Don't add per-tab `os.stat`/file reads/subprocesses to the draw path; add a `@_per_pass` helper. The spinner
  ticks unfocused OS windows at half rate. `_flush` does not even serialise verdicts on a tick where no verdict changed.
- In kitty 0.51.1 even a new OS window with `window_state="hidden"` replaces the focused and last-focused IDs in C. The visible window still has native keyboard focus, so requesting it again may produce no focus event. Keep minimised groups in their tab and filter the layout view. This also keeps native close counts, inactivity reporting and session membership intact. Check both the keyboard and the sidebar close button. Explicit ID matches must still reach the hidden pane.
- Tab clicks (kitty 0.49.2 `TabManager.handle_tab_bar_mouse`): a left PRESS only arms a drag; the tab is activated on the left RELEASE and only if `MouseEvents.is_click` holds — press+release within
  `click_interval`, **< 5 px apart**, same tab — while a drag needs `drag_threshold` (we set 14 so a wobbly click is not a drag). Movement of 5–14 px was therefore neither: the click silently did nothing
  (real mice/touchpads wobble this much, more on a scaled display; scripted clicks never do). `kittymux_barsize._tap_before/_tap_after` record the press and, when kitty did not act, activate the tab under a rule
  that matches the drag threshold (≤ max(5, drag_threshold) px, ≤ 1.5 s, same tab, no drag started). A middle-click on a tab running an agent is swallowed (kitty closes tabs on middle-click, and only asks if
  `confirm_os_window_close` says so). Smoke tests MUST click with wobble (`tests/smoke_click.sh`): a perfect click hides this whole class of bug.
- Bar drag-resize (`kittymux_barsize`): per mouse event `apply_width(final=False)` re-lays-out the bar and ONLY the visible tab; the release (or the watchdog /
  an error, via `_end_capture(finalize=True)`) applies `final=True` once for every tab. Events inside the pacing window are NOT dropped: `next_apply` arms one
  trailing timer that applies the pointer's latest width (the old code left the bar stuck until release after a fast burst). Why not relayout every tab per event:
  kitty itself retains ~100 objects (~14 MB per 1000) per option-change+relayout of 23 tabs (measured identical in a vanilla kitty), so touching one tab is 28× less.
  The pointer over the tab bar is ALWAYS a hand: kitty picks it in C for the whole bar rect, sends our code no hover and ignores OSC 22 there — a resize cursor over the bar
  edge is not possible (only real window dividers get one).
- Native divider (kitty ≥ 0.49.2, `kittymux_barsize._install_native_edge`): we wrap `kitty.borders.set_borders_rects` to add (a) two coloured `Border` rects — colour `(rgb << 8) | BorderColor.window_bg`, exact
  pixels, drawn by kitty's GPU border renderer in the pane padding next to the bar — and (b) one invisible hit rect (`border_type` < 0 = left edge, > 0 = right) over them. kitty hit-tests it IN C
  (`mouse_region`): hover → native `sb_h_double_arrow`, press → `Boss.drag_resize_start` (we answer for our rect), then `drag_resize_update/_end` until release, cursor restored by C. C only runs
  border hit-tests when the tab has 2+ visible windows, and the cursor over the tab bar rect is ALWAYS a hand (`in_tab_bar` → `POINTER_POINTER`) and the bar gets no motion events ("expensive and useless"
  in `handle_tab_bar_mouse`). So: split tabs get the arrow, single-pane tabs the bar-side grab zone. Every hook into a kitty method goes through `kittymux_barsize._hook`, which rebuilds it on EACH load around kitty's own method
  (an "already wrapped, skip" guard kept the first load's CODE for days: its globals were current, its body was not, and pixel-bar clicks hit the old
  cell layout; `tests/test_rewrap.py`, `smoke_upgrade`); the wrappers
  they never raise; the hook costs ~35 µs per border refresh and retains nothing. `L.edge_geometry` is the pure geometry; `tests/smoke_native.sh` reads the real X cursor and pixels.
- The divider (cell fallback: padding < 10 px, or a kitty we have not verified) is one hairline in the bar's last two columns (`tab_bar.SEP_COLS`); content stays left of them. The resize hit area is `kittymux_layout.in_grab_zone`: centred on
  the seam between them (`DIVIDER_CELLS`), ±`GRAB_CELLS` — exactly those two columns — so it never steals a click meant for a tab; the collapse button stops where it starts.
  Right-edge bars still draw the divider on the screen-side (outer) edge: a known limitation, not mirrored yet.
- The header row's `«`/`»` is a button: `kittymux_barsize._handle` consumes its press+release and toggles
  full ↔ rail via a saved layout and `kittymux_barwidth.apply_width`. Build the toggled layout from the live bar when nothing was saved.
  In kitty 0.51.1, `TabBar.layout` reads the process-wide width from `viewport_for_window`. Changing only `draw_data.max_tab_title_length` from 22 to 1 left the bar at 30 columns after resize. Set the process option and replace the title limit before laying out the bar. `TabManager.apply_options` can reload the custom module and draw with the old size. Hidden and edge changes still reload.
- kitty caps every vertical tab's HEIGHT at `tab_title_max_lines` (kittymux.conf sets 4): a tab that draws more rows spills into
  the spacer row (no gap, no hairline, wrong extent). The first tab's header (2 rows) + title + subtitle must fit in the cap —
  `kittymux_layout.header_rows` degrades to a 1-row header when the cap is 3.
- kitty ≥ 0.49.2 reorders dragged tabs by INSERTION (`TabBar.tab_insertion_target_at`, drop marker, `TabBeingDropped(tab_id, tab_ids)`);
  our 0.49.1 drag patches check `kittymux_barsize.native_insert_drag()` and stand down (only `_drop_spans` is nudged so the first tab's
  header does not count). Never touch `TabBeingDropped` without checking its fields.
- Tab drag-and-drop (0.49.1): kitty's first `on_tab_drop_move` of a drag has x=y=0 and seeds the dragged tab at the END (it jumped to the
  top of a vertical bar); `kittymux_barsize.make_on_tab_drop_move` seeds the real order, and `make_tab_id_at` applies
  `kittymux_layout.drag_target` (a tab counts only past its midpoint) so unequal tab heights cannot cascade swaps.
- Vertical-bar hit testing: kitty's tab extents skip the spacer line between tabs; `kittymux_barsize` wraps
  `TabBar.tab_id_at` (`kittymux_layout.snap_tab_id`) so drag-sorting and clicks on the gap resolve to the nearer tab.
- Python kittens are `exec`'d, not imported — no `__file__`, use
  `KITTY_CONFIG_DIRECTORY`; `styled()` wants `Color` objects, not ints/strings.
- Pixels in the tab bar (kitty 0.50, verified in a private kitty; `docs/agents/layout.md` has the module map): graphics-protocol images fed into the bar's Screen draw as black boxes (`a=T`, `a=t`+`a=p`, Unicode placeholders alike; the same PNG renders in a window), and COLR colour fonts render as their plain outline. What works: the OS window's background image shows through bar cells drawn with `cursor.bg = 0`. `Boss.set_background_image(path, (os_window_id,), False, "clamped", png_data=png)` sets it from inside kitty: the path must be non-empty (None CLEARS the image), and it shows only after `mark_os_window_dirty(id)` + `wakeup_main_loop()`. Beyond a narrow image kitty draws the plain background. Kitty composites the image over the window’s own translucent background. Leave the empty field transparent on glass and keep the shader map opaque. At 72% opacity on 0.51.1 with cards, a second 82% fill gave 95% opacity in GLX readback. Custom shaders get `mouse_pos` and `mouse_button_pressed` (also under Xvfb); an entry point must be `public float4 fragment_main(...)` (kitty compiles with warnings as errors); pipelines cannot load image files as textures; `animation_toggle user:<name>` + the `shader_event` action start and stop an animation.
- **Read a pane's LIVE screen, never `window.as_text()`.** `as_text()` is the visual view: with the pane scrolled up it returns the old output on display (kitty 0.50, measured 2026-11-13), so a waiting agent read as idle while you scrolled. `kittymux_scan._screen_text` uses `screen.as_text_non_visual` without history (the screen's own lines); `tests/smoke_scroll.sh`.
- **The pixel bar's close cross needs kitty >= 0.49.2.** Below it kittymux keeps its own cell divider (`kittymux_layout.NATIVE_EDGE_MIN`), whose grab zone is centred a cell inside the bar's edge and covers the row ends; the divider comes first (`kittymux_barsize._pxbar_click`), so on 0.49.1 the cross is drawn but a press on it resizes. `smoke_pxbar` skips its cross steps there (seen on CI 0.49.1, 2026-11-26); doctor already asks 0.49.1 users for 0.49.2.
- **kitty keeps drawing a hidden tab bar.** Under `tab_bar_min_tabs 2` with one tab left (or a hidden bar) `TabBar.update` still runs the custom draw whenever `update_tab_bar_data` is called (it checks only `laid_out_once`, true once the bar has been laid out while shown): every scanner pass while an agent works (`kittymux_scan.refresh_bar`), and kitty's own OSC 11 background change (`Boss.default_bg_changed_for`), with the window geometry of the bar's LAST layout. Anything the draw publishes outside the cells (the pixel bar's background picture, its shader events) must check `kittymux_barsize.bar_shown(tm)` first: `tab_bar._draw_px` and `kittymux_pxbar.metrics` both do, and the `layout_tab_bar` hook alone was undone by the next pass (a ghost sidebar behind the text, 2026-11-20 and again 2026-11-25; `smoke_pxbar` step 6).
- **kitty resets cairo on its way out** (`cairo_debug_reset_static_data`, from `main()`'s `finally` via `run_at_exit_cleanup_functions`: after `Boss.destroy()`, BEFORE Python's `atexit`). Any cairo font still referenced then aborts kitty (`_cairo_hash_table_destroy: Assertion`, a core dump on every quit with the pixel bar, measured 2026-11-30). Pango's default font map holds the fonts the picture used: `kittymux_pxbar.hook_exit` wraps `Boss.destroy` and swaps in an empty `PangoCairo.FontMap` (gi refuses `set_default(None)`). `smoke_pxbar` quits kitty and fails on the assertion.
- **A rig's kitty reads `~/.cache/kitty` unless told otherwise.** `remember_window_size` there gave an Xvfb kitty an 18860 px tall window; the pixel bar's picture then passed kitty's 10000 px PNG limit and the bar went black (`smoke_pxbar` failed on `main` for this alone). Rigs set `KITTY_CACHE_DIRECTORY` to their own folder; `kittymux_pxbar.picture_height` caps the picture at 8192 px.
- Picking the current tab in a card just dismisses the card. Dispatching a redundant background `focus-tab` also sends a later `focus-window` from the CLI. That can take focus from a card opened in the meantime.
- **Wait for reader removal before moving a covered pane.** Kitty can insert a kitten at the front of a group until it is ready. Its first window can therefore be a temporary reader. The pixel layer also makes the origin visible in C while kitty’s layout still considers it hidden. `mark_window_for_close` only requests removal. Wait for `actions_on_removal`, after kitty restores visibility, and recheck the original pane and group.
- **Keep the origin outline when an overlay has focus.** In kitty 0.51.1 the active geometry passed to shaders is the reader’s box. With pane cards on, the atlas names the active pane. Without it, the reader passes the origin’s outer edges in its render spaces (left tagged by adding viewport width plus one). Both outline paths round to device pixels. Mouse padding stays zero.
- **Split focus is a shader, not `inactive_text_alpha`.** That option fades a pane alone in its tab and every pane of an unfocused OS window. `kittymux-panefocus.pipeline` runs between `os-window-focus-in` and `-out` (which also fires on the first frame after a pipeline loads, so a reload starts it) with `animation_step 0`; the shader gets no focus flag or window count, so "one pane" is "the active pane fills `central_area`". Under Xvfb there are no focus events: the unfocused half is not testable there.
- **A custom shader costs time before the first window.** kitty asks `slangc` for its version on its main thread. `kittymux_start` holds the shaders back until the window is up.
- **A pango kitten must not leave the normal way.** Its threads make the process abort at exit; `palette-kit._leave` flushes and calls `os._exit(0)`.

- **Find keeps existing markers intact.** In kitty 0.51.1, `Window.current_marker_spec` drops the flags of an insensitive marker. `scroll_to_mark` steps by marked line and `Screen.set_marker` walks all history. Find counts matches in a row index and installs peer markers only after a typing pause. A transient overlay's `apply_options` handles the first reload even when the custom bar module is still cached.
- **A running kitty keeps the first copy of a shared library.** The loader matches by path, so `importlib.reload` plus `CDLL(same path)` returns the OLD code after an upgrade. `kittymux_cards.encoder` loads through an open descriptor and checks what the library produces.

### Why a terminal cannot use the palette layer

In stock kitty 0.51.1, `Window.set_geometry` resized an ordinary front PTY to 28 × 9 over a 60 × 20 rear PTY in a private Xvfb test. The front text and cursor appeared and typing reached the front. Both clients used mouse modes 1000 and 1006. A click on the front produced SGR press and release at column 15, row 7 **in the rear client**. Wheel up also reached the rear. A Shift drag selected no front text. Even with `redirect_mouse_handling(True)` swallowing button input, wheel down reached the rear. Resizing the OS window restored the split. Zoom, tab switch and config reload retained layout geometry.

The renderer walks visible windows forwards (`kitty/child-monitor.c:1147–1157`). Mouse lookup walks the same array forwards and stops on the first hit (`kitty/mouse.c:1152–1168`). Reordering reverses both. The palette can forward a subset of button events to its own reader, but `scroll_event` looks up a window directly (`mouse.c:1978–1998`). A normal terminal needs native selection, tracking, scrollback and grabbing to agree on the topmost window. Keep OS floats until kitty provides that routing.

### Float texture lifetime

In kitty 0.51.1, `child-monitor.c:1505–1511` destroys the GLFW window before removing the OS window from state. By the time `state.c:620` frees the background, that context is gone. In software GL, creating and closing a 640 × 400 card float 200 times left 200 textures of that size. The terminal image count remained zero. Release a published float picture in `Boss.mark_os_window_for_close` on an imperative close, while kitty can still select its GL context. A cancelled close keeps its picture. Standalone drawers keep the same OS window for their whole lifetime.
