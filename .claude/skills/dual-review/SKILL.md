---
name: dual-review
description: Use before merging an OpenCrane branch that changes how an index is stored or read, a dependency's major version (mcp, pymilvus, milvus-lite, sentence-transformers, transformers, torch), the HTTP authentication or source policy, the MCP tool names, schemas or output text, the generated Dockerfile, container_env or opencrane pack, or the release and CI workflows. Two new reviewers with the same rubric must both pass. Fix and review again for at most three rounds, then the user decides.
---

# Dual review

One reviewer finds only the defects in the parts it happens to read. Some changes break every deployed index, or show a caller documents that the caller may not read, when a reviewer misses one defect. On those changes, two reviewers must both pass. Both get the same rubric, and neither can see the verdict of the other.

This skill adapts ECC's `santa-method` (MIT license, Ronald Skelton and Affaan Mustafa), by way of the BeepBeep repository.

Dual review runs in addition to the other reviews and never replaces them. The superpowers per-task and final reviews and `/code-review` all still run. Dual review is one more gate before a branch in scope merges. It checks the branch against the rubric only, so it does not replace a review of the whole branch.

## In scope

Run dual review when the branch changes any of the following:

- The index and its settings:
  - `opencrane/mcp/services/milvus_client.py`
  - `opencrane/mcp/init_vector_db.py`
  - `opencrane/mcp/services/embedding_settings.py`
  - The format of `chunks.json` or `embeddings.json`
  - A new or renamed Milvus column
- A dependency bound in `pyproject.toml` that crosses a major version or removes a cap, for one of these packages:
  - `mcp`
  - `pymilvus`
  - `milvus-lite`
  - `sentence-transformers`
  - `transformers`
  - `torch`
- Access to the server:
  - `opencrane/mcp/auth/`
  - The `middleware`, `token_verifier` or `auth_provider` hooks
  - `resolve_allowed_sources`
  - The per-caller tool list in `opencrane/mcp/http_server.py`
- The MCP surface:
  - A built-in tool name, input schema or output text
  - The server `instructions`
  - `BUILTIN_TOOL_NAMES`
  - The `ExtraTool` API
- What ships to users:
  - `opencrane/templates.py` (Dockerfile)
  - `opencrane/container_env.py`
  - `opencrane/pack.py`
- Release and CI files:
  - `.github/workflows/`
  - `release-please-config.json`
  - `.release-please-manifest.json`

Everything else is out of scope, for example chunking strategies, and changes to only docs or only tests. Run the deterministic checks first: `./pytest.sh --check-coverage` must pass before dual review starts. Dual review covers what tests cannot check.

## Procedure

Run dual review in these steps:

1. Pick the rubric for the domain from the two rubric sections of this file. A branch can need both rubrics. Copy the rubric word for word. Under it, add the binding requirements of the branch from its plan, issue or PR description.
2. Write the diff to a file: `git diff origin/main...HEAD > <scratch>/diff.patch`.
3. Dispatch two `general-purpose` subagents as reviewers in one message, so that they run in parallel. Set the model of each one explicitly to the most capable model. Give both the same prompt, from the template in the Reviewer prompt section, with the same inputs:
   - The requirements
   - The rubric
   - The diff file
   - The worktree path

   Append the block from the `review-calibration` skill to the prompt. Under that block, BLOCKING means a Critical or Important finding, and the "Low confidence" items go to NON-BLOCKING. Never pass the output of one reviewer to the other, and never include your own assessment.
4. When both reviewers return `PASS`, dual review is done. Record the result in the PR body, for example "dual review: pass, round N". Otherwise, merge the two lists of blocking issues and remove the duplicates. Treat every issue that either reviewer raised as real, unless you can show from the code that the issue is wrong. When you reject an issue, give the reason in the PR body. When one reviewer misses an issue that the other reviewer found, that missed issue is the case dual review exists to catch, not a tie.
5. Fix only the flagged issues, with the instruction "fix only these issues; no refactors, no unrequested changes". Then run `./pytest.sh --check-coverage` again. When a fix needs a test to change, or a test to be added or removed, get the user's approval first (see "Test policy" in CLAUDE.md).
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
{DOMAIN_RUBRIC_WORD_FOR_WORD_AND_BRANCH_REQUIREMENTS}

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
- A change that makes users rebuild, re-index, re-pack or edit their
  configuration has `!` in the PR title and a `BREAKING CHANGE:` footer that
  says what to do.
- Every statement in CLAUDE.md, README.md and `docs/` that the change makes
  false is updated.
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
