# Verification: every test and rig

- `bash tests/smoke_panelpx.sh` drives graphical Usage/Inbox, details, dismiss/undo and a Kitty 0.50 pane dock in a private Xvfb Kitty with synthetic local/shared-cache data. `THEME=light COLS=26 OUT=/tmp/shots` covers narrow/light; `KMX_PANELPX_CONTROL=1` must fail at the graphics assertion; `KMX_PANELPX_SCROLL_CONTROL=1` must fail at scrolling after a stable post-Undo baseline. Dismiss must visibly remove the top card, and Undo must visibly restore its text before the scroll baseline is saved. Text masks ignore selection backgrounds, ages and footer timers. `KMX_PANELPX_UNDO_UI_CONTROL=1` presents a stale dismissed frame after the log is restored and must fail before scrolling. The synthetic history exceeds the viewport. It compares other Kitty window counts, restores Zoom in both two-pane split orientations and moves into a new tab while another OS window is focused. Input/render waits have deadlines. CI sets `KMX_REQUIRE_GRAPHICS=1` so missing graphics dependencies fail instead of skipping. This qualifies X11 transport/input, not Wayland placement or real-provider data.

What each check proves and when to run it. A failing rig is information about the rig AND the code: read the rule about rigs in AGENTS.md before trusting or changing one.

Part of the agent guide: start at [AGENTS.md](../../AGENTS.md) (the rules and the "read before you change" table); this page is the reference for one area.

- `python3 -m unittest discover -s tests` and `bash tests/test_mux_status.sh && bash tests/test_socket_lib.sh`.
- `python3 -m unittest tests.test_usage_coordination` (isolated fake providers: cross-process scan sharing, live cooldowns, monotonic publication, opt-out, bounded lock waits and cached fallback on lock I/O failures).
- Real-kitty smoke tests (Xvfb, private config/socket, SKIP if tools are missing): `bash tests/smoke_state.sh`
  (states from screens, spinner frame rate on an idle window, spacer-row click, `agents.json` and `tabs.json`) and `bash tests/smoke_reload.sh`
  (a running kitty upgraded under itself must draw cleanly after two reloads; `SMOKE_KEEP_STALE=1` must FAIL), and
  `bash tests/smoke_upgrade.sh` (a kitty started on a whole older release, e415a52, upgraded in place to the checkout: the bar must
  still be kittymux's, not kitty's plain fallback; `SMOKE_UPGRADE_TO=7601482` must FAIL — that release called `prefer_own` on the
  `kittymux_reload` the running kitty still held). Then, with `pxbar` on, a click on a row must activate the tab drawn there;
  `SMOKE_UPGRADE_TO=a414690` must FAIL there — that release kept the first load's hooks into kitty, so the old hit test answered; that step skips without cairo/pango/rsvg, as smoke_pxbar does, so CI runs only the first part).
  `bash tests/smoke_sidebar.sh` (collapse/expand button, right-click peek, edge drag with real mouse events),
  `bash tests/smoke_drag.sh` (tab drag-to-reorder with real pointer events — kitty's DnD works under Xvfb),
  `bash tests/smoke_resume.sh` (fake agents → `sessions save` → a second kitty restores them: claude started with `--resume <id>` and its flags, a lone opencode with `-c`, ambiguous droids as saved; autosave + pruning),
  `bash tests/smoke_psp.sh` (OSC 7501 through `bin/mux-pty` in a private kitty: the relayed window carries the report, a control window without the relay carries none),
  `bash tests/smoke_spawn.sh` (spawn by CLI and by real keys, pick through a fake rofi, reopen, mute/snooze),
  `bash tests/smoke_closeguard.sh` (real close keys on a working fake agent: the tab's row asks, the question lapses, the key twice closes, an idle pane and `closeguard` off close at once, a pane title bar asks in full),
  `bash tests/smoke_tabsnap.sh` (a real kitty publishes `tabs.json`: every tab, the agent tab's state and brand, the theme palette, a new tab in and a closed one out, no rewrite while nothing changes, a left bar's geometry, and an attached client blanking the bar's tabs until it dies),
  `bash tests/smoke_fanout.sh` (one prompt → three fake agents in three real worktrees in a real kitty, each CLI's own prompt form, compare/clean, main checkout untouched),
  `bash tests/smoke_changes.sh` (a fake agent edits a real git repo: baseline at run start, summary at run end, dirty-before and ignored files excluded, repo untouched),
  `bash tests/smoke_socket.sh` (`allow_remote_control socket-only` refuses a printed escape sequence — `yes` obeys it, the control — and the `$XDG_RUNTIME_DIR` socket is discovered),
  `bash tests/smoke_settings.sh [OUT_DIR]` (the panel's Settings view with real keys and mouse: `s` opens it, space writes the one flag file, a row held by the environment stays locked, a risky switch asks and esc cancels, a click on the state toggles, presets, reset, ten toggles cause ONE reload of the running kitties, the CLI agrees; PNGs when OUT_DIR is given),
  `bash tests/smoke_inbox.sh` (real OSC 99 notifications from an agent pane → typed inbox events, the pane follows a completion, focus acknowledges),
  `bash tests/smoke_click.sh` (tab clicks with wobble and slowness; a middle-click spares an agent tab),
  `bash tests/smoke_scroll.sh` (a waiting agent stays waiting while its pane is scrolled up 100 lines: the scanner reads the live screen; `tests/probe_scroll.py` is the control that kitty is scrolled and `as_text()` shows old output; on the release before the fix it read as idle),
  `bash tests/smoke_pxbar.sh` (the pixel tab bar: the picture is up, a click lands on the row drawn there and never on the blank cells under it, the close cross closes a plain tab, a busy agent's asks first, and with one tab left under `tab_bar_min_tabs 2` and an agent working there the hidden bar's picture is gone and stays gone — the release before 2026-11-20 fails that step; `tests/probe_pxbar.py` dumps the picture's hit bands),
  `bash tests/smoke_answer.sh` (`kittymux answer` in a real kitty: a fake Claude's permission menu; a different `--expect` is refused and nothing is typed, the same one types `1` into that pane, and with the prompt gone an answer is refused),
  `bash tests/smoke_focus.sh` (real `ctrl+alt+shift+comma` / `period` / `backspace` key events: back and forward across tabs, reopen a closed pane in its tab and folder; control `SMOKE_FOCUS_CONTROL=1` must FAIL),
  `bash tests/smoke_float.sh` (real `ctrl+alt+shift+equal` / `minus` key events: float a pane to a `kittymux-float` OS window, minimize and restore, return it to its home tab, open a new float, restore a minimized float via the palette; control `SMOKE_FLOAT_CONTROL=1` must FAIL),
  `bash tests/smoke_themes.sh` (real palette keys: opens the Theme Picker card, selects Rex Light, verifies live `kitty @ get-colors` switches to `#f6f8fa` and persists `$STATE/theme.conf`, resets to `kitty.conf` colours; control `SMOKE_THEMES_CONTROL=1` must FAIL),
  `bash tests/smoke_goto.sh` (real palette keys: opens Go to Directory, filters and drills into a nested folder with Tab, presses Enter to `cd` the origin pane and verifies its `cwd` changed; control `SMOKE_GOTO_CONTROL=1` must FAIL),
  `bash tests/smoke_tabnav.sh` (real `ctrl+tab` / `ctrl+shift+tab` key events walk the rows in the order the pixel bar draws them, across
  two interleaved projects, and wrap; `SMOKE_TABNAV_CONTROL=1` leaves the maps out and must FAIL — kitty's own order; SKIPs without cairo),
  `bash tests/smoke_native.sh` (kitty ≥ 0.49.2: the native divider's pixels, the real X cursor name over it, a native drag, the single-pane fallback),
  `bash tests/smoke_resize.sh` (a fast pointer burst: the bar edge reaches the pointer, every tab re-flows on release),
  `bash tests/smoke_panes.sh` (`ctrl+alt+1..9`, `ctrl+alt+0` = last pane and the `ctrl+alt+e` overview agree on pane numbers; `alt+1..9` / `alt+0` jump tabs; `alt+shift+h/l` resize ~3 columns and `alt+shift+=` equalizes; `ctrl+alt+z` zooms a corner pane on both axes and restores it; ends with a focus tripwire on every OTHER kitty; `ctrl+alt+PgUp/Home/End` scroll — real key events),
  `bash tests/smoke_prompts.sh` (a script printing sudo's prompt, a copy of bash named pacman/ssh: one fixed-text event each, cleared by answering, acknowledged when looked at, the switch silences it),
  `bash tests/smoke_legacy_socket.sh` (the socket in a private runtime dir, a key bound to a script that looks ONLY at <legacy dir>/mykitty-$PPID opens its tab; control: with `socketlink` off it does not; dead links are pruned),
  `bash tests/smoke_place.sh` (the folder line: twins, hidden duplicates, worktrees, a split's room, every switch on its own, all-off = the old line),
  `bash tests/smoke_panetitle.sh` (pane headers: branch kept, no leading slash, the project name not repeated, bold only on the focused pane, a task title, an empty title, tab renames, the switch; `THEME=light` for the light theme),
  `bash tests/smoke_titles.sh` (what a tab is CALLED: fresh shell, named/renamed/cleared tab, program titles, agents with and without a conversation title, a stale title, the resume prompt, hostile/long/blank/path titles),
  `bash tests/smoke_join.sh` (a three-pane tab joins a two-pane tab: all panes present, the big-pane + stack shape kept, no pane narrower than 18 columns, same-tab/missing-tab/bad input change nothing, a tall-layout target works) and
  `bash tests/smoke_join_ui.sh` (the picker with real key and mouse events: chord, one Esc, no stacking, filter, side, tab/pane, hover, Enter, left click joins, right click does not),
  `bash tests/smoke_palette.sh` (the command palette with real keys and mouse: chord opens/closes, typing filters, esc clears then closes, Enter/click focus a tab or jump to an event, fixed actions run, hostile `act` payloads are refused, View activity lists a waiting stand-in agent, groups by session and jumps; tripwire on other kitties),
  `bash tests/smoke_peek.sh` (quick look with real keys: nothing waiting opens nothing, the card is about the longest-waiting agent's tab, the chord again closes it, one Esc stays, ⏎ jumps),
  `python3 -m unittest tests.test_docs` (the published docs: links, chords, CLI coverage, status table, voice) and
  `bash tests/smoke_demo.sh` (`kittymux demo` opens every showcase tab — the front door must stay healthy),
  `bash tests/smoke_keys.sh` (the keymap overlay: one Esc/q/the chord closes it, no stacking, typing filters),
  `bash tests/smoke_openref.sh` (ctrl+shift+click on `src/app.py:42:7` opens `$EDITOR +42`; kitty ≥ 0.49.2),
  `bash tests/smoke_extras.sh` (`kittymux screenshot`; `kittymux dim` when `slangc` exists),
  `bash tests/smoke_workflows.sh` (two kitty instances with overlapping IDs: scratch isolation, target PID verification,
  unnamed-session attention jumps) and
  `bash tests/test_install.sh` (fresh-$HOME install → reinstall → config valid → uninstall; needs only kitty).
  They need modules as real copies in ONE config dir — a rig that mixes repo and config dirs hides real bugs.
- Kitten UI can be screenshotted offscreen: Xvfb + `env -u WAYLAND_DISPLAY __GLX_VENDOR_LIBRARY_NAME=mesa
  LIBGL_ALWAYS_SOFTWARE=1 DISPLAY=:99 kitty -o linux_display_server=x11 …`, then `xdotool windowsize` (forces a
  first redraw) and `import -window root out.png`.

- `python3 -m py_compile` on touched python; `bash -n` on shell.
- Reload a live kitty: `kitty @ --to unix:/tmp/mykitty-* action load_config_file`.
- Scratch instance for UI tests:
  `kitty --class X --listen-on unix:/tmp/X --session file` then
  `kitty @ --to unix:/tmp/X ls` / `get-text` to inspect without screenshots.
- README's key table must stay in sync with the .tpl.
- `docs/testing.md` separates automated edge-case coverage from manual compatibility checks; never promote a
  mocked provider response or an Xvfb run into a claim of live-provider / compositor verification.

## Also

- `bash tests/smoke_exit_save.sh` (a confirmed quit saves a layout changed less than the periodic settle time ago),
  `bash tests/smoke_pane_ux.sh` (native pane actions and the persistent Agents/Usage views, real keys in a private kitty) and
  `bash tests/smoke_workflow_argv.sh` (private native argv, scratch placement, stale-identity regressions).
- `bash tests/smoke_rexattach.sh` (private Rex server and Kitty under Xvfb with real keys, initial terminal content, live output, resize, pane close, split detach, and child exit). It skips when Rex is absent. `tests/test_rexattach.py` checks the wire protocol and stream resume offsets.
- `bash tests/smoke_rexclient.sh` (throwaway local Rex server + two sequential private Kitties under Xvfb: creates a persistent workspace + split with live output in Kitty #1, kills Kitty #1 completely, reattaches in Kitty #2 and verifies live output survived, checks idempotent re-open and `rex close` + `rex undo-close`). Skips when `rex` is absent. `tests/test_rexclient.py` covers layout flattening, `0600` token store, loopback Control API rev 30 methods, and local setup.
- `bash tests/test_panel_focus.sh` (`mux-panel summon|dock|toggle` against a fake `kitten`, and the real kitten's option name). The layer-shell grab itself cannot run under Xvfb: it is checked by hand on Hyprland, for seconds, with an unconditional `mux-panel dock` in the same command.
- `bash tests/soak_kitty.sh [CYCLES]` (minutes; runs weekly in `.github/workflows/soak.yml`, not on every push): windows come and go, the config reloads, and kitty's memory, fds, threads and zombies are measured, and the state directory must stay under 2 MB. Run it after changing `kittymux_scan`, `kittymux_barsize` or `tab_bar`.
- `python3 -m unittest tests.test_bounded_state`: every module-level container in `python/` is listed with the reason it cannot grow without limit; a new one fails until it is bounded (`kittymux_bounded`) or justified.
- `bash tests/probe_rex.sh [OUT_DIR]` starts two temporary Rex servers with private sockets and state, checks local and remote snapshots, OSC 7501 baseline and removal, server status, stale stop rejection and reconnect, then removes both servers. With `OUT_DIR`, it adds dark and narrow light pixel-bar shots with session clicks, plus dark/light palette and Settings runs with real digit, create and cancel input. These runs exercise the CLI and X11. Tailscale authentication and Wayland placement need separate checks.
- Pictures (read the PNG, do not only run them): `tests/shot_states.sh` (every state at once, both themes, three widths), `tests/shot_bar.sh`, `shot_panel.sh`, `shot_usage.sh`, `shot_agents.sh`, `shot_panes.sh`, `shot_premium.sh` (the whole look: the bar, pane pills and the pixel panel docked in a second private kitty, fake agents in every state, then each process's CPU at rest while one agent works and after; the numbers are Xvfb + software GL, compare runs, not machines), `shot_plain_tabs.sh` (the "before" for the docs site), `profile_bar.sh` (draw cost), `probe_*.sh` (one-off probes of kitty behaviour).
- The docs site (`site/`, with bun): `bun run check` (sync, unit tests, typecheck, build, crawl), `bun run axe` (accessibility in both themes, overflow at 320–1440, search, a click through the docs on a host with no server, no console errors under the CSP), `bun run budget` (first-visit JavaScript and requests that leave the site), `bun run cls` (layout shift on every page, theme and width, a slow first visit included; it must stay at 0).

## CI is a different machine

`.github/workflows/ci.yml` runs the Python tests, the shell tests, shellcheck and the smoke rigs on `ubuntu-24.04` against kitty 0.49.1, 0.49.2, 0.50.0 and 0.51.1 (`bin/kittymux` `TESTED_KITTY_MINOR` is the newest of them: doctor warns about anything newer, and `tests/test_agents_doc.py` keeps the two equal); `site.yml` builds and checks the site. The smoke matrix builds the exact Kitty release sources against `/usr/bin/python3` and first asserts Cairo/GI/typelib imports in that Kitty. The build provides the pinned Symbols Nerd Font in the source tree and a pinned portable `slangc` on `PATH` instead of depending on runner fonts or compilers. Upstream self-contained binaries use their own Python, so installing Ubuntu Python extensions does not enable graphics inside them; source builds keep the renderer check mandatory. The official 0.49.2 binary was separately observed to fall back to cells, and its sidebar rig passed locally. Differences that have bitten:

- The runner's **shellcheck is 0.9.0**, your machine's is newer: 0.9 reads `BG=#eff1f5;` as a comment. Quote hex colours (`BG='#eff1f5'`). To reproduce: `pip install shellcheck-py==0.9.0.6`.
- A rig must not assume **pid 1 is dead**, that `/tmp` is empty, or that a window manager exists: on a runner pid 1 is a live init.
- The `smoke` job is skipped when `unit` fails, so a red `unit` hides every rig behind it. Read the first failing step, fix, and expect the next one to surface.
- A new rig is added to `ci.yml` in the same commit; `tests/test_agents_doc.py` fails when a script in `tests/` is in neither this page nor an allowlist, and when a `smoke_*.sh` is not in `ci.yml` (six rigs, `smoke_pxbar` among them, ran nowhere until 2026-11-26). `smoke_pxbar`'s hidden-bar step reads pixels with PIL (the runner's ImageMagick 6 has no `magick`) and fails rather than skips under `CI`.
