#!/usr/bin/env bash
# xvfb.sh ARGS…: Xvfb on a free high display, its number written to fd 3 once it answers (exec: kill this pid to stop it).
# Never let Xvfb choose. `-displayfd` alone starts at :0, sees no abstract socket when the desktop's X server is Hyprland's
# Xwayland, and replaces /tmp/.X11-unix/X0: after the rig ends, no new X11 program can open on the real desktop.
start=$((1000 + (RANDOM * 32768 + RANDOM) % 8000))
for n in $(seq "$start" 8999) $(seq 1000 "$start"); do
  [ -e "/tmp/.X$n-lock" ] || [ -e "/tmp/.X11-unix/X$n" ] || exec Xvfb ":$n" -displayfd 3 "$@"
done
echo "no free display" >&2
exit 1
