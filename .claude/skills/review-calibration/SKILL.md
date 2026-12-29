---
name: review-calibration
description: Use when you dispatch any code-review subagent in this repository (the superpowers per-task reviewer, the final whole-branch review, requesting-code-review, a dual-review reviewer) or review a diff yourself. The skill adds an evidence rule for each finding, a section for low-confidence findings, the decided design as context, and the defects that are always findings in this repository.
---

# Review calibration

The main failure of a large language model (LLM) reviewer is a finding with no evidence behind it. Examples are a speculative "consider X", a severity set too high, and a defect that a caller one frame up already prevents. Each one costs a fix round.

The calibration block in this skill asks for evidence on every finding. It adapts ECC's `agents/code-reviewer.md` (MIT license, Affaan Mustafa), by way of the BeepBeep repository. The block adds to the superpowers templates (`task-reviewer-prompt.md`, `requesting-code-review/code-reviewer.md`) and keeps their sections, their severity levels and their "Strengths" section.

The block never tells a reviewer to drop or hide a finding. Superpowers forbids that in `subagent-driven-development/SKILL.md`, under "Do not pre-judge findings", because the controller decides on findings in the review loop. A finding without evidence goes to a separate section, where the controller can still see it.

When you fill a reviewer template, paste the block from the Calibration block section, word for word, at the end of the reviewer's prompt. When you review a diff yourself, apply the same rules to your own findings.

## Calibration block

Paste the following block at the end of the reviewer's prompt:

```text
## Evidence calibration for OpenCrane

This block adds to the review format earlier in this prompt. Keep every
section that the format asks for.

### Evidence for each finding
For every Critical or Important finding, give:
1. The exact file:line and the snippet.
2. The failure: the input or state, and the wrong outcome.
3. Why the existing guards (a caller's validation, a Pydantic model, the
   source policy, a startup check, a test) do not prevent it. Trace at least
   one caller before you call an input unvalidated.

When you believe a finding but cannot give all three, put it under
"### Low confidence", with what you would need to confirm it. Add that
section before your verdict. Do not drop the finding, and do not raise it to
Important. The controller decides on that section.

Fold repeats into one finding ("5 tools lack Y"). Prefer one well-argued
finding over five guesses. If no finding is left, a review with no Critical
or Important findings is a valid and expected result. Approve the change.

### Design decisions in CLAUDE.md
The following are project decisions, not defects. A finding about one of
them must show a concrete failure, not a preference for the alternative:
- Milvus Lite by default, Milvus server optional
- `INVERTED` indexes on scalar columns, because Milvus Lite rejects
  `AUTOINDEX` there
- Member and section lookups that interpolate a sanitized, width-capped ID
  into the filter, because Milvus Lite has no `filter_params`
- Stateless HTTP, and services initialized in the ASGI lifespan
- The embedding settings recorded in the index, and the server refusing to
  start on a mismatch
- `trust_remote_code` only through `resolve_trust_remote_code`
- 100% coverage, and tests run only through `./pytest.sh`
- Version, CHANGELOG and tags owned by release-please

### Always a finding in this repository
Report each of the following as Important or higher, and cite the CLAUDE.md
rule:
- A built-in tool that returns chunks without `resolve_allowed_sources`, or
  that answers a denied ID differently from a missing one.
- A caller-supplied value interpolated into a Milvus filter without the
  existing sanitizing and width cap.
- A new built-in tool name missing from `BUILTIN_TOOL_NAMES`.
- `trust_remote_code=True` set anywhere other than through
  `resolve_trust_remote_code`.
- Output to stdout on the stdio server path, or a log line with a token,
  credential or caller identity.
- A search or lookup failure that returns empty results instead of an error,
  or a health check that passes while search fails.
- Different text for the same chunk in embeddings, BM25 and the reranker.
- A change that forces users to embed or index again without `!` in the PR
  title and a `BREAKING CHANGE:` footer.
- A GitHub Action not pinned to a full commit SHA with its tag as a comment.
- A hand-edited version in `pyproject.toml`, `CHANGELOG.md`, a tag, or
  `.release-please-manifest.json`.
- A test that reads or writes `.opencrane/` or another production path
  instead of a temp directory.
- A test changed, added or removed without the user's approval recorded in
  the PR.
```
