#!/usr/bin/env bash
# The "Release label" check: a ready PR carries exactly one release:* label
# (docs/operations/README.md, "Releasing").
#
#   scripts/release-label.sh
#
# Reads DRAFT (true or false), RELEASE_LABELS (a JSON array of the PR's label names) and
# PR_NUMBER from the environment. Label names are data: they are never evaluated as shell code.
set -euo pipefail

# label_rules: the four labels and what each means, one per line.
label_rules() {
  cat <<'EOF'
  release:major  a breaking change from 1.0 on
  release:minor  a new feature, setting, command, or API route or field; a breaking change in 0.x
  release:patch  a bug fix or an internal change that ships
  release:skip   only docs, tests, CI, or desktop/
EOF
}

# add_label_command PR: how to label the PR.
add_label_command() {
  local pr=${1:-<number>}
  echo "gh pr edit $pr --add-label release:patch"
}

# check_release_label DRAFT LABELS_JSON PR
check_release_label() {
  local draft=$1 labels_json=$2 pr=${3:-} labels count unknown
  labels=$(jq -r '.[] | select(startswith("release:"))' <<<"$labels_json")
  count=$(grep -c . <<<"$labels" || true)
  unknown=$(grep . <<<"$labels" | grep -vxF -e release:major -e release:minor -e release:patch -e release:skip || true)

  if [ -n "$unknown" ]; then
    echo "::error::unknown release label(s): $(paste -sd' ' - <<<"$unknown"); use one of release:major, release:minor, release:patch, release:skip"
    return 1
  fi
  if [ "$count" -gt 1 ]; then
    echo "::error::pick one release label, not: $(paste -sd' ' - <<<"$labels")"
    return 1
  fi
  if [ "$count" -eq 1 ]; then
    echo "release label: $labels"
    return 0
  fi
  if [ "$draft" = true ]; then
    echo "::warning::this draft PR has no release label; add one before marking it ready for review"
    return 0
  fi
  {
    echo "::error::a ready PR needs one release label:"
    label_rules
    echo "$(add_label_command "$pr")"
  }
  return 1
}

if [ "${BASH_SOURCE[0]}" = "$0" ]; then
  check_release_label "${DRAFT:-false}" "${RELEASE_LABELS:-[]}" "${PR_NUMBER:-}"
fi
