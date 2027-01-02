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
install -Dm644 native/paint/THIRD-PARTY.txt "$stage/native/paint/THIRD-PARTY.txt"
dest=$stage/native/target/release
cp native/target/release/{kirx-rex-attach,libkirx_paint.so} "$dest/"
if [[ -f native/hooks/src/bin/kirx-read/main.rs ]]; then
    for name in kirx-read kirx-status; do
        helper=native/target/release/$name
        cp "$helper" "$dest/$name"
        "$helper" --kirx-abi "$PWD" > "$dest/$name.manifest"
        test -s "$dest/$name.manifest"
    done
else
    cp native/target/release/{kirx-status,kirx-tabs} "$dest/"
    "$dest/kirx-status" --kirx-abi
    "$dest/kirx-tabs" --kirx-abi
fi
sed -i "s/^VERSION = .*/VERSION = \"${version#v}\"/" "$stage/python/kirx_cli/__init__.py"
printf '%s\n' "$version" > "$stage/RELEASE"
for manifest in "$dest"/*.manifest; do
    [[ -e $manifest ]] || continue
    "${manifest%.manifest}" --kirx-abi "$stage" | cmp - "$manifest"
done
tar --exclude='__pycache__' --exclude='*.pyc' -C "$stage" -czf "$out/kirx-linux-$(uname -m).tar.gz" .
