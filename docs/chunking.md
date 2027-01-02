# Split documentation into chunks for RAG

The OpenCrane chunker splits documentation into chunks for retrieval-augmented generation (RAG). Each chunk holds one unit of content, such as a section of prose, a code block, a list item, or a table row.

> [!TIP]
> If you write documentation that OpenCrane indexes, see the [authoring guide](authoring-guide.md). It explains how to structure your Markdown so the chunks are high quality and easy to retrieve.

To generate the chunks, run the following command:

```bash
opencrane chunk
```

The command writes the chunks to `.opencrane/chunks.json`. To use a custom configuration class, add the `--config {MODULE}:{CLASS}` option.

## Document boundaries and page URLs

The chunker reads the `llms-full.txt` bundle and its companion `llms.txt` index. For details on the two files, see [Generate llms-full.txt bundles](llms-generation.md). The headings in `llms-full.txt` carry no URLs, so the chunker takes the page `source_url` of each chunk from the index. It matches the bundle content to the index in the following steps:

1. The chunker splits `llms-full.txt` into source blocks on `======` separators. The Nth block matches the Nth `## {SOURCE}` section in `llms.txt`.
2. Within a source block, the chunker splits pages on the `<!-- opencrane:page -->` separator. When the separator is missing, it splits on `#` H1 lines, but not on `#` lines inside fenced code blocks. The separator is an HTML comment, so a thematic break such as `---` in page content never splits a page.
3. For each page, the chunker takes the URL from the next entry in the index list of that source. It checks the title of that entry against the leading H1 title of the page, ignoring case and extra whitespace. On a mismatch, it looks ahead in the remaining entries of the same source for a matching title. If no title matches, `source_url` stays unset and the chunker logs a warning.
4. Every chunk produced from the page gets the resolved page URL.

The chunker matches titles within each source only, so the same page title in two sources causes no problems.

The following example shows a page in both input files and part of a chunk that the chunker produces from it:

```text
Input (llms-full.txt):          Input (llms.txt):
  # Setup Guide                   ## my-source
  Paragraph content...            - [Setup Guide](https://docs.example.com/setup)
  ## Prerequisites
  More content...

Output (.opencrane/chunks.json):
  {
    "chunk_type": "prose",
    "metadata": {
      "source_url": "https://docs.example.com/setup",
      "breadcrumb_path": "Setup Guide > Prerequisites",
      "section_anchor": "prerequisites",
      ...
    },
    "content": "## Prerequisites\nMore content..."
  }
```

The chunker uses the URL markers inside the bundle instead of the index in the following cases:

- No companion `llms.txt` is present, for example in a bundle that an older OpenCrane version built. Regenerate the bundle with `opencrane llms` to get an index.
- The number of source blocks in `llms-full.txt` differs from the number of source sections in `llms.txt`. The chunker logs a warning.

In this mode, each URL marker heading, such as `### https://...`, starts a new page, and the chunker takes the source URL from it.

## Prose sections

By default, a prose chunk holds one `#`, `##`, or `###` section with all its deeper headings, and has no size limit. A long section can exceed the input limit of the embedding model, and the model ignores the extra text.

The following variables control how the prose chunker splits text:

| Variable | Default | Description |
|---|---|---|
| `PROSE_SPLIT_HEADING_DEPTH` | `3` | Sets the deepest heading level that starts a new chunk. A deeper heading stays in the chunk of the heading above it. For example, with `3`, a `####` section is part of its `###` chunk. Raise the value to make search return smaller sections of deeply nested docs. Lower it to keep more context in each result. Documents converted from other formats can have headings seven or eight levels deep, so values up to `8` are useful. `0` turns off splitting at headings. |
| `PROSE_MAX_CHUNK_TOKENS` | `0` | Sets a token limit for each chunk, as a positive whole number. `0` turns the limit off. Set it below the input limit of your embedding model, so the model reads all of each chunk. OpenCrane counts tokens with the `TOKEN_ENCODING` tiktoken encoding, `cl100k_base` by default, not with the tokenizer of the model, so leave a margin. A section over the limit splits at paragraphs, then at lines, and each chunk repeats the section heading. Lines and code blocks never split. |
| `PROSE_MIN_CHUNK_TOKENS` | `0` | Sets a minimum token target for prose and list chunks, as a positive whole number. `0` turns merging off. Smaller adjacent prose chunks on the same page merge without crossing an H1 heading or `PROSE_MAX_CHUNK_TOKENS`. Small list sub-items fold into their parent item, small sibling list items merge within the same list, and a short standalone lead-in sentence right before a list, code, or YAML block is absorbed into that block instead of becoming its own prose chunk. |
| `PROSE_KEEP_HEADING_ONLY_SECTIONS` | `false` | `true` keeps a section that has a heading but no text, when the heading line is 15 characters or longer. Any other value drops such sections. Turn it on when headings carry meaning on their own, such as numbered clauses in a specification, so search can find them. |

The prose chunker always drops a chunk shorter than 15 characters.

The list chunker passes the text around a Markdown list to the prose chunker, so the variables apply to that text too. A list ends the prose chunk before it, and the text after the list starts a new chunk even without a heading. This applies only to a list whose first marker starts at the beginning of the line. A list indented by one or more spaces stays in the prose chunk and gets no list item chunks. See [Chunking strategies](#chunking-strategies).

> [!CAUTION]
> Rebuilding deletes the Milvus collection, and searches fail until the rebuild finishes. Before you rebuild, confirm that `MILVUS_COLLECTION` and the connection variables name the collection that you want to replace.

After you change a variable, run `opencrane chunk` and `opencrane embed` again, then rebuild the Milvus collection as [`opencrane index`](../README.md#index-the-embeddings-in-milvus-with-opencrane-index) describes.

## Table chunks

Every Markdown table becomes one `table_row` chunk for each data row. The chunker renders each row as natural-language `Column: value.` lines and leaves out empty cells. Each row chunk carries the section heading and the lead-in sentence from the source, so search can return the row on its own. For the fields that link the rows of a table, see [Table row metadata](../opencrane/mcp/metadata-schema.md#table-row-metadata).

A table ends at the first row whose number of cells differs from the header. The chunker splits cells at every `|` except an escaped `\|` and a `|` inside backticks, and stores `\|` as `|`.

A table with no heading or lead-in sentence still produces `table_row` chunks, but those chunks have no `breadcrumb_path` or `table_caption` metadata. To make them retrievable by semantic search, add a heading and a lead-in sentence to the source.

## Chunking strategies

Before the strategies run, the chunker splits each page at every fenced code block outside a list or a declared content block, and keeps each declared content block whole. A content block is a component written as a tag, such as `<details>`, that a strategy declares in `block_tags`. For details, see [Add a strategy for a content block](#add-a-strategy-for-a-content-block). A code block inside a list item stays in that item. The chunker then processes each code block, each content block, and each stretch of text between them on its own. Each stretch of text keeps the headings that it sits under, so a list or table after a code block gets its full breadcrumb. It also takes fenced `yaml` and `yml` blocks out of the text first, when the opening fence is unindented and has nothing after the language. Structured YAML specifications go to tree walkers. A tree walker is a class that walks the YAML tree of one specification format and creates one chunk for each property or element.

A content block goes to the strategy that declares its tag. The chunker evaluates the following strategies in this order for everything else, and for a content block whose strategy returns no chunks. The first strategy that matches the content and returns chunks handles it:

| Strategy | Content it handles |
|---|---|
| `DetailsChunkingStrategy` | `<details>` blocks of GitHub-flavored Markdown. The strategy puts the text of the `<summary>` element on top of the block as a heading, one level below the heading above the block, and chunks the rest of the block like any other part of the page. Each chunk gets the summary in its `details_summary` metadata. |
| `YamlChunkingStrategy` | Fenced `yaml` and `yml` blocks, and fenced `json` blocks that a configured tree walker accepts. The strategy skips fenced blocks in any other language. For unfenced text and for fenced blocks without a language, the strategy reads the first ten lines that are not blank or comments. It handles the text when at least two of those lines look like `key: value` pairs. Unfenced text goes to the next strategy when one of its `---` parts holds plain text or a list, such as a page that starts with front matter. Structured YAML specifications, such as Kubernetes CustomResourceDefinitions (CRDs), OpenAPI specifications, and AsyncAPI specifications, go to the first configured tree walker whose `can_handle` method accepts them. Other YAML becomes one `yaml_content` chunk, prefixed with its breadcrumb and lead-in sentence when a lead-in introduces the block. |
| `CodeChunkingStrategy` | Fenced code blocks, with the language from the opening fence. The strategy passes CRDs, OpenAPI specifications, and AsyncAPI specifications to the built-in tree walkers from a `yaml` or `yml` block that the chunker leaves in the text, for example a block whose opening fence has a title after the language. The built-in tree walkers do not read `yaml_tree_walkers`. To have your configured tree walkers handle the block, write its opening fence unindented, with nothing after the language. The strategy emits the text between the code blocks as prose chunks, in page order. A code chunk starts with the headings above the block as a `#` breadcrumb line and the sentence that introduces the block, when that sentence ends with a colon or with a full stop that names what follows (such as `the following` or `below`), followed by the code in a fenced block. A code block with neither keeps only the code. |
| `TableChunkingStrategy` | Markdown tables. The strategy emits one `table_row` chunk for each data row. It passes the text outside the tables to the list and prose strategies. |
| `ListChunkingStrategy` | Markdown lists. The strategy emits one chunk for each list item, nested items included (or folds small sub-items and merges small sibling items when `PROSE_MIN_CHUNK_TOKENS` is set). It passes the text around the lists to the prose strategy. When the sentence right before a list ends with a colon, such as `Prerequisites:`, or with a full stop that names what follows, such as `The following prerequisites are required.`, every item chunk repeats it under the breadcrumb. |
| `ProseChunkingStrategy` | Markdown and text with headings. This is the fallback strategy, and it splits the text as [Prose sections](#prose-sections) describes. |

To turn the tree walkers off, set `YAML_TREE_CHUNKING_ENABLED` to `false`. The default is `true`, and any other value also turns them off. Structured specifications then become `yaml_content` or `code_snippet` chunks.

## Chunk data model

Each chunk has a set of top-level fields and a `metadata` object. The fields in the `metadata` object depend on the chunk type. For every metadata field, see [Chunk metadata schema](../opencrane/mcp/metadata-schema.md).

### Top-level fields

Every chunk has the following top-level fields:

| Field | Type | Description | Example |
|---|---|---|---|
| `chunk_id` | string | Unique identifier of the chunk, as a 64-character hexadecimal string. OpenCrane builds it from a SHA-256 hash of the chunk content, source file, chunk type, and selected metadata such as the source URL. The same input produces the same ID on every run. Milvus uses it as the primary key. | `"195c9565…"` (shortened) |
| `chunk_type` | string | Semantic type of the chunk content. The value is a built-in chunk type or a custom chunk type from your own strategy or walker. For the values, see [Chunk types](#chunk-types). | `"prose"` |
| `content` | string or object | The chunk content. Prose, code, generic YAML, list item, and table row chunks store a string. CRD, OpenAPI, AsyncAPI, and JSON Schema chunks store a JSON object or array parsed from the YAML. | `"Run the following command to install the server."` |
| `source_file` | string | Path to the source file, relative to the directory where you run `opencrane`. This is usually the `llms-full.txt` file. | `".opencrane/llmstxt/llms-full.txt"` |
| `source_name` | string, optional | Path key of the source under `sources` in `.opencrane/config.yaml`. The chunker matches the `metadata.source_url` of the chunk against the `url` and `docs_url` of each source, and the longest match wins. The value is `null` when no source matches. The `source_names` parameter of `search_docs` filters on this field. | `"MicrosoftDocs/microsoft-style-guide"` |
| `token_count` | integer | Number of tokens in the chunk content, counted with the `TOKEN_ENCODING` tiktoken encoding, `cl100k_base` by default. | `412` |

### Chunk types

The built-in strategies and walkers set the `chunk_type` field to one of the following values:

| Value | Content |
|---|---|
| `"prose"` | Markdown or text with headings |
| `"code_snippet"` | One fenced code block |
| `"crd_definition"` | One property of a Kubernetes CRD |
| `"openapi_spec"` | One element of an OpenAPI specification |
| `"asyncapi_spec"` | One element of an AsyncAPI specification |
| `"json_schema"` | One property or definition of a JSON Schema |
| `"yaml_content"` | YAML that is not a recognized structured format |
| `"list_item"` | One Markdown list item |
| `"table_row"` | One data row of a Markdown table |

### Custom chunk types

A processing strategy or tree walker in your project can set a custom chunk type, for example `"arazzo_spec"`. A custom chunk type needs no change to OpenCrane.

A custom chunk type name must meet the following rules:

- Only letters, digits, `_`, and `-`
- Length from 1 to 32 characters, the width of the `chunk_type` column in Milvus

A chunk with a name that breaks these rules fails validation when your strategy or walker creates it.

The chunk model checks the metadata of the built-in chunk types only, except for `asyncapi_spec`. A chunk with a custom chunk type accepts any metadata keys and values, so your strategy or walker defines them. The content of the chunk must not be empty, as for every chunk type.

The MCP server handles custom chunk types in the following ways:

- The `chunk_types` parameter of `search_docs` lists every chunk type in the index, the custom ones included, and filters on them.
- The `get_metadata_schema` tool returns the universal metadata fields for a custom chunk type.
- Search results show the `breadcrumb_path` and `section_anchor` metadata of a custom chunk, when the chunk has them.

### CRD chunks

The chunker splits CRDs (`chunk_type: "crd_definition"`) by property, and only the properties under `spec` produce chunks. It splits a property further only when the property exceeds 800 tokens. The following table shows how the chunker handles each property:

| Property size and structure | Result |
|---|---|
| 800 tokens or fewer | One chunk with the nested content |
| More than 800 tokens, with nested `properties` | The chunker recurses into the nested properties and creates separate chunks |
| More than 800 tokens, with `items.properties` (an array) | The chunker recurses into the array item properties and creates separate chunks |
| More than 800 tokens, with no structure to split | One chunk, for example for a map with `additionalProperties` |

When the chunker splits a property, the property itself gets no chunk of its own. The following table shows examples of the result:

| Property | Size and structure | Chunks |
|---|---|---|
| `spec.replicas` | 50 tokens | One chunk with the full definition |
| `spec.config` | 1,200 tokens, nested properties | Separate chunks for `spec.config.database` and `spec.config.cache` |
| `spec.volumes` | 900 tokens, array items with properties | Separate chunks for `spec.volumes.items.name` and `spec.volumes.items.path` |

The chunker processes all CRD versions, and each version produces its own chunks with its `crd_version`. The `breadcrumb_path` and `logical_parent` of each version use the index of that version, for example `versions[1]`, so `neighbor_chunks` stay within one version.

When several CRDs embed the same standard Kubernetes schema (such as `Affinity`, `LabelSelector`, `matchLabels`, `matchExpressions`, `ObjectReference`, `Toleration`, `ResourceRequirements`, `SecurityContext`, or `Probe`), the chunker collapses repeated copies into a single canonical chunk under a `k8s.<group>.<version>.<Type>` path and records the referencing CRD kinds in `referenced_by_crds`. Control this with `YAML_DEDUP_K8S_SCHEMAS`:

- `per-source` (default): deduplicates within each `source_name`, keeping source authorization boundaries intact.
- `global` (or `true`): collapses repeated standard Kubernetes schemas into one indexed copy across all sources.
- `false` (or `off`): keeps every CRD's embedded copy separate.

### OpenAPI chunks

The chunker splits OpenAPI 3.x and Swagger 2.0 specifications (`chunk_type: "openapi_spec"`) by element. It splits a component schema further only when the schema exceeds 800 tokens. The following table shows how the chunker handles each kind of element:

| Element | Result |
|---|---|
| `info`, `security`, and `tags` | One chunk for each element |
| `servers` | One chunk for each server |
| Path operations, such as GET and POST | One chunk for each method |
| Components, such as schemas, security schemes, and responses | One chunk for each named component |
| Component schema of more than 800 tokens, with nested `properties` | The chunker recurses into the properties and creates separate chunks |
| Component schema of more than 800 tokens, with `items.properties` (an array schema) | The chunker recurses into the array item properties and creates separate chunks |

When the chunker splits a schema, the schema itself gets no chunk of its own. The chunker never splits a path operation, however large it is. The following table shows examples of the result:

| Element | Size and structure | Chunks |
|---|---|---|
| `components.schemas.User` | 200 tokens | One chunk |
| `components.schemas.Order` | 1,500 tokens, nested properties | Separate chunks for `Order.customer` and `Order.items` |
| Path operation `/users.post` | Large request and response | One chunk |

### AsyncAPI chunks

The chunker splits AsyncAPI 2.x and 3.x specifications (`chunk_type: "asyncapi_spec"`) by element. It splits a component schema further only when the schema exceeds 800 tokens. The following table shows how the chunker handles each kind of element:

| Element | Result |
|---|---|
| `info`, and the top-level `tags` of AsyncAPI 2.x | One chunk for each element |
| Other top-level fields, such as `id`, `defaultContentType`, and the `externalDocs` of AsyncAPI 2.x | One `root` chunk with all of them |
| `servers` | One chunk for each server |
| `channels` in AsyncAPI 2.x | One chunk for each `publish` or `subscribe` operation, and one chunk for the other fields of the channel |
| `channels` in AsyncAPI 3.x | One chunk for each channel, with its messages |
| `operations` in AsyncAPI 3.x | One chunk for each operation |
| Components, such as schemas, messages, and security schemes | One chunk for each named component |
| Component schema of more than 800 tokens, with nested `properties` or `items.properties` | One chunk for each property, at the first level that fits the limit |

When the chunker splits a schema, the schema itself gets no chunk of its own. The chunker never splits a channel, an operation, or a message, however large it is. Put a large message payload in `components.schemas` and reference it with `$ref`, so the chunker can split it.

An AsyncAPI 3.x operation only references its channel. Its chunk therefore gets the `channel_name` and `channel_address` of that channel in its metadata.

The following table shows examples of the result:

| Element | Version | Chunks |
|---|---|---|
| Channel `user/signedup` with a description and a `subscribe` operation | AsyncAPI 2.x | `channels.user/signedup` and `channels.user/signedup.subscribe` |
| Channel `userSignedUp` and operation `onUserSignUp` | AsyncAPI 3.x | `channels.userSignedUp` and `operations.onUserSignUp` |

### JSON Schema chunks

The chunker splits JSON Schema documents (`chunk_type: "json_schema"`) by property and definition. It splits a property further only when the property exceeds 800 tokens. The following table shows how the chunker handles each part of the schema:

| Part of the schema | Result |
|---|---|
| Root `title`, `description`, `$comment`, `examples`, or `default` | One root chunk, if any of these keys is present |
| Property of 800 tokens or fewer | One chunk with the property and its nested content |
| Property of more than 800 tokens, with nested `properties` | The chunker recurses into the nested properties |
| Property of more than 800 tokens, with `items.properties` (an array) | The chunker recurses into the array item properties |
| Definitions in `$defs`, or in `definitions` when there is no `$defs` | The same recursive logic as for properties |
| Boolean schemas and empty schemas (`{}`) | No chunk |

When the chunker splits a property or a definition, the property or definition gets no chunk of its own. Its children become property chunks. The following table shows examples of the result:

| Element | Size and structure | Chunks |
|---|---|---|
| `properties.username` | 30 tokens | One chunk |
| `properties.config` | 1,000 tokens, nested | Separate chunks for `config.database` and `config.cache` |
| `$defs.address` | 900 tokens, array items | Separate chunks for `$defs.address.items.street` and `$defs.address.items.city` |

## Extend the chunker

To extend the chunker, add a processing strategy or a tree walker. A processing strategy adds support for a new content type. A tree walker adds support for a new structured YAML specification.

You register both kinds of extension in a subclass of `OpenCraneConfig`. To load the subclass, see [Extend OpenCrane](../README.md#extend-opencrane).

## Add a processing strategy

To add support for a new content type, such as JSON, XML, or a custom Markdown component, complete the steps in this section.

### 1. Create a strategy class

A strategy implements the `ProcessingStrategy` interface. For a reference implementation, see `CodeChunkingStrategy` in `opencrane/rag/services/code_chunker.py`. The following example shows a strategy that handles text that starts with `{{custom}}`:

```python
from pathlib import Path
from typing import List
from opencrane.rag.services.base_strategy import ProcessingStrategy
from opencrane.rag.services.utils.chunk_id_generator import generate_unique_chunk_id
from opencrane.shared.models.chunk import Chunk
from opencrane.shared.utils.token_counter import get_token_count

class MyCustomStrategy(ProcessingStrategy):
    def can_process(self, node) -> bool:
        """Check if this strategy can handle the node."""
        return hasattr(node, 'text') and node.text.startswith('{{custom}}')

    def process(self, node, source_file: Path) -> List[Chunk]:
        """Process node into chunks."""
        content = node.text.removeprefix('{{custom}}').strip()
        metadata = {}

        chunk = Chunk(
            chunk_id=generate_unique_chunk_id(content, str(source_file), "prose", metadata),
            content=content,
            source_file=str(source_file),
            chunk_type="prose",
            metadata=metadata,
            token_count=get_token_count(content)
        )
        return [chunk]
```

The example creates `prose` chunks, so the chunk model checks their metadata. Prose chunks accept the keys that your strategies declare in `metadata_keys`, and the following built-in keys. OpenCrane sets most of the built-in keys after the strategies run:

- `source_url`
- `breadcrumb_path`
- `section_anchor`
- `heading_path`
- `clause_id`
- `parent_chunk_id`
- `position`
- `prev_chunk_id`
- `next_chunk_id`
- `doc_order`

To give the chunks a custom chunk type, pass a name such as `"custom_block"` as `chunk_type` and to `generate_unique_chunk_id`. A custom chunk type accepts any metadata keys. For the naming rules, see [Custom chunk types](#custom-chunk-types).

### 2. Register the strategy

Save the strategy class as `.opencrane/my_strategies.py`, next to `extensions.py`. When OpenCrane loads `extensions.py`, it adds that directory to the Python import path, so the import in the following example works.

The following example registers the strategy in your configuration class and places it second in the list:

```python
# .opencrane/extensions.py
from opencrane import OpenCraneConfig
from opencrane.rag.services.details_chunker import DetailsChunkingStrategy
from opencrane.rag.services.yaml_chunker import YamlChunkingStrategy
from opencrane.rag.services.code_chunker import CodeChunkingStrategy
from opencrane.rag.services.table_chunker import TableChunkingStrategy
from opencrane.rag.services.list_chunker import ListChunkingStrategy
from opencrane.rag.services.prose_chunker import ProseChunkingStrategy
from my_strategies import MyCustomStrategy

class Config(OpenCraneConfig):
    chunking_strategies = [
        DetailsChunkingStrategy(),  # <details> blocks, wherever it is listed
        YamlChunkingStrategy(),   # Priority 1: YAML (delegates to tree walkers)
        MyCustomStrategy(),       # Priority 2: Your custom strategy
        CodeChunkingStrategy(),   # Priority 3: Fenced code blocks
        TableChunkingStrategy(),  # Priority 4: Markdown tables
        ListChunkingStrategy(),   # Priority 5: Markdown lists
        ProseChunkingStrategy(),  # Priority 6: Prose (fallback)
    ]
```

> [!IMPORTANT]
> The first strategy that matches the content and returns chunks handles it. A strategy that returns no chunks passes the content to the next strategy. Place specific strategies before general ones.

The chunker uses your strategy the next time you run `opencrane chunk`.

## Add a strategy for a content block

A content block is a component that a page writes as a tag around ordinary Markdown, such as an MDX `<Tabs>` component or an HTML `<details>` element. Only your project knows what its components mean, so OpenCrane handles a component only when a strategy declares its tag. The built-in `DetailsChunkingStrategy` in `opencrane/rag/services/details_chunker.py` is a reference implementation.

A strategy for a content block uses three parts of `ProcessingStrategy`:

- `block_tags`: the tag names that the strategy owns, such as `("Tabs",)`. The names match exactly, so `Tabs` and `tabs` are different tags. The chunker keeps each block of these tags whole and gives it to the strategy, wherever the strategy is in `chunking_strategies`. A block opens on a line that starts with `<Tabs>` or `<Tabs ` at its first column, and closes at the matching `</Tabs>`. A tag inside a code fence, an inline code span or a sentence does not open or close a block. An indented tag, for example inside a list item, stays part of the surrounding content. A block that is never closed ends at the end of its page. Two strategies cannot declare the same tag.
- `chunk_text(text, node, source_file)`: chunks text that the strategy cuts out of its block, such as the body of one tab, the way the chunker chunks any part of a page. Lists, tables, code and YAML inside the text get their own chunks, a block of another declared tag inside it goes to its own strategy, and the chunks keep the headings above the block. To give the chunks a title, put it on top of the text as a Markdown heading. Calls can nest up to eight levels deep. Deeper text is chunked without the strategies that declare `block_tags`, and the chunker logs a warning.
- `metadata_keys`: the metadata keys that the strategy adds to prose chunks, each with a one-line description. Prose chunks accept only declared keys and built-in keys, and `get_metadata_schema` lists the declared keys for AI agents.

The following example handles a `<Note title="...">` component. It chunks the body under the title and records the title on each chunk:

```python
import re
from pathlib import Path
from typing import List
from opencrane.rag.services.base_strategy import ProcessingStrategy
from opencrane.shared.models.chunk import Chunk

class NoteStrategy(ProcessingStrategy):
    block_tags = ("Note",)
    metadata_keys = {"note_title": "Title of the Note component the chunk comes from."}

    def can_process(self, node) -> bool:
        return getattr(node, "block_tag", None) == "Note"

    def process(self, node, source_file: Path) -> List[Chunk]:
        lines = node.text.split("\n")
        title = re.search(r'title="([^"]*)"', lines[0])
        title = title.group(1) if title else ""
        body = "\n".join(lines[1:-1])
        chunks = self.chunk_text(f"### {title}\n\n{body}" if title else body, node, source_file)
        for chunk in chunks:
            chunk.metadata["note_title"] = title
        return chunks
```

A heading inside a content block counts for the block only. The sections after the block keep the headings from before it, and so does each part that the strategy sends through `chunk_text` on its own. A heading right above a block stays in the heading path of the block's chunks. The `section_anchor` of a chunk from a block links to the heading above the block, because a title that a strategy adds has no anchor on the rendered page.

## Add a tree walker for a YAML specification

To add support for a new YAML-based specification, such as Arazzo, complete the steps in this section. Only the optional step 3 changes the OpenCrane package itself.

The walker runs on every YAML document that `YamlChunkingStrategy` handles. The first walker in `yaml_tree_walkers` whose `can_handle` returns `True` processes the document. The built-in AsyncAPI walker is an exception, as [Register the walker](#2-register-the-walker) describes.

### 1. Create a tree walker class

A walker can set a custom chunk type. For the naming rules, see [Custom chunk types](#custom-chunk-types).

The following example walks Arazzo specifications and sets the custom chunk type `"arazzo_spec"`:

```python
from typing import List, Dict, Any
from opencrane.walkers import YamlTreeWalker
from opencrane.shared.models.chunk import Chunk
from opencrane.shared.utils.token_counter import get_token_count
import yaml

class ArazzoTreeWalker(YamlTreeWalker):
    """Walk Arazzo specification trees and generate element-based chunks."""

    @classmethod
    def can_handle(cls, doc: dict) -> bool:
        """Return True for Arazzo documents."""
        return "arazzo" in doc and "workflows" in doc

    def __init__(self, yaml_dict: Dict[str, Any], source_url: str,
                 source_file=None, original_yaml_file: str | None = None):
        """Initialize Arazzo tree walker."""
        super().__init__(yaml_dict, source_url, source_file, original_yaml_file)
        self.arazzo_version = self._extract_arazzo_version()

    def _extract_arazzo_version(self) -> str:
        """Extract Arazzo version from spec."""
        return self.yaml_dict.get("arazzo", "unknown")

    def walk(self) -> List[Chunk]:
        """Walk Arazzo tree and generate chunks for each element."""
        self.chunks = []

        # Process top-level elements
        if "info" in self.yaml_dict:
            self._process_info(self.yaml_dict["info"])

        if "workflows" in self.yaml_dict:
            self._process_workflows(self.yaml_dict["workflows"])

        if "components" in self.yaml_dict:
            self._process_components(self.yaml_dict["components"])

        # Assign neighbor relationships
        self._assign_neighbor_relationships()

        return self.chunks

    def _process_info(self, info: Dict[str, Any]) -> None:
        """Process info section."""
        yaml_str = yaml.dump(info, default_flow_style=False)
        token_count = get_token_count(yaml_str)
        source_file = self.source_file or self.source_url
        metadata = {
            "source_url": self.source_url,
            "breadcrumb_path": "info",
            "logical_parent": "root",
            "neighbor_chunks": [],
            "original_format": "yaml",
            "schema_type": "arazzo",
            "arazzo_version": self.arazzo_version,
            "arazzo_element": "info"
        }

        chunk = Chunk(
            chunk_id=self._generate_chunk_id(
                content=info,
                chunk_type="arazzo_spec",
                metadata=metadata,
                source_file=source_file
            ),
            content=info,
            source_file=source_file,
            chunk_type="arazzo_spec",
            token_count=token_count,
            metadata=metadata
        )

        self.chunks.append(chunk)

    def _process_workflows(self, workflows: List[Dict[str, Any]]) -> None:
        """Process workflows section (sequences of API calls)."""
        # Similar implementation to _process_info
        # Create chunks for each workflow
        pass

    def _process_components(self, components: Dict[str, Any]) -> None:
        """Process reusable components (inputs, parameters, and so on)."""
        # Similar implementation
        pass

    def _assign_neighbor_relationships(self) -> None:
        """Identify and assign sibling relationships."""
        # Group chunks by logical_parent
        parent_groups: Dict[str, List[Chunk]] = {}
        for chunk in self.chunks:
            parent = chunk.metadata.get("logical_parent", "")
            if parent not in parent_groups:
                parent_groups[parent] = []
            parent_groups[parent].append(chunk)

        # Set neighbors for each group
        for parent, siblings in parent_groups.items():
            if len(siblings) <= 1:
                continue
            for chunk in siblings:
                neighbor_ids = [s.chunk_id for s in siblings if s.chunk_id != chunk.chunk_id]
                chunk.metadata["neighbor_chunks"] = neighbor_ids
```

### 2. Register the walker

Save the walker class as `.opencrane/my_walkers.py`, next to `extensions.py`.

The following example adds the walker after the built-in walkers in your configuration class:

```python
# .opencrane/extensions.py
from opencrane import OpenCraneConfig
from my_walkers import ArazzoTreeWalker

class Config(OpenCraneConfig):
    yaml_tree_walkers = [
        *OpenCraneConfig.yaml_tree_walkers,
        ArazzoTreeWalker,
    ]
```

The built-in AsyncAPI walker is an exception to the list order. When your walker also accepts an AsyncAPI document, your walker processes it, even when yours is later in the list. A project with its own AsyncAPI walker therefore keeps its chunks. The exception does not cover a block that the code strategy handles, because that strategy uses only the built-in tree walkers. This can happen in a small file without an `llms.txt` index, when the opening fence of the block has text after the language, such as a title. To have your walker process the block, remove that text. Search results show these chunks as YAML with location comments, and `get_yaml_definition` returns them. To use the built-in walker instead, remove yours from the list.

### 3. (Optional) Document the chunk type in OpenCrane

For a custom chunk type, `get_metadata_schema(chunk_type="arazzo_spec")` returns only the universal metadata fields. To also return the fields of the new chunk type, change the OpenCrane package in the following places:

- Add the new chunk type and its metadata fields to [Chunk metadata schema](../opencrane/mcp/metadata-schema.md). The `get_metadata_schema` Model Context Protocol (MCP) tool returns this file.
- Add the chunk type to `_CHUNK_TYPE_SECTION_HEADINGS` in `opencrane/mcp/server.py`, so `get_metadata_schema(chunk_type=...)` returns its section.

The MCP server shows only `crd_definition`, `openapi_spec`, `asyncapi_spec`, and `json_schema` chunks as YAML with location comments. To show the new chunk type the same way, add it to `_YAML_CHUNK_TYPES` in `opencrane/mcp/server.py`.

The chunker uses your walker the next time you run `opencrane chunk`.
