#!/usr/bin/env bash
# Cut a devbox release: open the pin bump PR, wait for its CI, merge it, tag the merge commit and
# create the GitHub release with notes generated from the PRs merged since the last tag.
#
#   scripts/release.sh VERSION [--dry-run]
#
# VERSION is X.Y.Z (a leading v is accepted). Run it from a clean checkout of main that matches
# origin/main, with green CI on that commit. --dry-run runs every check, prints the pin diff, the
# PR body and the release notes, and changes nothing. The release body is a first draft; edit it
# on GitHub afterwards. See "Releasing" in docs/operations/README.md.
set -euo pipefail

REPO=${RELEASE_REPO:-cvillarr23/devbox}
PIN_FILES=(compose.yaml compose.work.yaml deploy/kubernetes/deployment.yaml deploy/kubernetes-workers/kustomization.yaml deploy/kubernetes/kustomization.yaml plugins/devbox/.claude-plugin/plugin.json scripts/install-macos.sh)

die() { echo "release: $*" >&2; exit 1; }
log() { echo "release: $*" >&2; }

# Echo the version with any leading v removed; fail unless it is X.Y.Z.
normalize_version() {
  local v=${1#v}
  [[ $v =~ ^(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]] || return 1
  echo "$v"
}

# True when $1 is a strictly higher version than $2.
version_gt() {
  [ "$1" != "$2" ] && [ "$(printf '%s\n%s\n' "$1" "$2" | sort -V | tail -n1)" = "$1" ]
}

# Echo the version the plugin manifest currently pins.
current_version() {
  sed -n 's/^ *"version": *"\([^"]*\)".*/\1/p' "${1:-.}/plugins/devbox/.claude-plugin/plugin.json" | head -n1
}

# bump_pins ROOT OLD NEW: rewrite every pin under ROOT, each of which must match exactly once.
bump_pins() {
  local root=$1 old=$2 new=$3 f n
  local oldre=${old//./\\.}
  for f in "${PIN_FILES[@]}"; do
    case $f in
      */plugin.json) n=$(grep -c "^ *\"version\": \"$oldre\"" "$root/$f" || true) ;;
      */kustomization.yaml) n=$(grep -c "^ *newTag: $oldre\$" "$root/$f" || true) ;;
      */install-macos.sh) n=$(grep -c "^DEVBOX_VERSION=$oldre\$" "$root/$f" || true) ;;
      *) n=$(grep -c "ghcr.io/cvillarr23/devbox:$oldre\$" "$root/$f" || true) ;;
    esac
    [ "$n" = 1 ] || die "$f: expected exactly one pin at $old, found $n"
  done
  for f in "${PIN_FILES[@]}"; do
    case $f in
      */plugin.json) sed -i.bak "s/^\( *\"version\": \"\)$oldre\"/\1$new\"/" "$root/$f" ;;
      */kustomization.yaml) sed -i.bak "s/^\( *newTag: \)$oldre\$/\1$new/" "$root/$f" ;;
      */install-macos.sh) sed -i.bak "s/^DEVBOX_VERSION=$oldre\$/DEVBOX_VERSION=$new/" "$root/$f" ;;
      *) sed -i.bak "s#\(ghcr.io/cvillarr23/devbox:\)$oldre\$#\1$new#" "$root/$f" ;;
    esac
    rm -f "$root/$f.bak"  # -i.bak: the one in-place form GNU and BSD sed share
  done
}

# release_prs RANGE [-- PATH...]: one "- title (#N)" line per merged PR, from the commit subjects in RANGE.
# Squash subjects end in "(#N)", possibly more than once; the last one is the PR. Merge commits
# and the release commits themselves are left out.
release_prs() {
  git log --reverse --format=%s "$@" | awk '
    /^Merge / || /^Bump devbox release pins/ || /^Release v/ { next }
    match($0, /\(#[0-9]+\)$/) {
      n = substr($0, RSTART + 2, RLENGTH - 3)
      t = substr($0, 1, RSTART - 1); sub(/[ ]+$/, "", t)
      while (match(t, /\(#[0-9]+\)$/)) { t = substr(t, 1, RSTART - 1); sub(/[ ]+$/, "", t) }
      print "- " t " (#" n ")"
    }'
}

# release_notes VERSION PREV RANGE
release_notes() {
  local version=$1 prev=$2 range=$3 prs count
  prs=$(release_prs "$range")
  count=$(grep -c . <<<"$prs" || true)
  echo "Changes since $prev: $count merged PR$([ "$count" = 1 ] || echo s)."
  echo
  echo "$prs"
  echo
  echo "Docker and rendered Kubernetes manifests select \`ghcr.io/$REPO:$version\`."
}

gate_checklist() {
  cat <<'GATE'

Release gate ("Release gate" in docs/operations/README.md). Do all of it before rolling the release
out to a deployment with live sessions, since the rollout restarts the pod and kills them:
  [ ] Deploy the release candidate to a staging instance
  [ ] Start 2+ sessions there, at least one Claude
  [ ] Restart the pod: kubectl -n devbox rollout restart deploy/devbox
  [ ] Confirm each session comes back connected, with its conversation resumed
GATE
}

pr_body() {
  local version=$1 prev=$2 range=$3
  echo "Release pins for v$version: \`compose.yaml\`, \`deploy/kubernetes\` and the \`devbox\` plugin version."
  echo
  echo "In this release since $prev:"
  echo
  release_prs "$range"
  echo
  tail -n +3 .github/PULL_REQUEST_TEMPLATE/release.md
  echo
  echo "Opened by \`scripts/release.sh\`. Merging this PR tags the merge commit v$version."
}

# release_assets_missing VERSION ASSET...: the names of ASSETs v VERSION's release does not have yet.
release_assets_missing() {
  local version=$1 have asset; shift
  have=$(gh release view "v$version" -R "$REPO" --json assets --jq '.assets[].name' 2>/dev/null || true)
  for asset in "$@"; do grep -qxF "$asset" <<<"$have" || echo "$asset"; done
}

# wait_for_assets VERSION: block until release-assets.yaml has uploaded the signed assets the native
# installer needs; without them an auto-update refuses the release.
wait_for_assets() {
  local version=$1 i missing
  for i in $(seq 1 40); do
    missing=$(release_assets_missing "$version" "devbox-$version.tar.gz" SHA256SUMS SHA256SUMS.minisig)
    [ -n "$missing" ] || { log "v$version has its signed assets"; return; }
    sleep 15
  done
  die "v$version is missing $(echo $missing); check the Release assets workflow and re-run it for v$version"
}

# check_main_ready: refuse unless this is a clean main equal to origin/main with green CI.
check_main_ready() {
  local branch sha conclusion
  branch=$(git rev-parse --abbrev-ref HEAD)
  [ "$branch" = main ] || die "on '$branch', not main"
  [ -z "$(git status --porcelain)" ] || die "working tree is not clean"
  git fetch --quiet origin main --tags
  sha=$(git rev-parse HEAD)
  [ "$sha" = "$(git rev-parse origin/main)" ] || die "main is not at origin/main (pull or push first)"
  conclusion=$(gh run list -R "$REPO" --branch main --commit "$sha" --workflow ci.yaml \
    --json status,conclusion --jq '.[0] | if . == null then "missing" elif .status != "completed" then .status else .conclusion end')
  [ "$conclusion" = success ] || die "CI on main ${sha:0:7} is '$conclusion', not green (wait for it, or fix it)"
}

# pr_checks PR: one "STATE NAME" line per check, leaving out the macOS workflow (its runners are
# often stuck in GitHub's queue) and the kind workflow (the pin bump PR starts it, and its
# throwaway cluster must not block a release). Neither is a merge gate here.
pr_checks() {
  gh pr checks "$1" -R "$REPO" --json name,bucket,workflow \
    --jq '.[] | select(.workflow != "macOS" and .workflow != "kind") | "\(.bucket) \(.name)"'
}

# wait_for_checks PR: block until the PR's checks (but macOS and kind) finish; fail on red.
wait_for_checks() {
  local checks failed
  sleep 20  # let the checks register
  while :; do
    checks=$(pr_checks "$1" || true)
    failed=$(grep -E '^(fail|cancel) ' <<<"$checks" | cut -d' ' -f2- | paste -sd, - || true)
    [ -z "$failed" ] || die "CI failed on PR $1 ($failed); not merging"
    [ -n "$checks" ] && ! grep -q '^pending ' <<<"$checks" && return
    sleep 30
  done
}

main() {
  local dry=0 version= arg
  for arg in "$@"; do
    case $arg in
      --dry-run) dry=1 ;;
      -h|--help) sed -n '2,10p' "${BASH_SOURCE[0]}" | sed 's/^# \{0,1\}//'; exit 0 ;;
      -*) die "unknown option $arg" ;;
      *) [ -z "$version" ] || die "one VERSION only"; version=$arg ;;
    esac
  done
  [ -n "$version" ] || die "usage: scripts/release.sh VERSION [--dry-run]"
  version=$(normalize_version "$version") || die "VERSION must be X.Y.Z"
  cd "$(git rev-parse --show-toplevel)"
  command -v gh >/dev/null || die "gh is required"

  check_main_ready
  local old prev range tmp f
  old=$(current_version .)
  [ -n "$old" ] || die "cannot read the current version from the plugin manifest"
  version_gt "$version" "$old" || die "$version is not newer than the current pin $old"
  git rev-parse -q --verify "refs/tags/v$version" >/dev/null && die "tag v$version already exists"
  prev=$(git tag --list 'v[0-9]*' --merged HEAD | sort -V | tail -n1)
  [ -n "$prev" ] || die "no previous v* tag on main"
  range="$prev..HEAD"

  tmp=$(mktemp -d); trap "rm -rf '$tmp'" EXIT
  for f in "${PIN_FILES[@]}"; do mkdir -p "$tmp/$(dirname "$f")"; cp "$f" "$tmp/$f"; done
  bump_pins "$tmp" "$old" "$version"

  if [ $dry = 1 ]; then
    echo "== dry run: v$version (pins $old -> $version, notes since $prev) =="
    for f in "${PIN_FILES[@]}"; do diff -u "$f" "$tmp/$f" | tail -n +3 | sed "1i --- $f" || true; done
    echo; echo "== PR body =="; pr_body "$version" "$prev" "$range"
    echo; echo "== release notes =="; release_notes "$version" "$prev" "$range"
    gate_checklist
    exit 0
  fi

  local branch=chore/release-$version pr sha
  git switch -c "$branch"
  bump_pins . "$old" "$version"
  git commit -qam "Bump devbox release pins to $version"
  git push -u origin "$branch"
  pr=$(gh pr create -R "$REPO" --base main --head "$branch" --title "Bump devbox release pins to $version" \
    --label release:skip --body "$(pr_body "$version" "$prev" "$range")" | tail -n1)
  log "opened $pr"
  wait_for_checks "$pr"
  gh pr merge "$pr" -R "$REPO" --squash --delete-branch --subject "Bump devbox release pins to $version (#${pr##*/})" --body "Release pins to $version."
  git switch main && git pull --quiet --ff-only origin main
  sha=$(gh pr view "$pr" -R "$REPO" --json mergeCommit --jq .mergeCommit.oid)
  [ "$sha" = "$(git rev-parse HEAD)" ] || die "merge commit $sha is not main's HEAD; tag it by hand"
  release_notes "$version" "$prev" "$range" > "$tmp/notes.md"
  gh release create "v$version" -R "$REPO" --target "$sha" --title "v$version" --notes-file "$tmp/notes.md"
  log "released v$version at ${sha:0:7}; the tag push publishes the $version image"
  wait_for_assets "$version"
  gate_checklist
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then main "$@"; fi
