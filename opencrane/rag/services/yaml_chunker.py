"""YAML chunking strategy for CRD and configuration content."""

import re
import yaml
import logging
from typing import List, Dict, Any
from pathlib import Path
from opencrane.rag.services.base_strategy import ProcessingStrategy
from opencrane.rag.services.utils.markdown_structure import wrap_in_fence
from opencrane.shared.models.chunk import Chunk
from opencrane.shared.utils.token_counter import get_token_count
from opencrane.shared.utils.metadata_helpers import extract_crd_identity, is_asyncapi_spec, is_openapi_spec, extract_openapi_metadata, is_json_schema
from opencrane.shared.config import get_config

logger = logging.getLogger(__name__)


def _is_k8s_crd(doc: Dict[str, Any]) -> bool:
    """Check if document is a K8s CRD (CustomResourceDefinition)."""
    return (
        doc.get("apiVersion", "").startswith("apiextensions.k8s.io/") and
        doc.get("kind") == "CustomResourceDefinition"
    )


def _has_yaml_tree_chunking_support(doc: Dict[str, Any]) -> bool:
    """Check if document type is supported by tree walkers."""
    return _is_k8s_crd(doc) or is_openapi_spec(doc) or is_asyncapi_spec(doc) or is_json_schema(doc)


# Fence languages that the YAML strategy always claims.
_YAML_LANGUAGES = frozenset({'yaml', 'yml'})

# The fence language: the leading word of the opening fence's info string.
_FENCE_LANGUAGE_RE = re.compile(r'\w+')

_FENCE_STARTS = ('```', '~~~')
_BARE_FENCE_RE = re.compile(r'\s*(?:`{3,}|~{3,})\s*')


def _document_texts(text: str) -> list[str]:
    """The text of each YAML document in *text*, as written, in the order
    ``yaml.safe_load_all`` returns the documents. A comment above the first
    line of a document's content is not part of it."""
    loader = yaml.SafeLoader(text)
    texts = []
    try:
        while loader.check_node():
            node = loader.get_node()
            texts.append(text[node.start_mark.index:node.end_mark.index].strip())
    finally:
        loader.dispose()
    return texts


class YamlChunkingStrategy(ProcessingStrategy):
    """Strategy for processing YAML/CRD content with intelligent splitting."""

    def __init__(self, yaml_tree_walkers=None):
        """Initialize YamlChunkingStrategy.

        Args:
            yaml_tree_walkers: Optional list of walker classes to use.  When
                None, falls back to the built-in defaults (K8sCRD, OpenAPI,
                AsyncAPI, JsonSchema) so existing call-sites keep working unchanged.
        """
        if yaml_tree_walkers is None:
            from opencrane.rag.services.chunking_strategies.k8s_crd_tree_walker import K8sCRDTreeWalker
            from opencrane.rag.services.chunking_strategies.openapi_tree_walker import OpenAPITreeWalker
            from opencrane.rag.services.chunking_strategies.asyncapi_tree_walker import AsyncAPITreeWalker
            from opencrane.rag.services.chunking_strategies.json_schema_tree_walker import JsonSchemaTreeWalker
            self.yaml_tree_walkers = [K8sCRDTreeWalker, OpenAPITreeWalker, AsyncAPITreeWalker, JsonSchemaTreeWalker]
        else:
            self.yaml_tree_walkers = yaml_tree_walkers

    def can_process(self, node) -> bool:
        """Check if node contains YAML content (excludes front matter).

        A fenced block is judged by the language on its opening fence:
        ``yaml`` and ``yml`` blocks are always claimed, ``json`` blocks only
        when a configured tree walker handles the parsed document (the
        built-in ``openapi`` and ``json-schema`` fence types inline ``.json``
        files as ``json`` blocks), and any other language is never claimed.
        Only unfenced text and language-less fenced blocks fall back to the
        ``key: value`` heuristic.
        """
        if not hasattr(node, 'text'):
            return False
        text = node.text.strip()

        if text.startswith(_FENCE_STARTS):
            opening, _, body = text.partition('\n')
            # The language is the leading word of the info string, read the
            # same way as the code strategy, so ``yaml{1}`` and
            # ``yaml title=...`` both count as ``yaml``.
            language_match = _FENCE_LANGUAGE_RE.match(opening.lstrip('`~').strip())
            body = self._strip_closing_fence(body)
            if language_match:
                language = language_match.group(0).lower()
                if language in _YAML_LANGUAGES:
                    return True
                if language == 'json':
                    return self._is_walkable_json(body)
                return False
            return self._looks_like_yaml(body)

        # Skip YAML front matter — flat key: value metadata blocks
        if self._is_front_matter(text):
            return False

        return self._looks_like_yaml(text)

    @staticmethod
    def _strip_closing_fence(body: str) -> str:
        """Drop the closing fence line from the body of a fenced block."""
        lines = body.rstrip().split('\n')
        if _BARE_FENCE_RE.fullmatch(lines[-1]):
            lines = lines[:-1]
        return '\n'.join(lines)

    def _is_walkable_json(self, body: str) -> bool:
        """Check if a JSON block is a document that a configured tree walker handles."""
        try:
            doc = yaml.safe_load(body)
        except yaml.YAMLError:
            return False
        return isinstance(doc, dict) and self._has_yaml_tree_chunking_support(doc)

    @staticmethod
    def _looks_like_yaml(text: str) -> bool:
        """Heuristic for unfenced or language-less YAML.

        Looks at the first ten lines that are neither blank nor comments and
        accepts the text when at least two of them look like ``key: value``.
        """
        # Strong indicators of YAML
        if text.startswith('---') or text.startswith('apiVersion:') or text.startswith('kind:'):
            return True

        # Check for key: value patterns typical of YAML, but exclude prose
        # YAML typically has keys at line starts with colons
        content_lines = [
            line.strip() for line in text.split('\n')
            if line.strip() and not line.strip().startswith('#')
        ][:10]
        yaml_like_lines = 0
        for stripped in content_lines:
            # Check if line matches key: value pattern (key at start, colon, space/value)
            if ':' in stripped:
                # Split at first colon
                key = stripped.split(':', 1)[0].strip()
                # Valid YAML key should be a single word or have quotes
                # Avoid matching prose like "text text: more text" or URLs
                if (len(key.split()) <= 2 and
                    not key.endswith(')') and
                    not '/' in key and
                    not '.' in key[-5:]):  # Avoid URLs and sentences
                    yaml_like_lines += 1

        # If we have multiple YAML-like lines, it's probably YAML
        return yaml_like_lines >= 2

    @staticmethod
    def _is_front_matter(text: str) -> bool:
        """Detect YAML front matter — flat key: scalar metadata blocks.

        Front matter is typically document metadata (title, author, date, etc.)
        with only flat key-value pairs and no nested structures.  We parse it
        as YAML and reject anything with non-scalar values or domain-specific
        keys like ``apiVersion`` / ``kind``.
        """
        import yaml as _yaml

        # Strip leading --- delimiter if present
        body = text.lstrip('-').strip() if text.startswith('---') else text.strip()
        if not body:
            return False

        try:
            parsed = _yaml.safe_load(body)
        except _yaml.YAMLError:
            return False

        if not isinstance(parsed, dict):
            return False

        # Domain YAML keys → not front matter
        if parsed.get("apiVersion") or parsed.get("kind") or parsed.get("openapi"):
            return False

        # Every value must be a scalar (str, int, float, bool, None) — no lists or dicts
        for value in parsed.values():
            if isinstance(value, (dict, list)):
                return False

        return True

    def process(self, node, source_file: Path) -> List[Chunk]:
        """Process YAML node into chunks.
        
        Args:
            node: Docling document node to process.
            source_file: Path to source file.
        """
        config = get_config()
        chunks = []

        candidate_source_url = getattr(node, 'source_url', None)
        base_source_url = candidate_source_url if isinstance(candidate_source_url, str) else None
        # The headings above the YAML block, so the chunk records the section it sits in.
        ancestry = getattr(node, 'heading_ancestry', None)
        breadcrumb = " > ".join(title for _, title in ancestry) if isinstance(ancestry, list) else ""
        lead_in = getattr(node, 'lead_in', None)
        lead_in = lead_in if isinstance(lead_in, str) else None

        text = node.text.strip()
        
        # Strip markdown fenced code block markers if present
        # This handles YAML embedded in markdown (e.g., in llms-full.txt)
        fenced = text.startswith(_FENCE_STARTS)
        if fenced:
            text = self._strip_closing_fence(text.partition('\n')[2]).strip()
        
        try:
            # Parse YAML - handle multi-doc
            data = list(yaml.safe_load_all(text))
            if not data:
                return []
            # Text after front matter parses as a plain string, and a Markdown
            # list as a YAML list. Such a page is not YAML, so it goes whole to
            # the next strategy.
            if not fenced and any(doc is not None and not isinstance(doc, dict) for doc in data):
                return []
            sources = _document_texts(text)
        except yaml.YAMLError as e:
            logger.debug(f"Failed to parse YAML: {e}")
            return []

        for doc, source in zip(data, sources):
            if not isinstance(doc, dict):  # pragma: no cover
                logger.debug(f"Skipping non-dict YAML document: {type(doc).__name__}")
                continue
            
            # If tree chunking is enabled and this is a supported type, use tree walkers
            if config.yaml_tree_chunking_enabled and self._has_yaml_tree_chunking_support(doc):
                logger.debug(f"Using tree walker for {source_file}")
                tree_chunks = self._process_with_tree_walker(doc, source_file, base_source_url)
                chunks.extend(tree_chunks)
            else:
                # Fall back to legacy processing
                doc_chunks = self._process_yaml_doc(
                    doc, source_file, config, base_source_url, breadcrumb, source, lead_in
                )
                chunks.extend(doc_chunks)

        return chunks

    def _has_yaml_tree_chunking_support(self, doc: Dict[str, Any]) -> bool:
        """Check if document type is supported by any configured tree walker."""
        return any(walker_cls.can_handle(doc) for walker_cls in self.yaml_tree_walkers)

    def _process_with_tree_walker(self, doc: Dict[str, Any], source_file: Path, base_source_url: str | None) -> List[Chunk]:
        """Process YAML using tree walkers for rich metadata.

        Instantiates the walker class that ``_select_walker`` picks and invokes
        its ``walk`` method.

        Args:
            doc: Parsed YAML document.
            source_file: Path to source file.
            base_source_url: Optional source URL.
        """
        source_url = base_source_url or str(source_file)
        walker_cls = self._select_walker(doc)
        if walker_cls is None:
            return []
        return walker_cls(
            yaml_dict=doc,
            source_url=source_url,
            source_file=source_file
        ).walk()

    def _select_walker(self, doc: Dict[str, Any]):
        """Return the first configured walker that handles the document, or None.

        A project walker listed after the built-in AsyncAPI walker wins over it.
        A project with its own AsyncAPI walker, written before the built-in one
        existed, would otherwise lose its chunks and metadata without an error.
        """
        from opencrane.walkers import AsyncAPITreeWalker, JsonSchemaTreeWalker, K8sCRDTreeWalker, OpenAPITreeWalker

        builtin = (K8sCRDTreeWalker, OpenAPITreeWalker, AsyncAPITreeWalker, JsonSchemaTreeWalker)
        matches = (walker_cls for walker_cls in self.yaml_tree_walkers if walker_cls.can_handle(doc))
        first = next(matches, None)
        if first is AsyncAPITreeWalker:
            return next((walker_cls for walker_cls in matches if walker_cls not in builtin), first)
        return first

    def _process_yaml_doc(
        self, doc: Dict[str, Any], source_file: Path, config, base_source_url: str | None = None,
        breadcrumb: str = "", source: str = "", lead_in: str | None = None,
    ) -> List[Chunk]:
        """Process a single YAML document (legacy fallback for non-CRD/OpenAPI).
        
        Args:
            doc: Parsed YAML document.
            source_file: Path to source file.
            config: Configuration object.
            base_source_url: Optional source URL.
            breadcrumb: The headings above the YAML block, joined by `` > ``.
            source: The document as written on the page. Re-dumping the parsed
                document would change what it means (``on:`` becomes
                ``true:``, ``1.10`` becomes ``1.1``), so the chunk keeps this
                text when there is one.
            lead_in: Sentence that introduces the YAML block, such as
                ``"See the configuration example:"``.
        """
        text = source or yaml.dump(doc, default_flow_style=False, sort_keys=False)

        # For non-tree-walker YAML, use yaml_content type
        # This avoids validation errors for missing tree metadata
        metadata = {}
        source_url = base_source_url or self._extract_source_url(text)
        if source_url:
            metadata["source_url"] = source_url
        if breadcrumb:
            metadata["breadcrumb_path"] = breadcrumb
        if lead_in:
            header = "\n".join(part for part in (f"# {breadcrumb}" if breadcrumb else "", lead_in) if part)
            content = f"{header}\n\n{wrap_in_fence(text.rstrip(), 'yaml')}"
            metadata["yaml_caption"] = lead_in
        else:
            content = text
        token_count = get_token_count(content)
        
        # Check if this looks like a CRD (but not a full K8s CRD definition)
        identity = extract_crd_identity(doc)
        if identity:
            metadata["root_identity"] = identity.model_dump()
        
        # Generate deterministic chunk ID based on content
        from .utils.chunk_id_generator import generate_unique_chunk_id
        chunk_id = generate_unique_chunk_id(
            content=content,
            source_file=str(source_file),
            chunk_type="yaml_content",
            metadata=metadata
        )

        chunk = Chunk(
            chunk_id=chunk_id,
            content=content,
            source_file=str(source_file),
            chunk_type="yaml_content",  # Use generic type for non-tree-walker YAML
            metadata=metadata,
            token_count=token_count,
        )
        chunk._url_from_content = bool(source_url) and not base_source_url
        return [chunk]

    @staticmethod
    def _extract_source_url(text: str) -> str | None:
        import re
        match = re.search(r'https://github\.com/[^\s\]]+', text)
        return match.group(0) if match else None