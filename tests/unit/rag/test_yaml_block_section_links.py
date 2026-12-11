"""YAML blocks get their section (breadcrumb_path, parent_chunk_id) and doc_order.

Chunks ``tests/fixtures/get_section_yaml_output/page.md`` and calls
``get_section`` on the chunks, with Milvus replaced by an in-memory lookup.
"""

import asyncio
import json
from pathlib import Path

from opencrane.config import OpenCraneConfig
from opencrane.mcp import server
from opencrane.rag.chunker import _annotate_prose_navigation, main
from opencrane.shared.models.chunk import Chunk

PAGE = Path(__file__).resolve().parents[2] / "fixtures" / "get_section_yaml_output" / "page.md"
_COLUMNS = ("list_id", "table_id", "clause_id", "parent_chunk_id")


def _chunk_page(tmp_path, monkeypatch) -> list[dict]:
    llms = tmp_path / "llmstxt"
    llms.mkdir()
    (llms / "llms-full.txt").write_text(PAGE.read_text())
    (llms / "llms.txt").write_text("# Docs\n## agent-docs\n- [Install the agent](https://docs.example.com/agent/install)\n")
    out = tmp_path / "chunks.json"
    monkeypatch.chdir(tmp_path)
    main(llmstxt_dir=llms, chunks_file=out)
    return json.loads(out.read_text())


class _Milvus:
    def __init__(self, chunks):
        self.rows = {}
        for c in chunks:
            row = {k: v for k, v in c.items() if k != "metadata"}
            row["metadata_json"] = json.dumps(c["metadata"])
            row.setdefault("source_name", "agent-docs")
            for column in _COLUMNS:
                value = c["metadata"].get(column)
                row[column] = value if isinstance(value, str) else ""
            self.rows[c["chunk_id"]] = row

    def get_chunk(self, chunk_id):
        row = self.rows.get(chunk_id)
        return dict(row) if row else None

    def query_by_values(self, field, values, chunk_type=None, limit=16384):
        return [dict(r) for r in self.rows.values()
                if r.get(field) in values and (chunk_type is None or r["chunk_type"] == chunk_type)]


def test_chunked_yaml_block_records_its_section(tmp_path, monkeypatch):
    chunks = _chunk_page(tmp_path, monkeypatch)
    yaml_chunk = next(c for c in chunks if c["chunk_type"] == "yaml_content")
    section = next(c for c in chunks if c["content"].startswith("## Create the Agent resource"))

    assert yaml_chunk["metadata"]["breadcrumb_path"] == "Install the agent > Create the Agent resource"
    assert yaml_chunk["metadata"]["parent_chunk_id"] == section["chunk_id"]
    assert yaml_chunk["metadata"]["doc_order"] == section["metadata"]["doc_order"] + 1


def test_get_section_shows_the_yaml_block_in_its_place(tmp_path, monkeypatch):
    chunks = _chunk_page(tmp_path, monkeypatch)
    milvus = _Milvus(chunks)
    monkeypatch.setattr(server, "get_milvus_service", lambda: milvus)
    monkeypatch.setattr(server, "_permitted_sources", lambda: None)
    section = next(c for c in chunks if c["content"].startswith("## Create the Agent resource"))
    yaml_chunk = next(c for c in chunks if c["chunk_type"] == "yaml_content")

    for chunk_id in (section["chunk_id"], yaml_chunk["chunk_id"]):
        text = asyncio.run(server.get_section({"chunk_id": chunk_id}))[0].text
        assert (
            "Create the `Agent` resource with the following content:\n\n"
            "```yaml\napiVersion: example.com/v1\nkind: Agent\nmetadata:\n  name: agent\nspec:\n  replicas: 2\n```\n\n"
            "Then apply it with kubectl."
        ) in text


def test_yaml_block_before_the_first_prose_of_its_page_links_to_it():
    chunks = [
        Chunk(chunk_id="top", content="# Page\n\nIntro.", source_file="f", chunk_type="prose",
              metadata={"source_url": "https://d/a"}, token_count=1),
        Chunk(chunk_id="yaml", content="kind: Agent\n", source_file="f", chunk_type="yaml_content",
              metadata={"source_url": "https://d/b", "breadcrumb_path": "Other"}, token_count=1),
        Chunk(chunk_id="other", content="# Other\n\nText.", source_file="f", chunk_type="prose",
              metadata={"source_url": "https://d/b"}, token_count=1),
    ]
    _annotate_prose_navigation(chunks, OpenCraneConfig())

    assert chunks[1].metadata["parent_chunk_id"] == "other"
    assert chunks[1].metadata["doc_order"] == 1
    assert chunks[2].metadata["doc_order"] == 2
