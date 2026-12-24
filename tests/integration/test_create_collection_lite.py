"""Creating the collection on Milvus Lite builds every index, records the settings and logs no errors."""

import logging

from opencrane.mcp.services.milvus_client import MilvusService


def test_create_collection_on_milvus_lite_logs_no_errors(tmp_path, monkeypatch, caplog):
    monkeypatch.setenv("MILVUS_DB_PATH", str(tmp_path / "milvus.db"))
    recorded = {"model": "test-model", "document_prompt": "doc: ", "query_prompt": "query: ", "dim": 8}
    service = MilvusService(collection_name="lite_indexes")
    try:
        with caplog.at_level(logging.ERROR):
            service.create_collection(dim=8, embedding_metadata=recorded)

        assert [r.getMessage() for r in caplog.records if r.levelno >= logging.ERROR] == []
        assert set(service.client.list_indexes("lite_indexes")) == {
            "embedding", "list_id", "table_id", "clause_id", "parent_chunk_id",
        }
        assert service.client.get_load_state("lite_indexes")["state"].name == "Loaded"
        # create_collection caches the settings, so a second service reads the stored ones.
        reader = MilvusService(collection_name="lite_indexes")
        try:
            assert reader.embedding_metadata() == recorded
        finally:
            reader.client.close()
    finally:
        service.client.close()
