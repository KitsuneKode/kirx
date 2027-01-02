# kirX short clips, post copy and launch film storyboard

All five active showcase clips are recorded from real kitty 0.51.1 on a private 2x (1920x1080 @ 192 DPI) Xvfb display with synthetic projects and rendered into three cuts:

- **Site (16:9, `960×540`)**: `site/public/assets/clips/<slug>.{webm,mp4,webp}` (VP9 yuv420p under 600 KB each, fixed size, no watermark, poster frame, lazy-loaded near view, muted auto-play in view, paused off screen, poster + Play under `prefers-reduced-motion`). Three clips stand beside the features they prove (`01-undo`, `02-survive`, `05-reconnect`).
- **X (4:5 `1080×1350` and 1:1 `1080×1080`)**: H.264 `yuv420p` MP4 framed on the Sidelong Damson stage with a persistent 1-line hook above, 2x camera move, pressed-only keycaps at the foot, and a quiet bottom-right `kirX` corner mark (under 5 MB each). Includes `03-waiting` and `06-palette` for X only.
- **Note on `04-drag`**: Left out of this build because dragging a pane card onto a drawn pixel-bar tab row requires the drop-target mapping in `parity/pane-moves` (not yet in `main`). Once merged, run `bash tools/build-site-clips.sh 4`.

Regenerate every clip after motion or sidebar branches merge with one command:

```sh
bash tools/build-site-clips.sh
# Optional: write X cuts to a specific folder
CLIPS_X_OUT=/path/to/x-cuts bash tools/build-site-clips.sh
```

Takes committed before those merges are marked `"placeholder": true` in `site/public/assets/clips/manifest.json`.

---

## Plain post text (one per clip)

### 1. Undo close (`01-undo`)
Closed the wrong tab by mistake. Press Undo within 30 seconds and the tab comes back with the same program still counting. Never killed, never restarted. Built inside kitty on Linux with kirX.

### 2. Survive terminal quit (`02-survive`)
Killed kitty with `kill -9`. Opened it again. The test runner inside a local Rex workspace kept counting the whole time and came right back in the same pane.

### 3. Four agents, one asks (`03-waiting`)
Four coding agents running in kitty. One asks for permission. One blue dot lights up in the sidebar, and `Ctrl+Alt+Y` takes you straight to its question.

### 4. Drag a pane to another tab (`04-drag`, pending `parity/pane-moves`)
Left out until `parity/pane-moves` merges pixel-bar drop targets to `main`.

### 5. Remote reconnect (`05-reconnect`)
Cut the network link to a remote build box. The pane keeps your screen, tells you the line dropped, refuses stray keystrokes, and reconnects on its own when the link returns.

### 6. Command palette (`06-palette`)
One shortcut opens the palette over your panes. Type three letters, press Enter, and you’re on that tab without hunting through windows.

---

## Launch film storyboard (26 s, not rendered)

**Aspect ratios**: 16:9 (`1920×1080`, 60 fps) master, center-safe crop for 4:5 (`1080×1350`) and 1:1 (`1080×1080`).  
**Visual language**: Damson (`#501F48`), Sidelong rose waves, Geist display type, real kitty 0.51.1 captures on synthetic repos (`orchard`, `api`, `buildbox`). No narration required; works completely silent. Optional minimal foley: soft mechanical keycap clicks on each shortcut, quiet low room tone, zero hype music.

| Beat | Time | Visual (what is on screen) | On-screen type / cue | Sound (optional) |
|---|---|---|---|---|
| 1. Hook | `00:00 – 00:02.5` | Full-bleed Damson `#501F48` field with Sidelong waves entering cleanly from lower-right. Immediate hard display type in Geist (`Six agents.` in paper `#FFF6FA`, `One needs you.` in blush `#FFBCE4`). No fade-in, frame 0 is already sharp. | **Six agents.** / **One needs you.** | Single crisp mechanical click on cut |
| 2. The workspace | `00:02.5 – 00:06.5` | Hard cut to a real kitty 0.51.1 window framed over Damson. Left sidebar shows 6 tabs across `orchard` and `api` with brand tiles; Codex diff running live in the focused pane beside Neovim and zsh. At `00:04.2`, Claude’s row (`Snapshots`) lights up with the single blue dot (`●`) and `Run bun test -u?`. | Subtle keycap beat at `00:05.5`: `Ctrl` `Alt` `Y` | Soft tactile tap |
| 3. Straight to the question | `00:06.5 – 00:10.5` | Instant jump to `Snapshots` showing Claude’s permission prompt (`bun test -u / Do you want to proceed?`). Quick cut to Activity’s Answer card (`Allow` highlighted, pressed) — blue dot clears to working `⋯`, nothing in the sidebar shifts. | Quiet lower-third line (1.5 s): *Answer without switching tabs.* | Subtle confirmation click |
| 4. Compact rail & hover | `00:10.5 – 00:13.5` | Tight push-in on the left edge of kitty. Sidebar snaps to the 48 px compact rail (`Ctrl+Alt+\`). Pointer glides onto Claude’s tile; the passive detail card appears cleanly beside it with the latest message. | — | Soft snap |
| 5. Undo close | `00:13.5 – 00:17.5` | Live `bun test --watch` pane ticking (`✓ 54 checks passed`). Tab closes (`Ctrl+Shift+Q`); `Closed Run checks   Undo` appears at the foot of the sidebar. Brief beat (`1.2 s`), sculpted Damson **Undo** key presses down — tab snaps back already at `✓ 63 checks passed` and still counting. | — | Keycap thock |
| 6. One palette, two machines | `00:17.5 – 00:22.0` | Quick two-beat sequence: (a) `Ctrl+Alt+Shift+Space` opens the centered palette, three letters `sch` + Enter lands on `Schema review`; (b) sidebar click to `api · buildbox` shows a remote Rex pane over SSH reconnecting cleanly after a dropped link. | — | Three crisp key taps |
| 7. Close & CTA | `00:22.0 – 00:26.0` | Hard cut back to the Damson field with Sidelong waves. The `kirX` lockup + one plain line (`A workspace for coding agents in kitty on Linux.`) and `github.com/KitsuneKode/kirx` (MIT, open source, install from source). Holds clean for 2.5 s so the final frame reads on pause. | **kirX** · *A workspace for coding agents in kitty on Linux.* | Silence |
