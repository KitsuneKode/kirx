# shellcheck shell=bash
# One test screen, two kinds. Source it; the rig then runs unchanged on either:
#   KMX_SCREEN=x11        Xvfb with software drawing (the default, and CI)
#   KMX_SCREEN=hyprland   a hidden Hyprland on the graphics chip (tests/hyprland.sh)
#   screen_start WxH [SCALE] [OUT_DIR]   before the rig makes anything: on Hyprland it starts the rig again inside the sandbox
#   X WORDS…                             xdotool's words, device pixels
#   screen_shot FILE [WxH+X+Y]           the whole screen, or a piece of it, as PNG (or rgb:- for raw bytes)
#   "${SCREEN_ENV[@]}" and "${SCREEN_KITTY[@]}"   what a kitty on this screen needs: env NAME=VALUE…, and its options
#   screen_stop                          in the rig's own cleanup
SCREEN=${KMX_SCREEN:-x11} SCREEN_PID="" SCREEN_DIR="" SCREEN_DISPLAY=${SCREEN_DISPLAY:-}
SCREEN_HOME=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
# the rig's own arguments (bash shows them to a sourced file)
SCREEN_ARGS=("$@")
screen_start() {
  local size=$1 scale=${2:-1} out=${3:-}
  case $SCREEN in
    x11)
      for dep in Xvfb xdotool import; do command -v "$dep" >/dev/null 2>&1 || { echo "SKIP: $dep not installed"; exit 0; }; done
      SCREEN_DIR=$(mktemp -d "${TMPDIR:-/tmp}/screen.XXXXXX")
      bash "$SCREEN_HOME/xvfb.sh" -noreset -screen 0 "${size}x24" 3>"$SCREEN_DIR/display" >/dev/null 2>&1 & SCREEN_PID=$!
      for _ in $(seq 100); do [ -s "$SCREEN_DIR/display" ] && break; sleep 0.1; done
      [ -s "$SCREEN_DIR/display" ] || { echo "SKIP: Xvfb would not start"; screen_stop; exit 0; }
      SCREEN_DISPLAY=:$(cat "$SCREEN_DIR/display")
      if [ "$scale" != 1 ]; then
        command -v xprop >/dev/null 2>&1 || { echo "FAIL: a scaled Xvfb needs xprop"; screen_stop; exit 1; }
        DISPLAY=$SCREEN_DISPLAY xprop -root -f RESOURCE_MANAGER 8s -set RESOURCE_MANAGER "Xft.dpi:	$(python3 -c "print(round(96*$scale))")"
      fi
      SCREEN_ENV=(DISPLAY="$SCREEN_DISPLAY" __GLX_VENDOR_LIBRARY_NAME=mesa LIBGL_ALWAYS_SOFTWARE=1)
      SCREEN_KITTY=(-o linux_display_server=x11) ;;
    hyprland)
      if [ "${KMX_INSIDE:-}" != 1 ]; then
        local -a give=(-m "$size@${KMX_HZ:-165}x$scale")
        [ -z "$out" ] || give+=(-o "$out")
        exec bash "$SCREEN_HOME/hyprland.sh" "${give[@]}" -- bash "$(realpath "$0")" "${SCREEN_ARGS[@]}"
      fi
      SCREEN_ENV=(WAYLAND_DISPLAY="$XDG_RUNTIME_DIR/$WAYLAND_DISPLAY" __EGL_VENDOR_LIBRARY_FILENAMES="$__EGL_VENDOR_LIBRARY_FILENAMES")
      SCREEN_KITTY=(-o linux_display_server=wayland) ;;
    *) echo "FAIL: KMX_SCREEN is x11 or hyprland"; exit 1 ;;
  esac
}
screen_stop() {
  if [ -n "$SCREEN_PID" ]; then kill "$SCREEN_PID" 2>/dev/null; wait "$SCREEN_PID" 2>/dev/null; SCREEN_PID=""; fi
  if [ -n "$SCREEN_DIR" ]; then rm -rf "$SCREEN_DIR"; SCREEN_DIR=""; fi
}
X() { DISPLAY=$SCREEN_DISPLAY xdotool "$@"; }      # in the sandbox `xdotool` is hypr/hands.py
screen_shot() {
  local -a crop=()
  [ -z "${2:-}" ] || crop=(-crop "$2" +repage)
  if [ "$SCREEN" = x11 ]; then DISPLAY=$SCREEN_DISPLAY import -window root "${crop[@]}" "$1"
  else grim -o WAYLAND-1 -t ppm - | magick ppm:- "${crop[@]}" -depth 8 "$1"; fi
}
