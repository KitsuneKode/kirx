#!/usr/bin/env bash
# The first process of tests/hyprland.sh's sandbox: the software monitor, Hyprland on it, then the command. Its end ends them all.
set -u
[ "${KMX_INSIDE:-}" = 1 ] || { echo "only inside tests/hyprland.sh"; exit 2; }
here=$(cd "$(dirname "$0")" && pwd)
b=/tmp/screen; mkdir -p "$b"
fail() { echo "FAIL: $*"; tail -5 "$b/screen.log" 2>/dev/null; grep -hE "CRIT|ERR" "$b/hypr.log" 2>/dev/null | tail -12; exit 1; }
# Nothing may start before this holds. Each line would be a way to the real screens, keyboard, seat or session.
for f in /dev/dri/card* /dev/input /dev/uinput /dev/tty[0-9]* /dev/nvidia* /run/seatd.sock /run/dbus /run/user /run/systemd /tmp/.X11-unix; do
  [ ! -e "$f" ] || fail "the sandbox leaks $f"
done
[ "$(ls /dev/dri)" = "$KMX_NODE" ] || fail "more than one chip in the sandbox"
[ "$(wc -l < /proc/net/unix)" = 1 ] || fail "sockets of the host are visible"
[ -z "${WAYLAND_DISPLAY:-}${DISPLAY:-}${HYPRLAND_INSTANCE_SIGNATURE:-}${DBUS_SESSION_BUS_ADDRESS:-}" ] || fail "the host's session is in the environment"
for fd in /proc/self/fd/*; do case $(readlink "$fd") in /dev/dri/*|/dev/input/*|/dev/nvidia*) fail "an open device came along" ;; esac; done
if [ -n "${KMX_PROVE:-}" ]; then echo "ok  isolated: $(ls -x /dev | tr '\n' ' ')"; [ "$KMX_PROVE" != only ] || exit 0; fi

p=$(pkg-config --variable=pkgdatadir wayland-protocols)/stable
for x in linux-dmabuf/linux-dmabuf-v1:dmabuf xdg-shell/xdg-shell:xdg; do
  wayland-scanner server-header "$p/${x%:*}.xml" "$b/${x#*:}.h" && wayland-scanner private-code "$p/${x%:*}.xml" "$b/${x#*:}.c" || fail "wayland-scanner"
done
# shellcheck disable=SC2046
gcc -O2 -Wall -I"$b" "$here/screen.c" "$b/dmabuf.c" "$b/xdg.c" -o "$b/screen" $(pkg-config --cflags --libs wayland-server gbm egl gl libdrm) || fail "the software monitor does not build"
read -ra modes <<< "$KMX_MODES"
"$b/screen" screen "/dev/dri/$KMX_NODE" "$b/frames" "${modes[@]%x*}" >"$b/screen.log" 2>&1 & screen=$!
for _ in $(seq 100); do [ -S "$XDG_RUNTIME_DIR/screen" ] && break; kill -0 "$screen" 2>/dev/null || fail "the software monitor"; sleep 0.05; done
WAYLAND_DISPLAY=screen HYPRLAND_NO_CRASHREPORTER=1 HYPRLAND_NO_SD_NOTIFY=1 HYPRLAND_NO_SD_VARS=1 \
  Hyprland --config "$here/hyprland.lua" >"$b/hypr.log" 2>&1 & hypr=$!
for _ in $(seq 200); do
  sig=$(ls "$XDG_RUNTIME_DIR/hypr" 2>/dev/null | head -1)
  [ -n "$sig" ] && hyprctl -i "$sig" monitors 2>/dev/null | grep -q WAYLAND-1 && break
  kill -0 "$hypr" 2>/dev/null || fail "Hyprland stopped"
  sleep 0.05
done
export HYPRLAND_INSTANCE_SIGNATURE=$sig WAYLAND_DISPLAY=wayland-1 KMX_FRAMES=$b/frames
for ((i = 2; i <= ${#modes[@]}; i++)); do hyprctl output create wayland "WAYLAND-$i" >/dev/null || fail "output $i"; done
for _ in $(seq 60); do [ "$(hyprctl monitors -j | grep -c '"name": "WAYLAND-')" = "${#modes[@]}" ] && break; sleep 0.05; done
[ "$(hyprctl monitors -j | grep -c '"name": "WAYLAND-')" = "${#modes[@]}" ] || fail "not every output came up"
export KMX_HANDS=$b/hands PATH=$b/bin:$PATH
mkdir "$b/bin"; printf '#!/bin/sh\nexec python3 %s/hands.py "$@"\n' "$here" > "$b/bin/xdotool"; chmod +x "$b/bin/xdotool"      # for the rigs' Python helpers
python3 "$here/hands.py" serve "$KMX_HANDS" 2>"$b/hands.log" & hands=$!
for _ in $(seq 100); do [ -S "$KMX_HANDS" ] && break; kill -0 "$hands" 2>/dev/null || { cat "$b/hands.log"; fail "no virtual keyboard and pointer"; }; sleep 0.05; done
"$@"; status=$?
kill -0 "$hypr" 2>/dev/null || { fail "Hyprland died during the run"; }
if [ -n "${KMX_LOGS:-}" ]; then mkdir -p "$KMX_LOGS"; cp "$b"/*.log "$b/frames" "$XDG_RUNTIME_DIR/hypr/$sig/hyprland.log" "$KMX_LOGS/"; fi
exit "$status"
