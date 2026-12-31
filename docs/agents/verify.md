# Verification: every test and rig

- `bash tests/look.sh dark|light OUT SCENES…` — pictures of the whole workspace in a private kitty: `eight`, `eight-26`, `eight-38`, `rail`, `one`, `empty`, `two`, `four`, `by-activity`, every page of the card (`palette`, `activity`, `usage`, `settings`, `keys`, `themes`), and `eight-cells` / `palette-cells` for the text twins. `KMX_TREE=/other/checkout` draws another tree, `KMX_CPU=10` prints the cost at rest and the redraw time (compare two trees side by side, not two machines). Read the PNGs.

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
  `bash tests/smoke_drag.sh` (tab drag-to-reorder with real pointer events — kitty's DnD works under Xvfb),
  `bash tests/smoke_resume.sh` (fake agents → `sessions save` → a second kitty restores them: claude started with `--resume <id>` and its flags, a lone opencode with `-c`, ambiguous droids as saved; autosave + pruning),
  `bash tests/smoke_psp.sh` (OSC 7501 through `bin/mux-pty` in a private kitty: the relayed window carries the report, a control window without the relay carries none),
  `bash tests/smoke_spawn.sh` (spawn by CLI and by real keys, pick through a fake rofi, reopen, mute/snooze),
  `bash tests/smoke_closeguard.sh` (real close keys on a working fake agent: the tab's row asks, the question lapses, the key twice closes, an idle pane and `closeguard` off close at once, a pane title bar asks in full),
  `bash tests/smoke_tabsnap.sh` (a real kitty publishes `tabs.json`: every tab, the agent tab's state and brand, the theme palette, a new tab in and a closed one out, no rewrite while nothing changes, a left bar's geometry, and an attached client blanking the bar's tabs until it dies),
  `bash tests/smoke_fanout.sh` (one prompt → three fake agents in three real worktrees in a real kitty, each CLI's own prompt form, compare/clean, main checkout untouched),
  `bash tests/smoke_changes.sh` (a fake agent edits a real git repo: baseline at run start, summary at run end, dirty-before and ignored files excluded, repo untouched),
  `bash tests/smoke_socket.sh` (`allow_remote_control socket-only` refuses a printed escape sequence — `yes` obeys it, the control — and the `$XDG_RUNTIME_DIR` socket is discovered),
  `bash tests/smoke_inbox.sh` (real OSC 99 notifications from an agent pane → typed inbox events, the pane follows a completion, focus acknowledges),
  `bash tests/smoke_click.sh` (tab clicks with wobble and slowness; a middle-click spares an agent tab),
  `bash tests/smoke_scroll.sh` (a waiting agent stays waiting while its pane is scrolled up 100 lines: the scanner reads the live screen; `tests/probe_scroll.py` is the control that kitty is scrolled and `as_text()` shows old output; on the release before the fix it read as idle),
  `bash tests/smoke_pxbar.sh` (the pixel tab bar: the picture is up, a click lands on the row drawn there and never on the blank cells under it, the close cross closes a plain tab, a busy agent's asks first, and with one tab left under `tab_bar_min_tabs 2` and an agent working there the hidden bar's picture is gone and stays gone — the release before 2026-11-20 fails that step; `tests/probe_pxbar.py` dumps the picture's hit bands),
  `bash tests/smoke_answer.sh` (`kittymux answer` in a real kitty: a fake Claude's permission menu; a different `--expect` is refused and nothing is typed, the same one types `1` into that pane, and with the prompt gone an answer is refused),
  `bash tests/smoke_focus.sh` (real `ctrl+alt+shift+comma` / `period` / `backspace` key events: back and forward across tabs, reopen a closed pane in its tab and folder; control `SMOKE_FOCUS_CONTROL=1` must FAIL),
  `bash tests/smoke_float.sh` (real `ctrl+alt+shift+equal` / `minus` key events: float a pane to a `kittymux-float` OS window, minimize and restore, return it to its home tab, open a new float, restore a minimized float via the palette; control `SMOKE_FLOAT_CONTROL=1` must FAIL),
  `bash tests/smoke_themes.sh` (real palette keys: opens the Theme Picker card, selects Rex Light, verifies live `kitty @ get-colors` switches to `#f6f8fa` and persists `$STATE/theme.conf`, resets to `kitty.conf` colours; control `SMOKE_THEMES_CONTROL=1` must FAIL),
  `bash tests/smoke_projects.sh` (real keys from the palette and CLI, browse, save, reuse and rebuild a split tab. `bash tests/look.sh dark OUT projects` captures the list and detail in a private kitty with test data, including long names, 20 projects and a narrow window. `SMOKE_PROJECTS_CONTROL=1` cancels Save and must fail. `SMOKE_PROJECTS_BENCH=1` measures Enter to visible text with 50 projects and 2,000 journal entries),
  `bash tests/smoke_find.sh` (`ctrl+shift+/`, Pane, Tab, All, counts, scrolling, markers, Esc, reader death, reload, palette launch, mouse selection and outside dismissal over a mouse-aware program. With the native encoder built, `FIND_CARDS=1` checks the field against the live card header. `SMOKE_FIND_CONTROL=1` cancels the jump and must fail. Set `FIND_OUT` for wide and narrow screenshots. Use `THEME=light`, `KMX_DPI=128` or `KITTYMUX_NO_PIXELS=1` for the other variants),
  `bash tests/smoke_goto.sh` (real palette keys: opens Go to Directory, filters and drills into a nested folder with Tab, presses Enter to `cd` the origin pane and verifies its `cwd` changed; control `SMOKE_GOTO_CONTROL=1` must FAIL),
  `bash tests/smoke_tabnav.sh` (real `ctrl+tab` / `ctrl+shift+tab` key events walk the rows in the order the pixel bar draws them, across
  two interleaved projects, and wrap; `SMOKE_TABNAV_CONTROL=1` leaves the maps out and must FAIL — kitty's own order; SKIPs without cairo),
  `bash tests/smoke_native.sh` (kitty ≥ 0.49.2: the native divider's pixels, the real X cursor name over it, a native drag, the single-pane fallback),
  `bash tests/smoke_resize.sh` (a fast pointer burst: the bar edge reaches the pointer, every tab re-flows on release),
  `bash tests/smoke_panes.sh` (`ctrl+alt+1..9`, `ctrl+alt+0` = last pane and the `ctrl+alt+e` overview agree on pane numbers; `alt+1..9` / `alt+0` jump tabs; `alt+shift+h/l` resize ~3 columns and `alt+shift+=` equalizes; `ctrl+alt+z` zooms a corner pane on both axes and restores it; ends with a focus tripwire on every OTHER kitty; `ctrl+alt+PgUp/Home/End` scroll — real key events),
  `bash tests/smoke_prompts.sh` (a script printing sudo's prompt, a copy of bash named pacman/ssh: one fixed-text event each, cleared by answering, acknowledged when looked at, the switch silences it),
  `bash tests/smoke_legacy_socket.sh` (the socket in a private runtime dir, a key bound to a script that looks ONLY at <legacy dir>/mykitty-$PPID opens its tab; control: with `socketlink` off it does not; dead links are pruned),
  `bash tests/smoke_place.sh` (where a tab is: twins, worktrees, subfolders, a split's room),
  `bash tests/smoke_panetitle.sh` (pane headers: branch kept, no leading slash, the project name not repeated, bold only on the focused pane, a task title, an empty title, tab renames, the switch; `THEME=light` for the light theme),
  `bash tests/smoke_titles.sh` (what a tab is CALLED: fresh shell, named/renamed/cleared tab, program titles, agents with and without a conversation title, a stale title, the resume prompt, hostile/long/blank/path titles),
  `bash tests/smoke_join.sh` (a three-pane tab joins a two-pane tab: all panes present, the big-pane + stack shape kept, no pane narrower than 18 columns, same-tab/missing-tab/bad input change nothing, a tall-layout target works) and
  `bash tests/smoke_join_ui.sh` (the picker with real key and mouse events: chord, one Esc, no stacking, filter, side, tab/pane, hover, Enter, left click joins, right click does not),
  `bash tests/smoke_palette.sh` (the command palette with real keys and mouse: chord opens/closes, typing filters, esc clears then closes, Enter/click focus a tab or jump to an event, fixed actions run, hostile `act` payloads are refused, View activity lists a waiting stand-in agent, groups by session and jumps; tripwire on other kitties),
  `python3 -m unittest tests.test_docs` (the published docs: links, chords, CLI coverage, status table, voice) and
  `bash tests/smoke_demo.sh` (`kittymux demo` opens every showcase tab — the front door must stay healthy),
  `bash tests/smoke_keys.sh` (the keymap overlay: one Esc/q/the chord closes it, no stacking, typing filters),
  `bash tests/smoke_openref.sh` (ctrl+shift+click on `src/app.py:42:7` opens `$EDITOR +42`; kitty ≥ 0.49.2),
  `bash tests/smoke_extras.sh` (`kittymux screenshot` of a real kitty),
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

- Build with `cargo build --locked --release --manifest-path native/rex-attach/Cargo.toml`. Run `python3 tests/conformance_rexattach.py` and the three Rex smoke rigs below with `KIRX_REX_ATTACH=python` and again with `KIRX_REX_ATTACH=native`. The PTY peer checks recorded synthetic streams, recovery, ownership, input, status and output under backpressure. The rigs check the running child against `/proc`. A native run without a binary must fail. Run `cargo test --release --locked --manifest-path native/rex-attach/Cargo.toml fuzz_frames -- --ignored --nocapture` for a minute of mutated WebSocket frames.
- `KIRX_REX_ATTACH=python python3 tests/bench_rexattach.py` and the same with `native` measure CLI launch through first VT content, one key through a scripted local echo, 100 MB through a PTY, Linux PSS and idle voluntary context switches per second. The numbers exclude Kitty rendering and network latency.
- `bash tests/smoke_exit_save.sh` (a confirmed quit saves a layout changed less than the periodic settle time ago),
  `bash tests/smoke_pane_ux.sh` (native pane actions and the persistent Agents/Usage views, real keys in a private kitty) and
  `bash tests/smoke_workflow_argv.sh` (private native argv, scratch placement, stale-identity regressions).
- `bash tests/smoke_ports.sh` (Rex, unprivileged Linux network namespaces, veth, Xvfb). The browser fetches a real HTTP response from the other loopback network. Checks same port, reuse, fallback, reload, palette, typed port, Delete, close, viewer and kitty SIGKILL, connection loss, no remaining forward or helper. `SMOKE_PORTS_CONTROL=off` and `SMOKE_PORTS_CONTROL=local` must fail the fetch. `SMOKE_PORTS_LATE=1` starts the listener after attach to check the event. Set `PORTS_OUT`, `THEME=light`, `KMX_DPI=128` or `KITTYMUX_NO_PIXELS=1` for pictures.
- `bash tests/smoke_rexattach.sh` (private Rex server and Kitty under Xvfb with real keys, initial terminal content, live output, resize, a second client that takes the size as a phone would, pane close, split detach, and child exit). It skips when Rex is absent. `tests/test_rexattach.py` checks the wire protocol and stream resume offsets.
- `bash tests/smoke_rexsessions.sh` (private Rex and two Xvfb kitties, a counter survives the close key and reopens through Still running with the same PID. Projects puts the counter away, follows a blocked event and restores it. Tests both split directions, leader keys, a prompt-marked idle shell, undo, confirmation and a control kitty. Set `KMX_TREE` to the pre-change checkout for a failing control).
- `bash tests/smoke_rexclient.sh` (throwaway local Rex server + two sequential private Kitties under Xvfb: creates a persistent workspace + split with live output in Kitty #1, kills Kitty #1 completely, reattaches in Kitty #2 and verifies live output survived, checks idempotent re-open and `rex close` + `rex undo-close`). Skips when `rex` is absent. `tests/test_rexclient.py` covers layout flattening, `0600` token store, loopback Control API rev 30 methods, and local setup.
- `bash tests/soak_kitty.sh [CYCLES]` (minutes; runs weekly in `.github/workflows/soak.yml`, not on every push): windows come and go, the config reloads, and kitty's memory, fds, threads and zombies are measured, and the state directory must stay under 2 MB. Run it after changing `kittymux_scan`, `kittymux_barsize` or `tab_bar`.
- `python3 -m unittest tests.test_bounded_state`: every module-level container in `python/` is listed with the reason it cannot grow without limit; a new one fails until it is bounded (`kittymux_bounded`) or justified.
- `bash tests/probe_rex.sh [OUT_DIR]` starts two temporary Rex servers with private sockets and state, checks local and remote snapshots, OSC 7501 baseline and removal, server status, stop and reconnect, then removes both servers. With `OUT_DIR`, it adds dark and light runs of the palette's Rex rows with real digit, create and cancel input. These runs exercise the CLI and X11. Tailscale authentication and Wayland placement need separate checks.
- `bash tests/smoke_cards.sh OUT` builds the Rust encoder and uses real kitty 0.51.1 grids with 1, 2, 4 and 8 panes. The probe compares cells, header hits and border pixels before and after zoom, overlay, reload and resize. `SMOKE_CARDS_CONTROL=1` must fail at the border. The private GLX audit library reads a strip at every swap during two resize bursts. Readback affects timing. Use `bash tests/look.sh dark OUT cards-2 cards-4 cards-8` or light, with `KMX_DPI=128` for fractional scale. `KMX_SIZE=2560x1440 KMX_CARDS_BENCH=1 bash tests/look.sh dark OUT cards-4` interleaves forced four- and eight-pane publishes, including signature assembly and the setter. It excludes group collection, scheduling and presentation.
- `bash tests/smoke_card_clicks.sh [OUT]` runs real Xvfb pointer events in the private kitty from `look.sh` on 0.51.1. It checks hover and press pixels, slide-off over text and sidebar, both splits, focus, zoom and double-click restore, guarded and ordinary close, text selection, SGR click and wheel bytes, float identity and a native pane drag to a new tab. `SMOKE_CARD_CLICKS_CONTROL=1` deliberately misses Split Right and must fail. Use `THEME=light KMX_DPI=128` for fractional scale. Run the Xvfb rigs one at a time.
- `bash tests/probe_cards_gpu.sh [DEVICE]` uses gcc, EGL device OpenGL and GL_TIME_ELAPSED without a display server. It compiles both pipelines with kitty's Slang builder and generates 2560×1600 inputs through the Rust encoder (Cargo, slangc, Pillow and the sidebar graphics dependencies). Skips without EGL or a hardware device. Prints renderer, median and p95 after 20 warmups (300 frames at zero pause, 40 at 50 ms). On Intel the four-pane median must be at most 4 ms at zero pause and at most 1.5 times the sidebar alone at 50 ms. Run locally on an idle GPU. No hosted timing gate. This measures the shader on a prepared texture, excluding upload, scheduling and presentation.
- Pictures for the docs: `tests/shot_panes.sh` (the pane guide, with real keys). `tests/probe_*.sh` are one-off probes of kitty behaviour.
- The docs site (`site/`, with bun): `bun run check` (sync, unit tests, typecheck, build, crawl), `bun run axe` (accessibility in both themes, overflow at 320–1440, search, a click through the docs on a host with no server, no console errors under the CSP), `bun run budget` (first-visit JavaScript and requests that leave the site), `bun run cls` (layout shift on every page, theme and width, a slow first visit included; it must stay at 0).

## CI is a different machine

`.github/workflows/ci.yml` runs the Python tests, the shell tests, shellcheck and the smoke rigs on `ubuntu-24.04` against kitty 0.49.1, 0.49.2, 0.50.0 and 0.51.1 (`bin/kittymux` `TESTED_KITTY_MINOR` is the newest of them: doctor warns about anything newer, and `tests/test_agents_doc.py` keeps the two equal); `site.yml` builds and checks the site. The smoke matrix builds the exact Kitty release sources against `/usr/bin/python3` and first asserts Cairo/GI/typelib imports in that Kitty. The build provides the pinned Symbols Nerd Font in the source tree and a pinned portable `slangc` on `PATH` instead of depending on runner fonts or compilers. Upstream self-contained binaries use their own Python, so installing Ubuntu Python extensions does not enable graphics inside them; source builds keep the renderer check mandatory. The official 0.49.2 binary was separately observed to fall back to cells, and its sidebar rig passed locally. Differences that have bitten:

- The runner's **shellcheck is 0.9.0**, your machine's is newer: 0.9 reads `BG=#eff1f5;` as a comment. Quote hex colours (`BG='#eff1f5'`). To reproduce: `pip install shellcheck-py==0.9.0.6`.
- A rig must not assume **pid 1 is dead**, that `/tmp` is empty, or that a window manager exists: on a runner pid 1 is a live init.
- The `smoke` job is skipped when `unit` fails, so a red `unit` hides every rig behind it. Read the first failing step, fix, and expect the next one to surface.
- A new rig is added to `ci.yml` in the same commit; `tests/test_agents_doc.py` fails when a script in `tests/` is in neither this page nor an allowlist, and when a `smoke_*.sh` is not in `ci.yml` (six rigs, `smoke_pxbar` among them, ran nowhere until 2026-11-26). `smoke_pxbar`'s hidden-bar step reads pixels with PIL (the runner's ImageMagick 6 has no `magick`) and fails rather than skips under `CI`.
