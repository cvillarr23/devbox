#!/usr/bin/env bash
# The desktop app's release steps, run by .github/workflows/desktop-release.yaml.
#
#   desktop/scripts/release.sh version               print the version in desktop/Cargo.toml
#   desktop/scripts/release.sh check TAG             fail unless TAG is desktop-vVERSION on main
#   desktop/scripts/release.sh collect BUNDLES OUT   copy the packages Tauri made, under their release names
#   desktop/scripts/release.sh assets VERSION OUT    add PKGBUILD and SHA256SUMS to the packages in OUT
#   desktop/scripts/release.sh notes TAG             print the release notes
#   desktop/scripts/release.sh publish TAG OUT       publish OUT as TAG's release, never as the latest
#
# See "Releasing the desktop app" in docs/operations/README.md.
set -euo pipefail

ROOT=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck source=../../scripts/release.sh
source "$ROOT/scripts/release.sh"

APP_PATHS=(desktop app/web/ui app/web/vendor)  # what the app is built from

desktop_version() {
  sed -n 's/^version = "\([^"]*\)"$/\1/p' "$ROOT/desktop/Cargo.toml"
}

check_tag() {
  local tag=$1 version
  version=$(desktop_version)
  [ "$tag" = "desktop-v$version" ] || die "the tag is $tag, but desktop/Cargo.toml has version $version"
  git merge-base --is-ancestor "$tag^{commit}" origin/main || die "$tag is not on main"
}

# asset_name FILE: FILE's name in the release. GitHub turns a space into a dot, so there is none, and an
# AppImage has the machine's name for its architecture (uname -m), as is usual.
asset_name() {
  local name
  name=$(basename "$1")
  name=${name/#Devbox Desktop_/devbox-desktop_}
  echo "${name/%_amd64.AppImage/_x86_64.AppImage}"
}

collect() {
  local bundles=$1 out=$2 file found=0
  mkdir -p "$out"
  for file in "$bundles"/dmg/*.dmg "$bundles"/deb/*.deb "$bundles"/appimage/*.AppImage; do
    [ -f "$file" ] || continue
    cp "$file" "$out/$(asset_name "$file")"
    found=1
  done
  [ "$found" = 1 ] || die "no packages in $bundles"
}

checksum() {
  sha256sum "$1" | cut -d' ' -f1
}

pkgbuild() {
  local version=$1 out=$2 amd64 arm64
  amd64=$(checksum "$out/devbox-desktop_${version}_amd64.deb")
  arm64=$(checksum "$out/devbox-desktop_${version}_arm64.deb")
  sed -e '/^# Take this file/,/^# and the checksums/d' \
    -e "s/^pkgver=.*/pkgver=$version/" \
    -e "s/^sha256sums_x86_64=.*/sha256sums_x86_64=('$amd64')/" \
    -e "s/^sha256sums_aarch64=.*/sha256sums_aarch64=('$arm64')/" "$ROOT/desktop/packaging/PKGBUILD"
}

# release_files VERSION: every package a release has.
release_files() {
  printf "devbox-desktop_$1_%s\n" aarch64.dmg amd64.deb arm64.deb x86_64.AppImage aarch64.AppImage
}

assets() {
  local version=$1 out=$2 file
  for file in $(release_files "$version"); do
    [ -f "$out/$file" ] || die "$file is missing"
  done
  pkgbuild "$version" "$out" > "$out/PKGBUILD"
  (cd "$out" && sha256sum PKGBUILD $(release_files "$version") > SHA256SUMS)
}

previous_tag() {
  git tag --list 'desktop-v[0-9]*' --merged "$1" | { grep -vxF "$1" || true; } | sort -V | tail -n1
}

desktop_notes() {
  local tag=$1 prev
  prev=$(previous_tag "$tag")
  if [ -n "$prev" ]; then
    echo "Changes since $prev:"
    echo
    release_prs "$prev..$tag" -- "${APP_PATHS[@]}"
  else
    echo "The first packages of Devbox Desktop."
  fi
  echo
  echo "How to install it, and how to open it on macOS, where it is not notarized:" \
    "[desktop/README.md](https://github.com/$REPO/blob/$tag/desktop/README.md#install)."
}

# require_unpublished TAG: a published release's files don't change under the people who checked them.
require_unpublished() {
  local draft
  draft=$(gh release view "$1" -R "$REPO" --json isDraft --jq .isDraft 2>/dev/null) || return 0
  [ "$draft" = true ] || die "$1 is already published; release a new version instead"
}

# require_gateway_latest: gateways and the installer read releases/latest, so it has to be one of theirs.
require_gateway_latest() {
  local latest
  latest=$(gh api "repos/$REPO/releases/latest" --jq .tag_name) || die "cannot read the latest release"
  [[ $latest =~ ^v[0-9] ]] ||
    die "$latest is now the latest release, which hides the gateway's; run: gh release edit vX.Y.Z --latest"
}

publish() {
  local tag=$1 out=$2 notes
  require_unpublished "$tag"
  notes=$(mktemp)
  desktop_notes "$tag" > "$notes"
  gh release view "$tag" -R "$REPO" >/dev/null 2>&1 ||
    gh release create "$tag" -R "$REPO" --draft --verify-tag --latest=false \
      --title "Devbox Desktop ${tag#desktop-v}" --notes-file "$notes"
  gh release upload "$tag" -R "$REPO" --clobber "$out"/*
  gh release edit "$tag" -R "$REPO" --draft=false --latest=false
  require_gateway_latest
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  case ${1:-} in
    version) desktop_version ;;
    check) check_tag "$2" ;;
    collect) collect "$2" "$3" ;;
    assets) assets "$2" "$3" ;;
    notes) desktop_notes "$2" ;;
    publish) publish "$2" "$3" ;;
    *) sed -n '4,9p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
fi
