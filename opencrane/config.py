"""OpenCrane base configuration class.

Subclass OpenCraneConfig to register project-specific fence types,
chunking strategies, and YAML tree walkers.
"""

import re
from pathlib import Path
from typing import Callable, Dict, List

from opencrane.fences import CodeFenceConfig, inline_file
from opencrane.rag.services.base_strategy import ProcessingStrategy
from opencrane.rag.services.yaml_chunker import YamlChunkingStrategy
from opencrane.rag.services.code_chunker import CodeChunkingStrategy
from opencrane.rag.services.table_chunker import TableChunkingStrategy
from opencrane.rag.services.list_chunker import ListChunkingStrategy
from opencrane.rag.services.prose_chunker import ProseChunkingStrategy
from opencrane.rag.services.details_chunker import DetailsChunkingStrategy
from opencrane.rag.generate_llms_txt import slugify
from opencrane.walkers import K8sCRDTreeWalker, OpenAPITreeWalker, AsyncAPITreeWalker, JsonSchemaTreeWalker


# Built-in anchor-slug builders, selectable via
# ``OpenCraneConfig.section_anchor_style`` (and the ``section_anchor_style``
# key in ``.opencrane/config.yaml``). ``slugify`` is the generic default
# (lowercase, non-alphanumeric runs → ``-``) that matches GitBook/GitHub-style
# anchors. Add an entry here to ship a new named style; for a project-specific
# rule, override ``section_anchor_for`` instead.
ANCHOR_STYLE_BUILDERS: Dict[str, Callable[[str], str]] = {
    "generic": slugify,
}

# Default ``OpenCraneConfig.section_clause_pattern``: a leading clause number
# (``5``, ``5.4.1.2.2.8``, ``4c.4.3``, ``6.1.1.2a``, ``16.1.4B.1``), an annex
# clause (``C.4.4.2``) or an annex heading (``Annex C``), followed by
# whitespace, ``:`` or the end of the title. A trailing ``.`` (``1. Install``)
# is tolerated but not part of the id.
DEFAULT_SECTION_CLAUSE_PATTERN = (
    r"(Annex\s+[A-Z]{1,2}|(?:\d+[A-Za-z]?|[A-Z])(?:\.\d+[A-Za-z]?)+|\d+[A-Za-z]?)"
    r"\.?(?=\s|:|$)"
)


class OpenCraneConfig:
    """Base configuration class for OpenCrane.

    Subclass this to register project-specific fence types, chunking strategies,
    and YAML tree walkers.

    Example:
        class MyConfig(OpenCraneConfig):
            fence_types = {
                "openapi": CodeFenceConfig(fence_type="openapi", handler=my_openapi_handler),
            }
    """

    # Built-in fence types — treat block content as a relative file path and
    # inline the file with a source URL section marker.
    fence_types: Dict[str, CodeFenceConfig] = {
        "openapi":      CodeFenceConfig(fence_type="openapi",      handler=inline_file),
        "asyncapi":     CodeFenceConfig(fence_type="asyncapi",     handler=inline_file),
        "crd":          CodeFenceConfig(fence_type="crd",          handler=inline_file),
        "json-schema":  CodeFenceConfig(fence_type="json-schema",  handler=inline_file),
    }

    # Markdown preprocessors applied in order by the ``llms`` step to every
    # Markdown file before it builds ``llms-full.txt``. Each entry is a callable
    # ``(content, file_path, project_name) -> str``: ``content`` is the file
    # body after the frontmatter is read (so the page title still comes from
    # the frontmatter), ``file_path`` the path of the file, and
    # ``project_name`` the name of its source. It returns the new body. Use it
    # to rewrite syntax that the chunker does not read, such as Starlight
    # ``:::note`` asides or MDX components. Default empty.
    markdown_preprocessors: List[Callable[[str, Path, str], str]] = []

    # Chunking strategies applied in order (first match wins).
    chunking_strategies: List[ProcessingStrategy] = [
        DetailsChunkingStrategy(),
        YamlChunkingStrategy(),
        CodeChunkingStrategy(),
        TableChunkingStrategy(),
        ListChunkingStrategy(),
        ProseChunkingStrategy(),
    ]

    # YAML tree walker classes for structured YAML chunking.
    # CRD, OpenAPI, AsyncAPI, JSON Schema are generic formats included by default.
    # These are classes (not instances) — they are instantiated at processing time
    # with the parsed YAML dict, source_url, and source_file arguments.
    yaml_tree_walkers: List = [
        K8sCRDTreeWalker,
        OpenAPITreeWalker,
        AsyncAPITreeWalker,
        JsonSchemaTreeWalker,
    ]

    # Auth escape-hatch hooks for ``auth.type: custom`` (Layer-1 authentication).
    # Set ``token_verifier`` to a ``TokenVerifier`` instance (resource-server mode) or
    # ``auth_provider`` to an ``OAuthAuthorizationServerProvider`` instance (self-hosted
    # authorization-server mode).  Both default to ``None`` (open — no auth).
    token_verifier = None
    auth_provider = None

    # ASGI middleware applied around the HTTP MCP app (Layer-1/Layer-2 escape hatch).
    # Each entry is a callable ``(app) -> asgi_app`` — typically a class whose
    # ``__init__(self, app)`` stores the wrapped app and which implements
    # ``async __call__(self, scope, receive, send)``. Entries are applied as the
    # outermost layers (first entry is outermost, so it runs first) and may call
    # ``opencrane.mcp.auth.runtime.set_allowed_sources(...)`` to declare the
    # request's permitted source names before the tool executes. Default empty.
    middleware: list = []

    # Optional reranker for ``search_docs``: an object with a
    # ``rerank(query, candidates) -> list[dict]`` method, or a plain callable with
    # that signature (protocol documented in ``opencrane.mcp.services.reranker``).
    # It receives the final candidate list of every search mode (after hybrid
    # fusion), ``RERANK_DEPTH`` candidates deep, and returns them reordered
    # (optionally rescored via ``distance`` and/or truncated); the server then
    # cuts to ``limit``. Takes precedence over the built-in cross-encoder selected
    # by the ``RERANKER_MODEL`` env var. ``None`` (default) = no reranking.
    reranker = None

    # Custom MCP tools served next to the built-in ones on both transports
    # (stdio and HTTP). Each entry is an ``opencrane.ExtraTool``; see
    # ``opencrane/mcp/extra_tools.py``. A name that collides with a built-in
    # tool or another extra tool stops the server at startup. Default empty.
    extra_tools: list = []

    # Each markdown sub-section chunk records a ``section_anchor`` in its
    # metadata — the in-page anchor slug of its nearest section heading — so
    # consumers can link straight to the section as
    # ``{source_url}#{section_anchor}`` while ``source_url`` stays a clean page
    # link. ``section_anchor_style`` picks a builder from ``ANCHOR_STYLE_BUILDERS``
    # ("generic" by default; "none" disables anchors entirely). It is settable
    # from ``.opencrane/config.yaml`` via the ``section_anchor_style`` key — no
    # subclass required. For a project-specific slug rule, override
    # ``section_anchor_for`` in .opencrane/extensions.py:Config.
    section_anchor_style: str = "generic"

    # Prose navigation metadata. When enabled, every prose chunk records its
    # full ``heading_path`` (heading ancestry within its page), an optional
    # ``clause_id`` taken from its section heading, its ``position`` among the
    # page's prose chunks, and links to its parent section chunk and its
    # previous/next prose chunk (``parent_chunk_id`` / ``prev_chunk_id`` /
    # ``next_chunk_id``). Metadata is neither embedded nor BM25-indexed, so
    # rankings are unaffected. The MCP ``get_section`` tool reads these fields.
    prose_navigation: bool = True

    # Regex that pulls a section/clause identifier out of a heading title. The
    # first capture group is the clause id (the whole match when the pattern has
    # no group). The default recognises numbered headings such as
    # ``5.4.1.2.2.8 Title``, ``4c.4.3``, ``6.1.1.2a``, ``16.1.4B.1``, ``C.4.4.2``
    # and ``Annex C``. Set to ``"none"`` (or empty) to record no clause ids.
    # Settable from ``.opencrane/config.yaml`` via ``section_clause_pattern``.
    section_clause_pattern: str = DEFAULT_SECTION_CLAUSE_PATTERN

    def section_clause_for(self, heading: str | None) -> str | None:
        """Return the clause identifier of *heading*, or ``None``.

        Applies ``section_clause_pattern`` at the start of the heading title.
        Subclasses may override this for a project-specific rule.
        """
        pattern = (self.section_clause_pattern or "").strip()
        if not heading or not pattern or pattern == "none":
            return None
        match = re.match(pattern, heading.strip())
        if not match:
            return None
        clause = (match.group(1) if match.re.groups else match.group(0)) or ""
        return clause.strip() or None

    def section_anchor_for(self, heading: str | None) -> str | None:
        """Return the in-page anchor slug for a chunk under *heading*.

        The default resolves ``section_anchor_style`` against
        ``ANCHOR_STYLE_BUILDERS``. Returns ``None`` when there is no heading,
        the style is ``"none"``, or the style is unknown. Subclasses may
        override this to implement a custom slug rule; an override takes
        precedence over ``section_anchor_style``.

        Args:
            heading: The nearest section heading above the chunk, or ``None``.

        Returns:
            A URL-fragment slug (no leading ``#``), or ``None`` for no anchor.
        """
        if not heading or self.section_anchor_style == "none":
            return None
        builder = ANCHOR_STYLE_BUILDERS.get(self.section_anchor_style)
        if builder is None:
            return None
        return builder(heading)
