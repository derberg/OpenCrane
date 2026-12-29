#!/usr/bin/env bash
# Record that a check passed on the committed code of this worktree.
# .claude/hooks/pr-guard.sh reads the record before `gh pr create`.
#
#   scripts/record-check.sh eval-gate|dual-review
set -euo pipefail

case "${1:-}" in
  eval-gate|dual-review) ;;
  *) echo "usage: $0 eval-gate|dual-review" >&2; exit 1 ;;
esac

cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [ -n "$(git status --porcelain)" ]; then
  echo "Not recorded: commit your changes, then run the $1 check again." >&2
  exit 1
fi
dir="$(git rev-parse --absolute-git-dir)/opencrane-checks"
mkdir -p "$dir"
git rev-parse 'HEAD^{tree}' > "$dir/$1"
echo "Recorded: $1 passed on $(git rev-parse --short HEAD)."
