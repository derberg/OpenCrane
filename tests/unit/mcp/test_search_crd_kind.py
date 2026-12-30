"""Search reads the kind of the CRD that a CRD chunk comes from.

The path of a CRD chunk starts at ``spec.versions[0]``, so two CRDs that share a
schema, such as a label selector, give chunks whose search text differs only
in a long path, and that never names the CRD.
"""

import json
from unittest.mock import patch

import pytest

from opencrane.mcp.services.embeddings import EmbeddingService
from opencrane.mcp.services.keyword_search import KeywordSearchService
from opencrane.mcp.services.reranker import candidate_text
from opencrane.rag.generate_embeddings import main as embed_main
from opencrane.shared.utils.search_text import (
    KIND_TEXT_FORMAT,
    NAMED_TEXT_FORMAT,
    PLAIN_TEXT_FORMAT,
    text_format,
)

pytestmark = pytest.mark.unit

PATH = "spec.versions[0].schema.openAPIV3Schema.properties.spec.selector"
SCHEMA = {"type": "object"}


def _chunk(chunk_id, content, chunk_type, **metadata):
    return {
        "chunk_id": chunk_id,
        "content": content,
        "source_file": "crds.md",
        "source_name": "crds",
        "chunk_type": chunk_type,
        "metadata": metadata,
        "token_count": 5,
        "line_start": None,
    }


RECEIVER = _chunk("receiver", SCHEMA, "crd_definition", breadcrumb_path=PATH, crd_kind="CDFReceiver")
SENDER = _chunk("sender", SCHEMA, "crd_definition", breadcrumb_path=PATH, crd_kind="CDFSender")
OPERATION = _chunk("op", {"action": "receive"}, "asyncapi_spec", breadcrumb_path="operations.onUserSignUp")
PROSE = _chunk("prose", "# Section\n\nSome prose.", "prose", breadcrumb_path="Page > Section")


@pytest.fixture(autouse=True)
def mock_model(monkeypatch):
    monkeypatch.setenv("AI_DOCS_EMBEDDINGS_BACKEND", "mock")
    monkeypatch.setenv("EMBEDDING_MODEL", "mock")
    for name in ("EMBEDDING_DOCUMENT_PROMPT", "EMBEDDING_QUERY_PROMPT", "DROP_EXISTING"):
        monkeypatch.delenv(name, raising=False)


def test_embedded_text_names_the_crd_kind():
    service = EmbeddingService(model_name="mock")
    with patch.object(service, "_mock_vector", return_value=[0.0]) as encode:
        service.generate_embeddings([RECEIVER, SENDER, OPERATION])
    texts = [call.args[0] for call in encode.call_args_list]
    assert texts == [
        f"CDFReceiver: {PATH}\ntype: object\n",
        f"CDFSender: {PATH}\ntype: object\n",
        "operations.onUserSignUp\naction: receive\n",
    ]


def test_keyword_search_finds_a_crd_chunk_by_kind():
    hits = KeywordSearchService(chunks=[RECEIVER, SENDER, PROSE, OPERATION]).search("CDFSender", limit=4)
    assert [hit["chunk_id"] for hit in hits if hit["distance"] > 0] == ["sender"]


def test_reranker_reads_the_crd_kind():
    candidate = {"content": json.dumps(SCHEMA), "metadata_json": json.dumps(RECEIVER["metadata"])}
    assert candidate_text(candidate) == f'CDFReceiver: {PATH}\n{json.dumps(SCHEMA)}'


@pytest.mark.parametrize("chunks, version", [
    ([RECEIVER, PROSE, OPERATION], KIND_TEXT_FORMAT),
    ([PROSE, OPERATION], NAMED_TEXT_FORMAT),
    ([PROSE], PLAIN_TEXT_FORMAT),
])
def test_text_format_names_the_crd_kind(chunks, version):
    assert text_format(chunks) == version


def test_embed_updates_a_file_from_before_the_crd_kind(tmp_path):
    chunks_file, embeddings_file = tmp_path / "chunks.json", tmp_path / "embeddings.json"
    chunks_file.write_text(json.dumps([RECEIVER], indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    embed_main(chunks_file, embeddings_file)

    old = json.loads(embeddings_file.read_text())
    old["text_format"] = NAMED_TEXT_FORMAT
    old["created_at"] = "old"
    embeddings_file.write_text(json.dumps(old))

    embed_main(chunks_file, embeddings_file)
    new = json.loads(embeddings_file.read_text())
    assert new["created_at"] != "old"
    assert new["text_format"] == KIND_TEXT_FORMAT
