"""Schema viewer: an MCP App that shows a CRD or OpenAPI document as a tree.

Experimental, and off unless ``SCHEMA_VIEWER=true``. The index holds a schema as many
chunks, so ``show_schema`` puts the document of one chunk together again from
the chunks' paths. The page in ``schema_viewer.html`` draws it.
"""

import importlib.resources
import json
import logging
import os
import re

from mcp.server.apps import Apps
from mcp.types import TextContent, Tool

logger = logging.getLogger(__name__)

TOOL_NAME = "show_schema"
RESOURCE_URI = "ui://opencrane/schema-viewer.html"

# Set on an object or array that the walker split into chunks of its fields.
# The index has no text of the object itself, so its description and its
# ``required`` list are unknown.
SPLIT_KEY = "x-opencrane-split"

_SUPPORTED_TYPES = ("crd_definition", "openapi_spec")

INCOMPLETE_NOTE = "The index did not return every part of this schema, so some parts can be missing."
MIXED_NOTE = (
    "The index has more than one schema with this source and version and cannot tell them apart, "
    "so the tree can mix their parts."
)

# The most rows that one Milvus query returns.
_ROW_CAP = 16384

# The text answer names at most this many fields or endpoints.
_OUTLINE_ENTRIES = 40


def enabled() -> bool:
    """True when ``SCHEMA_VIEWER=true``."""
    return os.getenv("SCHEMA_VIEWER", "").strip().lower() == "true"


def extensions() -> list:
    """The MCP Apps extension with the viewer page, or nothing when the viewer is off."""
    if not enabled():
        return []
    apps = Apps()
    html = importlib.resources.files("opencrane.mcp").joinpath("schema_viewer.html")
    apps.add_html_resource(
        RESOURCE_URI, html.read_text(encoding="utf-8"), name="schema-viewer", title="Schema viewer"
    )
    return [apps]


def available() -> bool:
    """True when the viewer is on and the index has a schema that it can show."""
    from opencrane.mcp import server as s

    return enabled() and bool(s._get_indexed_chunk_types() & set(_SUPPORTED_TYPES))


def tool() -> Tool:
    """The ``show_schema`` tool, linked to the viewer page."""
    from opencrane.mcp import server as s

    return Tool(
        name=TOOL_NAME,
        title="Show schema",
        description=(
            "Show the user an interactive tree of a whole Kubernetes CRD or OpenAPI document. "
            "Call it when the user wants to see or browse a schema. Pass the chunk_id of any "
            "crd_definition or openapi_spec result of search_docs. The tree opens at that chunk. "
            "To read a definition yourself, use get_yaml_definition."
        ),
        input_schema={
            "type": "object",
            "properties": {
                "chunk_id": {
                    "type": "string",
                    "description": "The chunk_id of a crd_definition or openapi_spec search result.",
                }
            },
            "required": ["chunk_id"],
        },
        annotations=s.BUILTIN_TOOL_ANNOTATIONS,
        _meta={"ui": {"resourceUri": RESOURCE_URI}},
    )


async def show_schema(arguments: dict) -> list:
    """Return the document that a chunk belongs to, for the viewer page and as a text outline."""
    from opencrane.mcp import server as s

    chunk_id = arguments["chunk_id"]
    permitted = s._permitted_sources()
    row = s.get_milvus_service().get_chunk(chunk_id)
    # A chunk of a source that the caller may not read is reported as missing.
    if not row or (permitted is not None and row.get("source_name") not in permitted):
        return s._not_found(f"Chunk not found: {chunk_id}", permitted)
    row = s._with_metadata(row)
    chunk_type = row["chunk_type"]
    if chunk_type not in _SUPPORTED_TYPES:
        return s._failure(
            f"Chunk {chunk_id} has the type {chunk_type}. show_schema shows only "
            f"{' and '.join(_SUPPORTED_TYPES)} chunks."
        )

    source = row.get("source_name")
    # A bundle without source markers gives chunks without a source name.
    found = s.get_milvus_service().query_by_field(
        "chunk_type", chunk_type, limit=_ROW_CAP, source_names=[source] if source else None
    )
    key = _document_key(row)
    others = [r for r in map(s._with_metadata, found) if _document_key(r) == key and r["chunk_id"] != chunk_id]
    view = build_view(row, others)
    view["incomplete"] = len(found) >= _ROW_CAP or all(r["chunk_id"] != chunk_id for r in found)
    return s.StructuredContent([TextContent(type="text", text=_outline(view))], view)


def _document_key(row: dict) -> tuple:
    """What the chunks of one document have in common.

    Two documents can still share a key, for example two OpenAPI documents of
    one version on one page. ``build_view`` reports that case.
    """
    meta = row["metadata"]
    return (
        row.get("source_name"),
        meta.get("source_url"),
        meta.get("original_yaml_file"),
        meta.get("crd_kind"),
        meta.get("crd_api_version"),
        meta.get("openapi_version"),
    )


def build_view(row: dict, others: list[dict]) -> dict:
    """The ``structuredContent`` that the page draws.

    Args:
        row: The requested chunk, with parsed ``metadata``.
        others: The other chunks of the same document.
    """
    crd = row["chunk_type"] == "crd_definition"
    path_of = _crd_path if crd else _openapi_path
    parts = []
    skipped = 0
    # Milvus returns rows in no useful order, and the index does not record the
    # order of the fields.
    for member in sorted([row, *others], key=lambda r: str(r["metadata"].get("breadcrumb_path"))):
        path = path_of(member["metadata"])
        try:
            content = json.loads(member["content"])
        except (json.JSONDecodeError, TypeError):
            path = None  # The index cut a chunk that is over the column size.
        if path:
            parts.append((tuple(path), content, member is row))
        else:
            skipped += 1

    # When two documents have a chunk at one path, the requested chunk stays,
    # or else the first one.
    kept: dict[tuple, object] = {}
    parents: set[tuple] = set()
    mixed = False
    for path, content, _ in sorted(parts, key=lambda part: not part[2]):
        above = {path[:length] for length in range(1, len(path))}
        if path in parents or above & kept.keys() or kept.get(path, content) != content:
            mixed = True
            continue
        kept[path] = content
        parents |= above

    document: dict = {}
    for path, _, _ in parts:
        if path in kept:
            _place(document, path, kept[path], schema_start=0 if crd else 3)

    meta = row["metadata"]
    if crd:
        title, subtitle = meta.get("crd_kind", ""), meta.get("crd_api_version", "")
    else:
        # The title of a mixed document can belong to the other document.
        info = {} if mixed else document.get("info") or {}
        title = info.get("title") or "OpenAPI"
        subtitle = " · ".join(
            part for part in (str(info.get("version") or ""), f"OpenAPI {meta.get('openapi_version')}") if part
        )
    return {
        "format": "crd" if crd else "openapi",
        "title": title,
        "subtitle": subtitle,
        "source_url": meta.get("source_url") or "",
        "focus": path_of(meta) or [],
        "skipped": skipped,
        "mixed": mixed,
        "document": document,
    }


def _crd_path(meta: dict) -> list[str] | None:
    """``spec.pools.items.name`` as the path of that field in the JSON Schema."""
    dotted = str(meta.get("crd_property_path") or "")
    if not dotted:
        return None
    # A field name can contain dots. The breadcrumb is the parent plus the name,
    # except for a direct field of spec.
    breadcrumb, parent = str(meta.get("breadcrumb_path") or ""), f"{meta.get('logical_parent')}."
    name = breadcrumb.removeprefix(parent) if breadcrumb.startswith(parent) else dotted.removeprefix("spec.")
    path: list[str] = []
    for index, token in enumerate(dotted.removesuffix(f".{name}").split(".")):
        # The walker writes "items" for the entries of an array. A field named
        # "items" that was split reads the same, except directly under spec,
        # which is never an array.
        if token == "items" and index > 1:
            path.append("items")
        else:
            path += ["properties", token]
    return [*path, "properties", name]


def _openapi_path(meta: dict) -> list[str] | None:
    """The path of the chunk in the OpenAPI document."""
    if meta.get("endpoint_path"):
        return ["paths", meta["endpoint_path"], meta["http_method"]]
    breadcrumb = str(meta.get("breadcrumb_path") or "")
    if breadcrumb.startswith("servers["):
        return ["servers", breadcrumb[len("servers["):-1]]
    if not breadcrumb.startswith("components."):
        return [breadcrumb] if breadcrumb else None
    kind = meta.get("component_type")
    # Names can contain dots, so take them from the metadata.
    name = meta.get("schema_name") or breadcrumb.removeprefix(f"components.{kind}.")
    path = ["components", kind, name]
    field = meta.get("property_name")
    if not field:
        return path
    # What is left is "properties", or for example "properties.address.properties".
    rest = breadcrumb.removeprefix(".".join(path) + ".").removesuffix(f".{field}")
    for part in re.split(r"(?:^|\.)((?:items\.)?properties)(?:\.|$)", rest):
        path += part.split(".") if part in ("properties", "items.properties") else [part] if part else []
    return [*path, field]


def _place(document: dict, path: tuple, content, schema_start: int) -> None:
    """Put *content* at *path*, and mark the schemas above it that have no own chunk.

    JSON Schema keywords start at the index *schema_start* of *path*. Before
    it, "items" and "properties" are names.
    """
    keywords, index = set(), schema_start
    while index < len(path):
        keywords.add(index)
        index += 2 if path[index] == "properties" else 1

    node = document
    for index, step in enumerate(path[:-1]):
        # The root of a CRD is no field, so it gets no mark.
        if index and index in keywords:
            node.setdefault(SPLIT_KEY, True)
            node.setdefault("type", "object" if step == "properties" else "array")
        node = node.setdefault(step, {})
    node[path[-1]] = content


def _outline(view: dict) -> str:
    """The text answer: what the model sees, and all that a client without Apps shows."""
    document = view["document"]
    if view["format"] == "crd":
        spec = document.get("properties", {}).get("spec", {}).get("properties", {})
        label = "Fields of spec"
        entries = [
            f"{name} ({schema.get('type', 'any') if isinstance(schema, dict) else 'any'})"
            for name, schema in spec.items()
        ]
    else:
        label = "Endpoints"
        entries = [
            " ".join(filter(None, [method.upper(), path, str(operation.get("summary") or "")]))
            for path, methods in document.get("paths", {}).items()
            for method, operation in methods.items()
        ]
    lines = [
        f"{view['title']} ({view['subtitle']})",
        f"Source: {view['source_url']}",
        "A client that supports MCP Apps shows the user the full schema as a tree.",
        "",
        f"{label}:",
        *(f"- {entry}" for entry in entries[:_OUTLINE_ENTRIES]),
    ]
    if len(entries) > _OUTLINE_ENTRIES:
        lines.append(f"- and {len(entries) - _OUTLINE_ENTRIES} more")
    if view["skipped"]:
        lines.append(f"\nParts of the schema that could not be read from the index: {view['skipped']}.")
    if view["incomplete"]:
        lines.append(f"\n{INCOMPLETE_NOTE}")
    if view["mixed"]:
        lines.append(f"\n{MIXED_NOTE}")
    return "\n".join(lines)
