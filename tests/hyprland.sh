#!/usr/bin/env bash
# Run a command on a hidden Hyprland that draws with the graphics chip and can reach nothing of the real desktop.
#   bash tests/hyprland.sh [-m WxH@HZxSCALE]… [-o OUT_DIR] [-s plain|desk] [-l] [--] COMMAND…
#   -m  one virtual output per mode (default 2560x1440@165x1.3333)   -o  the one folder the command may write (at the same path)
#   -s  desk draws gaps, rounding, blur and shadow   -l  keep the logs in OUT_DIR/hypr-logs   KMX_NODE=renderD129 picks the chip
# Hyprland cannot start from nothing: its headless backend has no allocator of its own. It starts as a window of hypr/screen.c, a software
# monitor that names the render node and "shows" each picture at the next refresh. docs/agents/verify.md has the whole story.
# The sandbox has no card*, input, uinput, seat, logind, D-Bus or network, and its own process tree: when this script ends, or is
# killed, the kernel ends everything in it. SKIP (exit 0) when something is missing. Inside, KMX_INSIDE=1.
set -euo pipefail
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)
skip() { echo "SKIP: $*"; exit 0; }
modes=() out="" style=${KMX_STYLE:-plain} logs=${KMX_LOGS:-}
while [ $# -gt 0 ]; do
  case $1 in
    -m) modes+=("$2"); shift 2 ;;
    -o) out=$2; shift 2 ;;
    -s) style=$2; shift 2 ;;
    -l) logs=1; shift ;;
    --) shift; break ;;
    *) break ;;
  esac
done
[ $# -gt 0 ] || { sed -n '2,5p' "$0"; exit 2; }
[ ${#modes[@]} -gt 0 ] || modes=(2560x1440@165x1.3333)
for dep in bwrap Hyprland hyprctl grim magick gcc wayland-scanner pkg-config python3 kitty; do command -v "$dep" >/dev/null 2>&1 || skip "$dep not installed"; done
pkg-config --exists wayland-server gbm egl gl libdrm wayland-protocols || skip "no headers for the software monitor"

# The first chip that Mesa drives from its render node alone. NVIDIA's driver also wants /dev/nvidia*, which this sandbox never gives.
node=""
for dir in /sys/class/drm/renderD*; do
  [ -e "$dir" ] || continue
  name=${dir##*/}
  [ -z "${KMX_NODE:-}" ] || [ "$name" = "$KMX_NODE" ] || continue
  if [ "$(cat "$dir/device/vendor")" = 0x10de ]; then
    [ -z "${KMX_NODE:-}" ] || skip "$name is an NVIDIA chip: its driver needs device nodes the sandbox does not give"
    continue
  fi
  node=$name; break
done
[ -n "$node" ] || skip "no graphics chip with a render node that Mesa can use"

box=(--unshare-all --die-with-parent --new-session --clearenv
  --ro-bind /usr /usr --symlink usr/lib /lib --symlink usr/lib /lib64 --symlink usr/bin /bin --symlink usr/bin /sbin
  --proc /proc --dev /dev --dev-bind "/dev/dri/$node" "/dev/dri/$node" --tmpfs /tmp --tmpfs /run --perms 0700 --dir /tmp/run --dir /tmp/home
  --ro-bind /sys/dev/char /sys/dev/char --ro-bind /sys/devices /sys/devices --ro-bind "$repo" "$repo" --chdir "$repo")
for f in ld.so.cache fonts passwd group localtime drirc glvnd alternatives; do [ ! -e "/etc/$f" ] || box+=(--ro-bind "/etc/$f" "/etc/$f"); done
fonts=$HOME/.local/share/fonts/Inter      # the drawn parts want Inter; the pictures without it are not the product's
[ ! -d "$fonts" ] || box+=(--ro-bind "$fonts" /tmp/home/.local/share/fonts/Inter)
if [ -n "$out" ]; then mkdir -p "$out"; out=$(cd "$out" && pwd); box+=(--bind "$out" "$out"); fi
if [ -n "${KMX_TREE:-}" ]; then box+=(--ro-bind "$KMX_TREE" "$KMX_TREE"); fi
# NVIDIA's EGL is asked first otherwise, and a seat library that looks for a seat must find none
env=(PATH=/usr/bin HOME=/tmp/home USER=me SHELL=/bin/sh LANG=C.UTF-8 TMPDIR=/tmp XDG_RUNTIME_DIR=/tmp/run REX_AUTOSTART=0
  __EGL_VENDOR_LIBRARY_FILENAMES=/usr/share/glvnd/egl_vendor.d/50_mesa.json LIBSEAT_BACKEND=seatd SEATD_SOCK=/nonexistent
  KMX_INSIDE=1 KMX_NODE="$node" KMX_MODES="${modes[*]}" KMX_STYLE="$style" KMX_LOGS="${logs:+$out/hypr-logs}")
while IFS= read -r v; do [[ " ${env[*]} " == *" $v="* ]] || env+=("$v=${!v}"); done < <(compgen -e | grep -E '^(KMX_|LOOK_)')
for v in "${env[@]}"; do box+=(--setenv "${v%%=*}" "${v#*=}"); done

# The tripwire: the real screens, and no window of ours on them. (Counts and focus move on their own: somebody is working there.)
desk() {
  [ -n "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] || return 0
  timeout 5 hyprctl monitors -j 2>/dev/null | grep -E '"(name|width|height|refreshRate|scale|transform|disabled|x|y)":' || true
  timeout 5 hyprctl clients -j 2>/dev/null | grep -cE '"class": "(aquamarine|kl-[a-z]*)"' || true
}
power() { [ -z "${HYPRLAND_INSTANCE_SIGNATURE:-}" ] || timeout 5 hyprctl monitors -j 2>/dev/null | grep '"dpmsStatus":' || true; }
before=$(desk) lit=$(power)
status=0
(
  for fd in /proc/"$BASHPID"/fd/*; do fd=${fd##*/}; [ "$fd" -le 2 ] || eval "exec $fd>&-"; done      # a desktop's shells inherit its chip's descriptors
  exec bwrap "${box[@]}" bash "$repo/tests/hypr/inside.sh" "$@"
) || status=$?
if [ "$(desk)" != "$before" ]; then echo "FAIL: the real desktop changed while the hidden one ran"; exit 1; fi
[ "$(power)" = "$lit" ] || echo "note: the real screens went on or off meanwhile (a desktop does that when nobody is there, and when somebody comes back)"
exit "$status"
