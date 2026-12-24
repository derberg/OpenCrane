"""The MCP servers of both transports, driven through the SDK client."""

import json
from unittest.mock import AsyncMock, patch

import httpx2
import jsonschema
import pytest
from mcp import Client, MCPError
from mcp.client.streamable_http import streamable_http_client

from opencrane import OpenCraneConfig
from opencrane.mcp import http_server
from opencrane.mcp import server as s
from opencrane.mcp.auth import runtime
from opencrane.mcp.auth.config_model import AuthConfigError
from opencrane.mcp.auth.runtime import reset_auth_runtime, set_allowed_sources

SOURCES = ["alpha", "beta"]
# "auto" negotiates 2026-07-28, "legacy" runs the older initialize handshake.
MODES = ["auto", "legacy"]


def _row(chunk_id, content, chunk_type="prose", score=0.5, **metadata):
    return {
        "chunk_id": chunk_id,
        "content": content,
        "chunk_type": chunk_type,
        "source_name": "alpha",
        "source_file": "alpha/page.md",
        "metadata_json": json.dumps(metadata),
        "distance": score,
    }


class FakeMilvus:
    def __init__(self):
        self.rows = [_row("p1", "hello")]

    def search(self, vector, **kwargs):
        return list(self.rows)

    def has_prose_navigation(self):
        return False


class FakeEmbeddings:
    class model:
        @staticmethod
        def encode(queries, **kwargs):
            return [[0.1] * 4 for _ in queries]


class SourcesFromHeader:
    """Project middleware that lets a caller read the source in ``x-source``."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            source = dict(scope["headers"]).get(b"x-source")
            if source:
                set_allowed_sources((source.decode(),))
        await self.app(scope, receive, send)


class Config(OpenCraneConfig):
    middleware = [SourcesFromHeader]


@pytest.fixture
def milvus(tmp_path, monkeypatch):
    path = tmp_path / "config.yaml"
    path.write_text("auth:\n  type: none\n", encoding="utf-8")
    monkeypatch.setenv("MAPPING_FILE", str(path))
    reset_auth_runtime()
    fake = FakeMilvus()
    monkeypatch.setattr(s, "_extra_tools", {})
    monkeypatch.setattr(s, "get_milvus_service", lambda: fake)
    monkeypatch.setattr(s, "get_embeddings_service", FakeEmbeddings)
    monkeypatch.setattr(s, "_query_prompt", lambda: "")
    monkeypatch.setattr(s, "_get_indexed_chunk_types", lambda: {"prose"})
    monkeypatch.setattr(s, "_get_source_keys", lambda: list(SOURCES))
    monkeypatch.setattr("opencrane.cli.load_config", lambda _arg: Config())
    yield fake
    reset_auth_runtime()


def _names(tools) -> list[str]:
    search = next(t for t in tools if t.name == "search_docs")
    return search.input_schema["properties"]["source_names"]["items"]["enum"]


async def _search(client, **args):
    return await client.call_tool("search_docs", {"query": "q", "search_mode": "semantic", **args})


@pytest.mark.parametrize("mode", MODES)
class TestStdioServer:
    @pytest.mark.anyio
    async def test_reports_the_opencrane_version(self, milvus, mode):
        import importlib.metadata

        async with Client(s.app, mode=mode) as client:
            assert client.server_info.version == importlib.metadata.version("opencrane")

    @pytest.mark.anyio
    async def test_unknown_tool_is_a_tool_error(self, milvus, mode):
        async with Client(s.app, mode=mode) as client:
            result = await client.call_tool("nope", {})
        assert result.is_error is True
        assert result.content[0].text == "Unknown tool: nope"

    @pytest.mark.anyio
    async def test_arguments_are_checked_against_the_schema(self, milvus, mode):
        async with Client(s.app, mode=mode) as client:
            result = await _search(client, limit=999)
        assert result.is_error is True
        assert result.content[0].text == (
            "Input validation error: 999 is greater than the maximum of 50"
        )

    @pytest.mark.anyio
    async def test_failed_search_is_a_tool_error(self, milvus, mode):
        async with Client(s.app, mode=mode) as client:
            result = await client.call_tool("search_docs", {"query": " "})
        assert result.is_error is True
        assert result.content[0].text == "Error: query must be a non-empty string."


class TestHttpServer:
    @pytest.mark.parametrize("mode", MODES)
    @pytest.mark.anyio
    async def test_each_caller_gets_their_own_tool_list(self, milvus, mode):
        async def listed(app, source):
            async with httpx2.AsyncClient(
                transport=httpx2.ASGITransport(app=app),
                base_url="http://test",
                headers={"x-source": source},
            ) as http, Client(
                streamable_http_client("http://test/mcp", http_client=http), mode=mode
            ) as client:
                return _names((await client.list_tools()).tools)

        with patch.object(http_server, "init_services", new=AsyncMock()), \
                patch.object(http_server, "_services_ready", True):
            app = http_server.build_asgi_app()
            async with app.app.router.lifespan_context(app.app):
                assert await listed(app, "alpha") == ["alpha"]
                assert await listed(app, "beta") == ["beta"]

    @pytest.mark.anyio
    async def test_tool_list_must_not_be_shared_between_callers(self, milvus):
        async with Client(http_server.build_app()._server) as client:
            result = await client.list_tools()
        assert (result.cache_scope, result.ttl_ms) == ("private", 0)

    @pytest.mark.anyio
    async def test_unknown_tool_is_a_tool_error(self, milvus):
        async with Client(http_server.build_app()._server) as client:
            result = await client.call_tool("nope", {})
        assert result.is_error is True
        assert result.content[0].text == "Unknown tool: nope"

    def test_auth_without_a_token_verifier_does_not_start(self):
        endpoint = http_server._McpEndpoint(
            "/mcp", lifespan=http_server._noop_lifespan, auth_kwargs={"auth": object()}
        )
        with pytest.raises(AuthConfigError, match="no token verifier"):
            endpoint.streamable_http_app()


class TestStructuredSearchResults:
    @pytest.mark.anyio
    async def test_prose_result(self, milvus):
        milvus.rows = [_row(
            "p1", "text", score=0.9, source_url="https://docs.example.com/page",
            section_anchor="setup", heading_path="Guide > Setup", parent_chunk_id="p0",
        )]
        async with Client(s.app) as client:
            result = await _search(client)
        assert result.structured_content == {"results": [{
            "url": "https://docs.example.com/page",
            "anchor": "setup",
            "title": "Guide",
            "heading_path": "Guide > Setup",
            "chunk_id": "p1",
            "chunk_type": "prose",
            "parent_chunk_id": "p0",
            "source": "alpha",
            "score": 0.9,
            "content": "text",
            "truncated": False,
        }]}
        assert "Source: https://docs.example.com/page" in result.content[0].text

    @pytest.mark.anyio
    async def test_long_content_is_cut_like_the_text(self, milvus):
        milvus.rows = [_row("p1", "x" * 1500)]
        async with Client(s.app) as client:
            result = await _search(client)
        [entry] = result.structured_content["results"]
        assert (entry["content"], entry["truncated"]) == ("x" * 1000, True)

    @pytest.mark.anyio
    async def test_matched_list_items_are_one_result(self, milvus):
        milvus.rows = [
            _row(f"l{i}", f"# Steps\nitem {i}", "list_item", i / 10,
                 list_id="L", position=i, breadcrumb_path="Steps")
            for i in (2, 1)
        ]
        async with Client(s.app) as client:
            result = await _search(client)
        [entry] = result.structured_content["results"]
        assert entry["content"] == "item 1\nitem 2"
        assert (entry["chunk_id"], entry["list_id"], entry["score"]) == ("l1", "L", 0.2)
        jsonschema.validate(result.structured_content, s.SEARCH_OUTPUT_SCHEMA)

    @pytest.mark.parametrize("rows, names, count", [
        ([], None, 0),
        ([_row("p1", "hello")], ["alpha", "beta"], 1),
    ])
    @pytest.mark.anyio
    async def test_notice_when_the_policy_hides_sources(
        self, milvus, monkeypatch, rows, names, count
    ):
        milvus.rows = rows

        def allowed(requested=None):
            return ["alpha"]

        monkeypatch.setattr(runtime, "resolve_allowed_sources", allowed)
        result = s.to_tool_result(await s.search_docs(
            {"query": "q", "search_mode": "semantic", "source_names": names}
        ))
        assert len(result.structured_content["results"]) == count
        assert result.structured_content["notice"] == s.ACCESS_RESTRICTED_NOTE
        assert "beta" not in json.dumps(result.structured_content)

    @pytest.mark.anyio
    async def test_unrestricted_empty_search_has_no_notice(self, milvus):
        milvus.rows = []
        async with Client(s.app) as client:
            result = await _search(client)
        assert result.structured_content == {"results": []}
        assert result.is_error is False


@pytest.mark.parametrize("score", [float("nan"), float("inf")])
@pytest.mark.anyio
async def test_a_non_finite_score_keeps_the_structured_result_valid(milvus, score):
    milvus.rows = [_row("p1", "hello", score=score)]
    async with Client(s.app) as client:
        result = await _search(client)
    assert result.structured_content["results"][0]["score"] == 0.0


def test_version_falls_back_without_package_metadata(monkeypatch):
    def missing(_name):
        raise s.importlib.metadata.PackageNotFoundError

    monkeypatch.setattr(s.importlib.metadata, "version", missing)
    assert s._opencrane_version() == "0.0.0"


@pytest.mark.anyio
async def test_metadata_of_another_type_is_left_out_of_the_structured_result(milvus):
    milvus.rows = [_row("p1", "hello", heading_path=["Guide"], section_anchor=3)]
    async with Client(s.app) as client:
        result = await _search(client)
    assert not result.is_error
    entry = result.structured_content["results"][0]
    assert entry["chunk_id"] == "p1"
    assert not {"title", "heading_path", "anchor"} & entry.keys()


@pytest.mark.parametrize("mode", MODES)
@pytest.mark.anyio
async def test_a_failed_tool_list_keeps_its_message(milvus, monkeypatch, mode):
    async def broken():
        raise RuntimeError("delete the file and rerun index")

    monkeypatch.setattr(s, "list_tools", broken)
    async with Client(s.app, mode=mode) as client:
        with pytest.raises(MCPError, match="delete the file and rerun index"):
            await client.list_tools()
