"""The text that search reads for a chunk: what is embedded, keyword-indexed, and reranked."""

from typing import Any, Dict, List

# Version of the embedded text. ``embed`` and ``index`` record it, so a corpus
# that an older version embedded is embedded and indexed again.
# 1: the chunk content only. 2: chunks of tree walkers start with their path.
# 3: the path of a CRD chunk starts with the kind of the CRD.
# 4: text chunks that start without a heading, such as the text after a code
#    block, start with their heading path.
PLAIN_TEXT_FORMAT = 1
NAMED_TEXT_FORMAT = 2
KIND_TEXT_FORMAT = 3
HEADED_TEXT_FORMAT = 4


def element_path(content: Any, metadata: Dict[str, Any] | None) -> str:
    """The path of a tree walker chunk in its document, or an empty string for other chunks.

    A tree walker stores the body of an element, such as an operation or a
    schema, as a dict or a list. The name of the element is a map key outside
    that body, so only the path in the metadata has it.
    """
    if not isinstance(content, (dict, list)):
        return ""
    path = str((metadata or {}).get("breadcrumb_path") or "")
    kind = crd_kind(content, metadata)
    return f"{kind}: {path}" if kind and path else path


def crd_kind(content: Any, metadata: Dict[str, Any] | None) -> str:
    """The kind of the CRD that a tree walker chunk comes from, or an empty string.

    The path of a CRD chunk starts at ``spec.versions[0]``, so without the kind
    the same schema in two CRDs gives the same text apart from the path.
    """
    if not isinstance(content, (dict, list)):
        return ""
    return str((metadata or {}).get("crd_kind") or "")


def heading_path(content: Any, metadata: Dict[str, Any] | None) -> str:
    """The heading path of a text chunk that starts without a heading, or an empty string.

    List, table and code chunks start with ``# <breadcrumb_path>``, and the first
    prose chunk of a section starts with its heading. A path on top of those
    repeats the heading and lowers the retrieval scores. A YAML example and the
    text after a code block or a list never say which page they belong to.
    A leading ``#`` line counts only when it names a part of the path, because
    in a YAML example it is a comment.
    """
    if not isinstance(content, str):
        return ""
    path = str((metadata or {}).get("breadcrumb_path") or "")
    first_line = content.lstrip().partition("\n")[0]
    if first_line.startswith("#"):
        heading = first_line.lstrip("#").strip().lower()
        if f" > {heading} > " in f" > {path.lower()} > ":
            return ""
    return path


def search_text(text: str, content: Any, metadata: Dict[str, Any] | None) -> str:
    """Put the element path or the heading path above *text*, which is *content* as a string."""
    path = element_path(content, metadata) or heading_path(content, metadata)
    return f"{path}\n{text}" if path else text


def text_format(chunks: List[Dict[str, Any]]) -> int:
    """The version of the embedded text that *chunks* need.

    A corpus keeps the oldest version that gives its text, so an upgrade embeds
    it again only when its text changes.
    """
    if any(heading_path(chunk.get("content"), chunk.get("metadata")) for chunk in chunks):
        return HEADED_TEXT_FORMAT
    if any(crd_kind(chunk.get("content"), chunk.get("metadata")) for chunk in chunks):
        return KIND_TEXT_FORMAT
    if any(element_path(chunk.get("content"), chunk.get("metadata")) for chunk in chunks):
        return NAMED_TEXT_FORMAT
    return PLAIN_TEXT_FORMAT
