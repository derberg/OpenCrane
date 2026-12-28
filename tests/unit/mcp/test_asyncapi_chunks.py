"""How the MCP server shows ``asyncapi_spec`` chunks."""

import json
from unittest.mock import AsyncMock, Mock, patch

import pytest

from opencrane.mcp import server
from opencrane.mcp.server import _rehydrate_to_yaml, get_metadata_schema, get_yaml_definition

pytestmark = pytest.mark.unit


def test_rehydrate_adds_asyncapi_comments():
    result = _rehydrate_to_yaml(
        {"summary": "A user signed up"},
        {
            "breadcrumb_path": "operations.onSignUp",
            "asyncapi_version": "3.0.0",
            "channel_address": "user.signedup",
            "operation_action": "receive",
        },
        "asyncapi_spec",
    )
    assert result == (
        "# Location: operations.onSignUp\n"
        "# AsyncAPI Version: 3.0.0\n"
        "# Channel: user.signedup\n"
        "# Action: receive\n"
        "\n"
        "summary: A user signed up\n"
    )


@pytest.mark.parametrize("chunk_type", ["asyncapi_spec", "openapi_spec"])
@pytest.mark.anyio
async def test_yaml_definition_shows_list_content_as_yaml(chunk_type):
    milvus = Mock()
    milvus.get_chunk.return_value = {
        "chunk_id": "c1",
        "chunk_type": chunk_type,
        "content": json.dumps([{"name": "accounts"}]),
        "metadata_json": json.dumps({"breadcrumb_path": "tags"}),
    }
    with patch.object(server, "get_milvus_service", return_value=milvus):
        result = await get_yaml_definition({"chunk_id": "c1"})
    assert "# Location: tags\n\n- name: accounts\n" in result[0].text


@pytest.mark.anyio
async def test_search_keeps_the_metadata_block():
    # A project walker can emit asyncapi_spec chunks with a section anchor.
    row = {
        "chunk_id": "c1",
        "chunk_type": "asyncapi_spec",
        "content": json.dumps({"summary": "A user signed up"}),
        "metadata_json": json.dumps({
            "breadcrumb_path": "operations.onSignUp",
            "logical_parent": "operations",
            "neighbor_chunks": ["c2"],
            "section_anchor": "events",
        }),
        "source_file": "events.md",
        "distance": 1.0,
    }
    with patch.object(server, "rank_chunks", AsyncMock(return_value=[row])):
        text = (await server._search_documentation_impl({"query": "sign up"}))[0].text
    metadata = text[text.index("Metadata:"):text.index("Content:")]
    assert "  Location: operations.onSignUp" in metadata
    assert "  Section Anchor: events" in metadata
    assert "  Parent: operations" in metadata
    assert "  Siblings: 1 chunks" in metadata


def test_asyncapi_chunks_enable_the_yaml_tool():
    with patch.object(server, "_get_indexed_chunk_types", return_value={"asyncapi_spec"}):
        assert server._has_yaml_chunks() is True


@pytest.mark.anyio
async def test_metadata_schema_returns_the_asyncapi_section():
    text = (await get_metadata_schema({"chunk_type": "asyncapi_spec"}))[0].text
    assert "## AsyncAPI-Specific Metadata" in text
    assert "`channel_address`" in text
    assert "## OpenAPI-Specific Metadata" not in text
