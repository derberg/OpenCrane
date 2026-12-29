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
# Most commands stop here, before the slower parser starts.
case "$command" in *gh*pr*) ;; *) exit 0 ;; esac

# Print the directory that `gh pr create` runs in, or nothing when the command
# only mentions it, as in a quoted commit message or a heredoc body.
read -r -d '' parser <<'PY'
import os, re, shlex

text = os.environ["COMMAND"].replace("\\\n", " ")
text = re.sub(r"<<-?[ \t]*(['\"]?)(\w+)\1([^\n]*)\n(?:.*?\n)?[ \t]*\2(?=\s|\)|$)", r"\3", text, flags=re.S)
text = re.sub(r"(?m)^[ \t]*#.*$", "", text)
lexer = shlex.shlex(text, posix=True, punctuation_chars=";&|()\n")
lexer.whitespace, lexer.whitespace_split, lexer.commenters = " \t\r", True, ""
try:
    tokens = list(lexer)
except ValueError:
    tokens = []

commands = [[]]
for token in tokens:
    if token.strip(";&|()\n"):
        commands[-1].append(token)
    else:
        commands.append([])

directory = os.environ["START"]
for words in commands:
    while words and (words[0] in ("if", "then", "else", "do", "!", "{", "time", "command", "env")
                     or re.match(r"\w+=", words[0])):
        words = words[1:]
    if words[:1] == ["cd"] and len(words) > 1 and "$" not in words[1]:
        directory = os.path.join(directory, os.path.expanduser(words[1]))
    if words[:1] != ["gh"] or {"--help", "-h"} & set(words):
        continue
    if len(words) > 2 and words[1] in ("-R", "--repo"):
        words = words[:1] + words[3:]
    if words[1:3] in (["pr", "create"], ["pr", "new"]):
        print(directory)
        break
PY
start=$(printf '%s' "$payload" | jq -r '.cwd // "."')
dir=$(COMMAND=$command START=$start python3 -I -c "$parser")
[ -n "$dir" ] || exit 0

# Only gate this repository. All its worktrees share one git-common-dir.
common_dir() {
  local common
  common=$(git -C "$1" rev-parse --git-common-dir 2>/dev/null) || return
  (cd "$1" && cd "$common" && pwd -P)
}
own=$(common_dir "$(dirname "$0")")
[ -n "$own" ] && [ "$(common_dir "$dir")" = "$own" ] || exit 0

base=$(git -C "$dir" merge-base origin/main HEAD 2>/dev/null) || exit 0
changed=$(git -C "$dir" diff --no-renames --name-only "$base" HEAD)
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
