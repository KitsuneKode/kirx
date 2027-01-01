#!/usr/bin/env bash
# compare.sh DIR: cairo left, rust right, for every theme and scale; scale 1 and 1.33 also enlarged 3x for the eye
cd "${1:-/var/tmp/kirx-t/px}"
for t in dark light; do for s in 1 1.33; do
  montage bar-$t-$s-cairo.png bar-$t-$s-rust.png card-$t-$s-cairo.png card-$t-$s-rust.png -depth 8 -tile 4x1 -geometry +12+12 -background '#808080' cmp-$t-$s.png &
done; done; wait
