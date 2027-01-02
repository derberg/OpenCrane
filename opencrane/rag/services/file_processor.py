"""File processor that orchestrates chunking strategies."""

import logging
import re
from functools import partial
from itertools import chain, count
from pathlib import Path
from typing import List
from docling.exceptions import ConversionError
from opencrane.rag.services.docling_adapter import DoclingAdapter
from opencrane.rag.services.prose_chunker import ProseChunkingStrategy
from opencrane.rag.services.yaml_chunker import YamlChunkingStrategy
from opencrane.rag.services.code_chunker import CodeChunkingStrategy
from opencrane.rag.services.table_chunker import _is_table_separator
from opencrane.rag.services.llms_index import PAGE_SEPARATOR
from opencrane.rag.services.utils.blocks import find_blocks
from opencrane.rag.services.utils.markdown_structure import (
    FenceTracker,
    HeadingTracker,
    is_heading_and_lead_in_only,
    is_lead_in_only,
    lead_in_line,
    list_item_fence_mask,
    wrap_in_fence,
)
from opencrane.shared.config import get_config
from opencrane.shared.utils.token_counter import get_token_count
from opencrane.shared.models.chunk import (
    BUILTIN_PROSE_METADATA_KEYS,
    Chunk,
    declared_metadata_keys,
    register_metadata_keys,
)

logger = logging.getLogger(__name__)

# Chunk types whose headings the chunker's prose navigation pass reads.
_NAVIGATED_TYPES = ("prose", "list_item", "table_row", "code_snippet", "yaml_content")

# How deep chunk_text calls may nest. Deeper text is chunked without block
# routing, so a strategy that sends its whole block back cannot loop forever.
MAX_BLOCK_NESTING = 8

_HEADING_PREFIX_RE = re.compile(r'^#{1,6}\s+')
# A quick test for text that may hold a fenced YAML block.
_YAML_FENCE_HINT_RE = re.compile(r'(?:```|~~~)ya?ml')
_LEADING_URL_RE = re.compile(r'(https?://[^\s\]]+)(.*)$')

# The SOURCE separator (``======``) emitted by the generator is always surrounded
# by BLANK lines (``\n\n======\n\n``). A Setext H1 underline, by contrast, sits
# directly under its title (``Title\n======`` — a NON-blank line immediately
# before), so requiring a blank line BEFORE the run of ``=`` distinguishes a real
# separator from a Setext underline; ``=`` runs are never thematic breaks, so the
# source separator is collision-safe.
_SOURCE_SEP_RE = re.compile(r'\n[ \t]*\n[ \t]*=+[ \t]*\n')
# The PAGE separator is a collision-proof HTML-comment sentinel
# (``<!-- opencrane:page -->``), matched exactly and blank-line-surrounded. A
# dash-based separator could NOT be used: any blank-line-surrounded run of 3+
# dashes is a valid markdown thematic break (horizontal rule), so real HRs in
# page content would split the page and strip its source_url. Matching the
# sentinel means content HRs (``---``/``-----``) are inert.
_PAGE_SEP_RE = re.compile(r'\n[ \t]*\n[ \t]*' + re.escape(PAGE_SEPARATOR) + r'[ \t]*\n')


def _section_has_table(text: str) -> bool:
    return any(_is_table_separator(line) for line in text.split("\n"))


def _section_has_heading(text: str) -> bool:
    return any(_HEADING_PREFIX_RE.match(line.strip()) for line in text.split("\n"))


def _bare_url_marker(heading_line: str) -> str | None:
    """Return the source URL when a heading is a bare (non-bracketed) URL marker.

    The ``llms`` step writes a standalone ``### <page-url>`` line as each file's
    boundary and prefixes every heading with that page URL. A heading is treated
    as a bare URL marker when its first token after the hashes is a URL and
    either:

    * it is a GitHub URL — the file-boundary / prefixed-heading form used for
      GitHub-sourced content (and the leading-token rule means an inline
      issue/discussion link later on the line is *not* a marker); or
    * the URL is the sole content of the heading — a standalone docs-site page
      marker (``### https://www.asyncapi.com/docs/...``), which carries no
      ``github.com`` and would otherwise go unrecognised.

    A non-GitHub URL followed by more text (a prefixed content heading) is not a
    boundary; its content inherits the page's own standalone marker.
    """
    after_hashes = _HEADING_PREFIX_RE.sub('', heading_line.strip(), count=1)
    match = _LEADING_URL_RE.match(after_hashes)
    if not match:
        return None
    url, rest = match.group(1), match.group(2).strip()
    if url.startswith('https://github.com/') or not rest:
        return url
    return None


_BRACKET_URL_RE = re.compile(r'\[https?://[^\]]+\]')


def _bracketed_marker(heading_line: str):
    """Parse a bracketed heading marker ``#+ [base] <page-url> <title>``.

    The combine step tags every heading with the source's base docs_url in
    brackets, followed by the page's own URL and (optionally) a title. The
    section's source URL is the specific *page* URL after the bracket, not the
    base tag. Returns ``(source_url, title)`` or ``None`` when not bracketed.
    """
    bracket = _BRACKET_URL_RE.search(heading_line)
    if not bracket:
        return None
    after_bracket = heading_line[heading_line.index(']') + 1:].strip()
    page = _LEADING_URL_RE.match(after_bracket)
    if page:
        return page.group(1), page.group(2).strip()
    # No page URL follows the tag — fall back to the bracket content.
    return bracket.group(0).strip('[]'), after_bracket


def _nearest_heading(item):
    """Title of the nearest heading above ``item``, or None."""
    ancestry = getattr(item, 'heading_ancestry', None) or []
    return ancestry[-1][1] if ancestry else None


def _heading_lines(text: str) -> List[str]:
    """The heading lines of ``text``, outside code fences."""
    lines = []
    fences = FenceTracker()
    for line in text.split('\n'):
        stripped = line.strip()
        if fences.feed(line) is None and _HEADING_PREFIX_RE.match(stripped):
            lines.append(stripped)
    return lines


def _is_url_marker(stripped: str) -> bool:
    """True when a stripped line is a page URL marker of the legacy format."""
    if not stripped.startswith('#'):
        return False
    if _bracketed_marker(stripped) is not None:
        return True
    return stripped.startswith('###') and _bare_url_marker(stripped) is not None


class TextItem:
    """A part of a page handed to the chunking strategies."""

    def __init__(self, text, source_url=None, heading_ancestry=None, starts_page=False, block_tag=None):
        self.text = text
        self.node_type = 'text'
        self.source_url = source_url
        # Headings in effect where this item starts on its page, as
        # (level, title) pairs. The list and table strategies seed
        # their breadcrumb with it, so a part of the page that follows
        # a code block keeps the headings above that code block.
        self.heading_ancestry = heading_ancestry or []
        self.starts_page = starts_page
        # The declared tag when this item is a whole content block, such as
        # "details". FileProcessor routes it to the strategy that declares it.
        self.block_tag = block_tag
        # The sentence that ends the part of the page right before this item
        # and introduces it, such as "Run this command:".
        self.lead_in = None
        # True when this prose item only holds the lead-in absorbed by the
        # block right after it, so no separate prose chunk should be emitted.
        self._absorbed_lead_in = False


def _assign_lead_ins(items):
    """Give each item the lead-in sentence of the prose part right before it."""
    min_tokens = get_config().prose_min_chunk_tokens
    previous = None
    for item in items:
        if (
            previous is not None
            and previous.block_tag is None
            and previous.source_url == item.source_url
            and not previous.text.lstrip().startswith(('```', '~~~'))
        ):
            item.lead_in = lead_in_line(previous.text)
            if (
                min_tokens > 0
                and item.lead_in
                and item.block_tag is None
                and item.text.lstrip().startswith(('```', '~~~'))
                and (is_lead_in_only(previous.text) or is_heading_and_lead_in_only(previous.text))
                and get_token_count(previous.text) < min_tokens
            ):
                previous._absorbed_lead_in = True
        previous = item
    return items


def split_text_into_parts(text: str, block_tags) -> list:
    """Split text at fenced code blocks and around declared content blocks.

    Returns ``(text, block_tag)`` pairs in page order. A declared block is one
    part with its tag, and fences inside it do not split it. Fences inside list
    items do not split the text either, so a list stays one list. Blank parts
    are left out.
    """
    lines = text.split('\n')
    item_fence = list_item_fence_mask(lines)
    spans = {span.start: span for span in find_blocks(lines, block_tags)}
    parts = []
    current = []
    fences = FenceTracker()

    def emit(part, tag=None):
        if part.strip():
            parts.append((part, tag))

    n = 0
    while n < len(lines):
        line = lines[n]
        span = spans.get(n)
        if span is not None:
            # Flush the prose before the block so it is not merged into it.
            emit('\n'.join(current).strip())
            current = []
            emit('\n'.join(lines[span.start:span.end + 1]).strip(), span.tag)
            n = span.end + 1
            continue
        current.append(line)
        role = None if item_fence[n] else fences.feed(line)
        if role == 'open':
            emit('\n'.join(current[:-1]).strip())
            current = [line]
        elif role == 'close':
            emit('\n'.join(current))
            current = []
        n += 1
    if current:
        emit('\n'.join(current).strip())
    return parts


def extract_yaml_items(sections):
    """Extract YAML blocks from markdown sections.
    
    For sections that contain fenced YAML blocks, extract them
    as separate items so they can be processed by YAML strategies.
    This ensures tree walkers (CRD/OpenAPI) are invoked correctly.
    """
    from opencrane.rag.services.chunking_strategies.yaml_extractor import YamlExtractor
    
    result = []
    extractor = YamlExtractor()
    
    for section in sections:
        # If section contains yaml fences, extract them
        # A declared block reaches its strategy whole, so its
        # YAML stays inside it.
        if getattr(section, 'block_tag', None) is None and _YAML_FENCE_HINT_RE.search(section.text):
            logger.debug(f"Extracting YAML blocks from section ({len(section.text)} chars)")
            yaml_blocks = extractor.extract_yaml_blocks(section.text, section.source_url or "")
            
            if yaml_blocks:
                logger.debug(f"Extracted {len(yaml_blocks)} YAML blocks")
                # Emit surrounding prose and extracted YAML blocks in reading
                # order, keeping heading ancestry accurate across the section
                # so each YAML block receives its breadcrumb and lead-in.
                lines = section.text.split('\n')
                tracker = HeadingTracker(list(section.heading_ancestry))
                cursor = 0
                for block in yaml_blocks:
                    before = '\n'.join(lines[cursor:block.line_start - 1])
                    if before.strip():
                        result.append(TextItem(before, section.source_url, list(tracker.stack)))
                        tracker.feed(before)
                    yaml_text = wrap_in_fence(block.yaml_content, 'yaml')
                    result.append(TextItem(yaml_text, block.source_url or section.source_url, list(tracker.stack)))
                    cursor = block.line_end
                after = '\n'.join(lines[cursor:])
                if after.strip():
                    result.append(TextItem(after, section.source_url, list(tracker.stack)))
            else:
                result.append(section)
        else:
            result.append(section)
    
    return result


class FileProcessor:
    """Orchestrates chunking of files using appropriate strategies."""

    def __init__(self, config=None):
        """Initialize FileProcessor.

        Args:
            config: Optional ``OpenCraneConfig`` instance.  When None a
                default config is created.  The config's ``yaml_tree_walkers``
                list is forwarded to ``YamlChunkingStrategy`` so custom walker
                classes are respected at processing time.
        """
        if config is None:
            from opencrane.config import OpenCraneConfig
            config = OpenCraneConfig()

        self.config = config
        self.docling_adapter = DoclingAdapter()

        # Build a YamlChunkingStrategy that uses the walkers from config.
        yaml_strategy = YamlChunkingStrategy(yaml_tree_walkers=config.yaml_tree_walkers)

        # Replace any bare YamlChunkingStrategy instances in the config list with
        # the configured one, preserving all other strategies.
        self.strategies = [
            yaml_strategy if isinstance(s, YamlChunkingStrategy) else s
            for s in config.chunking_strategies
        ]
        self.block_strategies = self._collect_block_strategies(self.strategies)
        self._block_parts = count(1)
        register_metadata_keys(self._collect_metadata_keys(self.strategies))

    def _chunk_items(self, items, source_file, depth: int):
        """Run the strategies on each item and return ``(chunks, items processed)``.

        An item cut from a declared block goes to the strategy that declares
        its tag first. Every other item, and a block whose strategy returns
        nothing, goes to the first strategy that accepts it and returns chunks.
        Above ``MAX_BLOCK_NESTING``, block routing and the strategies that
        declare block tags are skipped.
        """
        within_limit = depth <= MAX_BLOCK_NESTING
        strategies = [s for s in self.strategies if within_limit or not getattr(s, 'block_tags', ())]
        chunks = []
        nodes_processed = 0
        # Headings of parts that produced no chunk, such as a heading right
        # above a block. They go with the next chunk, so navigation keeps them.
        pending_headings: List[str] = []
        for item in items:
            if getattr(item, '_absorbed_lead_in', False):
                pending_headings += _heading_lines(getattr(item, 'text', ''))
                continue
            first_new = len(chunks)
            winner = None
            if isinstance(item, TextItem):
                item.chunk_text = partial(self._chunk_text, parent=item, depth=depth + 1)
            tag = getattr(item, 'block_tag', None)
            owner = self.block_strategies.get(tag) if (tag and within_limit) else None
            # A generator, so can_process runs only until a strategy wins.
            candidates = chain(
                [owner] if owner else [],
                (s for s in strategies if s is not owner and s.can_process(item)),
            )
            for strategy in candidates:
                try:
                    node_chunks = strategy.process(item, source_file)
                except Exception as e:  # pragma: no cover
                    logger.error(f"Error processing node with {strategy.__class__.__name__}: {e}")
                    continue  # Try next strategy
                self._check_prose_metadata(strategy, node_chunks)
                if tag:
                    anchor = _nearest_heading(item)
                    for chunk in node_chunks:
                        chunk._in_block = True
                        chunk._anchor_heading = anchor
                chunks.extend(node_chunks)
                logger.debug(f"Strategy {strategy.__class__.__name__} processed node, added {len(node_chunks)} chunks")
                nodes_processed += 1
                if node_chunks:
                    winner = strategy
                    break  # First matching strategy wins
            # The navigation pass reads headings from prose, list, table, code
            # and YAML chunks only, so the headings go with the first of those.
            first = next((c for c in chunks[first_new:] if c.chunk_type in _NAVIGATED_TYPES), None)
            if first is not None:
                if tag:
                    first._outer_headings = pending_headings + first._outer_headings
                else:
                    first._preceding_headings = pending_headings + first._preceding_headings
                pending_headings = []
            elif tag is None:
                pending_headings += _heading_lines(getattr(item, 'text', ''))
            # Headings the winning strategy dropped after its last chunk, such
            # as a heading right above the next block, go with the next item.
            pending_headings += list(
                getattr(winner, '_pending_headings', None)
                or getattr(winner, '_skipped_headings', None)
                or []
            )
        return chunks, nodes_processed

    def _chunk_text(self, text: str, source_file, parent, depth: int) -> List[Chunk]:
        """Chunk text from inside a block the way a part of a page is chunked.

        The text is split at code fences and around declared blocks, its YAML
        blocks are pulled out, and each part goes through the strategies. The
        parts keep the headings above ``parent`` and its source URL.
        """
        if depth > MAX_BLOCK_NESTING:
            logger.warning(
                f"Block '{parent.block_tag}' nests deeper than {MAX_BLOCK_NESTING} levels; "
                "chunking its text without block strategies"
            )
        items = [
            TextItem(part, parent.source_url, block_tag=tag)
            for part, tag in split_text_into_parts(text, self.block_strategies)
        ]
        tracker = HeadingTracker(list(parent.heading_ancestry))
        for item in items:
            item.heading_ancestry = list(tracker.stack)
            if item.block_tag is None:
                tracker.feed(item.text)
        chunks, _ = self._chunk_items(_assign_lead_ins(extract_yaml_items(items)), source_file, depth)
        part = next(self._block_parts)
        anchor = _nearest_heading(parent)
        for chunk in chunks:
            chunk._in_block = True
            chunk._anchor_heading = anchor
            if chunk._block_part is None:
                chunk._block_part = part
                chunk._part_ancestry = list(parent.heading_ancestry)
        return chunks

    @staticmethod
    def _check_prose_metadata(strategy, chunks) -> None:
        """Raise when a strategy left an undeclared metadata key on a prose chunk."""
        allowed = BUILTIN_PROSE_METADATA_KEYS | declared_metadata_keys().keys()
        for chunk in chunks:
            if chunk.chunk_type != "prose":
                continue
            for key in chunk.metadata:
                if key not in allowed:
                    raise ValueError(
                        f"{type(strategy).__name__} added metadata key '{key}' to a prose "
                        "chunk without declaring it in metadata_keys"
                    )

    @staticmethod
    def _collect_block_strategies(strategies) -> dict:
        """Map each declared block tag to the strategy that declares it."""
        owners: dict = {}
        for strategy in strategies:
            for tag in getattr(strategy, 'block_tags', ()):
                if tag in owners:
                    raise ValueError(
                        f"Block tag '{tag}' is declared by both "
                        f"{type(owners[tag]).__name__} and {type(strategy).__name__}"
                    )
                owners[tag] = strategy
        return owners

    @staticmethod
    def _collect_metadata_keys(strategies) -> dict:
        """Merge the metadata keys the strategies declare, with their descriptions."""
        keys: dict = {}
        for strategy in strategies:
            for key, description in getattr(strategy, 'metadata_keys', {}).items():
                if key in BUILTIN_PROSE_METADATA_KEYS:
                    raise ValueError(
                        f"{type(strategy).__name__} declares metadata key '{key}', "
                        "which is a built-in key"
                    )
                if key in keys and keys[key] != description:
                    raise ValueError(
                        f"Metadata key '{key}' is declared twice with different descriptions"
                    )
                keys[key] = description
        return keys

    def process_file(self, file_path: Path, index=None) -> List[Chunk]:
        """Process a file and return chunks.

        Args:
            file_path: File to chunk.
            index: Optional :class:`~opencrane.rag.services.llms_index.LlmsIndex`.
                When provided, page URLs are assigned by an ordered,
                title-validated join against the ``llms.txt`` index instead of
                inline URL markers.  When ``None`` the legacy marker-based
                behavior is used unchanged (backward compatibility for old
                files / no companion index).
        """
        from .utils.chunk_id_generator import reset_collision_tracking

        # Reset collision tracking for each file to ensure determinism
        reset_collision_tracking()

        logger.info(f"Processing file: {file_path}")

        display_path = self._to_display_path(file_path)

        # For .txt files, force fallback processing to handle section markers
        # Docling doesn't understand our custom ### URL section markers
        if file_path.suffix.lower() == '.txt':
            logger.debug(f"Detected .txt file, using fallback processing to handle section markers")
            document = self._create_fallback_document(file_path, index)
        else:
            try:
                # Convert file to docling document
                document = self.docling_adapter.convert_file(file_path)
                logger.debug("Converted document")

            except ConversionError as e:
                logger.debug(f"Docling conversion failed for {file_path}: {e}. Using fallback text processing.")
                document = self._create_fallback_document(file_path, index)

        chunks, nodes_processed = self._chunk_items(document.iterate_items(), display_path, 0)

        # If no nodes were processed successfully, fall back to plain text processing
        if nodes_processed == 0 and file_path.exists():
            logger.warning(f"FALLBACK: No Docling nodes processed, falling back to plain text processing for {file_path}")
            fallback_doc = self._create_fallback_document(file_path, index)
            logger.warning(f"FALLBACK: Created fallback document with {len(list(fallback_doc.iterate_items()))} items")
            chunks.extend(self._chunk_items(fallback_doc.iterate_items(), display_path, 0)[0])

        logger.info(f"Processed {len(chunks)} chunks from {file_path}")
        return chunks

    @staticmethod
    def _to_display_path(file_path: Path) -> Path:
        """Return a stable, repo-relative path for metadata when possible.

        The chunk JSON is meant to be portable, so we avoid embedding machine-specific
        absolute paths (e.g. /Users/.../test-repo/...).
        """
        try:
            return file_path.resolve().relative_to(Path.cwd().resolve())
        except Exception:
            return file_path

    def _update_header_context(self, node) -> None:
        """Log filtered heading markers used as boundaries in aggregated files."""
        if not hasattr(node, "text"):
            return  # pragma: no cover

        text = node.text.strip()
        if "\n" in text:
            return  # pragma: no cover

        if not text.startswith("#"):
            return  # pragma: no cover

        temp_line = text
        while temp_line.startswith("#"):
            temp_line = temp_line[1:]

        heading_text = temp_line.strip()
        if not heading_text:
            return  # pragma: no cover

        if heading_text.startswith("http://") or heading_text.startswith("https://"):
            url_parts = heading_text.split(None, 1)
            if len(url_parts) == 1:
                logger.debug(f"Filtered out H3 boundary marker: {heading_text[:50]}...")
            return

        if heading_text.startswith("Source missing:"):  # pragma: no cover
            logger.debug(f"Filtered out 'Source missing:' heading: {heading_text[:50]}...")

    def _create_fallback_document(self, file_path: Path, index=None):
        """Create a fallback document for unsupported formats.

        For large aggregated files (like llms-full.txt), splits content into
        logical sections to allow different chunking strategies to process
        different parts appropriately.

        When ``index`` (an ``LlmsIndex``) is supplied, page URLs are assigned by
        joining clean content to the ``llms.txt`` index instead of parsing
        inline URL markers.  When ``index`` is ``None`` the legacy marker-based
        splitting is used unchanged.
        """
        try:
            content = file_path.read_text()
        except Exception as e:  # pragma: no cover
            logger.error(f"Failed to read file {file_path}: {e}")
            content = ""

        config = self.config

        FakeTextItem = TextItem
        block_tags = list(self.block_strategies)

        def _assign_heading_ancestry(items):
            """Give each item the headings seen so far on its page."""
            tracker = HeadingTracker()
            for item in items:
                if item.starts_page:
                    tracker = HeadingTracker()
                item.heading_ancestry = list(tracker.stack)
                # A heading inside a declared block counts for the block only,
                # not for the parts of the page after it.
                if item.block_tag is None:
                    tracker.feed(item.text)
            return items

        class FakeDocument:
            def __init__(self, content, file_path, index=None):
                self.content = content
                self.file_path = file_path
                self.index = index


            def iterate_items(self):
                # Only return item if there's content
                if not self.content.strip():
                    return []

                # When an llms.txt index is available, assign page URLs via the
                # ordered, title-validated join instead of inline markers.
                if self.index is not None:
                    sections = self._split_into_pages(self.content, self.index)
                    if sections is not None:
                        return _assign_lead_ins(self._extract_yaml_from_sections(sections))
                    # Source-block count mismatch → fall through to legacy path.

                # Always split into sections if content has ### URL markers
                # These markers indicate logical file boundaries and must be respected
                # Matches both bare URLs (### https://github.com/...) and
                # bracketed docs URLs (# [https://...] Title) from the llms step.
                has_section_markers = bool(
                    '### https://github.com/' in self.content
                    or re.search(r'^#{1,6}\s+\[https?://', self.content, re.MULTILINE)
                )

                # For large files with mixed content, or files with section markers, split into logical sections
                # This allows prose, code, and YAML sections to be processed independently
                has_blocks = bool(find_blocks(self.content.split('\n'), block_tags))
                if has_section_markers or has_blocks or len(self.content) > 100000 or self.content.count('```') > 100:
                    logger.debug(f"File has section markers or is large, splitting into sections")
                    sections = _assign_heading_ancestry(self._split_into_sections(self.content))
                    # Extract YAML blocks as separate items
                    return _assign_lead_ins(self._extract_yaml_from_sections(sections))
                else:
                    # For small files, also extract YAML if present
                    if _YAML_FENCE_HINT_RE.search(self.content):
                        logger.debug(f"Small file with YAML blocks detected, extracting")
                        # Create a single section (source_url will be None for small files without markers)
                        section = FakeTextItem(self.content, None)
                        return _assign_lead_ins(self._extract_yaml_from_sections([section]))
                    else:
                        # Plain text with no YAML blocks
                        return [FakeTextItem(self.content, None)]
            
            def _extract_yaml_from_sections(self, sections):
                return extract_yaml_items(sections)

            def _split_into_pages(self, content, index):
                """Assign page URLs by joining clean content to the llms.txt index.

                Splits the combined content into source blocks (on ``======``),
                aligns the Nth block with ``index.sources()[N]``, then splits
                each block into pages (on the ``<!-- opencrane:page -->``
                sentinel when present, else on ``^# `` H1 lines).  Each page's
                title is joined against the index to get
                its URL, which is assigned to every sub-section produced from
                that page.

                Returns the list of ``FakeTextItem`` sub-sections, or ``None``
                when the source-block count does not match ``index.sources()``
                (caller then falls back to the legacy marker path).
                """
                sources = index.sources()

                # Split into source blocks on the generator's ====== delimiter.
                # Only a run of ``=`` preceded by a BLANK line is a separator; a
                # Setext H1 underline (``Title\n======``) is not, so it never
                # creates a phantom block.
                blocks = [
                    b for b in _SOURCE_SEP_RE.split(content)
                ]
                blocks = [b for b in blocks if b.strip()]

                # Single-source bundles carry no ====== delimiter.
                if len(blocks) != len(sources):
                    logger.warning(
                        "llms.txt index source count (%d) does not match content "
                        "blocks (%d); falling back to legacy marker extraction.",
                        len(sources), len(blocks),
                    )
                    return None

                sections = []
                for source_name, block in zip(sources, blocks):
                    cursor = 0
                    for title, page_text in self._split_block_into_pages(block):
                        url, cursor = index.match_page(source_name, title, cursor)
                        if url is None:
                            logger.warning(
                                "No llms.txt index match for page '%s' in source '%s'; "
                                "leaving source_url unset.", title, source_name,
                            )
                        sections.extend(self._subsplit_page(page_text, url))
                return [s for s in sections if s.text.strip()]

            @staticmethod
            def _split_block_into_pages(block):
                """Split a source block into ``(title, page_text)`` pairs.

                Pages are delimited by the ``<!-- opencrane:page -->`` sentinel
                when present; otherwise each ``^# `` H1 line starts a new page.
                A page's title is the first ``# `` heading text in the segment.
                """
                # The page separator is the collision-proof sentinel — never a
                # dash run, so markdown thematic breaks (``---``/``-----``) in
                # content do NOT split the page.
                if _PAGE_SEP_RE.search(block):
                    segments = _PAGE_SEP_RE.split(block)
                else:
                    # Split on H1 lines, keeping the H1 with its content.
                    # Track code-fence state so that '# comment' lines inside
                    # fenced blocks are not treated as page boundaries.
                    segments = []
                    current = []
                    fences = FenceTracker()
                    for line in block.split('\n'):
                        in_fence = fences.feed(line) is not None
                        if re.match(r'^#\s+', line) and current and not in_fence:
                            segments.append('\n'.join(current))
                            current = [line]
                        else:
                            current.append(line)
                    if current:
                        segments.append('\n'.join(current))

                pages = []
                for seg in segments:
                    if not seg.strip():
                        continue
                    title = ""
                    for line in seg.split('\n'):
                        m = re.match(r'^#\s+(.*)$', line.strip())
                        if m:
                            title = m.group(1).strip()
                            break
                    pages.append((title, seg))
                return pages

            def _subsplit_page(self, page_text, page_url):
                """Sub-split a single page into strategy-ready ``TextItem``s.

                Splits at code fences and around declared content blocks, so
                prose/code/yaml strategy dispatch is identical to the legacy
                path.  Each emitted item carries ``page_url`` (section anchors
                are added later, per chunk, by the chunker).
                """
                items = [
                    FakeTextItem(text, page_url, block_tag=tag)
                    for text, tag in split_text_into_parts(page_text, block_tags)
                ]
                return _assign_heading_ancestry(items)

            def _split_into_sections(self, content):
                """Split content into sections for independent processing.
                
                Sections are split on code fence boundaries, but declared
                content blocks are kept intact and emitted as complete sections.
                URL markers (### https://github.com/...) track the current source file.
                
                Args:
                    content: Markdown content to split
                """
                import re
                
                logger.debug(f"_split_into_sections: Starting with {len(content)} chars")
                
                sections = []
                current_section = []
                # Find first URL marker to use as initial source for any content before markers.
                # Matches both bare GitHub URLs and bracketed docs URLs.
                current_source_url = None
                for line in content.split('\n'):
                    stripped_line = line.strip()
                    if stripped_line.startswith('#'):
                        # Bracketed marker: # [base] <page-url> Title → page URL
                        bracketed = _bracketed_marker(stripped_line)
                        if bracketed:
                            current_source_url = bracketed[0]
                            break
                        # Bare URL marker: GitHub leading URL, or a standalone
                        # docs-site page URL (### https://www.asyncapi.com/docs/...).
                        leading = _bare_url_marker(stripped_line) if stripped_line.startswith('###') else None
                        if leading:
                            current_source_url = leading
                            break
                
                in_code_block = False
                fences = FenceTracker()
                # The declared block being collected, as (last line, tag).
                open_block = None
                current_heading = None
                # True until the first item of a new page (a marker with a new
                # URL) is emitted, so heading ancestry restarts on each page.
                page_start = False

                def _new_item(section_text, block_tag=None):
                    nonlocal page_start
                    item = FakeTextItem(section_text, current_source_url, starts_page=page_start, block_tag=block_tag)
                    page_start = False
                    return item

                def _emit(section_text):
                    # A table severed into a heading-less section gets its
                    # nearest heading back so it stays retrievable.
                    if (
                        current_heading
                        and _section_has_table(section_text)
                        and not _section_has_heading(section_text)
                    ):
                        section_text = f"{current_heading}\n\n{section_text}"
                    return _new_item(section_text)

                lines = content.split('\n')
                # Fences inside list items do not split the page, so the list
                # stays one list and the code stays inside its item.
                item_fence = list_item_fence_mask(lines)
                # A page marker ends a block that was never closed, so the
                # block cannot swallow the pages after it.
                page_markers = {
                    n for n, line in enumerate(lines)
                    if _is_url_marker(line.strip())
                }
                spans = {
                    span.start: span
                    for span in find_blocks(lines, block_tags, boundaries=page_markers)
                }

                for n, line in enumerate(lines):
                    stripped = line.strip()
                    
                    # Split on URL marker lines BEFORE processing.
                    # Matches both bare GitHub URLs (### https://github.com/...)
                    # and bracketed docs URLs (# [https://...] Title).
                    if open_block is None and not in_code_block and not item_fence[n]:
                        # Markers update the current source URL and start a new
                        # section. A bracketed marker (# [base] <page-url> ...)
                        # uses the page URL after the bracket, not the base tag.
                        # A bare marker is a leading GitHub URL or a standalone
                        # docs-site page URL; an inline link later on a prefixed
                        # heading is NOT a marker and cannot steal the URL.
                        bracketed = _bracketed_marker(stripped) if stripped.startswith('#') else None
                        bare_marker = _bare_url_marker(stripped) if (bracketed is None and stripped.startswith('###')) else None
                        is_url_marker = bracketed is not None or bare_marker is not None

                        if is_url_marker:
                            # Save accumulated content before this marker
                            if current_section:
                                section_text = '\n'.join(current_section).strip()
                                if section_text:
                                    logger.debug(f"Saving section with URL={current_source_url[:60] if current_source_url else 'None'}... ({len(section_text)} chars)")
                                    sections.append(_emit(section_text))

                            # Extract and update current source URL
                            new_url = bracketed[0] if bracketed is not None else bare_marker
                            if new_url != current_source_url:
                                page_start = True
                            if bracketed is not None:
                                new_url, title = bracketed
                                logger.debug(f"Found bracketed URL marker, updating URL from {current_source_url[:60] if current_source_url else 'None'}... to {new_url[:60]}...")
                                current_source_url = new_url
                                # Keep any title text (page URL already stripped).
                                hashes = stripped.split()[0]  # e.g. '#', '##', '###'
                                if title:
                                    current_section = [f"{hashes} {title}"]
                                    current_heading = f"{hashes} {title}"
                                else:
                                    current_section = []
                                    current_heading = None
                            else:
                                marker_url = bare_marker
                                if marker_url:
                                    logger.debug(f"Found new marker, updating URL from {current_source_url[:60] if current_source_url else 'None'}... to {marker_url[:60]}...")
                                    current_source_url = marker_url

                                    # Check if there's inline text after the URL (like "### https://...file.md Title")
                                    url_end = line.find(marker_url) + len(marker_url)
                                    inline_title = line[url_end:].strip()
                                    if inline_title:
                                        current_section = [f"### {inline_title}"]
                                        current_heading = f"### {inline_title}"
                                        logger.debug(f"Extracted inline title from marker: '{inline_title}'")
                                    else:
                                        current_section = []
                                        current_heading = None
                                else:
                                    current_section = []  # pragma: no cover
                            continue
                    
                    span = spans.get(n)
                    if span is not None and open_block is None and not in_code_block:
                        # Flush the prose before the block so it is not
                        # merged into it.
                        section_text = '\n'.join(current_section).strip()
                        if section_text:
                            sections.append(_emit(section_text))
                        current_section = []
                        open_block = (span.end, span.tag)

                    current_section.append(line)
                    if open_block is not None:
                        if n == open_block[0]:
                            # Emit the complete block as one section
                            sections.append(_new_item('\n'.join(current_section).strip(), open_block[1]))
                            current_section = []
                            open_block = None
                        continue
                    if (
                        not in_code_block
                        and not item_fence[n]
                        and _HEADING_PREFIX_RE.match(stripped)
                    ):
                        current_heading = line

                    # Track code block state
                    role = None if item_fence[n] else fences.feed(line)
                    if role == 'open':
                        # Starting a code block - save accumulated prose before it
                        section_text = '\n'.join(current_section[:-1]).strip()
                        if section_text:
                            sections.append(_emit(section_text))
                        current_section = [line]
                        in_code_block = True
                    elif role == 'close':
                        # Ending a code block - save the code block
                        in_code_block = False
                        sections.append(_new_item('\n'.join(current_section)))
                        current_section = []
                
                # Add final section
                if current_section:
                    section_text = '\n'.join(current_section).strip()
                    if section_text:
                        sections.append(_emit(section_text))
                
                logger.debug(f"_split_into_sections: Created {len(sections)} sections")
                # Show sample of URLs for debugging
                url_samples = {}
                for section in sections:
                    if section.source_url:
                        repo = section.source_url.split('/')[4] if len(section.source_url.split('/')) >= 5 else 'unknown'
                        url_samples[repo] = url_samples.get(repo, 0) + 1
                logger.debug(f"_split_into_sections: Sections by repo: {dict(sorted(url_samples.items(), key=lambda x: -x[1])[:10])})")
                
                return [section for section in sections if section.text.strip()]

            @staticmethod
            def _extract_source_url(text: str) -> str | None:  # pragma: no cover
                import re
                match = re.search(r'https://github\.com/[^\s\]]+', text)
                return match.group(0) if match else None
        
        return FakeDocument(content, file_path, index)


def process_file(file_path: Path) -> List[Chunk]:
    """Process a file and return chunks (convenience function)."""
    processor = FileProcessor()
    return processor.process_file(file_path)