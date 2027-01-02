### Fixed

- **Typed letters show sooner, most of all on a laptop's own graphics.** With a shader on, kitty drew a frame for the key before it drew
  the one with the letter. A letter now takes one frame, and that frame costs less: on a resting Intel chip, with four panes at 2560x1440,
  it shows after 31 ms in place of 65, against 21 without kirX's shader. Programs that take longer than 2 ms to answer a key, as agents
  do, still get the extra frame.
