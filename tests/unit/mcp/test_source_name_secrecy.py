"""Source names are secret: tools advertise and answer only within the caller's sources.

Covers:
- ``access_hint`` on an ``auth`` entry and ``current_access_hint`` per endpoint.
- ``_caller_source_keys``: the sources listed to the current caller, failing closed.
- ``tools/list`` on stdio and HTTP lists only the caller's sources, per request.
- ``search_docs`` answers a denied search with the access note, never "No results
  found.", and answers a denied name and a name that does not exist identically.
- The lookup tools add the same note to a not-found answer under a source policy.
"""

import json
from unittest.mock import AsyncMock, patch

import jsonschema
import pytest
from mcp.types import TextContent
from starlette.testclient import TestClient

from opencrane.mcp import server as s
from opencrane.mcp.auth import runtime
from opencrane.mcp.auth.config_model import AuthConfig, AuthConfigError, parse_auth_endpoints
from opencrane.mcp.auth.runtime import (
    current_access_hint,
    reset_auth_runtime,
    set_allowed_sources,
    set_current_endpoint,
)

NOTE = s.ACCESS_RESTRICTED_NOTE
SOURCES = ("alpha", "beta", "gtpc-gw")


def _config(tmp_path, monkeypatch, auth: str = "") -> None:
    """Write a config.yaml with three sources and the given ``auth`` block."""
    sources = "".join(f"  {n}:\n    url: https://github.com/org/{n}\n" for n in SOURCES)
    path = tmp_path / "config.yaml"
    path.write_text(f"sources:\n{sources}{auth}", encoding="utf-8")
    monkeypatch.setenv("MAPPING_FILE", str(path))
    reset_auth_runtime()


@pytest.fixture(autouse=True)
def _reset():
    reset_auth_runtime()
    yield
    reset_auth_runtime()


# ---------------------------------------------------------------------------
# access_hint config
# ---------------------------------------------------------------------------

class TestAccessHintConfig:
    def test_default_is_empty(self):
        assert parse_auth_endpoints({"auth": {"type": "none"}}, set())[""].access_hint == ""

    def test_flat_block_with_only_access_hint_is_flat(self):
        endpoints = parse_auth_endpoints({"auth": {"access_hint": "Ask the docs team."}}, set())
        assert endpoints == {"": AuthConfig(access_hint="Ask the docs team.")}

    def test_named_endpoint_keeps_its_own_hint(self):
        data = {"auth": {
            "public": {"type": "none", "access_hint": "Sign in at /mcp/private."},
            "private": {"type": "none", "access_hint": "  Ask #docs-access.  "},
        }}
        endpoints = parse_auth_endpoints(data, set())
        assert endpoints["public"].access_hint == "Sign in at /mcp/private."
        assert endpoints["private"].access_hint == "Ask #docs-access."

    @pytest.mark.parametrize("flat_key", ["access_hint", "type"])
    def test_flat_key_next_to_named_endpoints_is_rejected(self, flat_key):
        """Reading the mix as one flat block would drop the named endpoints' policies."""
        data = {"auth": {
            flat_key: "none",
            "public": {"type": "none", "default_sources": ["alpha"]},
        }}
        with pytest.raises(AuthConfigError, match=r"mixes single-endpoint keys .* \['public'\]"):
            parse_auth_endpoints(data, set())

    @pytest.mark.parametrize("value", [42, ["a"], {"a": 1}])
    def test_non_string_is_rejected(self, value):
        with pytest.raises(AuthConfigError, match="access_hint must be a string"):
            parse_auth_endpoints({"auth": {"type": "none", "access_hint": value}}, set())

    def test_current_access_hint_follows_the_endpoint(self, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch, (
            "auth:\n"
            "  public:\n"
            "    type: none\n"
            "    access_hint: Sign in.\n"
            "  private:\n"
            "    type: none\n"
        ))
        set_current_endpoint("public")
        assert current_access_hint() == "Sign in."
        set_current_endpoint("private")
        assert current_access_hint() == ""
        set_current_endpoint("unknown")
        assert current_access_hint() == ""

    def test_current_access_hint_is_empty_when_config_cannot_be_read(self, tmp_path, monkeypatch):
        path = tmp_path / "config.yaml"
        path.write_text("auth: [unclosed\n", encoding="utf-8")
        monkeypatch.setenv("MAPPING_FILE", str(path))
        reset_auth_runtime()
        assert current_access_hint() == ""


# ---------------------------------------------------------------------------
# Which sources the caller is shown
# ---------------------------------------------------------------------------

class TestCallerSourceKeys:
    def test_unrestricted_caller_gets_none(self, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        assert s._caller_source_keys() is None

    def test_middleware_set_is_listed_in_config_order(self, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(("gtpc-gw", "alpha", "not-a-source"))
        assert s._caller_source_keys() == ["alpha", "gtpc-gw"]

    def test_scope_policy_without_matching_scope_gets_default_sources(self, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch, (
            "auth:\n"
            "  type: none\n"
            "  scope_sources:\n"
            "    docs:all: [alpha, beta, gtpc-gw]\n"
            "  default_sources: [beta]\n"
        ))
        assert s._caller_source_keys() == ["beta"]

    def test_unresolvable_caller_is_shown_nothing(self, monkeypatch):
        def boom(requested=None):
            raise AuthConfigError("cannot parse config.yaml")

        monkeypatch.setattr(runtime, "resolve_allowed_sources", boom)
        assert s._caller_source_keys() == []


def _search_tool(tools):
    return next(t for t in tools if t.name == "search_docs")


def _advertised(tool) -> tuple[list[str] | None, str]:
    enum = tool.inputSchema["properties"].get("source_names", {}).get("items", {}).get("enum")
    return enum, tool.description


class TestStdioListTools:
    @pytest.mark.anyio
    async def test_lists_only_the_middleware_sources(self, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(("alpha",))
        enum, description = _advertised(_search_tool(await s.list_tools()))
        assert enum == ["alpha"]
        assert "gtpc gw" not in description
        assert "beta" not in description

    @pytest.mark.anyio
    async def test_unrestricted_caller_sees_every_source(self, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        enum, description = _advertised(_search_tool(await s.list_tools()))
        assert enum == list(SOURCES)
        assert "gtpc gw" in description

    @pytest.mark.anyio
    async def test_caller_with_no_sources_is_shown_no_names(self, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(())
        tool = _search_tool(await s.list_tools())
        assert "source_names" not in tool.inputSchema["properties"]
        assert tool.description == "Search indexed documentation."

    @pytest.mark.anyio
    async def test_enum_rejects_a_denied_and_a_missing_name_the_same_way(self, tmp_path, monkeypatch):
        """Schema validation does not tell a denied name from one that does not exist."""
        _config(tmp_path, monkeypatch)
        set_allowed_sources(("alpha",))
        schema = _search_tool(await s.list_tools()).inputSchema

        def error(name):
            with pytest.raises(jsonschema.ValidationError) as exc:
                jsonschema.validate({"query": "q", "source_names": [name]}, schema)
            return exc.value.message.replace(repr(name), "<name>")

        assert error("gtpc-gw") == error("no-such-source")


class TestHttpListTools:
    @pytest.mark.anyio
    async def test_authenticated_endpoint_lists_the_caller_sources(self, tmp_path, monkeypatch):
        from opencrane.mcp import http_server

        _config(tmp_path, monkeypatch)
        monkeypatch.setenv("PUBLIC_URL", "https://docs.example.com")
        monkeypatch.setattr(
            "opencrane.mcp.auth.wiring.build_token_verifier", lambda cfg: AsyncMock()
        )
        cfg = AuthConfig(type="oauth", oidc_issuer="https://idp", oidc_audiences=("a",))
        mcp, _ = http_server._build_mcp(cfg, "/mcp/private", http_server._noop_lifespan)

        set_allowed_sources(("alpha", "beta"))
        enum, description = _advertised(_search_tool(await mcp.list_tools()))
        assert enum == ["alpha", "beta"]
        assert "gtpc gw" not in description

        set_allowed_sources(("gtpc-gw",))
        enum, _ = _advertised(_search_tool(await mcp.list_tools()))
        assert enum == ["gtpc-gw"]

    @pytest.mark.anyio
    async def test_open_endpoint_never_lists_beyond_its_default_sources(self, tmp_path, monkeypatch):
        """A middleware set cannot widen what an open endpoint advertises."""
        from opencrane.mcp import http_server

        _config(tmp_path, monkeypatch)
        cfg = AuthConfig(type="none", default_sources=("alpha", "beta"))
        mcp, _ = http_server._build_mcp(cfg, "/mcp/public", http_server._noop_lifespan)

        set_allowed_sources(("beta", "gtpc-gw"))
        enum, _ = _advertised(_search_tool(await mcp.list_tools()))
        assert enum == ["beta"]

    @pytest.mark.anyio
    async def test_unresolvable_caller_is_shown_no_names(self, tmp_path, monkeypatch):
        from opencrane.mcp import http_server

        _config(tmp_path, monkeypatch)
        monkeypatch.setenv("PUBLIC_URL", "https://docs.example.com")
        monkeypatch.setattr(
            "opencrane.mcp.auth.wiring.build_token_verifier", lambda cfg: AsyncMock()
        )
        cfg = AuthConfig(type="oauth", oidc_issuer="https://idp", oidc_audiences=("a",))
        mcp, _ = http_server._build_mcp(cfg, "/mcp/private", http_server._noop_lifespan)

        def boom(requested=None):
            raise AuthConfigError("cannot parse config.yaml")

        monkeypatch.setattr(runtime, "resolve_allowed_sources", boom)
        tool = _search_tool(await mcp.list_tools())
        assert "source_names" not in tool.inputSchema["properties"]
        assert "Topics" not in tool.description

    def test_project_middleware_scopes_tools_list_per_request(self, tmp_path, monkeypatch):
        """End to end: the project middleware's set reaches a real tools/list request."""
        from opencrane.mcp import http_server

        _config(tmp_path, monkeypatch, "auth:\n  type: none\n")

        class SetSources:
            def __init__(self, app):
                self.app = app

            async def __call__(self, scope, receive, send):
                if scope["type"] == "http":
                    caller = dict(scope["headers"]).get(b"x-caller", b"").decode()
                    set_allowed_sources(("alpha",) if caller == "a" else ("gtpc-gw",))
                await self.app(scope, receive, send)

        class Config:
            middleware = [SetSources]

        monkeypatch.setattr("opencrane.cli.load_config", lambda _arg: Config())

        def tools_list(client, caller):
            response = client.post(
                "/mcp",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"},
                headers={"Accept": "application/json, text/event-stream", "x-caller": caller},
            )
            data = next(
                line[len("data:"):] for line in response.text.splitlines()
                if line.startswith("data:")
            )
            tools = json.loads(data)["result"]["tools"]
            search = next(t for t in tools if t["name"] == "search_docs")
            return search["inputSchema"]["properties"]["source_names"]["items"]["enum"]

        with patch("opencrane.mcp.http_server.init_services", new=AsyncMock()):
            with TestClient(http_server.build_asgi_app()) as client:
                assert tools_list(client, "a") == ["alpha"]
                assert tools_list(client, "b") == ["gtpc-gw"]


# ---------------------------------------------------------------------------
# search_docs answers
# ---------------------------------------------------------------------------

def _hit(source):
    return {
        "chunk_id": f"{source}_1",
        "content": f"text from {source}",
        "chunk_type": "prose",
        "source_name": source,
        "source_file": f"{source}/page.md",
        "metadata_json": "{}",
        "distance": 0.9,
    }


class FakeMilvus:
    """Returns one hit per requested source, or one per source when unfiltered."""

    def __init__(self, empty=False):
        self.empty = empty
        self.calls = []

    def search(self, vector, limit=5, chunk_types=None, source_names=None, metadata_contains=None):
        self.calls.append(source_names)
        if self.empty:
            return []
        return [_hit(n) for n in (source_names or ["alpha"]) if n in SOURCES]


class DummyEmbeddings:
    class DummyModel:
        def encode(self, queries, batch_size=None, show_progress_bar=False):
            return [[0.1] * 4 for _ in queries]

    model = DummyModel()


@pytest.fixture
def backend(monkeypatch):
    milvus = FakeMilvus()
    monkeypatch.setattr(s, "get_milvus_service", lambda: milvus)
    monkeypatch.setattr(s, "get_embeddings_service", lambda: DummyEmbeddings())
    return milvus


async def _search(**args) -> list[str]:
    args = {"query": "q", "search_mode": "semantic", "limit": 5, **args}
    return [r.text for r in await s.search_docs(args)]


RESTRICTED = f"No results. {NOTE}"


class TestSearchAnswers:
    @pytest.mark.anyio
    async def test_denied_name_and_missing_name_answer_identically(self, backend, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(("alpha",))
        denied = await _search(source_names=["gtpc-gw"])
        missing = await _search(source_names=["no-such-source"])
        assert denied == missing == [RESTRICTED]
        assert "gtpc-gw" not in denied[0]
        assert backend.calls == []

    @pytest.mark.anyio
    async def test_hint_follows_the_note(self, backend, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch, (
            "auth:\n"
            "  type: none\n"
            "  default_sources: [alpha]\n"
            "  access_hint: Ask the docs team for access.\n"
        ))
        assert await _search(source_names=["gtpc-gw"]) == [
            f"{RESTRICTED} Ask the docs team for access."
        ]

    @pytest.mark.anyio
    async def test_scope_policy_denied_and_missing_answer_identically(self, backend, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch, "auth:\n  type: none\n  default_sources: [alpha]\n")
        assert await _search(source_names=["gtpc-gw"]) == await _search(source_names=["nope"])

    @pytest.mark.anyio
    async def test_no_permitted_sources_gets_the_note(self, backend, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(())
        assert await _search() == [RESTRICTED]
        assert backend.calls == []

    @pytest.mark.anyio
    async def test_restricted_empty_search_gets_the_note(self, backend, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(("alpha",))
        backend.empty = True
        assert await _search() == [RESTRICTED]

    @pytest.mark.anyio
    async def test_unrestricted_empty_search_is_unchanged(self, backend, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        backend.empty = True
        assert await _search() == ["No results found."]
        assert await _search(source_names=["no-such-source"]) == ["No results found."]

    @pytest.mark.anyio
    async def test_partly_denied_request_returns_results_and_the_note(self, backend, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(("alpha",))
        denied = await _search(source_names=["alpha", "gtpc-gw"])
        missing = await _search(source_names=["alpha", "no-such-source"])
        assert denied == missing
        assert "text from alpha" in denied[0]
        assert denied[-1] == NOTE
        assert "gtpc-gw" not in "".join(denied)

    @pytest.mark.anyio
    async def test_allowed_filtered_search_has_no_note(self, backend, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(("alpha", "beta"))
        texts = await _search(source_names=["alpha", "beta"])
        assert len(texts) == 2 and all(NOTE not in text for text in texts)

    @pytest.mark.anyio
    async def test_unfiltered_search_with_results_is_unchanged(self, backend, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(("alpha",))
        texts = await _search()
        assert len(texts) == 1 and NOTE not in texts[0]

    @pytest.mark.anyio
    async def test_caller_who_reads_every_source_gets_no_note(self, backend, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(SOURCES)
        assert await _search(source_names=["no-such-source"]) == ["No results found."]
        backend.empty = True
        assert await _search() == ["No results found."]
        assert backend.calls == [list(SOURCES)]

    @pytest.mark.anyio
    async def test_policy_without_configured_sources_keeps_the_note(self, backend, tmp_path, monkeypatch):
        monkeypatch.setenv("MAPPING_FILE", str(tmp_path / "missing.yaml"))
        set_allowed_sources(())
        assert await _search() == [RESTRICTED]

    def test_note_and_hint_over_http_on_a_named_endpoint(self, tmp_path, monkeypatch):
        """End to end: the endpoint routing picks the hint of the endpoint called."""
        from opencrane.mcp import http_server

        _config(tmp_path, monkeypatch, (
            "auth:\n"
            "  docs:\n"
            "    type: none\n"
            "    default_sources: [alpha]\n"
            "    access_hint: Ask the docs team.\n"
        ))
        monkeypatch.setattr("opencrane.cli.load_config", lambda _arg: type("C", (), {})())

        def call(client, source):
            response = client.post(
                "/mcp/docs",
                json={"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
                    "name": "search_docs",
                    "arguments": {"query": "q", "source_names": [source]},
                }},
                headers={"Accept": "application/json, text/event-stream"},
            )
            data = next(
                line[len("data:"):] for line in response.text.splitlines()
                if line.startswith("data:")
            )
            return [c["text"] for c in json.loads(data)["result"]["content"]]

        with patch("opencrane.mcp.http_server.init_services", new=AsyncMock()):
            with TestClient(http_server.build_asgi_app()) as client:
                denied = call(client, "gtpc-gw")
                missing = call(client, "no-such-source")
        assert denied == missing == [f"{RESTRICTED} Ask the docs team."]

    @pytest.mark.anyio
    async def test_malformed_names_are_rejected_the_same_way(self, backend, tmp_path, monkeypatch):
        """The filter check runs before authorization, so it cannot confirm a name."""
        _config(tmp_path, monkeypatch)
        set_allowed_sources(("alpha",))
        assert await _search(source_names=['gtpc-gw"']) == await _search(source_names=['nope"'])


# ---------------------------------------------------------------------------
# Lookup tools
# ---------------------------------------------------------------------------

class FakeLookups:
    def __init__(self):
        self.rows = {
            "y_priv": {"chunk_id": "y_priv", "source_name": "gtpc-gw",
                       "chunk_type": "crd_definition", "content": "{}", "metadata_json": "{}"},
            "p_priv": {"chunk_id": "p_priv", "source_name": "gtpc-gw", "chunk_type": "prose",
                       "content": "## 5 Clause\n\ntext", "metadata_json": "{}",
                       "clause_id": "5"},
        }

    def get_chunk(self, chunk_id):
        return self.rows.get(chunk_id)

    def query_by_field(self, field, value, chunk_type=None, limit=16384, source_names=None):
        return []

    def query_by_values(self, field, values, chunk_type=None, limit=16384):
        return [r for r in self.rows.values() if r.get(field) in values]

    def query_by_prefix(self, field, prefix, chunk_type=None, limit=16384):
        return []


@pytest.fixture
def lookups(monkeypatch):
    fake = FakeLookups()
    monkeypatch.setattr(s, "get_milvus_service", lambda: fake)
    return fake


def _texts(result: list[TextContent]) -> list[str]:
    return [r.text for r in result]


LOOKUPS = [
    ("get_yaml_definition", {"chunk_id": "y_priv"}, {"chunk_id": "nope"}),
    ("get_list_members", {"list_id": "Lpriv"}, {"list_id": "nope"}),
    ("get_table_members", {"table_id": "Tpriv"}, {"table_id": "nope"}),
    ("get_section", {"chunk_id": "p_priv"}, {"chunk_id": "nope"}),
    ("get_section", {"clause_id": "5"}, {"clause_id": "9"}),
]


class TestLookupAnswers:
    @pytest.mark.parametrize("tool,denied,missing", LOOKUPS)
    @pytest.mark.anyio
    async def test_restricted_not_found_carries_the_note(
        self, lookups, tmp_path, monkeypatch, tool, denied, missing
    ):
        _config(tmp_path, monkeypatch, "auth:\n  type: none\n  access_hint: Ask us.\n")
        set_allowed_sources(("alpha",))
        denied_texts = _texts(await s.call_tool(tool, denied))
        missing_texts = _texts(await s.call_tool(tool, missing))
        assert denied_texts[1:] == missing_texts[1:] == [f"{NOTE} Ask us."]
        # The first block only echoes the id the caller sent.
        key = next(iter(denied))
        assert denied_texts[0].replace(str(denied[key]), "<id>") == \
            missing_texts[0].replace(str(missing[key]), "<id>")

    @pytest.mark.anyio
    async def test_section_with_no_permitted_sources_carries_the_note(self, lookups, tmp_path, monkeypatch):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(())
        assert _texts(await s.get_section({"chunk_id": "p_priv"})) == ["No section found.", NOTE]

    @pytest.mark.parametrize("tool,_denied,missing", LOOKUPS)
    @pytest.mark.anyio
    async def test_caller_who_reads_every_source_gets_no_note(
        self, lookups, tmp_path, monkeypatch, tool, _denied, missing
    ):
        _config(tmp_path, monkeypatch)
        set_allowed_sources(SOURCES)
        assert len(await s.call_tool(tool, missing)) == 1

    @pytest.mark.parametrize("tool,_denied,missing", LOOKUPS)
    @pytest.mark.anyio
    async def test_unrestricted_not_found_is_unchanged(
        self, lookups, tmp_path, monkeypatch, tool, _denied, missing
    ):
        _config(tmp_path, monkeypatch)
        assert len(await s.call_tool(tool, missing)) == 1
