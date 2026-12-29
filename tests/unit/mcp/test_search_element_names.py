"""Search finds a tree walker chunk by the name of its element, which is only in its path."""

import json
from unittest.mock import MagicMock, Mock, patch

import pytest

from opencrane.mcp import server
from opencrane.mcp.init_vector_db import main as index_main
from opencrane.mcp.services.embeddings import EmbeddingService
from opencrane.mcp.services.keyword_search import KeywordSearchService
from opencrane.mcp.services.reranker import candidate_text
from opencrane.rag.generate_embeddings import main as embed_main

pytestmark = pytest.mark.unit


def _chunk(chunk_id, content, **metadata):
    return {
        "chunk_id": chunk_id,
        "content": content,
        "source_file": "events.md",
        "source_name": "events",
        "chunk_type": "asyncapi_spec" if metadata else "prose",
        "metadata": metadata,
        "token_count": 5,
        "line_start": None,
    }


OPERATION = _chunk("op", {"action": "receive", "summary": "Someone joined"}, breadcrumb_path="operations.onUserSignUp")
TAGS = _chunk("tags", [{"name": "accounts"}], breadcrumb_path="tags")
PROSE = [_chunk(f"prose{i}", text) for i, text in enumerate(["An introduction.", "The broker settings.", "A final note."])]
SPEC_CORPUS = [OPERATION, TAGS, *PROSE]


@pytest.fixture(autouse=True)
def mock_model(monkeypatch):
    monkeypatch.setenv("AI_DOCS_EMBEDDINGS_BACKEND", "mock")
    monkeypatch.setenv("EMBEDDING_MODEL", "mock")
    for name in ("EMBEDDING_DOCUMENT_PROMPT", "EMBEDDING_QUERY_PROMPT", "DROP_EXISTING"):
        monkeypatch.delenv(name, raising=False)


def test_keyword_search_finds_an_element_by_name():
    hit = KeywordSearchService(chunks=SPEC_CORPUS).search("onUserSignUp", limit=1)[0]
    assert hit["chunk_id"] == "op"
    assert hit["distance"] > 0
    assert json.loads(hit["content"]) == OPERATION["content"]


@pytest.mark.parametrize("query, found", [("onUserSignUp", ["op"]), ("onUserSignOut", [])])
@pytest.mark.anyio
async def test_similarity_cutoff_keeps_an_exact_element_name(monkeypatch, query, found):
    monkeypatch.setenv("SEMANTIC_MIN_SCORE", "0.7")
    row = {**OPERATION, "content": json.dumps(OPERATION["content"]), "metadata_json": json.dumps(OPERATION["metadata"]), "distance": 0.4}
    milvus = Mock()
    milvus.search.return_value = [row]
    embeddings = Mock()
    embeddings.model.encode.return_value = [[0.1] * 4]
    with (
        patch.object(server, "get_milvus_service", return_value=milvus),
        patch.object(server, "get_embeddings_service", return_value=embeddings),
        patch.object(server, "_query_prompt", return_value=""),
        patch.object(server, "get_keyword_service", return_value=KeywordSearchService(chunks=SPEC_CORPUS)),
    ):
        results = await server.rank_chunks(query, limit=3, search_mode="semantic")
    assert [r["chunk_id"] for r in results] == found


def test_embedded_text_has_the_path_of_the_element():
    service = EmbeddingService(model_name="mock")
    with patch.object(service, "_mock_vector", return_value=[0.0]) as encode:
        service.generate_embeddings(SPEC_CORPUS)
    texts = [call.args[0] for call in encode.call_args_list]
    assert texts == [
        "operations.onUserSignUp\naction: receive\nsummary: Someone joined\n",
        "tags\n- name: accounts\n",
        *[chunk["content"] for chunk in PROSE],
    ]


@pytest.mark.parametrize("chunks, embedded_again", [(SPEC_CORPUS, True), (PROSE, False)])
def test_embed_updates_a_file_from_before_the_paths(tmp_path, chunks, embedded_again):
    chunks_file, embeddings_file = tmp_path / "chunks.json", tmp_path / "embeddings.json"
    chunks_file.write_text(json.dumps(chunks, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    embed_main(chunks_file, embeddings_file)

    old = json.loads(embeddings_file.read_text())
    del old["text_format"]
    old["created_at"] = "old"
    embeddings_file.write_text(json.dumps(old))

    embed_main(chunks_file, embeddings_file)
    assert (json.loads(embeddings_file.read_text())["created_at"] != "old") is embedded_again

    # The next run has nothing to do.
    before = embeddings_file.read_text()
    embed_main(chunks_file, embeddings_file)
    assert embeddings_file.read_text() == before


@pytest.mark.parametrize("chunks, rebuilt", [(SPEC_CORPUS, True), (PROSE, False)])
def test_index_rebuilds_a_collection_from_before_the_paths(tmp_path, chunks, rebuilt):
    chunks_file, embeddings_file = tmp_path / "chunks.json", tmp_path / "embeddings.json"
    chunks_file.write_text(json.dumps(chunks, indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    embed_main(chunks_file, embeddings_file)

    milvus = MagicMock()
    milvus.client.has_collection.return_value = True
    milvus.field_names.return_value = {"list_id", "table_id", "clause_id", "parent_chunk_id"}
    milvus.get_collection_stats.return_value = {"row_count": len(chunks)}
    milvus.vector_dim.return_value = 768
    recorded = {"model": "mock", "document_prompt": "", "query_prompt": "", "dim": 768}
    milvus.embedding_metadata.return_value = recorded
    with patch("opencrane.mcp.init_vector_db.MilvusService", return_value=milvus):
        index_main(chunks_file, embeddings_file)
        assert milvus.client.drop_collection.called is rebuilt
        if rebuilt:
            # The rebuilt collection records the format, so it is not rebuilt again.
            milvus.embedding_metadata.return_value = milvus.create_collection.call_args.kwargs["embedding_metadata"]
            milvus.client.drop_collection.reset_mock()
            index_main(chunks_file, embeddings_file)
            milvus.client.drop_collection.assert_not_called()


@pytest.mark.parametrize("content, metadata_json, text", [
    ('{"action": "receive"}', '{"breadcrumb_path": "operations.onUserSignUp"}', 'operations.onUserSignUp\n{"action": "receive"}'),
    ('{"action": "receive"}', None, '{"action": "receive"}'),
    ("{not json}", '{"breadcrumb_path": "Page > Section"}', "Page > Section\n{not json}"),
    ("Some prose", '{"breadcrumb_path": "Page > Section"}', "Page > Section\nSome prose"),
])
def test_reranker_reads_the_path_of_the_element(content, metadata_json, text):
    assert candidate_text({"content": content, "metadata_json": metadata_json}) == text
