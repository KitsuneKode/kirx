# A2 full-window drawing experiment

Run `bash tests/probe_cards_a2.sh OUT` from the checkout. Use a fresh output
directory for every run. See [the agent guide](../../docs/agents/verify.md)
for dependencies and controls. All changes are confined to the test. Without
custom shaders or slangc the installed look stays unchanged. Any future
integration must check both before reserving padding or publishing an atlas.

## What stock kitty supplies

In kitty 0.51.1, [types.slang](https://github.com/kovidgoyal/kitty/blob/v0.51.1/kitty/shaders/custom/types.slang)
exposes backbuffer (the rendered window including padding), group targets a
and b, and persist. There is no separate shader sampler for the background PNG.
The uniforms include the central area, viewport, colours, cursor and mouse,
active geometry and padding, and the last bell geometry. There is no pane array.
[shaders.c](https://github.com/kovidgoyal/kitty/blob/v0.51.1/kitty/shaders.c#L3140-L3165)
fills the active geometry. The final shader runs after the window layers.

On each test layout change the kitten reads Window.geometry with its spaces
and encodes the rectangles in row 900 of a 360×1440 background. Each RGB
pixel holds one 12-bit coordinate. Rows 700–879 identify the pane intersecting
each 8×8 tile. Tiles wholly inside a pane skip the rectangle lookup. Rows
1000–1335 hold Pango labels and buttons. The shader samples those areas and
paints over them in the sidebar. The pipeline stays loaded across tab and
focus changes. Layout changes are driven by the probe, with no production hook.

These offsets only fit this opaque, 1×, dark, short-sidebar fixture. A long
sidebar, rail, hidden bar, fractional scale or translucent image needs another
place for the data. Text, icons and buttons are samples. The full PNG baseline
uses the same sidebar and labels with Cairo cards and a shader early return.
Its inactive content does not receive the shader dimming.

## Reading the results

Three rounds each rotate four cases five times per pause. Delays are timer
requests after the previous setter, so rendering can consume some or all of a
pause. The CPU governor is unchanged. Each summary pair is median and inclusive
p95 in milliseconds across 15 observations. The raw samples retain the round.
The main-thread redraw starts after tab and focus selection and includes geometry,
paint, indexed encoding, copying the encoded bytes into Python and the setter.
Through-swap ends at the first GLX swap return, including kitty scheduling and
software rendering. It cannot establish real GPU or compositor latency.

[The setter](https://github.com/kovidgoyal/kitty/blob/v0.51.1/kitty/state.c#L1811-L1864)
borrows the input. [The decoder](https://github.com/kovidgoyal/kitty/blob/v0.51.1/kitty/png-reader.c#L64-L145)
reads through a copying callback into libpng. [The bitmap](https://github.com/kovidgoyal/kitty/blob/v0.51.1/kitty/graphics.c#L544-L560)
goes straight to [glTexImage2D](https://github.com/kovidgoyal/kitty/blob/v0.51.1/kitty/shaders.c#L380-L400).
The private process loads decode.c to time libpng setup through destruction,
subtracting the input callback spans (copy includes callback and clock overhead).
trace.c observes GLX dispatch. Texture time includes driver copying. Other
covers remaining setter work such as texture replacement and trace overhead.
Interleaving can charge disposal of a previous full texture to a small update.

Use normal runs for the gate. In the separate fenced run, glFinish brackets
non-instanced quads. The last quad before swap is the end shader in this static
pipeline. Compare it with the full case's bypass pass. Fences serialize work
and perturb timings. Quad zeros in normal runs mean unmeasured. The idle
check compares trace lengths over three seconds after settling, with cursor
blinking off and sleeping panes. It detects swaps, uploads and PNG reads.
