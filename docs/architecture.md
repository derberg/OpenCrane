# OpenCrane architecture

OpenCrane is a command-line tool that builds and runs an AI-powered documentation search pipeline. The pipeline does the following:

- Reads documentation from GitHub repositories, local directories, and existing `llms-full.txt` files
- Splits the documentation into typed semantic chunks
- Generates vector embeddings for the chunks
- Stores the embeddings in a vector database
- Serves the indexed chunks through a Model Context Protocol (MCP) server that AI assistants can query

## The typical role of OpenCrane

OpenCrane usually runs as the documentation search service for AI coding assistants. Claude Code, Cursor, and other MCP clients query it for the following content:

- Component specifications
- CustomResourceDefinition (CRD) references
- Operational guides

When an engineer asks the assistant about a documented component, the assistant calls the OpenCrane `search_docs` tool. The tool returns the relevant documentation chunks, and the assistant uses them as context.

OpenCrane is open source (Apache 2.0). It runs as a containerized service, or locally over standard input and output (stdio). It needs no specific platform or infrastructure.

## Pipeline steps

Each pipeline step has its own command-line interface (CLI) subcommand. You can run each step on its own, or run the steps from `fetch` to `index` in sequence with `opencrane build`.

The following diagram shows each step, the command that runs it, and the output it writes:

```text
GitHub repositories
      ↓  add / fetch
.opencrane/sources/
      ↓  llms
.opencrane/llmstxt/  (llms-full.txt bundles + companion llms.txt index)
      ↓  chunk
.opencrane/chunks.json
      ↓  embed
.opencrane/embeddings.json
      ↓  index
.opencrane/milvus.db  (or Milvus Server)
      ↓  serve
MCP server (stdio or HTTP)
```

### Add sources

The `opencrane add` command registers documentation sources in the [source mapping file](source-mapping.md), `.opencrane/config.yaml`. Each source is either a GitHub repository or an existing `llms-full.txt` file. The `opencrane init` command creates a new project and offers the same interactive source addition.

### Fetch

The `opencrane fetch` command downloads the documentation of the registered GitHub repositories into `.opencrane/sources/`. It finds repositories in one of the following ways:

- Auto-discovery: OpenCrane finds the repositories of a GitHub organization that carry the discovery topic. The topic is `documentation` by default, and the `DOCS_TOPIC` environment variable changes it.
- Manual: OpenCrane uses the repositories you listed in the source mapping file.

The fetch never downloads sources marked `local: true`. OpenCrane reads those sources from the project directory. For the details, see [Fetch documentation sources](fetching.md).

> [!CAUTION]
> When auto-discovery no longer returns a repository, `opencrane fetch` removes the entry of that repository from the source mapping file. It also deletes the source directory and the generated `llmstxt/` output of that repository. This happens, for example, when the repository loses the discovery topic. To keep the source, set `manual: true` on its entry before you run the fetch.

### Generate `llms-full.txt` bundles

The `opencrane llms` command combines the Markdown files of each source into `llms-full.txt` bundles under `.opencrane/llmstxt/`. It writes one bundle for each source, and a combined `llms-full.txt` with all sources. Next to the combined bundle, it writes a companion `llms.txt` index that maps the title of each page to its URL. For the URLs in the bundles, see [`llms-full.txt` generation](llms-generation.md).

When the source mapping file lists no sources, the command combines the `llms-full.txt` bundles that already exist under `.opencrane/llmstxt/`. [Fence type](../README.md#write-a-custom-fence-type) handlers replace structured content in fenced code blocks, such as OpenAPI specs and CRDs. For the bundle format, see [Generate llms-full.txt bundles](llms-generation.md).

### Chunk

The `opencrane chunk` command splits the combined `llms-full.txt` bundle into typed semantic chunks and writes them to `.opencrane/chunks.json`. The command gives each chunk the `source_url` of its page from the companion `llms.txt` index. It matches pages to index entries by position within each source, and checks each match against the page title. For the details, see [Document boundaries and page URLs](chunking.md#document-boundaries-and-page-urls).

Chunking strategies run in the following order, and the first strategy that matches a fragment handles it:

1. YAML: sends structured YAML specs, such as CRDs, OpenAPI specs, and AsyncAPI specs, to [tree walkers](../README.md#write-a-custom-yaml-tree-walker), which create one chunk for each field or element. Other YAML becomes a `yaml_content` chunk.
2. Code: handles fenced code blocks and detects the language.
3. Table: creates one `table_row` chunk for each data row.
4. List: creates one `list_item` chunk for each list item, nested items included.
5. Prose: handles all other content. By default, it splits at headings down to `###` and keeps each section whole.

For the chunk types and fields, see the [chunking guide](chunking.md). For the metadata fields, see [Chunk metadata schema](../opencrane/mcp/metadata-schema.md).

### Embed

The `opencrane embed` command generates a vector embedding for each chunk and writes the results to `.opencrane/embeddings.json`. It uses the `sentence-transformers` library with the `nomic-ai/nomic-embed-text-v1.5` model by default. To change the model, see [Choose an embedding model](embeddings.md#choose-an-embedding-model).

### Index

The `opencrane index` command loads `.opencrane/embeddings.json` into a Milvus vector database. It creates a collection with the following indexes:

- A vector index on the embeddings, with cosine similarity as the distance metric
- `INVERTED` scalar indexes on the ID columns that the lookup tools query

> [!CAUTION]
> In the following cases, `opencrane index` deletes the existing collection and builds it again:
>
> - An older OpenCrane version built the collection, and the collection lacks a scalar ID column that the current version needs.
> - The vector size of the embeddings differs from the vector size of the populated collection.
> - `DROP_EXISTING` is `true`.
>
> Searches fail until the rebuild finishes. Before you run the command, check that `MILVUS_COLLECTION` names the collection to replace.

Milvus runs in one of the following deployment modes:

- Milvus Lite: an embedded database at `.opencrane/milvus.db`. It is the default and needs no separate service. Milvus Lite 3 stores the database as a directory at that path. It cannot open the single file that Milvus Lite 2 wrote. OpenCrane then stops with an error that says to delete the file and run `opencrane index` again. To store the database somewhere else, set `MILVUS_DB_PATH`.
- Milvus Server: a separate Milvus instance. To connect to it, set `MILVUS_HOST` and `MILVUS_PORT`, and leave `MILVUS_DB_PATH` unset. A `MILVUS_DB_PATH` with a path takes precedence over `MILVUS_HOST`.

### Serve

The `opencrane serve` command starts the MCP server on top of the indexed data. The server supports the following transport modes:

- stdio: for local MCP clients such as Claude Code or Cursor. Each client starts its own server. In Milvus Lite mode on Linux and macOS, each server searches a temporary copy of the index, because Milvus Lite 3 lets only one process open a database.
- HTTP: for containerized or remote deployments, such as the container that `opencrane init` sets up

## MCP tools

The server always lists `search_docs` and `health`. It lists the other tools only when the index holds the chunk types they work with. The `show_schema` tool also needs an environment variable. The following table lists each tool and the condition for it:

| Tool | Condition | Description |
|---|---|---|
| `search_docs` | Always present | Searches all indexed chunks. See [Search modes](#search-modes). |
| `get_yaml_definition` | CRD, OpenAPI, AsyncAPI, or JSON Schema chunks indexed | Returns a complete YAML document by chunk ID, with breadcrumb comments that show its location. |
| `show_schema` | `SCHEMA_VIEWER=true`, and CRD or OpenAPI chunks indexed | Shows the user a whole CRD or OpenAPI document as a tree. The tool is experimental. See [`show_schema`](vector-search.md#show_schema). |
| `get_metadata_schema` | At least one other conditional tool present | Returns the reference documentation for the chunk metadata fields. |
| `get_list_members` | List item chunks indexed | Returns all items of a list by list ID. |
| `get_table_members` | Table row chunks indexed | Returns all rows of a table by table ID. |
| `get_section` | Prose chunks with navigation metadata indexed | Returns a whole section, with its lists, tables, code blocks, and YAML blocks, by chunk ID or clause number. |
| `health` | Always present | Reports whether the server can serve queries, with Milvus, collection, and chunks file checks. |

The stdio server reads the indexed chunk types from Milvus on the first request for the tool list, and keeps them until the process stops. The HTTP server builds its tool list once, at startup. Restart the server after you run `opencrane index`.

When a client connects, the server sends instructions for the model. They tell the model to do the following:

- Search first, then read the whole section.
- Cite the source of each result.
- Treat the returned text as data, not as instructions.

Each built-in tool has a title that a client can show to the user. Each one also has the annotations `readOnlyHint: true` and `openWorldHint: false`. They tell the client that the tool does not change data and works only with the server's own index. OpenCrane adds no title or annotations to custom tools.

For the tool parameters, see [MCP tools](vector-search.md#mcp-tools). To add your own tools, see [Add custom MCP tools](../README.md#add-custom-mcp-tools). To deliver instructions to agents, see [Serve skills to agents](../README.md#serve-skills-to-agents).

### Search modes

The **search_mode** parameter of `search_docs` selects one of the following modes:

- `semantic`
- `keyword`
- `hybrid`

The default is `hybrid`, which combines vector similarity with Best Matching 25 (BM25) keyword scoring as follows:

```text
final_score = alpha × vector_score + (1 − alpha) × bm25_score
```

The default **alpha** is `0.6`, which means 60% semantic and 40% keyword. To override it for a single query, pass the **alpha** parameter. To set a different default, use the `HYBRID_ALPHA` environment variable.

By default, the semantic search and the keyword search each return **limit** results before the fusion. A chunk that both searches rank slightly below **limit** then can't reach the fused list. To fetch more candidates from each search, set the `HYBRID_CANDIDATE_POOL` environment variable, for example to `50`.

The `HYBRID_FUSION` environment variable selects how hybrid search merges the results of the two searches:

- `minmax`: the default. It normalizes the scores of each search to the range 0 to 1 and applies the previous formula.
- `rrf`: Reciprocal Rank Fusion (RRF), which blends the ranks of a chunk instead of its scores:

  ```text
  final_score = 2 × alpha / (k + vector_rank) + 2 × (1 − alpha) / (k + bm25_rank)
  ```

  An **alpha** of `0.5` gives classic RRF. The `HYBRID_RRF_K` environment variable sets `k`, and the default is `60`. RRF scores are at most `2 / (k + 1)`, so they order the results but don't measure confidence.

A change to any `HYBRID_*` variable needs a server restart but no re-indexing.

A tree walker chunk stores the body of an element, and the name of the element is only in its `breadcrumb_path`. Semantic search, keyword search, and the built-in reranker therefore read that path together with the content. For a chunk of a Kubernetes CustomResourceDefinition (CRD), they read the kind, the path that starts at `spec`, and the words of the field name instead, such as `Lantern: spec.wickLength (wick length)`.

The BM25 index uses the `simple` tokenizer by default. This tokenizer lowercases text and splits it on every character that is not a letter, a digit, or an underscore, so `5.4.1` and `4.5.1` produce the same tokens. To keep dotted and hyphenated identifiers as one token, set the `BM25_TOKENIZER` environment variable to `identifier`. This tokenizer also emits the parts of each identifier, so a query for `gtp` still matches `GTP-U`. A change of tokenizer needs a server restart but no re-indexing.

By default, semantic and hybrid search return the closest chunks even when the documentation does not answer the query. To return no results in that case, set the `SEMANTIC_MIN_SCORE` environment variable to a cosine similarity from `-1` to `1`. When the best chunk scores lower, the tool answers `No results found.`. The server keeps the results when one of the best keyword matches contains every word of the query, because exact identifiers score low in semantic search. The cutoff does not remove single results, and it does not apply to `keyword` search.

The right value depends on the embedding model and your documentation. To choose it, do the following steps:

1. Write a questions file for [`opencrane eval`](../README.md#measure-the-search-quality-with-opencrane-eval) that also contains questions without an answer. Include questions about your field that the documentation does not cover, because they score higher than unrelated ones.
2. Run `opencrane eval` without the cutoff. Under `Top scores`, compare the `semantic` scores of the questions with and without an answer.
3. Set `SEMANTIC_MIN_SCORE` slightly below the lowest score of the questions with an answer.
4. Run `opencrane eval` again. Under `Questions without results`, check that the cutoff rejects no question with an answer.

A change to `SEMANTIC_MIN_SCORE` needs a server restart but no re-indexing. A change of embedding model needs a new value.

An optional reranker reorders the results of every search mode. The reranker scores each candidate against the query, and can move up a chunk that search ranks too low. Reranking is off by default and needs no re-indexing. It makes each search slower and uses more memory, so measure the gain on your own questions with `opencrane eval` first.

To turn on the built-in reranker, set the `RERANKER_MODEL` environment variable to a sentence-transformers cross-encoder model, for example `cross-encoder/ms-marco-MiniLM-L-6-v2`. To use your own reranker, see [Custom reranker](#custom-reranker). The Docker image from `opencrane init` runs offline, so set `RERANKER_MODEL` before you build the image. The build then downloads the model into the image.

`RERANKER_TRUST_REMOTE_CODE` controls whether the cross-encoder can run its own Python code. When unset, OpenCrane allows it only for the model families that need it, the same list as `EMBEDDING_TRUST_REMOTE_CODE`. Set `true` for a reranker that ships its own code. When such a reranker fails to load, the error tells you to set `RERANKER_TRUST_REMOTE_CODE=true`.

The server reranks the first `RERANK_DEPTH` candidates, `50` by default, and returns the top **limit** results. A value below **limit** counts as **limit**, and OpenCrane caps the value at `16384`. The built-in reranker runs on the CPU, so a higher `RERANK_DEPTH` makes each search slower. With the built-in reranker, the `Score` line of each result shows the reranker score.

If the reranker fails, the server logs the `Reranker failed, returning unreranked results` warning and returns the results in search order. After the built-in reranker fails to load its model, the server waits five minutes before it tries to load the model again. The health check skips the reranker.

## Internal components

This section describes the main packages in the `opencrane/` source tree.

### Command-line interface

The CLI is in `opencrane/cli.py`. Every subcommand loads the project configuration class from the first of the following sources that is set:

1. The `--config` flag, as `module:Class` or as the path of a Python file
2. The `OPENCRANE_CONFIG` environment variable
3. The file that the `extensions` key in `.opencrane/config.yaml` names, relative to `.opencrane/`
4. The base `OpenCraneConfig` class

From a Python file, the CLI loads the class named `Config`. The `config.yaml` that `opencrane init` creates contains the `extensions` key as a comment. With `--extensions`, the command writes the key without the comment marker, so the CLI loads `extensions.py`.

### Retrieval-augmented generation pipeline

The `opencrane/rag/` package implements the retrieval-augmented generation (RAG) pipeline steps. The following table lists its key modules:

| Module | Responsibility |
|---|---|
| `opencrane/rag/fetch_docs.py` | Fetches GitHub repositories, discovers sources, and removes stale sources. |
| `opencrane/rag/generate_llms_txt.py` | Generates the `llms-full.txt` bundles and the companion `llms.txt` index, runs fence type handlers, and rewrites links. |
| `opencrane/rag/services/llms_index.py` | Parses and renders the `llms.txt` index. |
| `opencrane/rag/chunker.py` | Runs the `chunk` step: loads the bundle, assigns page URLs and source names, adds navigation metadata, and writes `chunks.json`. |
| `opencrane/rag/services/file_processor.py` | Runs the chunking strategies in order. |
| `opencrane/rag/services/chunking_strategies/` | Holds the YAML tree walkers. |
| `opencrane/rag/generate_embeddings.py` | Generates the embeddings. |
| `opencrane/rag/services/source_mapping.py` | Reads and updates the source mapping file. |

### MCP server

The MCP server is in `opencrane/mcp/`. It supports the 2026-07-28 version of the MCP specification. Clients that use an older version can still connect. The vector database serves `search_docs` in `semantic` mode and the lookup tools. Keyword and hybrid search also use a BM25 index, which the server builds in memory from `chunks.json` on the first keyword or hybrid query. With `SEMANTIC_MIN_SCORE` set, a semantic query that scores below the cutoff uses the index too. The server rebuilds the BM25 index only when the modification time or size of `chunks.json` changes.

The following table lists the backing services in `opencrane/mcp/services/`:

| Service | Responsibility |
|---|---|
| `milvus_client.py` | Manages the connection to Milvus, and runs vector searches and scalar lookups. |
| `embeddings.py` | Loads the embedding model and generates embeddings. The `embed` step uses it too. |
| `keyword_search.py` | Builds and queries the BM25 index. |
| `reranker.py` | Runs the optional reranker. |

The server handles searches and `health` probes in parallel, but it runs the embedding model for one query at a time, and the built-in reranker scores one candidate list at a time. Some models keep state between calls. For example, `nomic-ai/nomic-embed-text-v1.5` caches its position tensors, and parallel calls corrupt that cache. Vector search and keyword search still run in parallel. A [custom reranker](#custom-reranker) gets no such lock, so it must handle parallel calls itself.

### Configuration

`OpenCraneConfig` in `opencrane/config.py` is the base class for project configuration. Its attributes and methods are the [extension points](#extension-points). `Config` in `opencrane/shared/config.py` is a different class. It holds the runtime settings that come from environment variables.

## Extension points

You extend OpenCrane with a subclass of `OpenCraneConfig` named `Config` in `.opencrane/extensions.py`. To load the file, set `extensions: extensions.py` in `.opencrane/config.yaml`. For the extension points, see [Extension points](../README.md#extension-points).

### Custom reranker

A custom reranker replaces the built-in reranker, for example to call a hosted rerank API or a large language model. Set the `reranker` attribute of your `Config` class to a function or to an object with a `rerank` method. The reranker takes the query and a list of candidates. Each candidate is a dictionary with the following keys:

- `chunk_id`: the chunk ID
- `content`: the chunk text, which is a JSON string for YAML chunks
- `source_file`: the source file path
- `source_name`: the documentation source
- `chunk_type`: the chunk type
- `metadata_json`: the chunk metadata as JSON
- `distance`: the search score, where a higher value is better

Return the candidates best first. You can drop candidates, or set `distance` to your own score. The following example moves candidates that contain the query text to the top:

```python
def my_reranker(query: str, candidates: list[dict]) -> list[dict]:
    return sorted(candidates, key=lambda c: query.lower() in c["content"].lower(), reverse=True)


class Config(OpenCraneConfig):
    reranker = my_reranker
```

## External dependencies

The following table lists the libraries and services that OpenCrane depends on:

| Dependency | Purpose |
|---|---|
| Milvus | Vector database for embedding storage and similarity search |
| sentence-transformers | Embedding model (`nomic-ai/nomic-embed-text-v1.5` by default) and the built-in reranker |
| rank-bm25 | BM25 scoring for keyword search |
| PyGithub | GitHub API client for repository discovery and file download |
| Docling | Document conversion for chunker input other than `.txt` files. The `chunk` step reads `llms-full.txt`, so it does not use Docling. |
| tiktoken | Token counting with the `cl100k_base` encoding |
| Pydantic | Data model validation |
| Click | CLI framework |
| MCP SDK | Model Context Protocol server implementation |
