"""`rank_chunks`: the ranking that search_docs and `opencrane eval` share."""

import asyncio

import pytest
from unittest.mock import MagicMock

from opencrane.mcp import server
from opencrane.mcp.services.milvus_client import MilvusService
from opencrane.mcp.services.reranker import apply_reranker

HITS = [
    {"chunk_id": f"c{n}", "content": "x", "source_file": "a.md", "chunk_type": "prose",
     "metadata_json": "{}", "distance": 1.0 - n / 10}
    for n in range(4)
]


@pytest.fixture
def keyword(monkeypatch):
    service = MagicMock()
    service.search.side_effect = lambda query, limit, **kwargs: HITS[:limit]
    monkeypatch.setattr(server, "get_keyword_service", lambda: service)
    return service


def _rank(**kwargs):
    return asyncio.run(server.rank_chunks("q", search_mode="keyword", **kwargs))


def test_returns_ranked_results(keyword):
    assert [slot["chunk_id"] for slot in _rank(limit=2)] == ["c0", "c1"]


def test_groups_list_items_into_one_slot(keyword):
    items = [{**hit, "chunk_type": "list_item", "metadata_json": '{"list_id": "l1"}'} for hit in HITS[:2]]
    keyword.search.side_effect = lambda query, limit, **kwargs: items + HITS[2:]
    slots = _rank(limit=4)
    assert [slot["chunk_id"] for slot in slots] == ["c0", "c2", "c3"]
    assert len(slots[0]["_grouped_items"]) == 2


def _broken_reranker(query, candidates):
    raise RuntimeError("reranker down")


def test_reranker_error_is_raised_only_on_request(keyword):
    assert len(_rank(limit=2, reranker=_broken_reranker)) == 2
    with pytest.raises(RuntimeError, match="reranker down"):
        _rank(limit=2, reranker=_broken_reranker, raise_on_error=True)


def test_reranker_of_the_wrong_type_is_raised_on_request():
    with pytest.raises(TypeError, match="expected list"):
        apply_reranker(lambda query, candidates: None, "q", HITS, 2, raise_on_error=True)


def test_milvus_error_is_raised_only_on_request(monkeypatch):
    service = MilvusService.__new__(MilvusService)
    service.collection_name = "c"
    service.client = MagicMock()
    service.client.search.side_effect = RuntimeError("milvus down")
    monkeypatch.setattr(service, "vector_dim", lambda: None)
    assert service.search([0.1]) == []
    with pytest.raises(RuntimeError, match="milvus down"):
        service.search([0.1], raise_on_error=True)

    embeddings = MagicMock()
    embeddings.model.encode.return_value = [[0.1]]
    monkeypatch.setattr(server, "get_embeddings_service", lambda: embeddings)
    monkeypatch.setattr(server, "get_milvus_service", lambda: service)
    monkeypatch.setattr(server, "_query_prompt", lambda: "")
    with pytest.raises(RuntimeError, match="milvus down"):
        asyncio.run(server.rank_chunks("q", limit=1, search_mode="semantic", raise_on_error=True))
