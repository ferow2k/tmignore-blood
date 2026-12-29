#!/bin/bash
set -euo pipefail

tag=${1:?expected a release tag such as v0.1.0}
version=$(awk -F '"' '/^[[:space:]]*version:/ {print $2}' package.blood)
if [[ ! $tag =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ || $tag != "v$version" ||
      $(./tmignore-blood --version) != "tmignore-blood $version" ]]; then
    echo "Tag $tag must match package.blood and the CLI version (v$version)." >&2
    exit 1
fi

lipo -verify_arch arm64 tmignore-blood
archive="tmignore-blood-${tag}-macos-arm64.tar.gz"
mkdir -p dist
COPYFILE_DISABLE=1 tar -czf "dist/$archive" tmignore-blood README.md LICENSE
cd dist
shasum -a 256 "$archive" > SHA256SUMS.txt
