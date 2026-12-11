"""Code snippet chunks record their section (parent_chunk_id) and doc_order."""

import json
from pathlib import Path

from opencrane.config import OpenCraneConfig
from opencrane.rag.chunker import _annotate_prose_navigation, main
from opencrane.shared.models.chunk import Chunk

PAGE = Path(__file__).resolve().parents[2] / "fixtures" / "get_section_code_output" / "page.md"


def _prose(chunk_id, content, url="https://d/a"):
    return Chunk(chunk_id=chunk_id, content=content, source_file="f", chunk_type="prose",
                 metadata={"source_url": url}, token_count=1)


def _code(chunk_id, breadcrumb, url="https://d/a"):
    return Chunk(chunk_id=chunk_id, content=f"# {breadcrumb}\n\n```bash\necho\n```", source_file="f",
                 chunk_type="code_snippet", token_count=1,
                 metadata={"language": "bash", "breadcrumb_path": breadcrumb, "source_url": url})


def test_code_blocks_link_to_their_section_and_count_doc_order():
    chunks = [
        _prose("top", "# Page\n\nIntro."),
        _prose("a", "## A\n\nText of A."),
        _code("in-a", "Page > A"),
        _prose("inner", "### A inner\n\nInner text."),
        _code("in-inner", "Page > A > A inner"),
        _prose("b", "## B\n\nText of B."),
    ]
    _annotate_prose_navigation(chunks, OpenCraneConfig())
    meta = {c.chunk_id: c.metadata for c in chunks}

    assert meta["in-a"]["parent_chunk_id"] == "a"
    assert meta["in-inner"]["parent_chunk_id"] == "inner"
    assert [meta[c.chunk_id]["doc_order"] for c in chunks] == [1, 2, 3, 4, 5, 6]
    # A code block does not change the prose navigation around it.
    assert meta["a"]["next_chunk_id"] == "inner"
    assert meta["b"]["parent_chunk_id"] == "top"


def test_code_block_before_the_first_prose_of_its_page_links_to_it():
    chunks = [
        _prose("top", "# Page\n\nIntro."),
        _code("next-page-code", "Other", url="https://d/b"),
        _prose("other", "# Other\n\nText.", url="https://d/b"),
    ]
    _annotate_prose_navigation(chunks, OpenCraneConfig())
    meta = {c.chunk_id: c.metadata for c in chunks}

    assert meta["next-page-code"]["parent_chunk_id"] == "other"
    assert meta["next-page-code"]["doc_order"] == 1
    assert meta["other"]["doc_order"] == 2


def test_code_block_opening_a_page_that_shares_its_url_links_into_that_page():
    code = _code("two-code", "Two")
    code._preceding_headings = ["# Two"]
    chunks = [
        _prose("one", "# One\n\nIntro."),
        _prose("one-b", "## B\n\nText of B."),
        code,
        _prose("two", "Intro of two."),
    ]
    _annotate_prose_navigation(chunks, OpenCraneConfig())
    meta = {c.chunk_id: c.metadata for c in chunks}

    assert meta["two-code"]["parent_chunk_id"] == "two"
    assert meta["two"]["heading_path"] == "Two"


def test_chunking_the_fixture_page_links_each_code_block(tmp_path, monkeypatch):
    llms = tmp_path / "llmstxt"
    llms.mkdir()
    (llms / "llms-full.txt").write_text(PAGE.read_text())
    (llms / "llms.txt").write_text("# Docs\n## agent-docs\n- [Install the agent](https://docs.example.com/agent/install)\n")
    out = tmp_path / "chunks.json"
    monkeypatch.chdir(tmp_path)
    main(llmstxt_dir=llms, chunks_file=out)
    chunks = json.loads(out.read_text())
    by_id = {c["chunk_id"]: c for c in chunks}
    code = [c for c in chunks if c["chunk_type"] == "code_snippet"]

    assert len(code) == 2
    for c in code:
        parent = by_id[c["metadata"]["parent_chunk_id"]]
        heading = c["metadata"]["breadcrumb_path"].split(" > ")[-1]
        assert parent["chunk_type"] == "prose"
        assert parent["content"].lstrip("#").lstrip().startswith(heading)
