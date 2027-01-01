#!/usr/bin/env bash
# Build once against the same system Python and graphics libraries as the display jobs.
set -euo pipefail
# kitty compiles its shaders with slangc, both when it is built and when it loads kirX's own shader.
slang() {
    mkdir -p "$RUNNER_TEMP/slang"
    curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors https://github.com/shader-slang/slang/releases/download/v2026.18.2/slang-2026.18.2-linux-x86_64-glibc-2.27.tar.gz -o "$RUNNER_TEMP/slang/slang.tar.gz"
    tar -xf "$RUNNER_TEMP/slang/slang.tar.gz" -C "$RUNNER_TEMP/slang"
    "$RUNNER_TEMP/slang/bin/slangc" -version
    echo "$RUNNER_TEMP/slang/bin" >> "$GITHUB_PATH"
}
case "$1" in
  deps)
    sudo apt-get update -qq
    sudo apt-get install -y -qq xvfb xdotool x11-utils imagemagick libxfixes3 bc jq fzf less htop neovim fontconfig dbus \
      python3-gi python3-gi-cairo python3-cairo python3-pil gir1.2-pango-1.0 gir1.2-rsvg-2.0 \
      build-essential pkg-config python3-dev libpng-dev liblcms2-dev libharfbuzz-dev libfontconfig-dev libssl-dev libxxhash-dev libcairo2-dev \
      libdbus-1-dev libxcursor-dev libxrandr-dev libxi-dev libxinerama-dev libgl1-mesa-dev libxkbcommon-x11-dev libx11-xcb-dev \
      libgl1-mesa-dri libglx-mesa0 libegl1 libxkbcommon-x11-0 libxcb-xkb1 libxcb-cursor0 libxcb-icccm4 libxcb-keysyms1 \
      libxcb-image0 libxcb-randr0 libxcb-render-util0 libxcb-shape0 libxcb-xfixes0 libxcb-xinerama0 libxcursor1 libxi6 libxrandr2
    ;;
  source)
    mkdir -p "$RUNNER_TEMP/kitty-src"
    curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors "https://github.com/kovidgoyal/kitty/releases/download/v$KITTY_VERSION/kitty-$KITTY_VERSION.tar.xz" -o "$RUNNER_TEMP/kitty-src/kitty.tar.xz"
    tar -xf "$RUNNER_TEMP/kitty-src/kitty.tar.xz" -C "$RUNNER_TEMP/kitty-src"
    # The build is shared by machines with different processors. kitty's default tunes it for the one that built it,
    # and it then dies with "illegal instruction" on an older one.
    setup="$RUNNER_TEMP/kitty-src/kitty-$KITTY_VERSION/setup.py"
    grep -q -- '-march=native -mtune=native' "$setup"
    sed -i 's/-march=native -mtune=native//' "$setup"
    # A required upstream build input; never depend on host user fonts.
    curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors https://github.com/ryanoasis/nerd-fonts/releases/download/v3.4.0/NerdFontsSymbolsOnly.tar.xz -o "$RUNNER_TEMP/kitty-src/symbols.tar.xz"
    mkdir -p "$RUNNER_TEMP/kitty-src/kitty-$KITTY_VERSION/fonts"
    tar -xf "$RUNNER_TEMP/kitty-src/symbols.tar.xz" -C "$RUNNER_TEMP/kitty-src/kitty-$KITTY_VERSION/fonts" SymbolsNerdFontMono-Regular.ttf
    curl -fsSL --retry 5 --retry-delay 3 --retry-all-errors https://github.com/simd-everywhere/simde/archive/refs/tags/v0.8.2.tar.gz -o "$RUNNER_TEMP/kitty-src/simde.tar.gz"
    tar -xf "$RUNNER_TEMP/kitty-src/simde.tar.gz" -C "$RUNNER_TEMP/kitty-src"
    slang      # on PATH from the next step, which builds
    ;;
  build)
    cd "$RUNNER_TEMP/kitty-src/kitty-$KITTY_VERSION"
    CFLAGS="-I$RUNNER_TEMP/kitty-src/simde-0.8.2" /usr/bin/python3 setup.py build --ignore-compiler-warnings
    ./kitty/launcher/kitty --version
    # Preserve symlinks and modes through artifact upload. No object files.
    tar --zstd --exclude=./build --exclude=./__pycache__ -cf "$RUNNER_TEMP/kitty.tar.zst" .
    ;;
  use)
    slang
    mkdir -p "$RUNNER_TEMP/kitty"
    tar -xf "$RUNNER_TEMP/kitty.tar.zst" -C "$RUNNER_TEMP/kitty"
    launcher="$RUNNER_TEMP/kitty/kitty/launcher"
    "$launcher/kitty" --version
    "$launcher/kitty" +runpy 'import cairo, gi; gi.require_version("PangoCairo", "1.0"); gi.require_version("Rsvg", "2.0"); from gi.repository import PangoCairo, Rsvg'
    echo "$launcher" >> "$GITHUB_PATH"
    # The first X server on a cold machine can take longer than a rig waits. Start one here so the rest are quick.
    bash tests/xvfb.sh -screen 0 800x600x24 3>"$RUNNER_TEMP/display" >"$RUNNER_TEMP/xvfb.log" 2>&1 & xvfb=$!
    for _ in {1..600}; do [[ -s $RUNNER_TEMP/display ]] && break; sleep .1; done
    kill "$xvfb"
    [[ -s $RUNNER_TEMP/display ]] || { cat "$RUNNER_TEMP/xvfb.log"; exit 1; }
    ;;
  *) exit 2 ;;
esac
