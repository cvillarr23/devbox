#!/usr/bin/env bash
# The automatic release's steps, run by .github/workflows/release.yaml after CI passes on main.
#
#   scripts/release-ci.sh plan SHA             print skip=, version=, prev=, bump= (and resume=) lines
#   scripts/release-ci.sh commit SHA VERSION   commit "Release vVERSION" on SHA and push it to main
#   scripts/release-ci.sh notes VERSION PREV   print the release notes
#
# Every PR merged since the last tag counts: release:major, release:minor and release:skip labels
# pick its bump, no label means patch, and the highest bump wins. Nothing to release (only skip
# PRs, or no commits but release commits) prints skip=true. A release whose commit reached main but
# was never tagged (its run failed) is finished instead: plan prints resume=<that commit>, and the
# newer commits wait for the next release.
#
# A run started by hand (GITHUB_EVENT_NAME=workflow_dispatch) is refused off main, and releases
# something new only when CI passed on SHA. See "Releasing" in docs/operations/README.md.
set -euo pipefail

# shellcheck source=release.sh
source "$(dirname "${BASH_SOURCE[0]}")/release.sh"

BUMPS=(skip patch minor major)  # lowest first

# last_tag REF: the newest v* tag REF contains.
last_tag() {
  git tag --list 'v[0-9]*' --merged "$1" | sort -V | tail -n1
}

# release_commits RANGE: the SHAs in RANGE, minus the release commits themselves.
release_commits() {
  git log --format='%H %s' "$1" | awk '!/^[0-9a-f]+ (Release v|Bump devbox release pins)/ { print $1 }'
}

# pr_labels SHA: the labels of the PRs that merged SHA, one per line.
pr_labels() {
  gh api "repos/$REPO/commits/$1/pulls" --jq '.[].labels[].name'
}

# commit_bump SHA: major, minor, skip or (by default, also for a commit without a PR) patch.
commit_bump() {
  local labels
  labels=$(pr_labels "$1")
  for bump in major minor skip; do
    grep -qxF "release:$bump" <<<"$labels" && { echo "$bump"; return; }
  done
  echo patch
}

# bump_rank BUMP: BUMP's place in BUMPS.
bump_rank() {
  local i
  for i in "${!BUMPS[@]}"; do [ "${BUMPS[$i]}" = "$1" ] && { echo "$i"; return; }; done
  die "unknown bump $1"
}

# highest_bump: the highest of the bumps on stdin, skip when there are none.
highest_bump() {
  local best=skip bump
  while read -r bump; do
    [ "$(bump_rank "$bump")" -gt "$(bump_rank "$best")" ] && best=$bump
  done
  echo "$best"
}

# next_version VERSION BUMP
next_version() {
  local major minor patch
  IFS=. read -r major minor patch <<<"$1"
  case $2 in
    major) echo "$((major + 1)).0.0" ;;
    minor) echo "$major.$((minor + 1)).0" ;;
    patch) echo "$major.$minor.$((patch + 1))" ;;
    *) die "no version for bump $2" ;;
  esac
}

# unfinished_release RANGE VERSION: the "Release vVERSION" commit in RANGE, when a run pushed
# it but failed before tagging it.
unfinished_release() {
  git log --format='%H %s' "$1" | awk -v want="Release v$2" 'substr($0, 42) == want { print $1; exit }'
}

manual_run() {
  [ "${GITHUB_EVENT_NAME:-}" = workflow_dispatch ]
}

# require_main_ref: a run by hand can start on any ref, and the release commit is pushed from
# that checkout to main, so a branch ahead of main would release its unmerged commits.
require_main_ref() {
  manual_run || return 0
  [ "${GITHUB_REF:-}" = refs/heads/main ] ||
    die "manual runs release main only, not ${GITHUB_REF:-an unknown ref}; run the workflow from main"
}

# require_green_ci SHA: a run by hand does not follow a passing CI run, so look for one.
require_green_ci() {
  local runs
  manual_run || return 0
  runs=$(gh run list -R "$REPO" --workflow ci.yaml --branch main --event push --commit "$1" \
    --status success --json databaseId --jq length) || die "cannot read the CI runs of ${1:0:7}"
  [ "$runs" -gt 0 ] ||
    die "no successful CI run for ${1:0:7} on main; wait for it (a passing run releases on its own) or fix it"
}

plan() {
  local sha=$1 prev old bump commit resume
  require_main_ref
  prev=$(last_tag "$sha")
  [ -n "$prev" ] || die "no previous v* tag before $sha"
  old=$(current_version .)
  if [ "v$old" != "$prev" ]; then
    resume=$(unfinished_release "$prev..$sha" "$old")
    [ -n "$resume" ] || die "the pins say $old but the last tag is $prev; fix the pins first"
    log "v$old was committed (${resume:0:7}) but never tagged; finishing it"
    printf 'prev=%s\nbump=resume\nskip=false\nversion=%s\nresume=%s\n' "$prev" "$old" "$resume"
    return
  fi
  bump=$(for commit in $(release_commits "$prev..$sha"); do commit_bump "$commit"; done | highest_bump)
  echo "prev=$prev"
  echo "bump=$bump"
  if [ "$bump" = skip ]; then
    echo "skip=true"
  else
    require_green_ci "$sha"
    echo "skip=false"
    echo "version=$(next_version "$old" "$bump")"
  fi
}

# commit SHA VERSION: on SHA (checked out), print the release commit's SHA once it is main's tip,
# or nothing when main has moved past SHA: the newer commit's own run releases both.
commit() {
  local sha=$1 version=$2 old
  [ "$(git rev-parse HEAD)" = "$sha" ] || die "HEAD is not $sha"
  old=$(current_version .)
  bump_pins . "$old" "$version"
  git commit -qam "Release v$version"
  if ! git push -q origin "HEAD:refs/heads/main"; then
    main_moved "$sha" || die "pushing the release commit to main failed"
    log "main moved past ${sha:0:7}; the next run releases it"
    return
  fi
  git rev-parse HEAD
}

# main_moved SHA: true when origin's main is no longer SHA, so a push on SHA can't fast-forward.
main_moved() {
  git fetch -q origin main
  [ "$(git rev-parse FETCH_HEAD)" != "$1" ]
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  case ${1:-} in
    plan) plan "$2" ;;
    commit) commit "$2" "$3" ;;
    notes) release_notes "$2" "$3" "$3..v$2" ;;
    *) sed -n '4,6p' "$0" | sed 's/^# \{0,1\}//' >&2; exit 2 ;;
  esac
fi
