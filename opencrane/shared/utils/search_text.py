"""The text that search reads for a chunk: what is embedded, keyword-indexed, and reranked."""

from typing import Any, Dict, List

# Version of the embedded text. ``embed`` and ``index`` record it, so a corpus
# that an older version embedded is embedded and indexed again.
# 1: the chunk content only. 2: chunks of tree walkers start with their path.
PLAIN_TEXT_FORMAT = 1
NAMED_TEXT_FORMAT = 2


def element_path(content: Any, metadata: Dict[str, Any] | None) -> str:
    """The path of a tree walker chunk in its document, or an empty string for other chunks.

    A tree walker stores the body of an element, such as an operation or a
    schema, as a dict or a list. The name of the element is a map key outside
    that body, so only the path in the metadata has it.
    """
    if not isinstance(content, (dict, list)):
        return ""
    return str((metadata or {}).get("breadcrumb_path") or "")


def search_text(text: str, content: Any, metadata: Dict[str, Any] | None) -> str:
    """Put the element path above *text*, which is *content* as a string."""
    path = element_path(content, metadata)
    return f"{path}\n{text}" if path else text


def text_format(chunks: List[Dict[str, Any]]) -> int:
    """The version of the embedded text that *chunks* need.

    A corpus without tree walker chunks keeps the old version, because its text
    is the same and it needs no new embeddings.
    """
    if any(element_path(chunk.get("content"), chunk.get("metadata")) for chunk in chunks):
        return NAMED_TEXT_FORMAT
    return PLAIN_TEXT_FORMAT
