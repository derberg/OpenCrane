"""Schema viewer: an MCP App that shows a CRD or OpenAPI document as a tree.

Experimental, and off unless ``SCHEMA_VIEWER=true``. The index holds a schema as many
chunks, so ``show_schema`` puts the document of one chunk together again from
the chunks' paths. The page in ``schema_viewer.html`` draws it.
"""

import importlib.resources
import json
import logging
import os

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

INCOMPLETE_NOTE = "The source has too many schema chunks to read at once, so parts of this schema can be missing."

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
    rows = [r for r in map(s._with_metadata, found) if _document_key(r) == key]
    view = build_view(row, rows)
    view["incomplete"] = len(found) >= _ROW_CAP
    return s.StructuredContent([TextContent(type="text", text=_outline(view))], view)


def _document_key(row: dict) -> tuple:
    """What the chunks of one document have in common."""
    meta = row["metadata"]
    return (
        row.get("source_name"),
        meta.get("source_url"),
        meta.get("original_yaml_file"),
        meta.get("crd_kind"),
        meta.get("crd_api_version"),
        meta.get("openapi_version"),
    )


def build_view(row: dict, rows: list[dict]) -> dict:
    """The ``structuredContent`` that the page draws.

    Args:
        row: The requested chunk, with parsed ``metadata``.
        rows: Every chunk of the same document, *row* included.
    """
    crd = row["chunk_type"] == "crd_definition"
    path_of = _crd_path if crd else _openapi_path
    document: dict = {}
    skipped = 0
    # Milvus returns rows in no useful order, and the index does not record the
    # order of the fields.
    for member in sorted(rows, key=lambda r: str(r["metadata"].get("breadcrumb_path"))):
        path = path_of(member["metadata"])
        try:
            content = json.loads(member["content"])
        except (json.JSONDecodeError, TypeError):
            path = None  # The index cut a chunk that is over the column size.
        if not path:
            skipped += 1
            continue
        _place(document, path, content)

    meta = row["metadata"]
    if crd:
        title, subtitle = meta.get("crd_kind", ""), meta.get("crd_api_version", "")
    else:
        info = document.get("info") or {}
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
        "document": document,
    }


def _crd_path(meta: dict) -> list[str] | None:
    """``spec.pools.items.name`` as the path of that field in the JSON Schema."""
    tokens = str(meta.get("crd_property_path") or "").split(".")
    if tokens == [""]:
        return None
    path: list[str] = []
    for index, token in enumerate(tokens):
        # The walker writes "items" for the entries of an array, never as the
        # last token. A field named "items" that was split reads the same.
        if token == "items" and 0 < index < len(tokens) - 1:
            path.append("items")
        else:
            path += ["properties", token]
    return path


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
    # A component name can contain dots, so take it from the metadata.
    name = meta.get("schema_name") or breadcrumb.removeprefix(f"components.{kind}.")
    path = ["components", kind, name]
    rest = breadcrumb.removeprefix(".".join(path)).lstrip(".")
    return path + (rest.split(".") if rest else [])


def _place(document: dict, path: list[str], content) -> None:
    """Put *content* at *path*, and mark the schemas above it that have no own chunk."""
    node = document
    for index, key in enumerate(path[:-1]):
        node = node.setdefault(key, {})
        following = path[index + 1]
        # Under "properties", the next key is a field name, even when it reads "items".
        if key != "properties" or index and path[index - 1] == "properties":
            if following in ("properties", "items"):
                node.setdefault(SPLIT_KEY, True)
                node.setdefault("type", "object" if following == "properties" else "array")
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
            " ".join(filter(None, [method.upper(), path, operation.get("summary", "")]))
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
        lines.append(f"\n{view['skipped']} parts of the schema could not be read from the index.")
    if view["incomplete"]:
        lines.append(f"\n{INCOMPLETE_NOTE}")
    return "\n".join(lines)
