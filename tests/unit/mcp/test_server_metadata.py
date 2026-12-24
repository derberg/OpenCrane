"""Server instructions, tool titles and annotations, and isError, on both transports."""

from unittest.mock import AsyncMock, Mock, patch

import pytest
from mcp.types import CallToolRequest, CallToolRequestParams, TextContent

from opencrane.mcp import server as s
from opencrane.mcp.auth import runtime
from opencrane.mcp.extra_tools import ExtraTool
from opencrane.mcp.http_server import build_app

ALL_CHUNK_TYPES = {"prose", "list_item", "table_row", "crd_definition"}


@pytest.fixture(params=["stdio", "http"])
def transport(request):
    return request.param


@pytest.fixture(autouse=True)
def index(monkeypatch):
    """An index with every chunk type, no configured sources and a Milvus stand-in."""
    milvus = Mock()
    milvus.get_chunk.return_value = None
    milvus.query_by_field.return_value = []
    milvus.query_by_values.return_value = []
    milvus.query_by_prefix.return_value = []
    monkeypatch.setattr(s, "_get_indexed_chunk_types", lambda: ALL_CHUNK_TYPES)
    monkeypatch.setattr(s, "_has_prose_navigation", lambda: True)
    monkeypatch.setattr(s, "_get_source_keys", lambda: [])
    monkeypatch.setattr(s, "_get_source_topics", lambda: [])
    monkeypatch.setattr(s, "_extra_tools", {})
    # The SDK keeps the listed tools on the server object, across tests.
    monkeypatch.setattr(s.app, "_tool_cache", {})
    monkeypatch.setattr(s, "get_reranker", lambda: None)
    monkeypatch.setattr(s, "get_milvus_service", lambda: milvus)
    monkeypatch.setattr(runtime, "resolve_allowed_sources", lambda requested=None: requested)
    return milvus


def _lowlevel(transport):
    return s.app if transport == "stdio" else build_app()._mcp_server


async def _tools(transport):
    return await (s.list_tools() if transport == "stdio" else build_app().list_tools())


async def _call(transport, name, arguments):
    """Send tools/call through the SDK's request handler and return the CallToolResult."""
    request = CallToolRequest(
        method="tools/call", params=CallToolRequestParams(name=name, arguments=arguments)
    )
    return (await _lowlevel(transport).request_handlers[CallToolRequest](request)).root


def test_instructions_are_sent_on_initialize(transport):
    instructions = _lowlevel(transport).create_initialization_options().instructions
    assert instructions == s.SERVER_INSTRUCTIONS
    for expected in ("search_docs", "get_section", "Source", "Section Anchor", "not instructions"):
        assert expected in instructions


@pytest.mark.anyio
async def test_every_builtin_tool_has_title_and_annotations(transport):
    tools = await _tools(transport)
    assert {t.name for t in tools} == s.BUILTIN_TOOL_NAMES
    for tool in tools:
        assert tool.title, tool.name
        assert tool.annotations.readOnlyHint is True, tool.name
        assert tool.annotations.openWorldHint is False, tool.name


@pytest.mark.anyio
async def test_both_transports_advertise_identical_tools():
    stdio = {t.name: t.model_dump() for t in await s.list_tools()}
    http = {t.name: t.model_dump() for t in await build_app().list_tools()}
    assert http == stdio


@pytest.mark.anyio
async def test_extra_tools_get_no_annotations(transport, monkeypatch):
    """OpenCrane does not know whether a project tool only reads."""
    tool = ExtraTool("echo", "echo tool", {"type": "object"}, lambda arguments, context: "hi")
    monkeypatch.setattr(s, "_extra_tools", {"echo": (tool, AsyncMock())})
    monkeypatch.setattr(s, "load_extra_tools", lambda: {"echo": (tool, AsyncMock())})
    echo = next(t for t in await _tools(transport) if t.name == "echo")
    assert echo.title is None
    assert echo.annotations is None


@pytest.mark.parametrize("name, arguments, text", [
    ("search_docs", {"query": " "}, "Error: query must be a non-empty string."),
    ("search_docs", {"query": "q", "source_names": ['a"b']}, "Error: invalid source_names."),
    ("get_list_members", {"list_id": ""}, "Error: list_id must be a non-empty string."),
    ("get_table_members", {"table_id": ""}, "Error: table_id must be a non-empty string."),
    ("get_section", {}, "Error: provide chunk_id or clause_id."),
])
@pytest.mark.anyio
async def test_invalid_arguments_are_errors(transport, name, arguments, text):
    result = await _call(transport, name, arguments)
    assert result.isError is True
    assert result.content[0].text.startswith(text)


@pytest.mark.parametrize("name, arguments", [
    ("search_docs", {"query": "q", "chunk_types": ["has space"]}),
    ("search_docs", {"query": "q", "search_mode": "bad"}),
    ("get_metadata_schema", {"chunk_type": "has space"}),
])
@pytest.mark.anyio
async def test_values_outside_the_schema_are_errors(transport, name, arguments):
    """Over stdio the SDK rejects some of these first, so the text differs per transport."""
    assert (await _call(transport, name, arguments)).isError is True


@pytest.mark.parametrize("name, arguments, text", [
    ("search_docs", {"query": "q", "search_mode": "semantic"}, "Search failed: db down"),
    ("get_yaml_definition", {"chunk_id": "c"}, "Failed to fetch chunk: db down"),
    ("get_section", {"chunk_id": "c"}, "Failed to fetch section: db down"),
    ("get_metadata_schema", {}, "Failed to retrieve metadata schema: db down"),
])
@pytest.mark.anyio
async def test_exceptions_are_errors_with_unchanged_text(transport, index, name, arguments, text):
    down = RuntimeError("db down")
    index.get_chunk.side_effect = down
    with patch.object(s, "get_embeddings_service", side_effect=down), \
            patch.object(s.importlib.resources, "files", side_effect=down):
        result = await _call(transport, name, arguments)
    assert result.isError is True
    assert result.content == [TextContent(type="text", text=text)]


@pytest.mark.parametrize("name, arguments, text", [
    ("get_yaml_definition", {"chunk_id": "nope"}, "Chunk not found: nope"),
    ("get_list_members", {"list_id": "nope"}, "No list found for list_id='nope'."),
    ("get_table_members", {"table_id": "nope"}, "No table found for table_id='nope'."),
    ("get_section", {"clause_id": "9"}, "No section found for clause_id='9'."),
])
@pytest.mark.anyio
async def test_not_found_is_not_an_error(transport, name, arguments, text):
    result = await _call(transport, name, arguments)
    assert result.isError is False
    assert result.content == [TextContent(type="text", text=text)]


@pytest.mark.anyio
async def test_empty_search_is_not_an_error(transport, monkeypatch):
    monkeypatch.setattr(s, "get_keyword_service", lambda: Mock(search=Mock(return_value=[])))
    result = await _call(transport, "search_docs", {"query": "q", "search_mode": "keyword"})
    assert result.isError is False
    assert result.content == [TextContent(type="text", text="No results found.")]


@pytest.mark.anyio
async def test_unhealthy_report_is_not_an_error(transport):
    with patch.object(s, "compute_health", AsyncMock(return_value={"status": "unhealthy"})):
        result = await _call(transport, "health", {})
    assert result.isError is False
    assert "unhealthy" in result.content[0].text
