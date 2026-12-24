"""``SEMANTIC_MIN_SCORE``: search answers nothing when no chunk is close enough to the query."""

from unittest.mock import patch

import pytest

from opencrane.mcp import server as mcp_server
from opencrane.mcp.services.keyword_search import KeywordSearchService
from opencrane.shared.config import Config


CHUNKS = [
    {"chunk_id": "retry", "content": "Set spec.retryPolicy to Always.", "source_name": "open"},
    {"chunk_id": "keys", "content": "Rotate the signing keys once a year.", "source_name": "open"},
    {"chunk_id": "vault", "content": "The vault token expires daily.", "source_name": "private"},
    {"chunk_id": "logs", "content": "Logs go to stderr.", "source_name": "open"},
]


class _Embeddings:
    class model:  # noqa: N801 - mimics the service attribute
        @staticmethod
        def encode(queries, batch_size=None, show_progress_bar=False):
            return [[0.5] * 4 for _ in queries]


class _Milvus:
    def __init__(self, *scores):
        self.hits = [
            {"chunk_id": f"s{i}", "content": "text", "source_file": "s.md", "chunk_type": "prose",
             "metadata_json": "{}", "distance": score}
            for i, score in enumerate(scores)
        ]

    def search(self, _vector, limit=5, **_filters):
        return self.hits[:limit]


@pytest.fixture
def search(monkeypatch):
    """Return ``run(query, *semantic_scores, cutoff=..., **rank_chunks_arguments)``."""
    monkeypatch.setattr(mcp_server, "_query_prompt", lambda: "")
    keyword = KeywordSearchService(chunks=CHUNKS)

    async def run(query, *scores, cutoff="0.7", **kwargs):
        monkeypatch.setenv("SEMANTIC_MIN_SCORE", cutoff)
        with patch.object(mcp_server, "get_embeddings_service", return_value=_Embeddings()), \
             patch.object(mcp_server, "get_milvus_service", return_value=_Milvus(*scores)), \
             patch.object(mcp_server, "get_keyword_service", return_value=keyword):
            slots = await mcp_server.rank_chunks(query, **{"limit": 3, **kwargs})
        return [slot["chunk_id"] for slot in slots]

    return run


both_modes = pytest.mark.parametrize("mode", ["semantic", "hybrid"])


# --- setting ----------------------------------------------------------------


@pytest.mark.parametrize("value, expected", [(None, None), (" ", None), ("0", 0.0), ("0.7", 0.7), ("-1", -1.0)])
def test_setting_from_env(monkeypatch, value, expected):
    monkeypatch.delenv("SEMANTIC_MIN_SCORE", raising=False)
    if value is not None:
        monkeypatch.setenv("SEMANTIC_MIN_SCORE", value)
    assert Config().semantic_min_score == expected


@pytest.mark.parametrize("value, message", [("high", "must be a number"), ("70", "from -1 to 1"), ("nan", "from -1 to 1")])
def test_invalid_setting_names_the_variable(monkeypatch, value, message):
    monkeypatch.setenv("SEMANTIC_MIN_SCORE", value)
    with pytest.raises(ValueError, match=f"SEMANTIC_MIN_SCORE.*{message}"):
        Config()


# --- search -----------------------------------------------------------------


@both_modes
@pytest.mark.anyio
async def test_a_query_below_the_cutoff_gets_no_results(search, mode):
    assert await search("rotate my tyres", 0.69, 0.5, search_mode=mode) == []


@both_modes
@pytest.mark.anyio
async def test_no_cutoff_by_default(search, mode):
    assert "s0" in await search("rotate my tyres", 0.1, cutoff="", search_mode=mode)


@both_modes
@pytest.mark.anyio
async def test_the_best_match_decides_for_all_results(search, mode):
    """The cutoff judges the query, so weaker results stay next to a good one."""
    assert {"s0", "s1"} <= set(await search("rotate my tyres", 0.7, 0.2, search_mode=mode))


@both_modes
@pytest.mark.anyio
async def test_a_chunk_with_every_query_term_keeps_the_results(search, mode):
    assert "s0" in await search("spec.retryPolicy", 0.3, search_mode=mode)


@pytest.mark.anyio
async def test_a_chunk_outside_the_source_filter_does_not_keep_the_results(search):
    """Otherwise the answer would show that a hidden source contains the words."""
    assert await search("vault token", 0.3, source_names=["open"]) == []
    assert "s0" in await search("vault token", 0.3, source_names=["private"])


@pytest.mark.anyio
async def test_keyword_results_survive_when_semantic_search_finds_nothing(search):
    """A Milvus error that a served search only logs also looks like no semantic results."""
    assert "keys" in await search("rotate my tyres")


@pytest.mark.anyio
async def test_keyword_mode_ignores_the_cutoff(search):
    assert "keys" in await search("rotate my tyres", 0.1, search_mode="keyword")


@both_modes
@pytest.mark.anyio
async def test_a_caller_can_ignore_the_cutoff(search, mode):
    assert "s0" in await search("rotate my tyres", 0.1, search_mode=mode, use_cutoff=False)


@pytest.mark.anyio
async def test_a_rejected_query_never_reaches_the_reranker(search):
    def reranker(query, candidates):
        raise AssertionError("must not run")

    assert await search("rotate my tyres", 0.3, reranker=reranker, raise_on_error=True) == []


@pytest.mark.parametrize("query", ["", "?!"])
def test_a_query_without_terms_matches_no_chunk(query):
    assert KeywordSearchService(chunks=CHUNKS).matches_every_term(query) is False


@pytest.mark.parametrize("rerank", [True, False])
@pytest.mark.anyio
async def test_the_health_probe_search_skips_the_cutoff(monkeypatch, rerank):
    """The cutoff can build the BM25 index, which could time out the first probe."""
    seen = {}

    async def rank_chunks(query, **kwargs):
        seen.update(kwargs)
        return []

    monkeypatch.setattr(mcp_server, "rank_chunks", rank_chunks)
    monkeypatch.setattr(mcp_server, "get_reranker", lambda: None)
    await mcp_server._search_documentation_impl({"query": "documentation"}, rerank=rerank)
    assert seen["use_cutoff"] is rerank
