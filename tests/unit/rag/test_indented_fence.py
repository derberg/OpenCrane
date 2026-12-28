"""A ``` line indented by four or more columns does not end a block opened at column 0.

``tests/fixtures/indented_fence/page.md`` has a CRD whose field description
shows a fenced example, as the Gateway API CRDs do.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from opencrane.rag.chunker import _content_headings, main
from opencrane.rag.generate_llms_txt import _synthesize_entries_from_full
from opencrane.rag.services.chunking_strategies.yaml_extractor import YamlExtractor
from opencrane.rag.services.code_chunker import CodeChunkingStrategy
from opencrane.rag.services.file_processor import FileProcessor, _heading_lines, split_text_into_parts
from opencrane.rag.services.list_chunker import ListChunkingStrategy
from opencrane.rag.services.prose_chunker import ProseChunkingStrategy, _paragraphs
from opencrane.rag.services.table_chunker import TableChunkingStrategy
from opencrane.rag.services.utils.markdown_structure import HeadingTracker, list_item_fence_mask

PAGE = Path(__file__).resolve().parents[2] / "fixtures" / "indented_fence" / "page.md"

# A code block with an indented fence around a line that looks like a heading.
BLOCK = "```yaml\na:\n  text: |\n    ```\n    # Not a heading\n    ```\nlast: true\n```"


def _chunk(bundle: str, tmp_path: Path) -> list[dict]:
    """Run the ``chunk`` step on a bundle, with an index entry for each ``# `` title."""
    llms = tmp_path / "llmstxt"
    llms.mkdir()
    (llms / "llms-full.txt").write_text(bundle)
    titles = [line[2:] for line in bundle.split("\n") if line.startswith("# ")]
    entries = "\n".join(f"- [{title}](https://docs.example.com/{title.split()[0].lower()})" for title in titles)
    (llms / "llms.txt").write_text(f"# Docs\n## docs\n{entries}\n")
    out = tmp_path / "chunks.json"
    main(llmstxt_dir=llms, chunks_file=out)
    return [{**c, "content": str(c["content"])} for c in json.loads(out.read_text())]


def test_crd_keeps_the_fields_after_an_indented_fence(tmp_path):
    chunks = _chunk(PAGE.read_text(), tmp_path)

    crd = [c for c in chunks if c["chunk_type"] == "crd_definition"]
    text = "\n".join(c["content"] for c in crd)
    assert "The first match wins." in text
    assert "Timeouts of the route." in text
    others = [c["content"] for c in chunks if c["chunk_type"] != "crd_definition"]
    assert not any("The first match wins." in content for content in others)
    assert any("Text after the schema." in content for content in others)


def test_yaml_extractor_reads_past_an_indented_fence():
    blocks = YamlExtractor().extract_yaml_blocks(f"{BLOCK}\n\nAfter.", "")

    assert [b.yaml_content for b in blocks] == [BLOCK.removeprefix("```yaml\n").removesuffix("\n```")]


def test_splitter_keeps_the_block_whole():
    assert split_text_into_parts(f"Before.\n\n{BLOCK}\n\nAfter.", []) == [
        ("Before.", None), (BLOCK, None), ("After.", None),
    ]


def test_code_strategy_keeps_the_block_whole():
    code = BLOCK.removeprefix("```yaml\n").removesuffix("\n```")

    assert CodeChunkingStrategy()._extract_code_blocks(BLOCK) == [("yaml", code)]


def test_masks_cover_the_whole_block():
    lines = BLOCK.split("\n")

    assert all(ListChunkingStrategy._compute_fence_mask(lines))
    assert all(TableChunkingStrategy._fence_mask(lines))


def test_lines_inside_the_block_are_not_headings():
    tracker = HeadingTracker()
    tracker.feed(BLOCK)

    assert tracker.stack == []
    assert _heading_lines(BLOCK) == []
    assert _content_headings(BLOCK) == (False, [])


def test_heading_after_an_unpaired_indented_fence():
    text = "# One\n\n```yaml\na:\n  text: |\n    ```\n```\n\n# Two"

    assert [e.title for e in _synthesize_entries_from_full("docs", text, "")] == ["One", "Two"]


def test_indented_block_in_a_list_item_still_closes():
    lines = ["- item", "", "  ```", "  code", "  ```", "", "  more"]

    assert list_item_fence_mask(lines) == [False, False, True, True, True, False, False]


def test_indented_code_block_outside_a_list_still_closes(tmp_path):
    chunks = _chunk("# Build\n\nRun this:\n\n    ```bash\n    make build\n    ```\n\nThen read the log.\n", tmp_path)

    code = next(c["content"] for c in chunks if "make build" in c["content"])
    assert code.count("```") == 2
    assert not code.endswith("```\n```")
    assert "Then read the log." not in code


@pytest.mark.parametrize("inner", [" ```", "   ```"])
def test_slightly_indented_fence_closes_the_block(inner):
    text = f"Before.\n\n```bash\nls\n{inner}\n\nAfter."

    assert [part for part, _ in split_text_into_parts(text, [])] == ["Before.", f"```bash\nls\n{inner}", "After."]
    assert len(YamlExtractor().extract_yaml_blocks(f"```yaml\na: 1\n{inner}\n\n```yaml\nb: 2\n```", "")) == 2


def test_tab_indented_fence_is_content():
    text = "```go\n\t```\nx\n```"

    assert split_text_into_parts(text, []) == [(text, None)]


@pytest.mark.parametrize("closing", ["```", " ```"])
def test_pages_after_a_block_keep_their_own_url(tmp_path, closing):
    bundle = (
        f"# One\n\nFirst.\n\n```yaml\na:\n  text: |\n    ```\n{closing}\n\n"
        "# Two\n\nSecond page explains how the route picks a backend.\n\n```bash\nls\n```\n\n# Three\n\nThird page explains how the timeouts work.\n"
    )

    chunks = _chunk(bundle, tmp_path)

    urls = {text: c["metadata"]["source_url"] for c in chunks for text in ("Second page", "Third page") if text in c["content"]}
    assert urls == {"Second page": "https://docs.example.com/two", "Third page": "https://docs.example.com/three"}


def test_sections_after_an_unpaired_indented_fence_keep_their_url(tmp_path):
    page = tmp_path / "page.txt"
    page.write_text(
        "### https://github.com/o/r/blob/main/one.md\n\nFirst.\n\n```yaml\na:\n  text: |\n    ```\n```\n\n"
        "### https://github.com/o/r/blob/main/two.md\n\nSecond page explains how the route picks a backend.\n"
    )

    second = next(c for c in FileProcessor().process_file(page) if "Second page" in str(c.content))
    assert second.metadata["source_url"] == "https://github.com/o/r/blob/main/two.md"


@pytest.mark.parametrize("fence", ["```", "~~~"])
def test_deeply_indented_code_block_in_details_closes(tmp_path, fence):
    page = (
        f"# Build\n\n<details>\n<summary>Install</summary>\n\n    {fence}bash\n    make\n    {fence}\n\n"
        "### Verify\n\nRead the log of the build.\n\n```bash\ntail build.log\n```\n</details>\n"
    )

    code = next(c for c in _chunk(page, tmp_path) if "tail build.log" in c["content"])
    assert code["metadata"]["breadcrumb_path"] == "Build > Install > Verify"


def test_list_items_after_a_table_and_a_code_block_keep_their_chunks(tmp_path):
    page = (
        "# Setup\n\n1.  Set the options:\n\n    | a | b |\n    |---|---|\n    | one | two |\n\n"
        "    ```bash\n    make\n    ```\n\n"
        "2.  Second step of the list here.\n\n3.  Third step of the list here.\n"
    )

    items = [c["content"] for c in _chunk(page, tmp_path) if c["chunk_type"] == "list_item"]
    assert any("Second step" in item and "Third step" not in item for item in items)


def test_code_strategy_counts_the_whole_block_as_code():
    code = "\n".join(f"  k{n}: {n}" for n in range(30))
    text = f"```yaml\na: |\n    ```\n{code}\n```\n" + "\n".join(f"Line {n}." for n in range(25))

    assert CodeChunkingStrategy().can_process(SimpleNamespace(text=text))


def test_prose_split_keeps_the_block_in_one_paragraph():
    lines = "```yaml\na:\n  text: |\n    ```\n\n    more\n```".split("\n")

    assert _paragraphs(lines) == [lines]


def test_text_after_a_nested_item_stays_with_its_parent_item():
    text = (
        "- alpha item\n```yaml\na:\n  b: |\n    ```\n```\n"
        "- parent item\n  - nested item\n\n  text of the parent item"
    )

    chunks = ListChunkingStrategy().process(SimpleNamespace(text=text, source_url=None), Path("page.md"))

    owner = next(c.content for c in chunks if "text of the parent item" in c.content)
    assert "nested item" not in owner


def test_token_cap_splits_after_a_deeply_indented_block():
    strategy = ProseChunkingStrategy()
    strategy._max_tokens = 20
    text = "    ```bash\n    make\n    ```\n\n" + "\n\n".join(f"Paragraph {n} explains one more step of the build." for n in range(4))

    assert len(strategy._split_oversized(text)) > 1
