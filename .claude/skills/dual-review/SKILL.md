---
name: dual-review
description: Use on every OpenCrane branch that changes code, before you open the pull request. Code means the package, the scripts, the hooks, the workflows, and the build and release configuration. Skip it only for a branch with only documentation or only tests. Two new reviewers with the same rubric must both pass. Fix and review again for at most three rounds, then the user decides.
---

# Dual review

One reviewer finds only the defects in the parts it happens to read. One missed defect can break every deployed index, or show a caller documents that the caller may not read. On every code change, two reviewers must both pass. Both get the same rubric, and neither can see the verdict of the other.

This skill adapts ECC's `santa-method` (MIT license, Ronald Skelton and Affaan Mustafa), by way of the BeepBeep repository.

Dual review runs in addition to the other reviews and never replaces them. The superpowers per-task and final reviews and `/code-review` all still run. Dual review is one more gate before the pull request opens. It checks the branch against the rubric only, so it does not replace a review of the whole branch.

## In scope

Run dual review on every branch that changes code, before you open the pull request. Code is any of the following:

- The package in `opencrane/`
- Scripts in `scripts/`, and `pytest.sh`
- Hooks in `.claude/hooks/`, and `.claude/settings.json`
- Workflows in `.github/`
- Build and release configuration: `pyproject.toml`, `pytest.ini`, `release-please-config.json` and `.release-please-manifest.json`

A branch with only documentation or only tests is out of scope. Run the deterministic checks first. `./pytest.sh --check-coverage` must pass before dual review starts, and `scripts/eval-gate.sh` too when the branch changes `opencrane/`, `pyproject.toml` or the gate itself. Dual review covers what these checks cannot find.

When a contributor opened the pull request, run dual review again before you merge a change that a domain rubric covers. The first review ran in the author's session.

## Procedure

Run dual review in these steps:

1. Take the rubric for every code change. Add each domain rubric that covers a part of the branch. Copy the rubrics word for word. Under them, add the binding requirements of the branch from its plan, issue or PR description.
2. Write the diff to a file: `git diff origin/main...HEAD > <scratch>/diff.patch`. Note the tree that the reviewers get, from `git rev-parse 'HEAD^{tree}'`.
3. Dispatch two `general-purpose` subagents as reviewers in one message, so that they run in parallel. Set the model of each one explicitly to the most capable model. Give both the same prompt, from the template in the Reviewer prompt section, with the same inputs:
   - The requirements
   - The rubric
   - The diff file
   - The worktree path

   Append the block from the `review-calibration` skill to the prompt. Under that block, BLOCKING means a Critical or Important finding, and the "Low confidence" items go to NON-BLOCKING. Never pass the output of one reviewer to the other, and never include your own assessment.
4. When both reviewers return `PASS`, dual review is done. Run `scripts/record-check.sh dual-review {TREE}` with the tree from step 2, so that the `pr-guard.sh` hook allows `gh pr create`. State the result in the PR body, for example "Dual review: pass, round N". Otherwise, merge the two lists of blocking issues and remove the duplicates. Treat every issue that either reviewer raised as real, unless you can show from the code that the issue is wrong. When you reject an issue, give the reason in the PR body. When one reviewer misses an issue that the other reviewer found, that missed issue is the case dual review exists to catch, not a tie.
5. Fix only the flagged issues, with the instruction "fix only these issues; no refactors, no unrequested changes". Commit the fix, then run `./pytest.sh --check-coverage` again, and `scripts/eval-gate.sh` when it applies. When a fix needs a test to change, or a test to be added or removed, get the user's approval first (see "Test policy" in CLAUDE.md).
6. Review the change again with two new reviewers, not the previous ones. Never tell them that the review is a second round.
7. If three rounds end without both reviewers passing, stop. Give the user the open issues, each with what both reviewers wrote.

## Reviewer prompt

Give both reviewers the following prompt, with the placeholders filled in:

```text
You are an independent reviewer. You have not seen any other review of this
change, and no other reviewer will see yours. Check every rubric line
against the change itself. A line passes only on evidence that you found,
and a clean change passes.

## What was required
{EXCERPT_FROM_THE_PLAN_ISSUE_OR_PR_DESCRIPTION}

## Rubric
{RUBRICS_WORD_FOR_WORD_AND_BRANCH_REQUIREMENTS}

## Under review
Diff: {DIFF_FILE_PATH}
Worktree with the branch checked out: {WORKTREE_PATH}. Read CLAUDE.md there first.

Do not dispatch subagents. Do not change files or git state.
You may run `./pytest.sh <path>` inside the worktree to confirm a finding.

For each rubric line, answer PASS, FAIL (cite file:line and the concrete
failure) or N/A. Then give:

VERDICT: PASS | FAIL
BLOCKING: [each FAIL that must be fixed before this ships]
NON-BLOCKING: [suggestions, at most five]

VERDICT is PASS only when nothing is blocking.
```

## Rubric for every code change

The following rubric covers every branch in scope:

- The change does what the requirements say, also for the inputs that the
  tests leave out.
- Every caller of a function whose behavior changed still gets a correct
  result. The reviewer lists the callers that they read.
- Two entries that share a name, a repository or a path do not overwrite each
  other, and concurrent work does not write to the same place.
- An error reaches the user or the agent as an error. No path hides it or
  returns an empty result instead.
- A test fails without the change. The requirements or the PR body say that
  the user approved each added, changed or removed test.
- A change that makes users embed, index or pack again, or edit their
  configuration, has `!` in the PR title and a `BREAKING CHANGE:` footer that
  says what to do.
- Every statement in CLAUDE.md, README.md and `docs/` that the change makes
  false is updated.

## Rubric for search and ranking

The following rubric covers chunking, embedding, keyword search, fusion and the reranker:

- Embeddings, BM25 and the reranker read the same text for the same chunk,
  also when the content starts with `[` or `{` or is not valid JSON.
- `scripts/eval-gate.sh` passes, and the requirements give the scores before
  and after the change. A score that drops has a reason that the user
  accepted.
- A change that is meant to improve search shows a question that ranks better
  with it. A count of changed chunks is not such evidence.
- A change to the embedded text bumps the version in
  `opencrane/shared/utils/search_text.py`, and documentation that keeps its
  text does not rebuild.

## Rubric for index, dependencies and shipping

The following rubric covers the index, the dependencies and what ships to users:

- An index built by the previous release either opens and serves the same
  results, or the first command that touches it fails with an error that
  names the fix. No path returns empty results without an error.
- The embedding settings (model, document prompt, query prompt, dimension)
  are written and read back on every backend the change touches, Milvus Lite
  and Milvus server; a mismatch still raises `EmbeddingSettingsMismatch`.
- `index`, `serve` over stdio, `serve` over HTTP (single and multi-endpoint),
  `opencrane pack` and the generated Dockerfile all still work with the
  change; `container_env` still stops a build whose settings differ from
  `embeddings.json`.
- Each dependency floor is a version the tests ran on, each ceiling is below
  the next major, no allowed version has a known advisory or compromise, and
  a cap is removed only when the reason in its comment is gone.
- A test changes only where the behavior it checks changed; no assert is
  weakened or deleted to make the suite pass.

## Rubric for access and MCP surface

The following rubric covers access to the server, the MCP surface and the workflows:

- Every built-in tool that returns chunks applies `resolve_allowed_sources`,
  and an ID from a source outside the policy gets the same answer as a
  missing ID.
- `tools/list` and the `source_names` enum name only the caller's sources; a
  policy decision that raises denies; a denied name and a missing one get
  the same answer.
- No endpoint becomes reachable with less authentication than before, and
  token checks (issuer, audience, scopes, expiry) are unchanged or stricter.
- A new built-in tool name is in `BUILTIN_TOOL_NAMES`.
- The result lines that consumers parse (`Result N:`, `Source:`,
  `Source Name:`, `Section Anchor:`, `Location:`) are unchanged, or the
  change is marked breaking.
- No token, credential or caller identity is written to a log, and nothing
  on the stdio path writes to stdout.
- Every action in `.github/workflows/` is pinned to a full commit SHA with
  its tag in a comment.
