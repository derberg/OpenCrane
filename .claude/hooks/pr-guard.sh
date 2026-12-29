#!/usr/bin/env bash
# PreToolUse guard for `gh pr create`. A branch that changes code opens a pull
# request only after dual review passed, and a branch that can change search
# results only after scripts/eval-gate.sh passed too. Both checks record the
# git tree they passed on, so a later edit makes the record stale, and a
# reworded commit message does not.
# Enforces .claude/skills/dev-workflow/SKILL.md ("Before you open a pull request").

set -u

payload=$(cat)
command=$(printf '%s' "$payload" | jq -r '.tool_input.command // ""')
create='(^|[;&|(])[[:space:]]*gh[[:space:]]+pr[[:space:]]+create([[:space:]]|$)'
printf '%s\n' "$command" | grep -qE "$create" || exit 0

# A command can start with `cd <worktree> &&`, so the branch is the one in that
# directory and not the one in the session's directory.
dir=$(printf '%s' "$payload" | jq -r '.cwd // "."')
target=$(printf '%s\n' "$command" | sed -nE "s/^[[:space:]]*cd[[:space:]]+[\"']?([^\"'&;]*[^\"'&;[:space:]])[\"']?[[:space:]]*(&&|;|\$).*/\1/p" | head -n 1)
case "$target" in
  "") ;;
  /*) dir=$target ;;
  "~"*) dir=$HOME${target#"~"} ;;
  *) dir=$dir/$target ;;
esac

base=$(git -C "$dir" merge-base origin/main HEAD 2>/dev/null) || exit 0
changed=$(git -C "$dir" diff --name-only "$base" HEAD)
tree=$(git -C "$dir" rev-parse 'HEAD^{tree}')

passed() {
  [ "$(cat "$(git -C "$dir" rev-parse --absolute-git-dir)/opencrane-checks/$1" 2>/dev/null)" = "$tree" ]
}

code='^(opencrane/|scripts/|\.github/|\.claude/hooks/|\.claude/settings\.json$|pyproject\.toml$|pytest\.(sh|ini)$|release-please-config\.json$|\.release-please-manifest\.json$)'
search='^(opencrane/|tests/fixtures/eval/|scripts/eval-gate\.sh$|pyproject\.toml$)'

missing=""
if printf '%s\n' "$changed" | grep -qE "$search" && ! passed eval-gate; then
  missing="$missing Run scripts/eval-gate.sh on the committed branch."
fi
if printf '%s\n' "$changed" | grep -qE "$code" && ! passed dual-review; then
  missing="$missing Run the dual-review skill. It records the pass."
fi
[ -z "$missing" ] && exit 0

jq -n --arg r "dev-workflow violation: this branch is not ready for a pull request. These checks have not passed on the current commit:$missing See \"Before you open a pull request\" in .claude/skills/dev-workflow/SKILL.md." '{
  hookSpecificOutput: {
    hookEventName: "PreToolUse",
    permissionDecision: "deny",
    permissionDecisionReason: $r
  }
}'
