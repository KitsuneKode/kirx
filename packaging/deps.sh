#!/usr/bin/env bash
# Only the package manager may need privilege. Never elevate kirX or its downloads.
set -euo pipefail
# shellcheck source=/dev/null
. /etc/os-release
bin=${XDG_BIN_HOME:-$HOME/.local/bin}
export PATH="$bin:$PATH"
packages=()
bundle=false
family=$ID
case " $ID ${ID_LIKE:-} " in
    *" ubuntu "*|*" debian "*) family=debian ;;
    *" fedora "*) family=fedora ;;
    *" arch "*) family=arch ;;
esac
case $family in
    arch|archlinux)
        manager=(pacman -S --needed)
        command -v kitty >/dev/null || packages+=(kitty)
        command -v python3 >/dev/null || packages+=(python)
        python3 -c 'import cairo, gi; gi.require_version("Rsvg","2.0"); gi.require_version("PangoCairo","1.0")' 2>/dev/null ||
            packages+=(python-cairo python-gobject librsvg pango)
        ;;
    fedora)
        manager=(dnf --setopt=install_weak_deps=False --setopt=max_parallel_downloads=10 install)
        command -v kitty >/dev/null || packages+=(kitty)
        command -v python3 >/dev/null || packages+=(python3)
        python3 -c 'import cairo, gi; gi.require_version("Rsvg","2.0"); gi.require_version("PangoCairo","1.0")' 2>/dev/null ||
            packages+=(python3-cairo python3-gobject librsvg2 pango)
        ;;
    ubuntu|debian)
        manager=(apt-get install --no-install-recommends)
        command -v python3 >/dev/null || packages+=(python3)
        installed=$(kitty --version 2>/dev/null || :)
        if [[ -z $installed ]] || [[ $installed =~ ^kitty\ 0\.([0-9]+) && ${BASH_REMATCH[1]} -lt 48 ]]; then
            echo "Using kitty 0.51.1 in $bin. Your system kitty stays installed." >&2
            bundle=true
            for package in xz-utils fontconfig libgl1 libx11-xcb1 libxkbcommon-x11-0 libxcursor1 libxrandr2 libxi6 libxinerama1 libdbus-1-3 libwayland-client0 libegl1; do
                [[ $(dpkg-query -W -f='${Status}' "$package" 2>/dev/null) == 'install ok installed' ]] || packages+=("$package")
            done
        elif [[ $(readlink -f "$(command -v kitty)") != */kirx/kitty-0.51.1/bin/kitty ]] && ! kitty +runpy 'import cairo, gi; gi.require_version("Rsvg","2.0"); gi.require_version("PangoCairo","1.0")' 2>/dev/null; then
            packages+=(python3-cairo python3-gi python3-gi-cairo gir1.2-rsvg-2.0 gir1.2-pango-1.0)
        fi
        ;;
    *) echo "Install kitty 0.48+ and python3 with your package manager." ;;
esac
if (( ${#packages[@]} )); then
    if (( EUID )); then manager=(sudo "${manager[@]}"); fi
    printf 'Missing packages. Run %s %s? [y/N] ' "${manager[*]}" "${packages[*]}" >&2
    answer=
    read -r answer || :
    if [[ $answer == [Yy] || $answer == yes ]]; then
        "${manager[@]}" "${packages[@]}"
    fi
fi
command -v python3 >/dev/null || exit 1
if "$bundle"; then
    # Ubuntu 24.04 and Debian stable ship kitty versions without vertical tabs.
    target=${XDG_DATA_HOME:-$HOME/.local/share}/kirx/kitty-0.51.1
    case $(uname -m) in
        x86_64) arch=x86_64; sha=d309be978f017dbdcccae175d281092fefe7c8bc64478fa620581604ab0b53c0 ;;
        aarch64) arch=arm64; sha=9c3e8e38a5068c511e3a94e065cbd2c5af4922d76d2d205d5084018e8572648d ;;
        *) exit 1 ;;
    esac
    if [[ ! -d $target ]]; then
        curl --proto '=https' --proto-redir '=https' -fsSL "https://github.com/kovidgoyal/kitty/releases/download/v0.51.1/kitty-0.51.1-$arch.txz" -o kitty.txz
        printf '%s  kitty.txz\n' "$sha" | sha256sum -c -
        mkdir kitty
        tar --no-same-owner -xJf kitty.txz -C kitty
        kitty/bin/kitty +runpy 'import kitty.fast_data_types'
        mv -T kitty "$target"
    fi
    mkdir -p "$bin"
    old=()
    for name in kitty kitten; do
        if [[ ! -e $bin/$name && ! -L $bin/$name ]]; then ln -s "$target/bin/$name" "$bin/$name"; fi
        [[ $bin/$name -ef $target/bin/$name ]] || old+=("$bin/$name")
    done
    if (( ${#old[@]} )); then
        echo "An older kitty is in the way, and kirX does not replace your files. Move it aside and run this again: ${old[*]}" >&2
        exit 1
    fi
    echo "Start $bin/kitty directly, or put $bin first on PATH and open a fresh shell."
fi
command -v kitty >/dev/null || exit 1
