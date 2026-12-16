#!/usr/bin/env bash
# Build a release's downloadable assets: devbox-VERSION.tar.gz (the tree at REF) and SHA256SUMS.
#
#   scripts/release-assets.sh VERSION REF OUTDIR
#
# .github/workflows/release-assets.yaml runs it for each release and signs SHA256SUMS with
# minisign; scripts/install-macos.sh checks that signature and the checksum before it unpacks.
# The macOS CI job runs it too, to install a release signed with a throwaway key.
set -euo pipefail

[ $# = 3 ] || { sed -n '4p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2; }
version=${1#v} ref=$2 out=$3
mkdir -p "$out"
git archive --format=tar.gz --prefix="devbox-$version/" -o "$out/devbox-$version.tar.gz" "$ref"
(cd "$out" && shasum -a 256 "devbox-$version.tar.gz" > SHA256SUMS)
