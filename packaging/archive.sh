#!/usr/bin/env bash
# Run from the root after the workspace build. Output directory must be outside the tree.
set -euo pipefail
version=${1:?version}
out=${2:?output}
shaders=${3:?compiled shader directory}
[[ $version =~ ^v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?$ ]] || exit 2
mkdir -p "$out"
stage=$(mktemp -d "$out/.package.XXXXXXXX")
trap 'rm -rf -- "$stage"' EXIT
cp -a bin lib python integrations tools addons install.sh kittymux.conf ./*.conf.tpl LICENSE "$stage"
mkdir -p "$stage"/{assets,packaging,native/target/release}
cp -a assets/{icons,logos,notify,shaders,templates,*.json,*.ttf} "$stage/assets/"
cp "$shaders"/kittymux-pxbar{,-cards}.glsl.json "$stage/assets/shaders/"
cp packaging/{switch.py,deps.sh} "$stage/packaging/"
cp get-kirx.sh "$stage/"
cp native/target/release/{kirx-status,kirx-tabs,kirx-rex-attach,libcards_encode.so} "$stage/native/target/release/"
sed -i "s/^VERSION = .*/VERSION = \"${version#v}\"/" "$stage/python/kirx_cli/__init__.py"
printf '%s\n' "$version" > "$stage/RELEASE"
tar --exclude='__pycache__' --exclude='*.pyc' -C "$stage" -czf "$out/kirx-linux-$(uname -m).tar.gz" .
