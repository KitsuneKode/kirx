# SPIKE: where kirX's memory is, and a painter without cairo

Not for merging. Evidence for a decision; the report is outside the repository.

- `native/paint/`: the drawing calls of `kittymux_paint.py` in Rust (tiny-skia, cosmic-text, skrifa, resvg) behind a C ABI. Build: `cd native/paint && cargo build --release`.
- `python/kittymux_paintrs.py`: the same calls under cairo's and Pango's names, so every layout module draws with either. `KIRX_PAINT=rust KIRX_PAINT_LIB=…/libkirx_paint.so`.
- `spike/paint/`: `run.sh` draws one scene with both painters and times them, `compare.sh` puts them side by side, `tests_rust.py` runs the repository's picture tests on the Rust painter, `times.sh` is the timed run (lane 1).
- `spike/mem/`: `round2.py` measures arms at the same moment in private kitties on real GL (`cell.py` is one of them), `show.py` prints a cell, `steps.py` and `shared.py` measure the painter outside a window.
- `KIRX_MALLOC=mmap` or `mmap,trim` switches the allocator experiment on (`tab_bar.py`, `kittymux_scan.py`).

Paths under `/var/tmp/kirx-t` are this experiment's scratch folder (VirtualGL, builds).
