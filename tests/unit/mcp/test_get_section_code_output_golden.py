"""Golden test: the exact text ``get_section`` returns for a page with code blocks.

Renders ``get_section`` from the chunks in
``tests/fixtures/get_section_code_output/chunks.json`` and compares each output
with the matching file in ``expected/``. See the fixture README for details.

REGEN mode
----------
Set REGEN=1 to rewrite the ``expected/`` files from the current output:

    REGEN=1 ./pytest.sh tests/unit/mcp/test_get_section_code_output_golden.py --no-cov -v

Review the diff of ``expected/`` before you commit it.
"""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest

from opencrane.mcp import server

_FIXTURE_DIR = Path(__file__).parent.parent.parent / "fixtures" / "get_section_code_output"
_EXPECTED_DIR = _FIXTURE_DIR / "expected"

# Metadata keys the index lifts into their own scalar columns.
_COLUMNS = ("list_id", "table_id", "clause_id", "parent_chunk_id")


def _rows() -> dict[str, dict]:
    """Fixture chunks as Milvus rows (``metadata`` serialized to ``metadata_json``)."""
    chunks = json.loads((_FIXTURE_DIR / "chunks.json").read_text())
    rows = {}
    for chunk in chunks:
        row = {k: v for k, v in chunk.items() if k != "metadata"}
        row["metadata_json"] = json.dumps(chunk["metadata"])
        for column in _COLUMNS:
            value = chunk["metadata"].get(column)
            row[column] = value if isinstance(value, str) else ""
        rows[chunk["chunk_id"]] = row
    return rows


class _Milvus:
    """In-memory stand-in for the Milvus lookups the section tools use."""

    def __init__(self, rows: dict[str, dict]):
        self.rows = rows

    def _match(self, row, chunk_type):
        return chunk_type is None or row["chunk_type"] == chunk_type

    def get_chunk(self, chunk_id):
        row = self.rows.get(chunk_id)
        return dict(row) if row else None

    def query_by_field(self, field, value, chunk_type=None, limit=16384, source_names=None):
        return [dict(r) for r in self.rows.values() if r.get(field) == value and self._match(r, chunk_type)]

    def query_by_values(self, field, values, chunk_type=None, limit=16384):
        return [dict(r) for r in self.rows.values() if r.get(field) in values and self._match(r, chunk_type)]

    def query_by_prefix(self, field, prefix, chunk_type=None, limit=16384):
        return [dict(r) for r in self.rows.values()
                if (r.get(field) or "").startswith(prefix) and self._match(r, chunk_type)]


# expected file -> get_section arguments
CASES = {
    "get_section_kubeconfig.txt": {"chunk_id": "kubeconfig"},
    "get_section_kubeconfig_with_subsections.txt": {"chunk_id": "kubeconfig", "include_subsections": True},
    "get_section_from_code_block.txt": {"chunk_id": "version-code"},
}


@pytest.mark.anyio
@pytest.mark.parametrize("expected_name", sorted(CASES))
async def test_get_section_code_output_matches_golden_file(monkeypatch, expected_name):
    milvus = _Milvus(_rows())
    monkeypatch.setattr(server, "get_milvus_service", lambda: milvus)
    results = await server.get_section(CASES[expected_name])
    actual = "\n---\n".join(r.text for r in results)
    expected_path = _EXPECTED_DIR / expected_name

    if os.environ.get("REGEN"):
        expected_path.write_text(actual)
        return

    assert actual == expected_path.read_text(), (
        f"Output differs from {expected_path.name}. Run with REGEN=1 to update expected files."
    )


@pytest.mark.parametrize("language,fence", [("bash", "```bash"), ("unknown", "```"), (None, "```")])
def test_code_block_without_header_gets_a_fence(language, fence):
    # A code block with no heading above it and no lead-in sentence is stored
    # as the bare code.
    metadata = {"language": language} if language else {}
    chunk = {"chunk_id": "c", "chunk_type": "code_snippet", "content": "echo hi", "metadata": metadata}
    assert server._code_block_text(chunk) == f"{fence}\necho hi\n```"


def test_code_block_with_header_keeps_only_the_fence():
    chunk = {
        "chunk_id": "c", "chunk_type": "code_snippet",
        "content": "# Page > Section\nRun this:\n\n```bash\necho hi\n```",
        "metadata": {"language": "bash", "breadcrumb_path": "Page > Section", "code_caption": "Run this:"},
    }
    assert server._code_block_text(chunk) == "```bash\necho hi\n```"


def test_code_block_under_a_heading_the_section_does_not_show_names_its_location():
    # A heading with no text of its own has no prose chunk, so the section
    # text does not show it. The code block then says where it sits.
    chunk = {
        "chunk_id": "c", "chunk_type": "code_snippet",
        "content": "# Page > Section\n\n```bash\necho hi\n```",
        "metadata": {"language": "bash", "breadcrumb_path": "Page > Section"},
    }
    assert server._code_block_text(chunk, {"Page"}) == "Location: Page > Section\n```bash\necho hi\n```"
    assert server._code_block_text(chunk, {"Page", "Section"}) == "```bash\necho hi\n```"
