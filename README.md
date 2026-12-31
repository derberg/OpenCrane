<img src="assets/logo.png" alt="OpenCrane logo" width="25%">

# OpenCrane

OpenCrane is a standalone, extensible pipeline for AI-powered documentation search, based on retrieval-augmented generation (RAG) and the Model Context Protocol (MCP). With its command-line interface (CLI), you can do the following:

- Fetch documentation from GitHub.
- Generate `llms-full.txt` bundles.
- Chunk and embed the bundles.
- Index the embeddings into Milvus.
- Serve the index through an MCP server.

## Table of contents

This README covers the following topics:

- [Features](#features)
- [Quick start](#quick-start)
- [Installation](#installation)
- [Usage](#usage)
  - [CLI](#cli)
    - [init](#create-a-project-with-opencrane-init)
    - [add](#add-documentation-sources-with-opencrane-add)
    - [build](#run-the-full-pipeline-with-opencrane-build)
    - [fetch](#fetch-documentation-from-github-with-opencrane-fetch)
    - [llms](#generate-llms-fulltxt-bundles-with-opencrane-llms)
    - [tokens](#count-tokens-with-opencrane-tokens)
    - [chunk](#chunk-the-documentation-with-opencrane-chunk)
    - [embed](#generate-embeddings-with-opencrane-embed)
    - [index](#index-the-embeddings-in-milvus-with-opencrane-index)
    - [eval](#measure-the-search-quality-with-opencrane-eval)
    - [serve](#start-the-mcp-server-with-opencrane-serve)
    - [pack](#package-the-server-with-opencrane-pack)
    - [inspect](#open-the-mcp-inspector-with-opencrane-inspect)
    - [visualize](#compare-a-paragraph-with-the-indexed-documentation-with-opencrane-visualize)
  - [Health endpoint](#health-endpoint)
  - [Default file and directory names](#default-file-and-directory-names)
  - [Environment variables](#environment-variables)
  - [Source mapping file](#source-mapping-file)
- [Extend OpenCrane](#extend-opencrane)
  - [Extension points](#extension-points)
  - [Section anchors](#section-anchors)
  - [Section navigation and clause IDs](#section-navigation-and-clause-ids)
  - [Built-in fence types](#built-in-fence-types)
  - [Built-in YAML tree walkers](#built-in-yaml-tree-walkers)
  - [Write a custom fence type](#write-a-custom-fence-type)
  - [Preprocess Markdown files](#preprocess-markdown-files)
  - [Write a custom YAML tree walker](#write-a-custom-yaml-tree-walker)
  - [Add custom MCP tools](#add-custom-mcp-tools)
  - [Serve skills to agents](#serve-skills-to-agents)
- [Authentication and authorization](#authentication-and-authorization)
- [Development](#development)
- [Credits](#credits)
- [License](#license)

## Features

OpenCrane provides the following features:

- Flexible RAG pipeline: OpenCrane runs the full flow, or only the steps you need. The full flow is fetch → generate `llms-full.txt` → chunk → embed → index → serve.
- MCP server: the server exposes search tools that any MCP-compatible client can use, for example Claude or Cursor.
- Extensibility: an `OpenCraneConfig` subclass adds your own code at the [extension points](#extension-points), for example a custom chunking strategy. Built-in [fence types](#built-in-fence-types) insert the content of API and schema files, for example OpenAPI specs, into the documentation bundle.
- Section anchors: each chunk records a `section_anchor`, so citations link to the exact section of a page (`{source_url}#{section_anchor}`). Section anchors are on by default. Each project can choose the anchor style or override the anchors.
- Skills: the server can also deliver the [skills of your project](#serve-skills-to-agents) to agents.
- Command-line interface: every pipeline step is a subcommand. The CLI works in continuous integration and continuous delivery (CI/CD) pipelines and in projects that don't use Python.

## Quick start

To create a project without installing OpenCrane, run the following command:

```bash
uvx opencrane init
```

The command creates the `.opencrane/` directory with the project configuration and the container files. It then prompts you to add documentation sources.

To build and serve the index, complete the following steps:

1. Install OpenCrane with the `pipeline` extra, as described in [Installation](#installation).
2. Set the `GITHUB_TOKEN` environment variable to a GitHub API token. The fetch step of `opencrane build` fails without it, even when no source is a GitHub repository.
3. Run `opencrane build`.
4. Run `opencrane serve`.

The MCP server starts and prints the commands that add it to common MCP clients.

## Installation

OpenCrane requires Python 3.11 or later. The base package runs the MCP server on an index that is already built. To install only the base package, run the following command:

```bash
pip install opencrane
```

To build an index, install the `pipeline` extra. The following commands need it:

- `build`
- `fetch`
- `llms`
- `chunk`
- `tokens`

To install the `pipeline` extra, run one of the following commands:

```bash
# with pip
pip install 'opencrane[pipeline]'

# with uv
uv pip install 'opencrane[pipeline]'
```

To run a command with the `pipeline` extra without installing OpenCrane, use `uvx`:

```bash
uvx --from 'opencrane[pipeline]' opencrane {COMMAND}
```

## Usage

This section is the reference for the OpenCrane CLI and its configuration.

### CLI

Each pipeline step and each project task has its own `opencrane` command. Commands that show `[--config {MODULE}:{CLASS}]` in their usage line accept the `--config` flag, which loads a custom `OpenCraneConfig` subclass. The flag takes one of the following values:

- A module and a class name, for example `myproject.config:MyConfig`. Python must be able to import the module, for example from an installed package or a directory in `PYTHONPATH`.
- The path to a Python file that defines a class named `Config`. If the file does not exist, OpenCrane uses the base configuration and reports no error.

The `OPENCRANE_CONFIG` environment variable takes the same values. Without the flag and the variable, OpenCrane loads the file that the `extensions` key in `.opencrane/config.yaml` names.

#### Create a project with `opencrane init`

The `opencrane init` command creates a new project. It has the following syntax:

```bash
opencrane init [--podman] [--force] [--no-add] [--extensions]
```

The command creates the `.opencrane/` directory with the following files:

| Generated file | Description |
|---|---|
| `.opencrane/config.yaml` | Template for the source mapping and the project configuration, with commented examples of a GitHub source and an `llmstxt` source |
| `.opencrane/README.md` | Quick reference for the `.opencrane/` directory |
| `.opencrane/Dockerfile` | Multi-stage build: dependencies → embedding settings from `embeddings.json` and model download → Milvus index → runtime |
| `.opencrane/docker-compose.yml` | Builds and runs the MCP server on port 8000 |
| `.opencrane/extensions.py` | Template for custom Python extensions. The command generates it only with `--extensions`. |

> [!CAUTION]
> `--force` replaces every file that the command generates, except `.opencrane/config.yaml`, with a fresh template. You lose your changes to those files. With `--extensions`, this includes `.opencrane/extensions.py`. Commit or back up those files before you run `opencrane init --force`.

The command accepts the following flags:

| Flag | Description |
|---|---|
| `--podman` | Generates `.opencrane/Containerfile` instead of `.opencrane/Dockerfile`. The generated README uses `podman` commands. |
| `--force` | Overwrites existing generated files. By default, the command skips them. The command never overwrites `.opencrane/config.yaml`. |
| `--no-add` | Skips the interactive prompt to add sources, which is useful in CI or in scripts. The prompt works like [`opencrane add`](#add-documentation-sources-with-opencrane-add). |
| `--extensions` | Generates `.opencrane/extensions.py` for custom Python extensions. A new `.opencrane/config.yaml` then sets `extensions: extensions.py`, so OpenCrane loads the file. |

> [!IMPORTANT]
> The command never changes an existing `.opencrane/config.yaml`. To load `.opencrane/extensions.py` in an existing project without the `--config` flag, add the `extensions: extensions.py` key to `.opencrane/config.yaml`. Name the class in the file `Config`.

#### Add documentation sources with `opencrane add`

The `opencrane add` command adds documentation sources to `.opencrane/config.yaml` interactively. Run `opencrane init` first, because the command needs the `.opencrane/` directory. The command has the following syntax:

```bash
opencrane add
```

For each source, the command asks you to choose one of the following kinds of source:

1. GitHub repository: the command asks for the following values:
   - Repository URL
   - Path to the documentation in the repository
   - Published documentation URL, optional
   - Source name
   - [Git ref to pin](#source-mapping-file), optional

   The next `fetch` step downloads the documentation.
2. Existing `llms.txt` file: the command asks for the following values:
   - Source name
   - URL or local path of the `llms-full.txt` file
   - Published documentation URL, optional

   The next `fetch` step downloads or copies the file into `.opencrane/llmstxt/{NAME}/llms-full.txt`. If a companion `llms.txt` exists next to the file, the fetch copies it too, so each page gets its own source URL.

After each source, the command asks whether to add another source.

#### Run the full pipeline with `opencrane build`

The `opencrane build` command runs all steps in sequence: fetch → llms → chunk → embed → index.

> [!CAUTION]
> The fetch step deletes the fetched files of every auto-discovered source that auto-discovery no longer returns, and removes its entry from the source mapping file. The build never passes `--org`. If `AUTO_DISCOVERY_ORGS` does not list the `ORG_NAME` organization, the fetch step deletes every auto-discovered source of that organization. To keep a source, set `manual: true` on its entry. See [How the fetch removes stale sources](docs/fetching.md#how-the-fetch-removes-stale-sources).

The command has the following syntax:

```bash
opencrane build [--config {MODULE}:{CLASS}] [--sources-dir {PATH}]... [--llmstxt-dir {PATH}]
                [--chunks-file {PATH}] [--embeddings-file {PATH}]
```

The command accepts the following flags:

| Flag | Description |
|---|---|
| `--sources-dir {PATH}` | Source directory to process. Repeat the flag for several directories. Overrides the `AI_DOCS_SOURCES_DIRS` environment variable. |
| `--llmstxt-dir {PATH}` | Output directory for the `llms-full.txt` files, and input directory for the chunk step. Overrides the `AI_DOCS_LLMSTXT_DIR` environment variable. |
| `--chunks-file {PATH}` | Output path for the chunks JSON file, and input path for the embed and index steps. Overrides the `AI_DOCS_CHUNKS_FILE` environment variable. |
| `--embeddings-file {PATH}` | Output path for the embeddings JSON file, and input path for the index step. Overrides the `AI_DOCS_EMBEDDINGS_FILE` environment variable. |

The `llms` step of the build runs without `--force`. For when to run `opencrane llms --force` first, see the `--force` row of [`opencrane llms`](#generate-llms-fulltxt-bundles-with-opencrane-llms).

#### Fetch documentation from GitHub with `opencrane fetch`

The `opencrane fetch` command fetches documentation from GitHub repositories.

> [!CAUTION]
> The command deletes the fetched files of every auto-discovered source that auto-discovery no longer returns, and removes its entry from the source mapping file. To keep a source, set `manual: true` on its entry. See [How the fetch removes stale sources](docs/fetching.md#how-the-fetch-removes-stale-sources).

The command has the following syntax:

```bash
opencrane fetch [--config {MODULE}:{CLASS}] [--org {NAME}] [--source {NAMES}]
```

The command accepts the following flags:

| Flag | Description |
|---|---|
| `--org {NAME}` | GitHub organization to fetch from. The flag also turns on auto-discovery for that organization. Auto-discovery fetches every repository of the organization that has the GitHub topic set in `DOCS_TOPIC` (default `documentation`). Overrides the `ORG_NAME` environment variable. |
| `--source {NAMES}` | Fetches only these sources, by their key under `sources:` in `.opencrane/config.yaml`. Takes one name or a comma-separated list, for example `my-repo,other-repo`. The `--repo` flag is an alias. Overrides the `FETCH_REPO` environment variable. |

For details about fetching, see [Fetch documentation sources](docs/fetching.md).

#### Generate `llms-full.txt` bundles with `opencrane llms`

The `opencrane llms` command writes one `llms-full.txt` file for each source, in `.opencrane/llmstxt/{SOURCE}/`. It also writes a combined `llms-full.txt` bundle of all sources in `.opencrane/llmstxt/`. Next to the bundle, it writes a companion `llms.txt` index that maps each page title to the page URL. For details, see [the `llms-full.txt` generation guide](docs/llms-generation.md).

The command has the following syntax:

```bash
opencrane llms [--config {MODULE}:{CLASS}] [--sources-dir {PATH}]... [--llmstxt-dir {PATH}] [--force]
```

The command accepts the following flags:

| Flag | Description |
|---|---|
| `--sources-dir {PATH}` | Source directory to process. Repeat the flag for several directories. Overrides the `AI_DOCS_SOURCES_DIRS` environment variable. |
| `--llmstxt-dir {PATH}` | Output directory for the `llms-full.txt` files. Overrides the `AI_DOCS_LLMSTXT_DIR` environment variable. |
| `--force` | Regenerates the bundles even when the step detects no changes in the directories passed with `--sources-dir` or set in `AI_DOCS_SOURCES_DIRS`. Without either, the step always regenerates the bundles. Git compares tracked files with the last commit only. Pass `--force` after changes that are already committed, for example after `git pull`. For files that Git ignores, the step compares their content with its last run. See [Process specific directories](docs/llms-generation.md#process-specific-directories). |

#### Count tokens with `opencrane tokens`

The `opencrane tokens` command writes a Markdown report with the number of tokens in each `llms-full.txt` file. Use the report to check how much of a model's context window each bundle takes. The command has the following syntax:

```bash
opencrane tokens [--source-dir {PATH}] [--output-file {PATH}]
```

The command accepts the following flags:

| Flag | Description |
|---|---|
| `--source-dir {PATH}` | Directory with the `llms-full.txt` files to count. Overrides the `TOKEN_SOURCE_DIR` environment variable. |
| `--output-file {PATH}` | Output path for the Markdown report. Overrides the `TOKEN_OUTPUT_FILE` environment variable. |

#### Chunk the documentation with `opencrane chunk`

The `opencrane chunk` command splits the documentation into chunks and writes them to `.opencrane/chunks.json`. It has the following syntax:

```bash
opencrane chunk [--config {MODULE}:{CLASS}] [--llmstxt-dir {PATH}] [--chunks-file {PATH}] [--force]
```

The command reads the combined `llms-full.txt` and its companion `llms.txt` index, and assigns each chunk the `source_url` of its page. For a bundle from an earlier OpenCrane version, which has no index, the command reads the page URLs from the bundle itself.

The command accepts the following flags:

| Flag | Description |
|---|---|
| `--llmstxt-dir {PATH}` | Directory with `llms-full.txt` and its companion `llms.txt`. Overrides the `AI_DOCS_LLMSTXT_DIR` environment variable. |
| `--chunks-file {PATH}` | Output path for the chunks JSON file. Overrides the `AI_DOCS_CHUNKS_FILE` environment variable. |
| `--force` | Has no effect, because the command always regenerates the chunks. |

> [!TIP]
> To learn how to structure Markdown so that its chunks are high quality and easy to retrieve, see the [authoring guide](docs/authoring-guide.md).

#### Generate embeddings with `opencrane embed`

The `opencrane embed` command generates the vector embeddings for the chunks. It has the following syntax:

```bash
opencrane embed [--config {MODULE}:{CLASS}] [--chunks-file {PATH}] [--embeddings-file {PATH}] [--force]
```

The command accepts the following flags:

| Flag | Description |
|---|---|
| `--chunks-file {PATH}` | Input chunks JSON file. Overrides the `AI_DOCS_CHUNKS_FILE` environment variable. |
| `--embeddings-file {PATH}` | Output embeddings JSON file. Overrides the `AI_DOCS_EMBEDDINGS_FILE` environment variable. |
| `--force` | Regenerates the embeddings even when the chunks, the model, the document prompt, and the version of the embedded text are unchanged. A changed query prompt needs no `--force`: a skipped run still writes it to the embeddings file. |

#### Index the embeddings in Milvus with `opencrane index`

The `opencrane index` command loads the chunks and their embeddings into Milvus. By default, it reads them from `.opencrane/chunks.json` and `.opencrane/embeddings.json`.

> [!CAUTION]
> The command deletes and rebuilds the collection in the following cases: the collection has a different vector size, it lacks fields that this OpenCrane version needs, or it records a different embedding model, prompt, or version of the embedded text than the embeddings file. The version differs once after an upgrade from OpenCrane 0.43 or earlier, when your documentation has tree walker chunks, such as OpenAPI operations. It also differs once after an upgrade from 0.45 or earlier, when your documentation has text chunks without a heading, such as YAML examples or the text after a code block or a list. After an upgrade from 0.46 or earlier, it differs once when your documentation has Kubernetes CustomResourceDefinitions (CRDs). Searches fail until the rebuild finishes. First, check that the embeddings come from the model you want to serve.

The command records the embedding model, the document prompt, the query prompt, the vector size, and the version of the embedded text in the collection. The MCP server reads the model and the prompts, so it embeds queries the same way as the indexed chunks. See [Embedding settings in the index](docs/embeddings.md#embedding-settings-in-the-index).

The command has the following syntax:

```bash
opencrane index [--config {MODULE}:{CLASS}] [--chunks-file {PATH}] [--embeddings-file {PATH}]
```

The command accepts the following flags:

| Flag | Description |
|---|---|
| `--chunks-file {PATH}` | Input chunks JSON file. Overrides the `AI_DOCS_CHUNKS_FILE` environment variable. |
| `--embeddings-file {PATH}` | Input embeddings JSON file. Overrides the `AI_DOCS_EMBEDDINGS_FILE` environment variable. |

When the Milvus collection already has rows and records the same embedding settings, the command skips indexing and keeps the existing data. A collection that an earlier OpenCrane version built records no settings. The command keeps it and logs a warning. This also applies to the index step of `opencrane build`, so after a documentation update, the build leaves the old data in Milvus.

To replace the existing data, set `DROP_EXISTING=true`.

> [!CAUTION]
> `DROP_EXISTING=true` deletes the Milvus collection before the command rebuilds it. On a Milvus server that an MCP server already uses, searches fail until the rebuild finishes. Before you run the command, confirm that `MILVUS_COLLECTION` and the connection variables point to the collection that you want to replace. The connection variables are `MILVUS_DB_PATH` in Lite mode, or `MILVUS_HOST` and `MILVUS_PORT` in server mode.

The following command replaces the existing data:

```bash
DROP_EXISTING=true opencrane index
```

#### Measure the search quality with `opencrane eval`

The `opencrane eval` command runs a file of labeled questions against your index and scores the results. Use the scores to choose an embedding model, a reranker, or search settings for your own documentation. The command uses the same ranking as the `search_docs` tool. It searches all sources and does not apply the source policy from [Authentication and authorization](#authentication-and-authorization).

First, write the questions in a YAML file. The following example shows a question with an answer and a question that the documentation does not answer:

```yaml
- query: How do I rotate the signing keys?
  expected: [https://docs.example.com/security/keys]
- query: How do I bake bread?
  expected: []
```

Each question needs both keys. The `expected` key takes one label or a list of labels. The following table lists the types of labels:

| Label | Matches |
|---|---|
| Page URL | Any chunk that has this page as its `source_url` in `chunks.json`. The label stays valid when you chunk the documentation again. |
| Page URL with a section anchor | Any chunk of the section |
| Source file | Any chunk of the `source_file` in `chunks.json` |
| Chunk ID | One chunk |

A file with the `.jsonl` extension holds one JSON object with the same keys on each line.

> [!CAUTION]
> The questions file and the JSON report contain the full text of every question. Questions from real users can contain personal data. Before you commit either file, check the questions.

The command has the following syntax:

```bash
opencrane eval {QUESTIONS_FILE} [--config {MODULE}:{CLASS}] [--mode {MODE}] [--k {NUMBER}] [--json {PATH}] [--baseline {PATH}] [--min {RUN}.{METRIC}={VALUE}]
```

The command accepts the following flags:

| Flag | Description |
|---|---|
| `--mode {MODE}` | Search mode to measure: `semantic`, `keyword`, or `hybrid`. Repeat the flag for more modes. By default, the command measures all modes. |
| `--k {NUMBER}` | Number of results to score recall at. Repeat the flag for more values. The default values are 1, 5, and 10, and the maximum is 50. |
| `--json {PATH}` | Writes the report with the details of each question to a JSON file. With `-`, the command prints the JSON report instead of the text report. |
| `--baseline {PATH}` | Compares the scores with an earlier `--json` report. Both runs need the same questions and the same largest `--k` value. |
| `--min {RUN}.{METRIC}={VALUE}` | Exits with an error when the score is lower than the value, for example `--min hybrid.recall@5=0.8`. Repeat the flag for more scores. The metric is `recall@{NUMBER}` or `mrr`. For a run with the reranker, add `+rerank` to the mode, for example `hybrid+rerank.mrr=0.7`. |

When a [reranker](docs/architecture.md#search-modes) is configured, the command measures each mode without the reranker and then with it. The report contains the following values:

- Recall at each number of results, which is the share of the expected labels that the search finds
- Mean reciprocal rank (MRR), which is 1 when the first result is always correct and lower when the correct result comes later
- Query latency as the median (p50) and the 95th percentile (p95), without the time to load the models
- Peak memory of the process
- Questions with an expected label that the search did not find
- Top scores of the questions with and without an answer, when the file has a question without an answer
- Number of questions without results, when `SEMANTIC_MIN_SCORE` is set

MRR and latency come from the search with the largest `--k` value. The text report leaves out the top scores of hybrid search without a reranker, because they are relative to the other results of the same query.

To compare two embedding models, build one index for each model and measure each index in its own run. The following commands compare two indexes that you built from the same chunks:

```bash
MILVUS_DB_PATH={FIRST_DB_PATH} opencrane eval {QUESTIONS_FILE} --json first.json
MILVUS_DB_PATH={SECOND_DB_PATH} opencrane eval {QUESTIONS_FILE} --baseline first.json
```

The second command prints each value as `{FIRST} -> {SECOND}` and lists the search and embedding settings that differ. It does not compare how the documentation was chunked. A Milvus or reranker error stops the command, so an error never counts as a missed question.

#### Start the MCP server with `opencrane serve`

The `opencrane serve` command starts the MCP server. It has the following syntax:

```bash
opencrane serve [--config {MODULE}:{CLASS}] [--transport stdio|http]
```

> [!CAUTION]
> With `--transport http`, the server has no authentication by default and listens on all network interfaces. Anyone who can reach the port can search every source. Before you expose the port, set up [authentication](#authentication-and-authorization). To accept only local connections, set `MCP_HTTP_HOST=127.0.0.1`.

The `--transport` flag accepts the following values:

| Value | Description |
|---|---|
| `stdio` | Default. Standard input and output (stdio) transport for local MCP clients. At startup, the server prints the configuration for common MCP clients, for example Claude Code and Cursor. |
| `http` | Streamable HTTP transport in stateless mode, on port 8000 by default. The MCP endpoint is `http://localhost:8000/mcp`, and the [health endpoint](#health-endpoint) is `/health`. Docker and Podman containers use this transport. For its settings, see [Variables for the HTTP transport](#variables-for-the-http-transport). |

The server always exposes the `search_docs` and `health` tools. The following tools appear only when the index contains the chunk types that they read:

- `get_list_members`
- `get_table_members`
- `get_yaml_definition`
- `get_section`
- `get_metadata_schema`
- `show_schema`, which also needs `SCHEMA_VIEWER=true`

For the condition behind each tool, see [MCP tools](docs/architecture.md#mcp-tools). For the parameters, see [the MCP tools reference](docs/vector-search.md#mcp-tools).

> [!IMPORTANT]
> The image needs no database mount. The generated `.opencrane/Dockerfile` builds the Milvus Lite database in a dedicated build stage and copies it into the image with `COPY`. A volume over the database directory hides that copy.

#### Package the server with `opencrane pack`

The `opencrane pack` command packages the built MCP server and its data into a standalone Python package that others can run with `uvx`. Before you pack, run `opencrane build`. The command packs `.opencrane/milvus.db` and `.opencrane/chunks.json` from these fixed paths. It also packs the skills that `.opencrane/config.yaml` lists. See [Serve skills from a package](#serve-skills-from-a-package). The command has the following syntax:

```bash
opencrane pack [--name {NAME}] [--output {PATH}] [--version {VERSION}]
```

The command accepts the following flags:

| Flag | Default | Description |
|---|---|---|
| `--name {NAME}` | none | Package name. Without this flag, the command prompts for the name. |
| `--output {PATH}` | `.opencrane/pack/` | Output directory for the package |
| `--version {VERSION}` | `1.0.0` | Package version |

To generate a wheel, the command needs the optional `build` Python package. To install it, run `pip install 'opencrane[pack]'`.

After you pack, share one of the following commands with the people who use the server:

```bash
# From PyPI (after publishing)
claude mcp add {SERVER_NAME} -- uvx {PACKAGE_NAME}

# From GitHub
claude mcp add {SERVER_NAME} -- uvx --from "git+https://github.com/{OWNER}/{PACKAGE_NAME}" {PACKAGE_NAME}

# From local path
claude mcp add {SERVER_NAME} -- uvx --from .opencrane/pack {PACKAGE_NAME}
```

The generated package includes the Milvus database and the chunks file, so the people you share it with don't need to rebuild anything. The server downloads the embedding model on the first search or `health` call.

When you pack updated documentation again, raise the version with `--version` above the previous one. Otherwise, `uvx` serves the package from its cache instead of pulling the new version.

#### Open the MCP Inspector with `opencrane inspect`

The `opencrane inspect` command opens the [MCP Inspector](https://github.com/modelcontextprotocol/inspector) web interface, connected to the server over stdio. Use the MCP Inspector to call the server's tools from a browser and check the results. The command starts the server as a local process, so you can test it before you build a container image. The command has the following syntax:

```bash
opencrane inspect [--config {MODULE}:{CLASS}]
```

The command requires `npx`, which comes with Node.js. The MCP Inspector serves its web interface on port 6274 and prints the URL to open, with its session token.

#### Compare a paragraph with the indexed documentation with `opencrane visualize`

The `opencrane visualize` command shows how close a paragraph is to the indexed chunks. Use it for the following checks:

- Detect duplicates: if the top neighbor has a very high similarity, the content you are writing might already exist.
- Find the right source: the per-source alignment chart shows which source has the closest existing content.
- Check new documentation: if the neighbors are a random mix of unrelated sources with low similarity, your paragraph does not match any existing documentation.

You can pass the paragraph as text, as a file, or through standard input:

```bash
opencrane visualize --text "{PARAGRAPH}"
opencrane visualize --file {PATH_TO_FILE}
echo "{PARAGRAPH}" | opencrane visualize
```

The command encodes the paragraph the way the server encodes a search query. It then renders an interactive HTML page with the following views side by side:

- Scatter: a projection of the indexed chunks, or of a random sample of them when you set `--sample`. The new paragraph is a highlighted diamond, and the chart draws a ring around each nearest neighbor.
- Local neighborhood: a projection of only the paragraph and its nearest neighbors. Because the projection uses only these points, the distances between the neighbors are meaningful.
- Per-source alignment: a horizontal bar chart of the highest similarity in each source, with a tick for the mean of its 30 closest chunks. The chart shows which source the paragraph is closest to.

The scatter view uses one of the following dimensionality-reduction methods:

- Principal component analysis (PCA)
- Uniform manifold approximation and projection (UMAP)
- t-distributed stochastic neighbor embedding (t-SNE)

The local neighborhood view always uses PCA.

The following table lists the main flags:

| Flag | Default | Description |
|---|---|---|
| `--method pca\|umap\|tsne` | `umap` | Dimensionality-reduction method |
| `--dim 2\|3` | `3` | Number of dimensions of the scatter view |
| `--viz scatter\|neighbors\|sources\|all` | `all` | Views to render |
| `--sample {N}` | `0` (all chunks) | Limits the scatter view to `{N}` randomly sampled chunks. The scatter view always includes the nearest neighbors. If the browser slows down, or if UMAP or t-SNE is too slow, use a smaller `{N}`. The neighbor search always runs on all chunks. |
| `--neighbors {K}` | `12` | Number of nearest neighbors to highlight |
| `--seed {N}` | `42` | Random seed for sampling and for the dimensionality-reduction methods, for repeatable output |
| `--embeddings-file {PATH}` | `.opencrane/embeddings.json` | Embeddings to place the paragraph against |
| `--chunks-file {PATH}` | `.opencrane/chunks.json` | Chunks that match the embeddings |
| `--output {PATH}` | `.opencrane/visualization.html` | Output path for the HTML page |
| `--no-open` | Off | Does not open the HTML page in a browser |

The command requires the optional `viz` extra. To install it, run the following command:

```bash
pip install 'opencrane[viz]'
```

### Health endpoint

The HTTP transport of `opencrane serve` exposes `GET /health` for the liveness and readiness probes of a container platform, for example Cloud Run. The endpoint reports the following checks:

- Embedding service and Milvus service state
- The embedding model and query prompt in use, and the source of each: `env`, `index`, or `default`
- Collection statistics, such as the row count
- A test search for one result, with a timeout
- Presence of the chunks file (`chunks.json`), which keyword search, hybrid search and `SEMANTIC_MIN_SCORE` need
- Free memory, read from the cgroup
- Whether the keyword search index, which uses the Best Matching 25 (BM25) ranking function, is already loaded in memory

The overall `status` is the worst status of the individual checks. The following table lists the statuses:

| `status` | HTTP code | Meaning |
|---|---|---|
| `healthy` | `200` | Serving queries normally |
| `degraded` | `200` | Still serving, but a check found a problem: a slow probe, low memory headroom, or missing collection stats |
| `unhealthy` | `503` | Some or all queries fail, because a service is down, the chunks file is missing, or the probe failed or timed out |
| `initializing` | `503` | Services failed to load at startup, for example because Milvus was unreachable. The server tries again every few seconds until they load. |

The following example shows a response with the `200` status code:

```json
{
  "status": "healthy",
  "checks": {
    "embeddings_service": "healthy",
    "milvus_service": "healthy",
    "collection_stats": { "row_count": 1234 },
    "embedding": {
      "model": "nomic-ai/nomic-embed-text-v1.5",
      "model_source": "index",
      "query_prompt": "search_query: ",
      "query_prompt_source": "index"
    },
    "heavy_maps": {
      "keyword_index_resident": true
    },
    "memory": {
      "source": "cgroup_v2",
      "used_bytes": 536870912,
      "limit_bytes": 2147483648,
      "headroom_pct": 75.0,
      "status": "healthy"
    },
    "query_probe": {
      "status": "healthy",
      "latency_ms": 143.7
    },
    "keyword_search": {
      "status": "healthy"
    }
  }
}
```

When OpenCrane finds no readable cgroup memory files, for example outside a container, `memory.status` is `unavailable` and the response leaves out the byte fields. The `health` MCP tool returns the same report. To tune the probe and the memory threshold, use the [health check environment variables](#variables-for-the-health-check).

To use the endpoint on a container platform, configure the probes as follows:

- Point the liveness and readiness probes at `GET /health` on port 8000.
- Set the startup or initial delay long enough for the embedding model to load. The server loads the model and connects to Milvus before it accepts connections, so the probe fails until then. Afterwards, `/health` reports the status without waiting for a first MCP request.
- Use a long liveness period, so that the probe does not run a real search every few seconds.

### Default file and directory names

To override a default for one run, use the CLI flag. To override it persistently, set the environment variable. A CLI flag takes precedence over the environment variable. The following table lists the default files and directories of the pipeline:

| File or directory | Default | CLI flag | Environment variable |
|---|---|---|---|
| Fetched documentation | `.opencrane/sources` | none | `TARGET_DIR` |
| `llms-full.txt` bundles | `.opencrane/llmstxt` | `--llmstxt-dir` | `AI_DOCS_LLMSTXT_DIR` |
| Chunks file | `.opencrane/chunks.json` | `--chunks-file` | `AI_DOCS_CHUNKS_FILE` |
| Embeddings file | `.opencrane/embeddings.json` | `--embeddings-file` | `AI_DOCS_EMBEDDINGS_FILE` |
| Input directory of the token report | `.opencrane/llmstxt` | `--source-dir` | `TOKEN_SOURCE_DIR` |
| Token report | `.opencrane/llmstxt/README.md` | `--output-file` | `TOKEN_OUTPUT_FILE` |
| Source mapping file | `.opencrane/config.yaml` | none | `MAPPING_FILE` |
| Milvus database directory (Lite mode) | `.opencrane/milvus.db` | none | `MILVUS_DB_PATH` |

The MCP server also reads the chunks file, for keyword search.

Keep the following variables at their defaults in these cases:

- `TARGET_DIR`, when you run the `llms` step without `--sources-dir`. The step reads the fetched documentation only from `.opencrane/sources`.
- `AI_DOCS_LLMSTXT_DIR`, when you use `llmstxt` sources. The `fetch` step writes them only to `.opencrane/llmstxt`.

### Environment variables

Environment variables set persistent defaults, for example in a CI/CD pipeline. For the variables that set file paths, see [Default file and directory names](#default-file-and-directory-names). The following sections list the other variables.

#### Variables for all commands

Every `opencrane` command reads the following variable:

| Variable | Default | Description |
|---|---|---|
| `LOG_LEVEL` | `INFO` | Log level: `DEBUG`, `INFO`, `WARNING`, `ERROR`, or `CRITICAL`, in uppercase or lowercase. OpenCrane writes its log to stderr. `opencrane fetch` also appends it to `.opencrane/fetch_docs.log`. An unknown value logs one warning and uses `INFO`. `opencrane eval` logs at `WARNING` when the variable is unset. |

#### Variables for the `fetch` step

You need the following variables only if you run the `fetch` step, directly or through `opencrane build`:

| Variable | Default | Description |
|---|---|---|
| `GITHUB_TOKEN` | none | GitHub API token. Required: `opencrane fetch` and `opencrane build` fail without it. |
| `ORG_NAME` | none | GitHub organization to auto-discover repositories from. Auto-discovery runs only when `AUTO_DISCOVERY_ORGS` also lists the organization. The `--org` flag adds the organization to `AUTO_DISCOVERY_ORGS`. |
| `AUTO_DISCOVERY_ORGS` | none | Comma-separated list of the organizations where topic-based auto-discovery runs |
| `DOCS_TOPIC` | `documentation` | GitHub topic that marks the repositories of an organization for auto-discovery |
| `FETCH_REPO` | none | Limits the fetch to one or more sources, by their key under `sources:`, as a comma-separated list. See also the `--source` flag. |

#### Variables for the `llms` step

The `llms` step, run directly or through `opencrane build`, reads the following variable:

| Variable | Default | Description |
|---|---|---|
| `AI_DOCS_SOURCES_DIRS` | none | Comma-separated list of source directories to process. See also the `--sources-dir` flag. When the variable is empty, the step processes the sources in the source mapping file. |

#### Variables for the `chunk` step

The `chunk` step, run directly or through `opencrane build`, reads the following variables:

| Variable | Default | Description |
|---|---|---|
| `YAML_TREE_CHUNKING_ENABLED` | `true` | When `false`, the step does not use the [YAML tree walkers](#built-in-yaml-tree-walkers) and uses the generic YAML chunking for every YAML document. |
| `TOKEN_ENCODING` | `cl100k_base` | The tiktoken encoding that the `chunk` and `tokens` steps use to count tokens |

For the `PROSE_*` variables, see [Prose sections](docs/chunking.md#prose-sections).

#### Variables for the `embed` step

You need the following variables only if you run the `embed` step, directly or through `opencrane build`:

| Variable | Default | Description |
|---|---|---|
| `EMBEDDING_MODEL` | The model that `.opencrane/embeddings.json` records, else `nomic-ai/nomic-embed-text-v1.5` | Hugging Face embedding model. When it is unset, `embed` keeps the model of the existing embeddings file. When it differs from that model, `embed` generates new embeddings. To switch back to the default model, set it to `nomic-ai/nomic-embed-text-v1.5`. `index` records the model in the collection, and the MCP server uses the recorded model. See [Choose an embedding model](docs/embeddings.md#choose-an-embedding-model). |
| `EMBEDDING_DOCUMENT_PROMPT` | the model's document prompt | Prefix that `embed` adds to every chunk. An empty value turns the prompt off. See [Embedding prompts](docs/embeddings.md#embedding-prompts). |
| `EMBEDDING_QUERY_PROMPT` | the model's query prompt | Query prompt that `embed` writes to the embeddings file and `index` records in the collection. An empty value turns the prompt off. See [Embedding prompts](docs/embeddings.md#embedding-prompts). |
| `EMBEDDING_DTYPE` | `float32` | Model weight precision: `float32`, `bfloat16`, or `float16`. `bfloat16` about halves the memory of the loaded weights. `serve` reads it too. See [Model loading settings](docs/embeddings.md#model-loading-settings). |
| `EMBEDDING_DEVICE` | `cpu` | Torch device for the embedding model, for example `cuda` or `mps`. `serve` reads it too. |
| `EMBEDDING_BATCH_SIZE` | `8` | Number of chunks that `embed` encodes at once |
| `EMBEDDING_MAX_SEQ_LENGTH` | `0` | Maximum tokens per input. `0` keeps the model's limit. `serve` reads it too. |
| `EMBEDDING_TRUST_REMOTE_CODE` | auto | `true` or `false`. When unset, only `nomic-ai/*` models can run their own code. `serve` reads it too. |

#### Variables for the `index` and `serve` steps

You need the following variables when you load data into Milvus or run the MCP server. OpenCrane supports two Milvus modes:

- Lite mode: the default. Milvus Lite stores the data in a local directory at `.opencrane/milvus.db` and needs no server. Milvus Lite 3 cannot open the single file that Milvus Lite 2 wrote. Delete that file and run `opencrane index` again. Only one process can open the directory at a time, so on Linux and macOS each stdio server searches its own temporary copy. After you run `opencrane index`, restart the stdio servers to load the new index. An HTTP server opens the directory itself. Stop the HTTP server before you run `opencrane index` or start a stdio server on the same index.
- Server mode: a separate Milvus server. To use it, set `MILVUS_HOST` and `MILVUS_PORT`, and leave `MILVUS_DB_PATH` unset. The maintainers tested OpenCrane 0.38.0 with Milvus 3.0.8 and Milvus 2.6.28.

When you set `MILVUS_DB_PATH`, the variable selects the mode, even if `MILVUS_HOST` is also set. A path selects Lite mode, and an empty string selects server mode.

The following table lists the variables:

| Variable | Default | Description |
|---|---|---|
| `MILVUS_DB_PATH` | `.opencrane/milvus.db` | Path to the Milvus Lite database directory. The variable takes precedence over `MILVUS_HOST`. An empty string selects server mode. |
| `MILVUS_HOST` | `localhost` | Milvus server host. When `MILVUS_DB_PATH` is unset, this variable selects server mode. |
| `MILVUS_PORT` | `19530` | Milvus server port, in server mode only |
| `MILVUS_COLLECTION` | `ai_docs_chunks_v1` | Milvus collection name |
| `MILVUS_INSERT_BATCH_SIZE` | `2000` | Maximum number of chunks in each insert call during `index`. If `index` creates duplicate rows, lower this value. |
| `DROP_EXISTING` | `false` | When `true`, `index` deletes and rebuilds the Milvus collection. When `false`, `index` keeps a collection that already has rows, unless its vector size, its fields, or its recorded embedding settings no longer match. See [`opencrane index`](#index-the-embeddings-in-milvus-with-opencrane-index). |
| `EMBEDDING_MODEL` | Recorded in the index | Embedding model for queries. Leave it unset so that the server uses the model that the index records. When it is set and differs from the recorded model, the server does not start. See [Embedding settings in the index](docs/embeddings.md#embedding-settings-in-the-index). |
| `EMBEDDING_QUERY_PROMPT` | Recorded in the index | Prompt that `serve` and `visualize` apply to each query. An empty value turns the prompt off. The server follows the same rules as for `EMBEDDING_MODEL`. `visualize` uses the variable when it is set, and otherwise the prompt that the embeddings file records. See [Embedding prompts](docs/embeddings.md#embedding-prompts). |
| `HYBRID_ALPHA` | `0.6` | Weight of vector search compared to keyword search. `1.0` is pure vector search, and `0.0` is pure BM25 keyword search. |
| `HYBRID_CANDIDATE_POOL` | `0` | Number of results that the semantic search and the keyword search each return before hybrid search fuses them. `0` means the requested `limit`, or `RERANK_DEPTH` when a reranker is on. A wider pool, for example `50`, can surface chunks that both searches rank just below `limit`. |
| `HYBRID_FUSION` | `minmax` | How hybrid search merges the results of the two searches. `minmax` blends normalized scores, and `rrf` blends ranks with Reciprocal Rank Fusion. See [Search modes](docs/architecture.md#search-modes). |
| `HYBRID_RRF_K` | `60` | The RRF smoothing constant `k`. OpenCrane uses it only when `HYBRID_FUSION` is `rrf`. |
| `SEMANTIC_MIN_SCORE` | none | Lowest cosine similarity, from `-1` to `1`, that the best chunk needs for `semantic` and `hybrid` search to return results. The right value depends on the embedding model. See [Search modes](docs/architecture.md#search-modes). |
| `BM25_TOKENIZER` | `simple` | Keyword (BM25) tokenizer. `simple` splits text on every character that is not a letter, a digit, or an underscore. `identifier` also keeps dotted and hyphenated identifiers such as `5.4.1` or `GTP-U` as one token. A change needs a server restart, but no new index. See [Search modes](docs/architecture.md#search-modes). |
| `RERANKER_MODEL` | none | Cross-encoder model that turns on the built-in reranker. See [Search modes](docs/architecture.md#search-modes). |
| `RERANK_DEPTH` | `50` | Number of candidates the reranker reorders |
| `RERANKER_TRUST_REMOTE_CODE` | auto | `true` or `false`. When unset, only `nomic-ai/*` reranker models can run their own code. |
| `OPENCRANE_SKILLS_DIR` | none | Folder with skills. When it is set, the server serves every skill in this folder and ignores the top-level `skills` key in `.opencrane/config.yaml`, including its `sources` limits. A package from `opencrane pack` sets it. See [Serve skills from a package](#serve-skills-from-a-package). |
| `SCHEMA_VIEWER` | `false` | When `true`, the server adds the experimental `show_schema` tool, which shows a CRD or OpenAPI document as a tree. See [`show_schema`](docs/vector-search.md#show_schema). |

#### Variables for the HTTP transport

The following variables configure the HTTP transport of `opencrane serve`:

| Variable | Default | Description |
|---|---|---|
| `MCP_HTTP_PORT` | `8000` | Port that the server listens on |
| `MCP_HTTP_HOST` | `0.0.0.0` | Network interface that the server listens on. `127.0.0.1` accepts only local connections. |
| `MCP_ALLOWED_HOSTS` | none | Comma-separated list of `host[:port]` values that the server accepts in the `Host` header of a request. When it is set, the server rejects other hosts, which protects against Domain Name System (DNS) rebinding attacks. When it is empty, the server accepts any host, so it works behind a reverse proxy. |

For `PUBLIC_URL` and the other authentication variables, see [Authentication and authorization](docs/auth.md).

#### Variables for the health check

The following variables tune the search probe and the memory threshold of the [health endpoint](#health-endpoint). All of them are optional.

| Variable | Default | Description |
|---|---|---|
| `OPENCRANE_HEALTH_PROBE_QUERY` | `documentation` | Query for the search probe |
| `OPENCRANE_HEALTH_PROBE_TIMEOUT` | `10` | Hard timeout for the probe, in seconds. A probe that exceeds it reports `unhealthy`. |
| `OPENCRANE_HEALTH_PROBE_BUDGET` | `2` | Soft latency budget, in seconds. A probe that succeeds but takes longer reports `degraded`. |
| `OPENCRANE_HEALTH_MEM_WARN_HEADROOM` | `0.15` | Minimum fraction of free memory. Below it, the memory check reports `degraded`. |

### Source mapping file

The source mapping file, `.opencrane/config.yaml`, lists the documentation sources under the `sources:` key. The `fetch` step adds and updates the entries of the repositories that it auto-discovers. You edit the entries that you manage yourself. The same file also holds other project settings, for example `section_anchor_style`. For the fields of an entry, see [Source mapping file](docs/source-mapping.md).

By default, `opencrane fetch` pulls from the latest GitHub release of a repository, or from the default branch when the repository has no releases. To pin an entry with `manual: true` to a specific Git ref instead, set one of the following fields:

- `sha`: a commit SHA
- `tag`: a Git tag
- `release`: the tag name of a GitHub release
- `branch`: a branch

OpenCrane ignores these fields on entries without `manual: true`. Set only one of the fields. If you set several, OpenCrane logs a warning and uses the first one in the order of the previous list.

The following example pins a manually managed source to a tag:

```yaml
sources:
  my-product:
    url: https://github.com/myorg/my-product
    docs_path: docs
    docs_url: https://docs.example.com/my-product
    manual: true
    tag: v2.1.0
```

#### Index a local documentation site

A local source reads a directory in the project instead of fetching a repository. The following example reads the pages of a Starlight site, including its `.mdx` files:

```yaml
markdown_extensions: [".md", ".mdx"]   # default: [".md"]
sources:
  my-site:                              # source name
    local: true
    docs_path: src/content/docs/docs    # directory to read, relative to the project root
    docs_url: https://www.example.com/docs
    trailing_slash: true                # optional: page URLs end with /
```

The example uses the following settings:

- `markdown_extensions`: the file extensions that the `llms` step reads as Markdown. Page URLs drop these extensions, and an `index.mdx` file maps to the URL of its directory, like `index.md`.
- `docs_path`: the directory of a local source. The path key, `my-site`, is then the source name. The `llms.txt` index, the `source_name` of each chunk, and the `source_names` filter of `search_docs` use it. Without `docs_path`, the path key is the directory.
- `trailing_slash`: adds `/` to each page URL built from `docs_url`, for a site that serves `/docs/faq/` and redirects `/docs/faq`.

To rewrite syntax that the chunker does not read, such as `:::note` asides or MDX components, add a Markdown preprocessor. See [Preprocess Markdown files](#preprocess-markdown-files). For all fields of an entry, see [Source mapping file](docs/source-mapping.md).

## Extend OpenCrane

To register extensions for your project, subclass `OpenCraneConfig`, as in the following example:

```python
# myproject/config.py
from opencrane import OpenCraneConfig
from opencrane.fences import CodeFenceConfig, inline_file
from opencrane.rag.services.yaml_chunker import YamlChunkingStrategy
from opencrane.rag.services.code_chunker import CodeChunkingStrategy
from opencrane.rag.services.table_chunker import TableChunkingStrategy
from opencrane.rag.services.list_chunker import ListChunkingStrategy
from opencrane.rag.services.prose_chunker import ProseChunkingStrategy
from myproject.strategies.custom import CustomChunkingStrategy
from myproject.walkers.terraform import TerraformTreeWalker

class Config(OpenCraneConfig):
    fence_types = {
        **OpenCraneConfig.fence_types,  # keep openapi, asyncapi, crd, json-schema
        "terraform": CodeFenceConfig(fence_type="terraform", handler=inline_file),
    }
    chunking_strategies = [
        YamlChunkingStrategy(),
        CustomChunkingStrategy(),
        CodeChunkingStrategy(),
        TableChunkingStrategy(),
        ListChunkingStrategy(),
        ProseChunkingStrategy(),
    ]
    yaml_tree_walkers = [
        *OpenCraneConfig.yaml_tree_walkers,  # keep CRD, OpenAPI, AsyncAPI, JSON Schema
        TerraformTreeWalker,
    ]
```

To use the subclass, pass it to the `--config` flag:

```bash
opencrane build --config myproject.config:Config
```

Python must be able to import the `myproject` module, as described in [CLI](#cli). OpenCrane tries the chunking strategies in list order and uses the first one that matches the content. Put a custom strategy before the general strategies that would otherwise match first.

### Extension points

Each extension point is an attribute or a method of `OpenCraneConfig`. The following table lists the pipeline step that uses each one:

| Extension point | Pipeline step | Description |
|---|---|---|
| `fence_types` | `llms` | Registers custom fence language identifiers and controls how OpenCrane transforms matching blocks during `llms-full.txt` generation. |
| `markdown_preprocessors` | `llms` | Rewrites the body of each Markdown file before OpenCrane builds `llms-full.txt`. See [Preprocess Markdown files](#preprocess-markdown-files). |
| `chunking_strategies` | `chunk` | Adds or replaces chunking strategies for different content types. |
| `yaml_tree_walkers` | `chunk` | Adds walkers for custom YAML document formats. |
| `section_anchor_for` | `chunk` | Builds the in-page anchor that each chunk records in its `section_anchor` metadata. |
| `section_clause_for` | `chunk` | Extracts the `clause_id` from a section heading. |
| `middleware` | `serve` | Adds Asynchronous Server Gateway Interface (ASGI) middleware around the HTTP MCP server, for example for custom authorization. See [Authentication and authorization](#authentication-and-authorization). |
| `token_verifier`, `auth_provider` | `serve` | Replaces token validation or the authorization server in `custom` authentication mode. See [Authentication and authorization](#authentication-and-authorization). |
| `reranker` | `serve` | Reorders the `search_docs` results. See [Custom reranker](docs/architecture.md#custom-reranker). |
| `extra_tools` | `serve` | Adds custom MCP tools to the server. See [Add custom MCP tools](#add-custom-mcp-tools). |

### Section anchors

Each chunk from a Markdown section records a `section_anchor` in its metadata. The value is the in-page anchor of the nearest heading above the chunk, at H2 or deeper. OpenCrane skips the page title (H1). The anchor is a slug: the URL fragment that the documentation site generates from the heading text. `source_url` holds the page URL without a fragment. MCP clients and AI agents build a direct link to the section by joining the two values:

```text
{source_url}#{section_anchor}
```

For example, a chunk under the "Who We Serve" heading of the About page gets `source_url: https://docs.example.com/guide/about` and `section_anchor: who-we-serve`. The direct link is `https://docs.example.com/guide/about#who-we-serve`. The `search_docs` results show the anchor on a `Section Anchor:` line, and `get_metadata_schema` documents it.

#### Choose an anchor style

To choose the slug style, set `section_anchor_style` in `.opencrane/config.yaml`. You don't need a config subclass for this setting. The setting accepts the following values:

- `generic`: builds GitBook-style and GitHub-style slugs. This is the default.
- `none`: turns section anchors off.

Any other value also turns section anchors off. The following example sets the default style:

```yaml
section_anchor_style: generic   # default: GitBook/GitHub-style slugs
# section_anchor_style: none    # disable section anchors entirely
```

#### Write a custom anchor builder

If your documentation host builds heading slugs in a different way, override `section_anchor_for` in your config subclass, for example the `Config` class in `.opencrane/extensions.py`. Your override receives the nearest heading. It must return the fragment slug without the `#`, or `None` to skip the anchor. The following example shows an override:

```python
from opencrane import OpenCraneConfig


class Config(OpenCraneConfig):
    def section_anchor_for(self, heading):
        if not heading:
            return None
        # Example: a host that lowercases and uses underscores instead of hyphens
        return heading.strip().lower().replace(" ", "_")
```

An override takes precedence over `section_anchor_style`.

### Section navigation and clause IDs

Each prose chunk records its heading path and clause number, and each list item, table row, code block, and YAML block records the section it sits in. The [`get_section`](docs/vector-search.md#get_section) tool uses them to return whole sections, with their lists, tables, code blocks, and YAML blocks. For the fields, see [Prose navigation metadata](opencrane/mcp/metadata-schema.md#prose-navigation-metadata).

To change the clause format, set `section_clause_pattern` in `.opencrane/config.yaml` to a regular expression whose first capture group is the clause ID. The value `none` turns clause IDs off. The following example matches plain dotted numbers:

```yaml
section_clause_pattern: '(\d+(?:\.\d+)*)\s'
```

To turn the navigation metadata off, set `prose_navigation = False` in your config subclass.

An index from an earlier OpenCrane version has no navigation metadata, so the server does not offer `get_section`. To add the metadata, run `opencrane chunk` and `opencrane embed`, and then run `opencrane index`.

> [!CAUTION]
> `opencrane index` deletes a collection that an earlier version built and rebuilds it. Searches fail until the rebuild finishes. First confirm that `MILVUS_COLLECTION` and the connection variables name the collection to replace.

The following command rebuilds the index:

```bash
opencrane chunk && opencrane embed && opencrane index
```

### Built-in fence types

A fence type is the language identifier after the opening backticks of a code block, for example `openapi` in ```` ```openapi ````. `OpenCraneConfig` registers the following fence types by default:

- `openapi`
- `asyncapi`
- `crd`
- `json-schema`

Each type uses the `opencrane.fences.inline_file` handler. The handler reads the file path written inside the fence block and replaces the block with the file content. The path is relative to the Markdown file, and the file must be inside the project. If the file is missing or outside the project, the handler writes a `# Source missing` comment instead. When OpenCrane can build the source URL of the file, the handler adds the URL as a `### {source_url}` heading. The chunks from the file then get that URL.

The following Markdown example uses two of the built-in fence types:

````markdown
```openapi
path/to/openapi.json
```

```asyncapi
path/to/asyncapi.yaml
```
````

You don't need a config subclass to use these types. To keep these built-in types when you add your own, include `**OpenCraneConfig.fence_types` when you define `fence_types` in your config subclass. The example in [Extend OpenCrane](#extend-opencrane) shows how.

### Built-in YAML tree walkers

A YAML tree walker splits one kind of structured YAML document into chunks that follow the structure of the document. OpenCrane includes the following YAML tree walkers:

- `K8sCRDTreeWalker`: Kubernetes CustomResourceDefinitions
- `OpenAPITreeWalker`: OpenAPI 3.x specs
- `AsyncAPITreeWalker`: AsyncAPI 2.x and 3.x specs
- `JsonSchemaTreeWalker`: JSON Schema documents

### Write a custom fence type

To add a fence type, register a fence language identifier and provide a `handler` function. The fence language identifier is the word after the opening backticks of a fence block. When the `llms` step finds a fence block of that type, OpenCrane calls your handler with the raw block content and the file context. OpenCrane then replaces the block with the string that the handler returns. The following example registers a handler for the `my-type` fence type:

```python
from pathlib import Path
from opencrane import OpenCraneConfig
from opencrane.fences import CodeFenceConfig

def my_handler(content: str, file_path: Path, project_dir: Path, project_name: str) -> str:
    # content:      raw text inside the fence block
    # file_path:    path of the Markdown file that contains the block
    # project_dir:  root directory of the project being processed
    # project_name: name of the project, used to build source URLs
    # return the full replacement string
    return f"```yaml\n# processed\n{content}\n```\n"

class Config(OpenCraneConfig):
    fence_types = {
        **OpenCraneConfig.fence_types,
        "my-type": CodeFenceConfig(fence_type="my-type", handler=my_handler),
    }
```

To inline a file that the block references by path, pass `handler=inline_file` from `opencrane.fences`, as the `terraform` entry in the example in [Extend OpenCrane](#extend-opencrane) does. The handler works as described in [Built-in fence types](#built-in-fence-types).

### Preprocess Markdown files

The `fence_types` handlers change only fenced code blocks. To rewrite other syntax, for example Starlight asides or MDX `import` lines, add functions to `markdown_preprocessors`. The `llms` step runs them in list order on every Markdown file. It runs them after it reads the frontmatter and before it handles images and links, so the page title still comes from the frontmatter. Each preprocessor receives the following arguments and returns the new body as a string:

- `content`: the body of the file, without the frontmatter
- `file_path`: the path of the Markdown file
- `project_name`: the name of the source

The following example removes MDX `import` lines and turns Starlight asides into blockquotes:

```python
import re
from pathlib import Path
from opencrane import OpenCraneConfig

def mdx_imports(content: str, file_path: Path, project_name: str) -> str:
    return re.sub(r"^import .*\n?", "", content, flags=re.MULTILINE)

def starlight_asides(content: str, file_path: Path, project_name: str) -> str:
    return re.sub(
        r"^:::(note|tip|caution|danger)\n(.*?)\n:::$",
        lambda m: f"> **{m.group(1).capitalize()}:** {m.group(2)}",
        content,
        flags=re.MULTILINE | re.DOTALL,
    )

class Config(OpenCraneConfig):
    markdown_preprocessors = [mdx_imports, starlight_asides]
```

A preprocessor that returns a value other than a string stops the `llms` step with a `TypeError`.

### Write a custom YAML tree walker

To support a custom YAML document format, subclass `YamlTreeWalker`, as in the following example:

```python
from opencrane.walkers import YamlTreeWalker

class TerraformTreeWalker(YamlTreeWalker):
    @classmethod
    def can_handle(cls, doc: dict) -> bool:
        return "terraform" in doc

    def walk(self):
        # return List[Chunk]
        ...
```

The `can_handle` method returns `True` for the documents that the walker supports. The `walk` method returns the chunks of the document. Each chunk needs a `chunk_type`. The walker can use a built-in chunk type or its own custom chunk type, such as `terraform_resource`. For the naming rules, see [Custom chunk types](docs/chunking.md#custom-chunk-types).

To register the walker, add it to `yaml_tree_walkers`, as in the example in [Extend OpenCrane](#extend-opencrane).

### Add custom MCP tools

To serve custom MCP tools on both transports, list `ExtraTool` entries in `extra_tools`. Your agents then get project-specific lookups without a second MCP server.

> [!CAUTION]
> OpenCrane does not filter the output of extra tools. If you restrict the sources a caller can read, filter the output in each handler that returns documentation content. Call `context.allowed_sources()` and drop content from other sources, as the next example does.

The following example adds a tool that returns the stored content of a chunk:

```python
from opencrane import ExtraTool, OpenCraneConfig


def read_chunk(arguments, context):
    chunk = context.milvus.get_chunk(arguments["chunk_id"])
    allowed = context.allowed_sources()
    if chunk is None or (allowed is not None and chunk["source_name"] not in allowed):
        raise ValueError(f"Chunk not found: {arguments['chunk_id']}")
    return {"source": chunk["source_file"], "content": chunk["content"]}


class Config(OpenCraneConfig):
    extra_tools = [
        ExtraTool(
            name="read_chunk",
            description="Returns the full stored content of a chunk by its ID.",
            input_schema={
                "type": "object",
                "properties": {"chunk_id": {"type": "string"}},
                "required": ["chunk_id"],
            },
            handler=read_chunk,
        ),
    ]
```

OpenCrane calls the synchronous or asynchronous `handler` as `handler(arguments, context)`. If `name` matches another extra tool or a built-in tool other than `get_section`, the server does not start. The name `show_schema` is reserved only when `SCHEMA_VIEWER=true`.

The `context` argument is a `ToolContext` with the following members:

| Member | Description |
|---|---|
| `milvus`, `embeddings`, `keyword_search` | The server's `MilvusService`, `EmbeddingService`, and `KeywordSearchService` instances |
| `config` | Your `OpenCraneConfig` instance |
| `allowed_sources()` | The sources that `search_docs` allows for the current caller, or `None` for all sources |

OpenCrane sends the handler's return value to the client as follows:

- A string becomes a text content block.
- An MCP content block, or a list of them, stays unchanged.
- Any other value becomes JSON text.

If the handler raises an exception, the client receives an MCP tool error with the exception message.

### Serve skills to agents

A skill is a folder with instructions that an agent loads when a task needs them, for example how to write a page in your documentation style. OpenCrane serves the skills of your project through the MCP [Skills extension](https://github.com/modelcontextprotocol/modelcontextprotocol/pull/2640). Your users then get the skills with the documentation, without a separate plugin. The extension is in beta, and an agent sees the skills only when its client supports the extension.

To serve a skill, follow these steps:

1. Create the `.opencrane/skills/{SKILL_NAME}/SKILL.md` file. The name can have up to 64 lowercase letters, digits, and hyphens. The following example is a complete skill:

    ```markdown
    ---
    name: write-docs
    description: Use when you write or review a page of the product documentation.
    ---

    Before you write, search the documentation for pages on the same topic.
    Follow the rules in [style.md](references/style.md).
    ```

2. List the skill under the `skills` key in `.opencrane/config.yaml`. OpenCrane serves only the listed skills. The following example lists two skills:

    ```yaml
    skills:
      write-docs:                # every caller of an endpoint that serves the skill
      internal-release:
        sources: [product-a]     # only callers who may read all of these sources
    ```

3. If the HTTP endpoint accepts anonymous callers, name the skills in its `auth` entry. By default, such an endpoint serves no skills. The following example serves one skill on an open endpoint at `/mcp`:

    ```yaml
    auth:
      type: none
      skills: [write-docs]
    ```

4. Restart the server. OpenCrane reads the skills only at startup.

The server logs the names of the skills that it serves.

> [!CAUTION]
> A skill gives instructions to every agent that loads it. Before you serve a skill on an open endpoint, check that the skill holds nothing private and that only trusted people can change it.

A skill can contain only instructions. OpenCrane does not start when a listed skill breaks one of the following rules:

- The frontmatter has only the fields `name`, `description`, `license`, `compatibility`, and `metadata`. Fields that grant tools, such as `allowed-tools`, are not accepted.
- All files are UTF-8 text with the extension `.md`, `.txt`, `.json`, `.yaml`, `.yml`, or `.csv`.
- No file is a script or contains a command that runs when the agent loads the skill, such as `` !`command` ``.
- The folder is not a symbolic link, and contains no symbolic links and no second `SKILL.md` file.

OpenCrane does not serve hidden files, such as `.env`.

The stdio transport serves all listed skills whose `sources` the caller may read. For the rules of each endpoint, see [Choose the skills of an endpoint](docs/auth.md#choose-the-skills-of-an-endpoint).

#### Serve skills from a package

The [`opencrane pack`](#package-the-server-with-opencrane-pack) command copies the listed skills into the package. A user who runs the package with `uvx` gets these skills over stdio. The packaged server serves no other skills, even when the user starts it in a directory with its own `.opencrane/skills/` folder.

> [!CAUTION]
> Everyone who can download the package can read its skills. Before you share the package, check that the skills hold nothing private.

The following rules apply when you pack:

- If a listed skill is not valid, the command stops before it writes the package.
- The command leaves out a skill with `sources` and logs a warning with its name. A package has no source policy, so every user could read that skill.
- The command does not pack hidden files or skills that `.opencrane/config.yaml` does not list.

A package with skills does not start when `uv` installs it with the link mode `symlink`, because OpenCrane does not read skills through symbolic links. The default link modes of `uv` work.

To serve the packed skills over HTTP, set `OPENCRANE_SKILLS_DIR` together with the paths of the other package data. In the following command, `{DATA_DIRECTORY}` is the `data` folder of the installed package, for example `.venv/lib/python3.12/site-packages/my_docs_mcp/data`:

```bash
MILVUS_DB_PATH={DATA_DIRECTORY}/milvus.db \
AI_DOCS_CHUNKS_FILE={DATA_DIRECTORY}/chunks.json \
OPENCRANE_SKILLS_DIR={DATA_DIRECTORY}/skills \
opencrane serve --transport http
```

An endpoint that accepts anonymous callers still serves no skills by default. To serve some, name them in the `auth` entry of the `.opencrane/config.yaml` file in the directory where you start the server.

## Authentication and authorization

The HTTP transport (`opencrane serve --transport http`) supports OAuth 2.1 authentication and scope-based authorization of content. The stdio transport has no authentication, following the MCP specification.

You choose the authentication mode with the `auth.type` key in `.opencrane/config.yaml`. The default mode, `none`, has no authentication. The other modes need the `PUBLIC_URL` environment variable, set to the public base URL of the server. The exception is `oauth` with `allow_anonymous: true`. The following table lists the modes with authentication:

| Mode | Who issues the tokens | Configuration |
|---|---|---|
| `local` | OpenCrane acts as its own authorization server. When an MCP client starts authorization, OpenCrane redirects the browser to its `/login` form. | Set `auth.type: local` and `OPENCRANE_ACCESS_TOKEN`. For a username and password instead of a token, set `auth.local.method: password`, `OPENCRANE_LOGIN_USER`, and `OPENCRANE_LOGIN_PASS`. |
| `oauth` | An external identity provider, such as Keycloak or Microsoft Entra ID. OpenCrane is an OAuth resource server. | Install the `auth` extra with `pip install 'opencrane[auth]'`. Set `auth.type: oauth` with the OpenID Connect (OIDC) settings `oidc.issuer` and `oidc.audience`. |
| `custom` | Your own code, for full control over token validation or the authorization server. | Set `auth.type: custom`, and supply your own `token_verifier` or `auth_provider` on `OpenCraneConfig`. Without either, the server refuses to start. |

To limit which sources a caller can search, set `scope_sources`. It maps OAuth scopes to sets of documentation sources. Callers get content only from the sources that the scopes of their token allow.

For authorization that the configuration cannot express, register a custom ASGI middleware on your `OpenCraneConfig` subclass. Your middleware can call `set_allowed_sources(...)` from `opencrane.mcp.auth.runtime` to declare the sources that a request may access. For example, the middleware can get the allowed sources from an external permissions service.

The [authentication and authorization guide](docs/auth.md) has the full configuration reference, including the environment variables and a complete middleware example.

## Development

The following commands clone the repository and install the development dependencies with pip or with uv:

```bash
git clone https://github.com/derberg/OpenCrane.git
cd OpenCrane

# with pip
pip install -e ".[dev]"

# with uv
uv sync --extra dev
```

To run the tests, use the following command:

```bash
./pytest.sh
```

For more test options, see [Run the tests](docs/running-tests.md). For the development setup, see [Development](docs/development.md).

## Credits

OpenCrane started from a real-world use case at [Cennso](https://cennso.com): AI-powered search over telecommunications product documentation.

OpenCrane builds on the following open-source projects:

- [Milvus](https://milvus.io): vector database that runs the similarity search
- [Docling](https://github.com/docling-project/docling): document parsing and chunking
- [sentence-transformers](https://www.sbert.net): embedding generation
- [rank-bm25](https://github.com/dorianbrown/rank_bm25): keyword search with the BM25 ranking function, which complements vector similarity search
- [Model Context Protocol](https://modelcontextprotocol.io): the protocol that lets AI clients call the search tools

## License

OpenCrane uses the Apache License 2.0. For the full text, see [LICENSE](LICENSE).
