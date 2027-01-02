### Fixed

- **Typed letters show sooner, most of all on a laptop's own graphics.** With kirX on, kitty drew a frame for the key before it drew
  the one with the letter, and each frame was slow on a resting Intel chip. A letter now takes one frame, and that frame costs less: on a resting chip,
  with four panes at 2560x1440, it shows after 30 ms in place of 67, against 22 without kirX's shader. The picture is the
  same. Programs that take longer than a few milliseconds to answer a key, as agents do, still get the extra frame.
