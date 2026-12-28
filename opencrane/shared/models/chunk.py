"""Pydantic models for the Structure-Aware Hybrid Chunker."""

import re
from typing import Dict, Any, Mapping, Union
from pydantic import BaseModel, Field, PrivateAttr, field_validator, model_validator


# Chunk types that OpenCrane's own strategies and walkers emit. Each one has a
# fixed metadata contract, checked in Chunk.validate_content_and_metadata. The
# exception is asyncapi_spec: the docs used that name in their custom walker
# example, so a project walker can emit it with other metadata.
BUILTIN_CHUNK_TYPES = frozenset({
    "prose", "code_snippet", "crd_definition", "openapi_spec", "asyncapi_spec",
    "yaml_content", "json_schema", "list_item", "table_row",
})

# Width of the chunk_type VARCHAR column in the Milvus schema. A longer value
# cannot be indexed, so the model rejects it at chunking time.
CHUNK_TYPE_MAX_LENGTH = 32

_CHUNK_TYPE_PATTERN = re.compile(r"[A-Za-z0-9_-]+")

# Metadata keys a prose chunk may carry from OpenCrane's own strategies and
# the chunker's post-passes.
BUILTIN_PROSE_METADATA_KEYS = frozenset({
    "source_url", "breadcrumb_path", "section_anchor",
    # Navigation metadata (see _annotate_prose_navigation in rag/chunker.py)
    "heading_path", "clause_id", "parent_chunk_id", "position",
    "prev_chunk_id", "next_chunk_id", "doc_order",
})

# Keys that the configured strategies declare in ``metadata_keys``, with their
# descriptions. FileProcessor registers them before any strategy runs.
_declared_metadata_keys: Dict[str, str] = {}


def register_metadata_keys(keys: Mapping[str, str]) -> None:
    """Replace the declared metadata keys that prose chunks accept."""
    global _declared_metadata_keys
    _declared_metadata_keys = dict(keys)


def declared_metadata_keys() -> Dict[str, str]:
    """Return the declared metadata keys and their descriptions."""
    return dict(_declared_metadata_keys)


def is_valid_chunk_type(value: object) -> bool:
    """Return True when ``value`` can be used as a chunk_type.

    A valid chunk type is a string of letters, digits, ``_`` and ``-`` that
    fits the Milvus column. The rule keeps custom types safe to place in a
    Milvus filter expression.
    """
    return (
        isinstance(value, str)
        and len(value) <= CHUNK_TYPE_MAX_LENGTH
        and _CHUNK_TYPE_PATTERN.fullmatch(value) is not None
    )


class Chunk(BaseModel):
    """Represents a chunk of processed documentation."""

    chunk_id: str | None = Field(None, description="Unique identifier (UUID) for the chunk")
    content: Union[str, Dict[str, Any], list] = Field(..., description="Chunk payload: string for prose/code, dict/list for YAML")
    source_file: str = Field(..., description="Absolute or repo-relative path of the source file")
    source_name: str | None = Field(
        None,
        description="Human-readable source identifier (matches a key in .opencrane/config.yaml sources). Resolved from source_url at chunking time; None when no mapping matches."
    )
    chunk_type: str = Field(
        ...,
        description=(
            "Categorizes processing strategy. One of BUILTIN_CHUNK_TYPES, or a custom "
            "type of letters, digits, '_' and '-', at most CHUNK_TYPE_MAX_LENGTH characters"
        ),
    )
    metadata: Dict[str, Any] = Field(default_factory=dict, description="Contextual data")
    token_count: int = Field(..., ge=0, description="Tokens per standard tokenizer")
    # TODO: line_start is currently unused (always None). Would require tracking line numbers during
    # document parsing. Kept for future use if line-level source tracking is implemented.
    line_start: int | None = Field(None, description="Starting line number in source file (1-indexed)")
    # Heading lines of sections the prose chunker dropped (no text of their own)
    # right before this chunk. Not serialized; read by the chunker's prose
    # navigation pass so heading ancestry includes them.
    _preceding_headings: list = PrivateAttr(default_factory=list)
    # Headings right above the declared block this chunk opens. The prose
    # navigation pass applies them before the block, so they outlast it.
    _outer_headings: list = PrivateAttr(default_factory=list)
    # True when the chunk comes from inside a declared content block. Not
    # serialized; the prose navigation pass keeps the block's headings out of
    # the sections that follow the block.
    _in_block: bool = PrivateAttr(default=False)
    # Title of the heading above the outermost block the chunk comes from, or
    # None. A block's own titles have no anchor on the rendered page, so the
    # section anchor of a block chunk comes from this heading.
    _anchor_heading: str | None = PrivateAttr(default=None)
    # Which chunk_text call produced the chunk, and the headings in effect
    # where that call starts. Two parts of one block, such as two tabs, do not
    # share the headings inside them.
    _block_part: int | None = PrivateAttr(default=None)
    _part_ancestry: list = PrivateAttr(default_factory=list)
    # True when a code or YAML block has no page URL and its source_url is a
    # GitHub URL found in its own content. That URL does not name the page, so
    # the prose navigation pass treats the block as one without a URL.
    _url_from_content: bool = PrivateAttr(default=False)

    @field_validator("chunk_type")
    @classmethod
    def validate_chunk_type(cls, value: str) -> str:
        """Accept a built-in type or a custom identifier that fits the Milvus column."""
        if not is_valid_chunk_type(value):
            raise ValueError(
                "chunk_type must be 1 to "
                f"{CHUNK_TYPE_MAX_LENGTH} characters of letters, digits, '_' and '-'"
            )
        return value

    @model_validator(mode='after')
    def validate_content_and_metadata(self):
        """Validate content is non-empty and metadata matches chunk type."""
        # Validate content is non-empty
        if isinstance(self.content, str):
            if not self.content.strip():
                raise ValueError("string content must not be empty")
        elif isinstance(self.content, dict):
            if not self.content:
                raise ValueError("dict content must not be empty")
        elif isinstance(self.content, list):
            if not self.content:
                raise ValueError("list content must not be empty")
        
        # Validate metadata shape based on chunk_type
        if self.chunk_type == "prose":
            allowed_keys = BUILTIN_PROSE_METADATA_KEYS | _declared_metadata_keys.keys()
            invalid_keys = set(self.metadata.keys()) - allowed_keys
            if invalid_keys:
                raise ValueError("prose chunks must use supported metadata keys only")
        elif self.chunk_type == "code_snippet":
            if "language" not in self.metadata:
                raise ValueError("code_snippet chunks must have language in metadata")
        elif self.chunk_type == "crd_definition":
            required = ["breadcrumb_path", "logical_parent", "neighbor_chunks", 
                       "crd_kind", "crd_api_version", "crd_version", "crd_property_path"]
            missing = [f for f in required if f not in self.metadata]
            if missing:
                raise ValueError(f"crd_definition chunks must have {', '.join(missing)} in metadata")
            if not isinstance(self.content, dict):
                raise ValueError("crd_definition chunks must have dict content")
        elif self.chunk_type == "openapi_spec":
            required = ["breadcrumb_path", "logical_parent", "neighbor_chunks",
                       "openapi_version", "openapi_element"]
            missing = [f for f in required if f not in self.metadata]
            if missing:
                raise ValueError(f"openapi_spec chunks must have {', '.join(missing)} in metadata")
            if not isinstance(self.content, (dict, list)):
                raise ValueError("openapi_spec chunks must have dict or list content")
        elif self.chunk_type == "json_schema":
            required = ["breadcrumb_path", "logical_parent", "neighbor_chunks",
                       "schema_version", "schema_element"]
            missing = [f for f in required if f not in self.metadata]
            if missing:
                raise ValueError(f"json_schema chunks must have {', '.join(missing)} in metadata")
            if not isinstance(self.content, (dict, list)):
                raise ValueError("json_schema chunks must have dict or list content")
        elif self.chunk_type == "list_item":
            required = [
                "breadcrumb_path", "list_id", "list_style", "position",
                "total_siblings", "sibling_ids", "sibling_previews",
                "parent_item_id", "depth",
            ]
            missing = [f for f in required if f not in self.metadata]
            if missing:
                raise ValueError(f"list_item chunks must have {', '.join(missing)} in metadata")
            if self.metadata["list_style"] not in ("ordered", "unordered"):
                raise ValueError("list_item list_style must be 'ordered' or 'unordered'")
            if not isinstance(self.content, str):
                raise ValueError("list_item chunks must have string content")
        elif self.chunk_type == "table_row":
            required = ["table_id", "columns", "row_index", "total_rows", "row_key", "sibling_ids", "sibling_previews"]
            missing = [f for f in required if f not in self.metadata]
            if missing:
                raise ValueError(f"table_row chunks must have {', '.join(missing)} in metadata")
            if not isinstance(self.content, str):
                raise ValueError("table_row chunks must have string content")
        # A custom chunk type gets no metadata checks: the strategy or walker
        # that emits it owns its metadata keys. Content must still be non-empty.

        return self

    def refresh_token_count(self) -> None:
        """Recalculate token count with current tokenizer.
        
        This is useful when the tokenizer encoding changes or when
        validating chunks loaded from storage.
        """
        from opencrane.shared.utils.token_counter import get_token_count
        
        # Convert content to string for token counting if it's a dict/list
        if isinstance(self.content, (dict, list)):
            import yaml
            content_str = yaml.dump(self.content, default_flow_style=False, allow_unicode=True)
        else:
            content_str = self.content
            
        self.token_count = get_token_count(content_str)


class RootIdentity(BaseModel):
    """Helper structure for CRD identity extraction."""

    apiVersion: str
    kind: str
    name: str
    namespace: str | None = None