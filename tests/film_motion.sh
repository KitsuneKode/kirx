#!/usr/bin/env bash
# The film of what moves: each moment at real speed and once at a quarter of it, from the pictures a private kitty drew (tests/film_motion.py).
#   bash tests/film_motion.sh OUT.mp4 [FOLDER]     FOLDER keeps the pictures (a few GB); THEMES="dark"; FILM_ONLY="menu drag" takes a part
# 1600x1000, 60 pictures a second: all moments in the dark theme, then the menu and an agent's two lights in the light one.
# Needs what smoke_motion.sh needs, libXtst and ffmpeg. For a person to look at: it checks nothing.
set -euo pipefail
cd "$(dirname "$0")/.."
[[ -n ${1:-} ]] || { echo "usage: $0 OUT.mp4 [FOLDER]"; exit 2; }
for dep in kitty Xvfb xdotool gcc cargo slangc ffmpeg; do command -v "$dep" >/dev/null || { echo "SKIP: $dep not installed"; exit 0; }; done
cargo build -q --locked --release --manifest-path native/Cargo.toml -p kirx-paint
out=${2:-$(mktemp -d)}; folders=()
trap 'if [[ -z ${2:-} ]]; then rm -rf "$out"; fi' EXIT
export KMX_ABOVE=$PWD/tests/film_motion.py KMX_SIZE=1600x936 KMX_DPI=${KMX_DPI:-120} KMX_THREADS=${KMX_THREADS:-12} KMX_RAIL_MANY=1
for theme in ${THEMES:-dark light}; do
  mkdir -p "$out/$theme"; folders+=("$out/$theme")
  KMX_ABOVE_FRAMES=$out/$theme/now.frames bash tests/look.sh "$theme" "$out/$theme" cards-4
done
python3 tests/film_motion.py compose "$1" "${folders[@]}"
