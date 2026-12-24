"""`opencrane eval` against a real Milvus Lite index."""

import json
from types import SimpleNamespace

import pytest

from opencrane import evaluate as ev
from opencrane.mcp import server
from opencrane.mcp.services.milvus_client import MilvusService
from opencrane.shared.models.vector_chunk import VectorChunk

URL = "https://docs.example.com"
PAGES = {
    "keys": ("Rotate the signing keys once a year.", [1.0, 0.0, 0.0]),
    "limits": ("A rate limit slows down fast clients.", [0.0, 1.0, 0.0]),
    "backup": ("Store the snapshot in another region.", [0.0, 0.0, 1.0]),
}


class _Model:
    """Encodes a query as the vector of the page it names."""

    def encode(self, texts, batch_size=None, show_progress_bar=False):
        return [next(vector for page, (_, vector) in PAGES.items() if page in text) for text in texts]


@pytest.fixture
def project(tmp_path, monkeypatch):
    chunks = [
        {"chunk_id": page, "content": text, "source_file": "llms-full.txt", "source_name": "docs",
         "chunk_type": "prose", "token_count": 8, "metadata": {"source_url": f"{URL}/{page}"}}
        for page, (text, _) in PAGES.items()
    ]
    (tmp_path / "chunks.json").write_text(json.dumps(chunks))
    monkeypatch.setenv("AI_DOCS_CHUNKS_FILE", str(tmp_path / "chunks.json"))
    monkeypatch.setenv("MILVUS_DB_PATH", str(tmp_path / "milvus.db"))
    milvus = MilvusService(collection_name="eval_test")
    for name, value in (("_milvus_service", milvus), ("_keyword_service", None), ("_embedding_settings", None)):
        monkeypatch.setattr(server, name, value)
    monkeypatch.setattr(server, "get_reranker", lambda: None)
    monkeypatch.setattr(server, "get_embeddings_service",
                        lambda: SimpleNamespace(model=_Model(), model_name="test/model"))
    yield SimpleNamespace(milvus=milvus, chunks=chunks)
    milvus.client.close()


def test_scores_a_real_index(project):
    project.milvus.create_collection(dim=3, embedding_metadata={
        "model": "test/model", "document_prompt": "", "query_prompt": "", "dim": 3})
    project.milvus.insert_chunks([
        VectorChunk(chunk_id=c["chunk_id"], embedding=PAGES[c["chunk_id"]][1], content=c["content"],
                    source_file=c["source_file"], source_name=c["source_name"], chunk_type=c["chunk_type"],
                    metadata_json=json.dumps(c["metadata"]), token_count=c["token_count"])
        for c in project.chunks
    ])
    project.milvus.load_collection()

    report = ev.evaluate(
        [
            ev.Question(query="signing keys", expected=f"{URL}/keys"),
            ev.Question(query="limits", expected=["limits"]),
            ev.Question(query="backup", expected=[f"{URL}/keys"]),
        ],
        [1, 3],
        ["semantic", "hybrid"],
    )

    assert report["settings"]["embedding_model"] == "test/model"
    for run in report["runs"].values():
        # The last label is wrong on purpose, so only a search for all three pages finds it.
        assert run["recall"] == {"1": pytest.approx(2 / 3), "3": 1.0}


def test_a_missing_collection_is_an_error_and_not_a_miss(project):
    with pytest.raises(Exception, match="eval_test"):
        ev.evaluate([ev.Question(query="keys", expected=["keys"])], [1], ["semantic"])
