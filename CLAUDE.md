# OpenCrane

A standalone, extensible RAG/MCP pipeline for building AI-powered documentation search. Fetch docs from GitHub, generate `llms-full.txt` bundles, chunk and embed them, index into Milvus, and serve them through an MCP server, all from one CLI.

## Commit rules

- **NEVER include `Co-Authored-By: Claude` or any AI co-author attribution in commit messages.** This applies to all commits, with no exceptions.
- Keep commit messages concise: `type: short description` (for example, `feat: add custom walker support`, `fix: token count for empty files`)
- Types: `feat`, `fix`, `docs`, `test`, `ci`, `chore`, `refactor`

## Pull request descriptions

Keep the description short and to the point:

- Open with one or two sentences on what changes and why.
- List the user-facing changes as a few short bullets. No section per file, no restating the diff.
- Do not write about tests: no test plan, no test counts, no coverage numbers. CI shows them. The one exception is the approval that the test policy requires. Say in one line that the user approved the added, changed or removed tests, and name each expectation that changed.
- State the result of the dual review in one line, for example "Dual review: pass, round 2".
- When the retrieval scores change, put the scores before and after the change in the collapsed block.
- Put long detail, such as measurements, examples or migration steps, inside a collapsed `<details><summary>…</summary>` block.
- A breaking change ends the body with a `BREAKING CHANGE:` footer of a few sentences. The repo squash-merges, so release-please reads the PR title and body.
- A change that makes users embed, index or pack again, or edit their configuration, is a breaking change. This also applies when the next `embed` or `index` run rebuilds everything without a configuration change, because searches fail during the rebuild. Put `!` in the PR title and say in the footer what to do.

## Before you open a pull request

These rules apply to every contributor, with or without the skills in `.claude/skills/`:

1. Run `./pytest.sh --check-coverage`.
2. Run `scripts/eval-gate.sh` when the change touches `opencrane/`, `pyproject.toml` or the gate itself. CI runs the same script and fails when a score is below its minimum.
3. Review the whole diff with `/code-review`. Check every caller of the code you changed, and fix or answer each finding. After a fix, repeat the first two steps.
4. Run the `dual-review` skill on every code change. A change to only documentation or only tests does not need it.

After you open the PR, wait for CI. Do not start another PR on top of one that fails.

## GitHub Actions conventions

**Always pin GitHub Actions to full commit SHA, not tags or versions.**

```yaml
# Correct:
uses: actions/checkout@de0fac2e4500dabe0009e67214ff5f5447ce83dd # v6.0.2

# Incorrect:
uses: actions/checkout@v6
uses: actions/checkout@v6.0.2
```

Always include the version tag as a comment for reference.

## Project structure

```text
opencrane/                  # Main Python package
├── cli.py                  # Click CLI entry point
├── add_source.py           # Source addition logic (GitHub repos + llms.txt files)
├── config.py               # OpenCraneConfig base class (extension points)
├── templates.py            # Files that `opencrane init` and `opencrane pack` write
├── container_env.py        # Embedding settings for the generated container image build
├── pack.py                 # `opencrane pack`: builds a uvx-installable MCP server package
├── evaluate.py             # `opencrane eval`: scores retrieval against labeled questions
├── visualize.py            # `opencrane visualize`: embedding-placement HTML (needs viz extras)
├── fences/                 # Fence type configuration API
├── mcp/                    # MCP server (stdio + HTTP transport)
│   ├── server.py           # Stdio MCP server and the tool implementations
│   ├── http_server.py      # HTTP transport for Docker
│   ├── init_vector_db.py   # `opencrane index`
│   ├── extra_tools.py      # ExtraTool API for project-defined MCP tools
│   ├── skills.py           # Project skills through the MCP Skills extension
│   ├── schema_viewer.py    # Experimental `show_schema` MCP App (page in schema_viewer.html)
│   ├── auth/               # HTTP authentication and source authorization
│   └── services/           # Milvus client, embeddings, BM25 search, reranker
├── rag/                    # RAG pipeline modules
│   ├── fetch_docs.py       # GitHub repo fetching
│   ├── generate_llms_txt.py # llms-full.txt generation with fence handlers
│   ├── chunker.py          # Chunking orchestrator, page URLs, prose navigation
│   ├── generate_embeddings.py
│   └── services/           # Chunking strategies, YAML tree walkers, llms.txt index
├── shared/                 # Shared utilities, runtime Config, Pydantic models
│   ├── models/             # Chunk, VectorChunk, EmbeddingsFile, File, Repository
│   └── utils/              # Token counter, embedding prompts, git helpers, URL parsing
└── walkers/                # Public walker API re-exports
tests/
├── unit/                   # Fast, mocked tests (no Milvus)
├── integration/            # Requires Milvus Lite
├── fixtures/               # Test data (markdown, YAML)
└── conftest.py             # Session fixtures, temp dirs
docs/                       # User documentation
scripts/worktree.sh         # Per-topic git worktrees
scripts/eval-gate.sh        # Retrieval gate that CI runs, on tests/fixtures/eval/
```

## Tech stack

- **Python >= 3.11** (uses modern type hints)
- **CLI**: Click
- **Validation**: Pydantic v2
- **Chunking**: custom strategies and YAML tree walkers (Docling only for non-`.txt` input, so the `chunk` step's `llms-full.txt` bypasses it)
- **Embeddings**: sentence-transformers (default: `nomic-ai/nomic-embed-text-v1.5`)
- **Vector DB**: Milvus (Lite mode by default, server mode optional)
- **Search**: hybrid of cosine similarity and BM25 (configurable alpha blend)
- **MCP**: stdio and HTTP transports
- **Tokens**: tiktoken (cl100k_base encoding)

## Pipeline

```text
add → fetch → llms → chunk → embed → index → serve
```

- `opencrane add`: interactively add GitHub repos or pre-existing llms.txt files as sources
- `opencrane init`: scaffolds project and offers interactive source addition (same as `add`)
- Each step is independently callable from the CLI (`opencrane <step>`) or through `opencrane build` for the full pipeline
- `build` stops gracefully after `llms` when no `llms-full.txt` was generated (suggests `opencrane add`)
- The `llms` step combines pre-existing llms-full.txt files even when `config.yaml` is empty
- The `llms` step also writes a companion `llms.txt` index next to the combined `llms-full.txt`; the `chunk` step reads both to assign each chunk its specific page `source_url`

## Development

### Running tests

**All tests must be run with `./pytest.sh` and not directly with `pytest` or `python -m pytest`.** This is mandatory because `./pytest.sh` sets PYTHONPATH to the project root. As a result, `opencrane` imports resolve to the source tree. `from mcp import ...` resolves to the pip-installed MCP SDK, not to `opencrane/mcp/`.

```bash
./pytest.sh                              # All tests, unit and integration
./pytest.sh --check-coverage             # With 100% coverage enforcement
./pytest.sh tests/unit/                  # Unit tests only
./pytest.sh tests/integration/           # Integration tests (needs Milvus Lite)
```

- **100% code coverage is enforced**: `./pytest.sh --check-coverage` fails below 100%
- Test markers: `tests/integration/conftest.py` adds the `integration` marker to every test in `tests/integration/`, so new files need no marker. Select unit tests by path (`tests/unit/`), because not every unit test has the `unit` marker
- `./pytest.sh` with no arguments runs both unit and integration tests

### Test policy

- **NEVER modify, add, or remove tests without explicit user confirmation.** Tests represent the specification of expected behavior. Changing them without approval means changing requirements.
- If tests fail during implementation, report failures to the user and request permission before making changes.
- **Test isolation is mandatory**: tests must never touch production files or directories. Always use temp directories and fixture copies. No hardcoded production paths in tests or fixtures.
- Place reusable test assets under `tests/fixtures/`.

### Debugging

`LOG_LEVEL=DEBUG` turns on debug logging for every command, for example `LOG_LEVEL=DEBUG opencrane chunk`. The log goes to stderr, never to stdout.

### Installing for development

```bash
pip install -e ".[dev]"
```

## Extension points

Subclass `OpenCraneConfig` in `.opencrane/extensions.py` to customize:

1. **`fence_types`**: custom fence block handlers for llms-full.txt generation
   **`markdown_preprocessors`**: callables `(content, file_path, project_name) -> str` that the `llms` step runs in order on the body of every Markdown file, after the frontmatter is read and before images and links are handled. Which extensions count as Markdown is the `markdown_extensions` key in `.opencrane/config.yaml` (default `[".md"]`)
2. **`chunking_strategies`**: custom chunking strategies (first match wins). A strategy can set `block_tags` (content block tags it owns, such as `("Tabs",)`), call `chunk_text` to chunk text from inside its block through all strategies, and declare `metadata_keys` (prose metadata keys it adds, with descriptions that `get_metadata_schema` lists)
3. **`yaml_tree_walkers`**: custom YAML tree walkers for structured docs (K8s CRD, OpenAPI, AsyncAPI, JSON Schema built-in). In `YamlChunkingStrategy`, a project walker that also accepts an AsyncAPI document wins over the built-in one, wherever it is listed. `search_docs` keeps the `Metadata:` block for `asyncapi_spec`, and the chunk model does not check `asyncapi_spec` metadata, because the docs used that chunk type in their custom walker example
4. **`section_anchor_for`**, **`section_clause_for`**, **`prose_navigation`**: section anchor slug, clause ID and prose navigation metadata on chunks. `section_anchor_style` and `section_clause_pattern` can also be set as keys in `.opencrane/config.yaml`
5. **`middleware`, `token_verifier`, `auth_provider`**: authentication and authorization hooks for the HTTP transport, see `docs/auth.md`
6. **`extra_tools`**: custom MCP tools (`ExtraTool`) served on both transports. An extra tool cannot reuse a built-in tool name, so add every new built-in tool, with its display title, to `BUILTIN_TOOL_TITLES` in `mcp/server.py`. OpenCrane does not filter extra tool output
7. **`reranker`**: optional `search_docs` reranker, `(query, candidates) -> list[dict]`

Config is auto-discovered from the file that the `extensions` key in `.opencrane/config.yaml` names, for example `extensions: extensions.py`. The class in that file must be named `Config`. The `opencrane init` template ships the key commented out. Config can also be set with `--config` / `OPENCRANE_CONFIG` env var.

## Key design decisions

- **Strategy Pattern** for chunking: extensible without modifying core
- **Milvus Lite by default**: no Docker needed. Lite 3 stores the DB as a directory at the `.db` path and cannot open a Lite 2 file. `MilvusService` then raises an error that says to delete the file and rerun `index`. Lite 3 does not keep a collection loaded across processes, so the server loads it on connect. Lite connections turn gRPC keepalive off (`LITE_GRPC_OPTIONS`), because the Lite server answers pymilvus pings with a "too many pings" GOAWAY
- **Service init**: the stdio server loads the embedding model and the other services on first use for fast startup. At startup it only reads the index's embedding settings: it skips that when the Milvus Lite directory does not exist (so it never creates it) and gives a Milvus server `_STARTUP_CONNECT_TIMEOUT` seconds. The HTTP server initializes its services in the ASGI app lifespan, in both single- and multi-endpoint mode, because the endpoints share the services and the SDK runs its own lifespan once per endpoint. `/health` is therefore ready without an MCP request, and a lifespan failure exits the process non-zero. Any other init failure leaves the services not ready, and a background task from the lifespan retries `init_services` every `_INIT_RETRY_SECONDS`
- **MCP SDK v2, low-level `Server` on both transports**: `create_mcp_server` in `mcp/server.py` builds the server for stdio and for each HTTP endpoint (`_McpEndpoint`). The SDK answers a handler exception with a protocol error that hides the message, so `on_call_tool` catches it and returns `is_error`. The SDK does not check arguments against the input schema: the stdio server does it itself, and HTTP does not. The low-level `streamable_http_app` leaves an endpoint open when it gets an `auth_server_provider` without a `token_verifier`, so `_McpEndpoint` passes `ProviderTokenVerifier` and refuses to start when auth has no verifier. `tools/list` sends `cacheScope: private`, because the list differs per caller. The minor version is pinned, because parts of the 2.x API are provisional
- **Structured search results**: `search_docs` returns `structuredContent` in the `SEARCH_OUTPUT_SCHEMA` format next to the text. Both come from the same filtered results. A handler returns `StructuredContent` or `ToolFailure`, which are lists of content blocks, and `to_tool_result` builds the protocol result. A tool with an `output_schema` must return structured content or an error, because the SDK client rejects anything else
- **Stdio servers copy a Milvus Lite index**: Milvus Lite 3 locks the database directory for one process, and every MCP client starts its own stdio server. `mcp/services/index_copy.py` copies the index to a temporary directory on the first connect. It holds a shared lock during the copy, so it never copies an index that `index` is writing. A lock on the `OWNER` file marks a copy in use, and the next server deletes copies whose process was killed. The HTTP server and `eval` open the original, and so does a stdio server on Windows, which has no `flock`. A copy that cannot be opened, or that has no collection, is deleted and not cached, so the next call copies again. Without an index, a stdio server lists only the tools that need no chunk type, and a search fails with a hint to run `index`. It never opens the original path, because Milvus Lite would create an empty database there and lock it. `main()` resets `_copy_lite_index` when it ends, because an HTTP app in the same process must open the original
- **Token-based YAML splitting**: recursive split when chunks exceed 800 tokens
- **Hybrid search scoring**: `HYBRID_ALPHA * vector + (1 - HYBRID_ALPHA) * BM25` over min-max normalized semantic and keyword scores (default 0.6), or weighted RRF with `HYBRID_FUSION=rrf` (`HYBRID_RRF_K`, alpha 0.5 = classic RRF). `HYBRID_CANDIDATE_POOL` widens each search before fusion. Score-0 keyword hits are dropped before fusion, and ties break by `chunk_id`. The `alpha` schema is built from config, so agents see the real default and, under `rrf`, that scores are rank-only
- **Similarity cutoff judges the query, not each result**: `SEMANTIC_MIN_SCORE` (unset = off) compares the best raw cosine score of the semantic arm, because fused scores are relative to the other candidates and keyword-only hits have no cosine score. Below it, `rank_chunks` returns nothing, unless `matches_every_term` finds a top keyword hit with every query term, which keeps exact identifiers and, for a CRD chunk, a search for its full `breadcrumb_path`. The scale differs per embedding model, so there is no default value. Empty semantic results never trigger the cutoff. The health probe skips it
- **Encoder settings from env**: `EMBEDDING_DTYPE`, `EMBEDDING_DEVICE`, `EMBEDDING_BATCH_SIZE`, `EMBEDDING_MAX_SEQ_LENGTH` in `shared/config.py`, validated at `Config()` time with errors that name the variable. `EMBEDDING_TRUST_REMOTE_CODE` / `RERANKER_TRUST_REMOTE_CODE` default to auto: `resolve_trust_remote_code` trusts only `REMOTE_CODE_MODEL_PREFIXES` (Nomic), so naming an arbitrary model never runs its code unless opted in. `embed`, `serve` and `visualize` all load through it. A load error that mentions remote code, with trust off, is re-raised with a hint to set the trust variable (`remote_code_error`). The dtype kwarg is `dtype` on transformers >= 4.56, `torch_dtype` before. Nomic's remote code drops that kwarg, so `cast_to_dtype` also casts the loaded model and the load log reports the dtype of its first parameter
- **Asymmetric embedding prompts**: `shared/utils/embedding_prompts.py` prepends the document prompt to chunks and applies the query prompt to vector queries, `visualize` included. Each prompt resolves as: env var when set (empty = no prompt, so config keeps unset as `None`), then the model's non-empty `prompts`, then `KNOWN_MODEL_PROMPTS` (nomic and e5 models that need prompts but don't ship them), then empty. BM25 gets the raw query. `embeddings.json` records the model, the effective document and query prompts and the chunks file hash, so `embed` skips an unchanged run. `embed` uses `EMBEDDING_MODEL` when set, else the model `embeddings.json` records, else the default, the same way `serve` follows the index; a set model that differs from the recorded one re-embeds. The skip check resolves the prompt without loading the model by reading `config_sentence_transformers.json` from a local dir or the HF cache. A skipped run still writes the current effective query prompt (temp file plus `os.replace`), because it does not change the vectors. A file without `query_prompt` (0.33) gets `EMBEDDING_QUERY_PROMPT` or `""` instead, the same rule `index` records, so the model default applies only after a real re-embed
- **Index records its embedding settings**: `index` stores model, document prompt, query prompt and dim as JSON in the collection schema `description` and in the `opencrane_embedding` collection property. Milvus Lite 3 drops the description and keeps properties. An index from an older release has only the description, so reads try the description first. `index` rebuilds a populated collection whose recorded settings differ from the embeddings file; a collection without them is kept with a warning. `index` reads the embeddings file through the mock backend, so it never loads the model. An embeddings file without `query_prompt` (0.33 and older) records `EMBEDDING_QUERY_PROMPT` or `""`, the rule those versions served with. The server resolves `EMBEDDING_MODEL` / `EMBEDDING_QUERY_PROMPT` in `mcp/services/embedding_settings.py`: unset env (or empty `EMBEDDING_MODEL`) uses the index value. A collection with no recorded settings (`None`), and the query prompt of one that records a document prompt but no query prompt, keep the 0.33 rule: env value or no prompt (source `legacy`). With no collection to read yet (`{}`), the model falls back to `EMBEDDING_MODEL` or its default and the prompts to `resolve_prompt`. A different env value, an explicit empty query prompt included, raises `EmbeddingSettingsMismatch`, which stops both transports at startup; the error points at stale compose files when the env query prompt is `""`. `server.get_embedding_settings` caches only settings read from the index (`embedding_metadata(raise_on_error=True)`), so a server started before `index` re-reads it and swaps in the indexed model. `health` reports each value and its source (`env`, `index`, `default`, `legacy`)
- **Search reads the path of a tree walker chunk**: the name of an operation, channel or schema is a map key outside the chunk's dict or list content, so `shared/utils/search_text.py` puts `breadcrumb_path` above the text that is embedded, BM25-indexed and reranked. The stored content stays the same. `embeddings.json` and the collection record this as `text_format`, so `embed` and `index` rebuild once after an upgrade from 0.43 or earlier. The path of a CRD chunk is `<crd_kind>: <crd_property_path> (<words of the field name>)`, for example `Lantern: spec.wickLength (wick length)`. The kind separates CRDs that share a schema. The full `breadcrumb_path` starts with the same `spec.versions[0].schema...` for every field, and with the kind in front it lowered the rank of a field when the query did not name the CRD. That is format 5, so `embed` and `index` rebuild documentation with CRDs once after an upgrade from 0.46 or earlier. A text chunk that starts without a heading, such as a YAML example or the text after a code block or a list, gets `breadcrumb_path` above its text too. A chunk that starts with its own heading does not, because the repeated heading lowers the retrieval gate scores. That is format 4, with a rebuild after an upgrade from 0.45 or earlier. A corpus keeps the oldest format that gives its text, so a corpus without such chunks keeps format 1 and rebuilds nothing. Bump the format when the embedded text changes again
- **Opt-in identifier-aware BM25 tokenizer**: `BM25_TOKENIZER=identifier` (default `simple`) emits each `.`/`-`/`_`-joined compound (`5.4.1`, `gtp-u`) plus its de-duplicated parts, so exact identifiers outrank scattered fragments while part queries still match. Resolved once per `KeywordSearchService` so documents and queries always share it. No stopword list: BM25 IDF already discounts common words
- **Optional reranker, off by default**: after fusion, it reorders `RERANK_DEPTH` candidates (default 50, at least `limit`, capped at 16384, the Milvus server topk limit). `OpenCraneConfig.reranker` overrides the built-in CrossEncoder from `RERANKER_MODEL`. A failed model load is retried after `_LOAD_RETRY_SECONDS`. A failing reranker falls back to the unreranked order, and the health probe skips it
- **Content blocks, no component names in core**: `utils/blocks.py` finds the blocks of the tags that strategies declare in `block_tags`. Both page splitters and small unsplit files keep each block whole as one `TextItem` with `block_tag`, page-level YAML extraction skips it, and its headings do not change the heading ancestry after it. `FileProcessor` routes it to the declaring strategy wherever that strategy is listed, and a duplicate tag fails at startup. Each `TextItem` carries a `chunk_text` callable that splits text, extracts YAML and runs the strategies one level deeper, up to `MAX_BLOCK_NESTING` (8). A block opens only at column 0, ends at a page marker when unclosed, and ignores tags in inline code. Chunks from blocks get `_in_block`, `_anchor_heading` (section anchor = heading above the outermost block) and a `_block_part` per `chunk_text` call, so `_annotate_prose_navigation` restores the heading stack after the block and between parts. Headings of a part that yields no chunk ride on the next chunk's `_preceding_headings`. Prose metadata accepts `BUILTIN_PROSE_METADATA_KEYS` plus keys registered from `metadata_keys`, and `FileProcessor` rejects an undeclared prose key a strategy adds. `DetailsChunkingStrategy` (GitHub `<details>`) is the only built-in block strategy: its `<summary>` becomes a heading and `details_summary` metadata
- **Prose chunks split at heading boundaries**: preserves complete sections for semantic coherence. The `PROSE_*` variables in `docs/chunking.md` change the split
- **MCP lookups are vector-DB-backed**: semantic search and the lookup tools read from Milvus. Chunk lookups use the primary key. Member and section lookups use the `list_id`, `table_id`, `clause_id`, and `parent_chunk_id` scalar columns. These columns have `INVERTED` indexes, because Milvus Lite rejects `AUTOINDEX` on scalar fields, so lookups don't scan all documents. The only in-memory copy is the BM25 index for keyword and hybrid search, built from `chunks.json`. Member queries interpolate a sanitized, width-capped ID into the filter, because Milvus Lite has no `filter_params` templating. `index` writes these IDs to their own columns. A new column is a schema change, so the next `index` run drops and rebuilds a collection that an older version built. Every built-in tool that returns chunks applies the source policy through `resolve_allowed_sources`, and an ID from a source outside the policy gets the same answer as a missing ID
- **A Milvus error is never an empty result**: `MilvusService.search` and the lookups log and raise it, so the agent gets an `isError` result instead of "No results found.". Hybrid search does not fall back to BM25 alone, because the caller could not tell that the results are worse; `keyword` mode needs no Milvus. A failed read of the chunk types is not cached, so tools are not hidden until a restart over stdio. The health probe searches without the source policy and discards the results
- **Tool failures are marked, not raised**: a built-in handler returns `_failure(text)` (a `ToolFailure` list), and `to_tool_result` turns it into an `isError` result. `create_mcp_server` also turns a raised exception into such a result, with only the exception message as text. Not-found answers stay normal results. `SERVER_INSTRUCTIONS` goes to every client before any source policy applies, so it must not name sources
- **Source names are private to the callers who may read them**: `tools/list` names only the caller's sources (`_caller_source_keys`, `[]` when the decision raises). HTTP rebuilds `search_docs` per request in `_McpEndpoint`, within the endpoint's `_advertised_source_keys` limit. When the caller's policy hides a configured source (`_policy_hides_sources`), an empty search answers `No results.` plus `ACCESS_RESTRICTED_NOTE` and the endpoint's `access_hint`, and a dropped requested name or a lookup miss gets the note as an extra content block, so a denied name and a missing one get the same answer. A single-block `auth` key (`access_hint` included) next to a named endpoint fails startup
- **Project skills are an allow-list of instructions**: `mcp/skills.py` serves `.opencrane/skills/<name>/` only when the `skills` key in config.yaml lists the name. It rejects scripts, inline commands, nested skills and unknown frontmatter fields at startup, because a served skill gives instructions to every connected agent. An endpoint that accepts anonymous callers serves none unless its `auth` entry names them. The catalog is built per request, so a skill whose `sources` the caller may not read gets the same answer as a missing one. `opencrane pack` validates the listed skills with the same loader and writes only the files that the loader accepted. It leaves out a skill with `sources`, because a package has no source policy. The packed launcher always sets `OPENCRANE_SKILLS_DIR`, even without skills, so a packed server never serves the skills of the project in the user's working directory. There is no built-in skill, because `SERVER_INSTRUCTIONS` already teaches the search workflow to every client
- **Schema viewer is an opt-in MCP App**: `SCHEMA_VIEWER=true` adds `show_schema` and the page `ui://opencrane/schema-viewer.html` on both transports. The index holds no whole schema, so `mcp/schema_viewer.py` builds the document of one chunk from the `crd_property_path` and `breadcrumb_path` metadata of its chunks. A walker gives an object that it splits no chunk of its own, so the viewer marks it with `x-opencrane-split`. The tool name is not in `BUILTIN_TOOL_NAMES`: `load_extra_tools` reserves it only while the viewer is on. The page has no dependencies and no build step, and sets schema text only as text, because the text comes from fetched documentation. The SDK accepts one `apply_extensions` call per server, so `add_skills` registers the viewer page too
- **Container image cannot drift from the embeddings**: the `settings` stage of the generated Dockerfile runs `python -m opencrane.container_env`, which reads the build args through `Config` and the top-level fields of `embeddings.json` in any key order. It skips the `embeddings` list without decoding it, and a file it cannot parse fails the build with its own error. The Dockerfile installs `opencrane>=` the version that rendered it, so a cached deps layer cannot hold a release without `container_env`. It writes `/build/image.env` with the recorded model, the trust flags from `resolve_trust_remote_code`, and `EMBEDDING_QUERY_PROMPT`, `EMBEDDING_DTYPE` and `EMBEDDING_DEVICE` only when the build sets them. An `EMBEDDING_MODEL` or `EMBEDDING_QUERY_PROMPT` build arg that differs from `embeddings.json` fails the build, because the server would refuse to start against the index. The model download, `opencrane index`, and the runtime entrypoint source that file. Each line sets its variable only when it is unset, so `docker run -e` still wins. An unset query prompt stays unset, so the server uses the value that the index records
- **Vector size follows the embedding model**: `index` sizes the `embedding` field from the embeddings file and rebuilds a collection of another size. `MilvusService.search` raises on a wrong-size query vector instead of returning empty results
- **`eval` scores the served ranking**: `rank_chunks` in `mcp/server.py` ranks and groups the results, `_search_documentation_impl` applies the source policy and formats the text, and `evaluate.py` calls `rank_chunks` directly, without the policy. `eval` passes `raise_on_error=True`, because a served search hides reranker errors, which would change the scores. It runs one search per k, because hybrid min-max scores depend on the candidates that the limit fetches. One process measures one index: the server caches its services, and peak RSS never goes down, so a comparison reads an earlier `--json` report (`--baseline`). Bump `REPORT_VERSION` when a report field changes meaning. Questions in this public repository are invented, never from real users
- **Prose navigation metadata**: `_annotate_prose_navigation` in `rag/chunker.py` adds `heading_path`, `clause_id`, `parent_chunk_id`, `position`, and `prev_chunk_id`/`next_chunk_id` to prose chunks, one page at a time (a new `source_url` or page-title H1 starts a page). `get_section` reads the indexed `clause_id`/`parent_chunk_id` columns, which upgrade like `list_id`/`table_id`. The server lists the tool only when an indexed prose chunk has `position`
- **Per-page `source_url` from the companion `llms.txt`**: `llms-full.txt` page headings carry no URLs. Only a file that the built-in `inline_file` fence handler inlines starts with a `### {source_url}` heading. The `chunk` step recovers each chunk's page URL by joining the clean content to the standard `llms.txt` index, matched positionally per source and validated by H1 title. External `llmstxt` sources contribute their fetched companion `llms.txt` (real per-page URLs) or a synthesized index from their `docs_url`

## CI/CD

- **test-coverage.yml**: runs on PRs to main, enforces 100% coverage, then runs `scripts/eval-gate.sh`, which fails when a retrieval score drops below its minimum. `.claude/hooks/pr-guard.sh` blocks `gh pr create` in Claude Code until the gate and the dual review passed on the committed code
- **release-please.yml**: on push to `main`, maintains a release PR that computes the next version from conventional commits, writes `CHANGELOG.md` and bumps `pyproject.toml`. Merging it tags and creates the GitHub release. Never hand-edit the version, changelog or tags, because release-please owns them and `.release-please-manifest.json` tracks the current version. `bump-minor-pre-major` is on, so before 1.0 a breaking change bumps the minor version, not to 1.0.0
- **publish-pypi.yml**: publishes to PyPI on GitHub release (trusted publisher, OIDC). Also runnable manually with a tag input, needed because a release created with the default GITHUB_TOKEN cannot trigger another workflow; setting a `RELEASE_PLEASE_TOKEN` PAT removes that step
- Actions pinned by SHA with tag comments
- CI installs `pip install -e '.[dev]'`: `pyproject.toml` is the single source of dependency truth, and the `dev` extra pulls the pipeline, viz and auth deps the full suite needs. It gates on 100% coverage through `./pytest.sh --check-coverage`

## Default paths

All outputs go to `.opencrane/` directory:
- `.opencrane/sources/`: fetched documentation source files
- `.opencrane/llmstxt/`: generated `llms-full.txt` bundles plus a companion `llms.txt` index (page title → page URL) written next to the combined `llms-full.txt`
- `.opencrane/chunks.json`: chunked documents
- `.opencrane/embeddings.json`: embedding vectors
- `.opencrane/config.yaml`: source mapping and project configuration
- `.opencrane/milvus.db`: Milvus Lite database (a directory)

## Documentation maintenance

When updating documentation, avoid including specific counts or numbers that will quickly become outdated (for example, "992 chunks", "349 files"). Describe capabilities and structure without hardcoded metrics.
