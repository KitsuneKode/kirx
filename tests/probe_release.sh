#!/usr/bin/env bash
# Run from the checkout root. Set CONTAINER_HOST for a rootless Podman service.
set -euo pipefail
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
mkdir "$work/glsl"
kitty +launch python/kittymux_glsl.py "$work/glsl"
for version in v1.0.0 v1.0.1; do
    bash packaging/archive.sh "$version" "$work/$version" "$work/glsl"
    (cd "$work/$version" && sha256sum ./*.tar.gz | sed 's|  \./|  |' > SHA256SUMS)
done
cp get-kirx.sh "$work/"
python3 tests/release_server.py "$work" "$@"
