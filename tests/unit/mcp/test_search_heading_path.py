"""Search reads the heading path of a text chunk that starts without a heading.

The text after a code block or a list has no heading, and neither has a YAML example. Their text
never says which page they belong to. A chunk that starts with its own
heading keeps its text.
"""

import json
from unittest.mock import MagicMock, patch

import pytest

from opencrane.mcp.init_vector_db import main as index_main
from opencrane.mcp.services.embeddings import EmbeddingService
from opencrane.mcp.services.keyword_search import KeywordSearchService
from opencrane.mcp.services.reranker import candidate_text
from opencrane.rag.generate_embeddings import main as embed_main
from opencrane.shared.utils.search_text import (
    HEADED_TEXT_FORMAT,
    NAMED_TEXT_FORMAT,
    PLAIN_TEXT_FORMAT,
    text_format,
)

pytestmark = pytest.mark.unit


def _chunk(chunk_id, content, chunk_type="prose", **metadata):
    return {
        "chunk_id": chunk_id,
        "content": content,
        "source_file": "docs.md",
        "source_name": "docs",
        "chunk_type": chunk_type,
        "metadata": metadata,
        "token_count": 5,
        "line_start": None,
    }


PROSE = _chunk("prose", "Look at these metrics when subscribers cannot connect.", breadcrumb_path="RADIUS metrics")
YAML_EXAMPLE = _chunk("yaml", "spec:\n  hostname: cdf.example.com", "yaml_content", breadcrumb_path="CDFReceiver > Hostname")
LIST_ITEM = _chunk("item", "# Database issues > Diagnosis\nCheck the metric.", "list_item", breadcrumb_path="Database issues > Diagnosis")
SECTION = _chunk("section", "## Diagnosis\n\nCheck the metric.", breadcrumb_path="Database issues > Diagnosis")
NO_PATH = _chunk("bare", "A chunk without a path.")
OPERATION = _chunk("op", {"action": "receive"}, "asyncapi_spec", breadcrumb_path="operations.onUserSignUp")
CORPUS = [PROSE, YAML_EXAMPLE, LIST_ITEM, SECTION, NO_PATH]


@pytest.fixture(autouse=True)
def mock_model(monkeypatch):
    monkeypatch.setenv("AI_DOCS_EMBEDDINGS_BACKEND", "mock")
    monkeypatch.setenv("EMBEDDING_MODEL", "mock")
    for name in ("EMBEDDING_DOCUMENT_PROMPT", "EMBEDDING_QUERY_PROMPT", "DROP_EXISTING"):
        monkeypatch.delenv(name, raising=False)


def test_embedded_text_starts_with_the_heading_path():
    service = EmbeddingService(model_name="mock")
    with patch.object(service, "_mock_vector", return_value=[0.0]) as encode:
        service.generate_embeddings(CORPUS)
    texts = [call.args[0] for call in encode.call_args_list]
    assert texts == [
        "RADIUS metrics\nLook at these metrics when subscribers cannot connect.",
        "CDFReceiver > Hostname\nspec:\n  hostname: cdf.example.com",
        LIST_ITEM["content"],
        SECTION["content"],
        NO_PATH["content"],
    ]


def test_keyword_search_finds_prose_by_its_heading():
    hit = KeywordSearchService(chunks=CORPUS).search("RADIUS", limit=1)[0]
    assert hit["chunk_id"] == "prose"
    assert hit["content"] == PROSE["content"]


@pytest.mark.parametrize("content, breadcrumb, text", [
    ("Some prose", "Page > Section", "Page > Section\nSome prose"),
    ("# Page > Section\nAn item", "Page > Section", "# Page > Section\nAn item"),
    ("# Page\n\n## Section\n\nText", "Page > Section", "# Page\n\n## Section\n\nText"),
    ("## Section\n\nText", "Page > Section", "## Section\n\nText"),
    ("# A comment\nspec: {}", "Page > Section", "Page > Section\n# A comment\nspec: {}"),
    ("[A link](https://example.com) to a page", "Page", "Page\n[A link](https://example.com) to a page"),
    ("{{ variable }} is set", "Page", "Page\n{{ variable }} is set"),
    ("Some prose", None, "Some prose"),
])
def test_every_search_stage_reads_the_same_text(content, breadcrumb, text):
    metadata = {"breadcrumb_path": breadcrumb} if breadcrumb else {}
    service = EmbeddingService(model_name="mock")
    with patch.object(service, "_mock_vector", return_value=[0.0]) as encode:
        service.generate_embeddings([_chunk("one", content, **metadata)])
    assert encode.call_args.args[0] == text
    assert candidate_text({"content": content, "metadata_json": json.dumps(metadata)}) == text


def test_reranker_keeps_the_content_when_the_metadata_is_not_json():
    assert candidate_text({"content": "Some prose", "metadata_json": "{broken"}) == "Some prose"


@pytest.mark.parametrize("chunks, version", [
    (CORPUS, HEADED_TEXT_FORMAT),
    ([OPERATION, LIST_ITEM, SECTION, NO_PATH], NAMED_TEXT_FORMAT),
    ([LIST_ITEM, SECTION, NO_PATH], PLAIN_TEXT_FORMAT),
])
def test_text_format_names_the_paths_the_text_has(chunks, version):
    assert text_format(chunks) == version


def _write(tmp_path, chunks):
    chunks_file, embeddings_file = tmp_path / "chunks.json", tmp_path / "embeddings.json"
    chunks_file.write_text(json.dumps(chunks, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    return chunks_file, embeddings_file


def test_embed_updates_a_file_from_before_the_heading_paths(tmp_path):
    chunks_file, embeddings_file = _write(tmp_path, CORPUS)
    embed_main(chunks_file, embeddings_file)

    old = json.loads(embeddings_file.read_text())
    old["text_format"] = NAMED_TEXT_FORMAT
    old["created_at"] = "old"
    embeddings_file.write_text(json.dumps(old))

    embed_main(chunks_file, embeddings_file)
    new = json.loads(embeddings_file.read_text())
    assert new["created_at"] != "old"
    assert new["text_format"] == HEADED_TEXT_FORMAT


def test_index_rebuilds_a_collection_from_before_the_heading_paths(tmp_path):
    chunks_file, embeddings_file = _write(tmp_path, CORPUS)
    embed_main(chunks_file, embeddings_file)

    milvus = MagicMock()
    milvus.client.has_collection.return_value = True
    milvus.field_names.return_value = {"list_id", "table_id", "clause_id", "parent_chunk_id"}
    milvus.get_collection_stats.return_value = {"row_count": len(CORPUS)}
    milvus.vector_dim.return_value = 768
    milvus.embedding_metadata.return_value = {
        "model": "mock", "document_prompt": "", "query_prompt": "", "dim": 768, "text_format": NAMED_TEXT_FORMAT,
    }
    with patch("opencrane.mcp.init_vector_db.MilvusService", return_value=milvus):
        index_main(chunks_file, embeddings_file)
    assert milvus.client.drop_collection.called
