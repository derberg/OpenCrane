"""Search reads the kind of the CRD and the field name of a CRD chunk.

The path of a CRD chunk starts at ``spec.versions[0]`` and never names the CRD, so
two CRDs that share a schema, such as a label selector, need the kind. The long
start of the path is the same for every field, so search reads the short path
and the words of the field name instead.
"""

import json
from unittest.mock import patch

import pytest

from opencrane.mcp.services.embeddings import EmbeddingService
from opencrane.mcp.services.keyword_search import KeywordSearchService
from opencrane.mcp.services.reranker import candidate_text
from opencrane.rag.generate_embeddings import main as embed_main
from opencrane.shared.utils.search_text import (
    FIELD_TEXT_FORMAT,
    HEADED_TEXT_FORMAT,
    NAMED_TEXT_FORMAT,
    PLAIN_TEXT_FORMAT,
    search_text,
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


RECEIVER = _chunk("receiver", SCHEMA, "crd_definition", breadcrumb_path=PATH,
                  crd_property_path="spec.selector", crd_kind="CDFReceiver")
SENDER = _chunk("sender", SCHEMA, "crd_definition", breadcrumb_path=PATH,
                crd_property_path="spec.selector", crd_kind="CDFSender")
OPERATION = _chunk("op", {"action": "receive"}, "asyncapi_spec", breadcrumb_path="operations.onUserSignUp")
PROSE = _chunk("prose", "# Section\n\nSome prose.", "prose", breadcrumb_path="Page > Section")
HEADLESS = _chunk("headless", "kind: Lantern", "yaml_content", breadcrumb_path="Page > Example")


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
        "CDFReceiver: spec.selector (selector)\ntype: object\n",
        "CDFSender: spec.selector (selector)\ntype: object\n",
        "operations.onUserSignUp\naction: receive\n",
    ]


def test_keyword_search_finds_a_crd_chunk_by_kind():
    hits = KeywordSearchService(chunks=[RECEIVER, SENDER, PROSE, OPERATION]).search("CDFSender", limit=4)
    assert [hit["chunk_id"] for hit in hits if hit["distance"] > 0] == ["sender"]


@pytest.mark.parametrize("path, words", [
    ("spec.lamp.wickLength", "wick length"),
    ("spec.lamps.items.wick_length", "wick length"),
    ("spec.lamp.brightness", "brightness"),
    ("spec.lamp.TLSConfig", "tls config"),
    ("spec.lamp.oilIPPool", "oil ip pool"),
    ("spec.lamp.podCIDRs", "pod cidrs"),
    ("spec.lamp.enableIPsec", "enable ipsec"),
])
def test_search_text_has_the_words_of_the_field_name(path, words):
    metadata = {"breadcrumb_path": f"spec.versions[0].schema.openAPIV3Schema.properties.{path}",
                "crd_property_path": path, "crd_kind": "Lantern"}
    assert search_text("type: string", SCHEMA, metadata) == f"Lantern: {path} ({words})\ntype: string"


def test_keyword_search_finds_a_crd_field_by_its_words_without_the_kind():
    fields = [
        _chunk(name, {"type": "string"}, "crd_definition", breadcrumb_path=f"{PATH}.{name}",
               crd_property_path=f"spec.{name}", crd_kind="Lantern")
        for name in ("oilLevel", "wickLength", "glassColor")
    ]
    hits = KeywordSearchService(chunks=[PROSE, *fields]).search("how do I set the wick length", limit=4)
    assert [hit["chunk_id"] for hit in hits if hit["distance"] > 0] == ["wickLength"]


def test_similarity_cutoff_keeps_a_search_for_the_full_location_of_a_crd_field():
    service = KeywordSearchService(chunks=[RECEIVER, PROSE, OPERATION])
    assert service.matches_every_term(PATH)
    assert not service.matches_every_term(f"{PATH}.missing")


def test_reranker_reads_the_crd_kind():
    candidate = {"content": json.dumps(SCHEMA), "metadata_json": json.dumps(RECEIVER["metadata"])}
    assert candidate_text(candidate) == f'CDFReceiver: spec.selector (selector)\n{json.dumps(SCHEMA)}'


@pytest.mark.parametrize("chunks, version", [
    ([RECEIVER, PROSE, OPERATION], FIELD_TEXT_FORMAT),
    ([HEADLESS, RECEIVER], FIELD_TEXT_FORMAT),
    ([PROSE, OPERATION], NAMED_TEXT_FORMAT),
    ([PROSE], PLAIN_TEXT_FORMAT),
])
def test_text_format_depends_on_crd_chunks(chunks, version):
    assert text_format(chunks) == version


@pytest.mark.parametrize("old_format", [NAMED_TEXT_FORMAT, 3, HEADED_TEXT_FORMAT])
def test_embed_updates_a_file_with_an_older_crd_text(tmp_path, old_format):
    chunks_file, embeddings_file = tmp_path / "chunks.json", tmp_path / "embeddings.json"
    chunks_file.write_text(json.dumps([RECEIVER], indent=2, sort_keys=True, ensure_ascii=False), encoding="utf-8")
    embed_main(chunks_file, embeddings_file)

    old = json.loads(embeddings_file.read_text())
    old["text_format"] = old_format
    old["created_at"] = "old"
    embeddings_file.write_text(json.dumps(old))

    embed_main(chunks_file, embeddings_file)
    new = json.loads(embeddings_file.read_text())
    assert new["created_at"] != "old"
    assert new["text_format"] == FIELD_TEXT_FORMAT
