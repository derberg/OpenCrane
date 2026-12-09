"""Unit tests for Layer-2 authorization enforcement at search time.

Tests cover:
- AllowAll (no scope_sources): source_names passed through unchanged.
- ScopeSourcesPolicy constrains source_names to permitted sources.
- Empty allowlist short-circuits to the access note and backend is never called.
- current_scopes() returns () when get_access_token returns None.
- Missing MAPPING_FILE treated as empty config (AllowAll); unparseable one fails closed.
"""

import pytest
from unittest.mock import patch

from opencrane.mcp import server as mcp_server
from opencrane.mcp.auth import reset_auth_runtime


# ---------------------------------------------------------------------------
# Recording fake Milvus service
# ---------------------------------------------------------------------------

class RecordingMilvus:
    """Fake Milvus service that records calls to .search()."""

    def __init__(self, results=None):
        self.calls = []  # list of source_names values received
        self._results = results if results is not None else []

    def search(self, vector, limit=5, chunk_types=None, source_names=None, metadata_contains=None):
        self.calls.append(source_names)
        return self._results


class DummyEmbeddings:
    """Fake embeddings service returning a small fixed vector."""

    class DummyModel:
        def encode(self, queries, batch_size=None, show_progress_bar=False):
            return [[0.1] * 4 for _ in queries]

    model = DummyModel()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _write_config(path, content: str) -> None:
    path.write_text(content, encoding="utf-8")


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

@pytest.mark.anyio
async def test_allow_all_passes_source_names_unchanged(tmp_path, monkeypatch):
    """AllowAll policy: source_names = None is passed through to the backend unchanged."""
    config_yaml = tmp_path / "config.yaml"
    _write_config(config_yaml, "sources:\n  cgw:\n    url: https://github.com/org/cgw\n")

    monkeypatch.setenv("MAPPING_FILE", str(config_yaml))
    reset_auth_runtime()

    recording = RecordingMilvus()
    monkeypatch.setattr(mcp_server, "get_milvus_service", lambda: recording)
    monkeypatch.setattr(mcp_server, "get_embeddings_service", lambda: DummyEmbeddings())

    # No token → empty scopes
    with patch("mcp.server.auth.middleware.auth_context.get_access_token", return_value=None):
        res = await mcp_server._search_documentation_impl({
            "query": "test",
            "search_mode": "semantic",
            "limit": 1,
        })

    assert recording.calls, "backend must have been called"
    # AllowAll returns requested (None) unchanged
    assert recording.calls[0] is None


@pytest.mark.anyio
async def test_scope_sources_constrains_source_names(tmp_path, monkeypatch):
    """ScopeSourcesPolicy maps caller scopes to a restricted set of sources."""
    config_yaml = tmp_path / "config.yaml"
    _write_config(config_yaml, (
        "sources:\n"
        "  cgw:\n"
        "    url: https://github.com/org/cgw\n"
        "  other:\n"
        "    url: https://github.com/org/other\n"
        "auth:\n"
        "  scope_sources:\n"
        "    docs:tp:\n"
        "      - cgw\n"
    ))

    monkeypatch.setenv("MAPPING_FILE", str(config_yaml))
    reset_auth_runtime()

    recording = RecordingMilvus()
    monkeypatch.setattr(mcp_server, "get_milvus_service", lambda: recording)
    monkeypatch.setattr(mcp_server, "get_embeddings_service", lambda: DummyEmbeddings())

    from mcp.server.auth.middleware.auth_context import AccessToken
    fake_token = AccessToken(token="t", client_id="c", scopes=["docs:tp"], expires_at=None)

    with patch("mcp.server.auth.middleware.auth_context.get_access_token", return_value=fake_token):
        await mcp_server._search_documentation_impl({
            "query": "test",
            "search_mode": "semantic",
            "limit": 1,
        })

    assert recording.calls, "backend must have been called"
    # ScopeSourcesPolicy for scopes=("docs:tp",) with no requested → returns sorted(allowed)
    assert recording.calls[0] == ["cgw"]


@pytest.mark.anyio
async def test_empty_allowlist_short_circuits_no_backend_call(tmp_path, monkeypatch):
    """SECURITY: empty allowlist must not reach the backend — proves no source leak."""
    config_yaml = tmp_path / "config.yaml"
    _write_config(config_yaml, (
        "sources:\n"
        "  cgw:\n"
        "    url: https://github.com/org/cgw\n"
        "auth:\n"
        "  scope_sources:\n"
        "    docs:tp:\n"
        "      - cgw\n"
    ))

    monkeypatch.setenv("MAPPING_FILE", str(config_yaml))
    reset_auth_runtime()

    recording = RecordingMilvus()
    monkeypatch.setattr(mcp_server, "get_milvus_service", lambda: recording)
    monkeypatch.setattr(mcp_server, "get_embeddings_service", lambda: DummyEmbeddings())

    # Caller has a scope that maps to nothing (not in scope_sources) and no default_sources
    from mcp.server.auth.middleware.auth_context import AccessToken
    fake_token = AccessToken(token="t", client_id="c", scopes=["docs:no-match"], expires_at=None)

    with patch("mcp.server.auth.middleware.auth_context.get_access_token", return_value=fake_token):
        res = await mcp_server._search_documentation_impl({
            "query": "test",
            "search_mode": "semantic",
            "limit": 1,
        })

    # Short-circuit must return the access note
    assert len(res) == 1
    assert res[0].text == f"No results. {mcp_server.ACCESS_RESTRICTED_NOTE}"
    # SECURITY: backend must never have been called
    assert recording.calls == [], "backend must NOT be called when allowlist is empty"


@pytest.mark.anyio
async def test_current_scopes_no_token_returns_empty_tuple(monkeypatch):
    """current_scopes() returns () when get_access_token returns None (stdio / no-auth)."""
    from opencrane.mcp.auth.runtime import current_scopes

    with patch("mcp.server.auth.middleware.auth_context.get_access_token", return_value=None):
        scopes = current_scopes()

    assert scopes == ()


@pytest.mark.anyio
async def test_current_scopes_with_token_returns_tuple(monkeypatch):
    """current_scopes() converts token.scopes list to a tuple."""
    from opencrane.mcp.auth.runtime import current_scopes
    from mcp.server.auth.middleware.auth_context import AccessToken

    fake_token = AccessToken(token="t", client_id="c", scopes=["a", "b"], expires_at=None)

    with patch("mcp.server.auth.middleware.auth_context.get_access_token", return_value=fake_token):
        scopes = current_scopes()

    assert scopes == ("a", "b")


@pytest.mark.anyio
async def test_missing_mapping_file_treated_as_allow_all(tmp_path, monkeypatch):
    """Missing MAPPING_FILE → AllowAll (empty config), no restriction on source_names."""
    monkeypatch.setenv("MAPPING_FILE", str(tmp_path / "nonexistent.yaml"))
    reset_auth_runtime()

    recording = RecordingMilvus()
    monkeypatch.setattr(mcp_server, "get_milvus_service", lambda: recording)
    monkeypatch.setattr(mcp_server, "get_embeddings_service", lambda: DummyEmbeddings())

    with patch("mcp.server.auth.middleware.auth_context.get_access_token", return_value=None):
        await mcp_server._search_documentation_impl({
            "query": "test",
            "search_mode": "semantic",
            "limit": 1,
        })

    assert recording.calls, "backend must have been called (AllowAll)"
    assert recording.calls[0] is None


@pytest.mark.anyio
async def test_get_access_policy_is_cached(tmp_path, monkeypatch):
    """get_access_policy() returns the same object on repeated calls (cached)."""
    config_yaml = tmp_path / "config.yaml"
    _write_config(config_yaml, "sources:\n  cgw:\n    url: https://github.com/org/cgw\n")

    monkeypatch.setenv("MAPPING_FILE", str(config_yaml))
    reset_auth_runtime()

    from opencrane.mcp.auth.runtime import get_access_policy

    policy1 = get_access_policy()
    policy2 = get_access_policy()
    assert policy1 is policy2


@pytest.mark.anyio
async def test_reset_auth_runtime_clears_cache(tmp_path, monkeypatch):
    """reset_auth_runtime() causes get_access_policy() to rebuild the cache."""
    config_yaml = tmp_path / "config.yaml"
    _write_config(config_yaml, "sources:\n  cgw:\n    url: https://github.com/org/cgw\n")

    monkeypatch.setenv("MAPPING_FILE", str(config_yaml))
    reset_auth_runtime()

    from opencrane.mcp.auth.runtime import get_access_policy

    policy1 = get_access_policy()
    reset_auth_runtime()
    policy2 = get_access_policy()
    assert policy1 is not policy2


@pytest.mark.anyio
async def test_unparseable_mapping_file_fails_closed(tmp_path, monkeypatch):
    """Unparseable MAPPING_FILE → the search raises and never reaches the backend."""
    config_yaml = tmp_path / "config.yaml"
    # Write invalid YAML that will raise on parse
    config_yaml.write_bytes(b"\x00\x01\x02invalid yaml \xff")

    monkeypatch.setenv("MAPPING_FILE", str(config_yaml))
    reset_auth_runtime()

    recording = RecordingMilvus()
    monkeypatch.setattr(mcp_server, "get_milvus_service", lambda: recording)
    monkeypatch.setattr(mcp_server, "get_embeddings_service", lambda: DummyEmbeddings())

    from opencrane.mcp.auth.config_model import AuthConfigError

    with patch("mcp.server.auth.middleware.auth_context.get_access_token", return_value=None):
        with pytest.raises(AuthConfigError, match="cannot parse"):
            await mcp_server._search_documentation_impl({
                "query": "test",
                "search_mode": "semantic",
                "limit": 1,
            })

    assert not recording.calls, "backend must not be called when the auth config is unreadable"


@pytest.mark.anyio
async def test_stdio_unparseable_mapping_file_logs_once_and_searches(tmp_path, monkeypatch, caplog):
    """Over stdio an unparseable MAPPING_FILE logs one error and search runs unrestricted."""
    import logging

    from opencrane.mcp.auth.runtime import mark_stdio_transport

    config_yaml = tmp_path / "config.yaml"
    config_yaml.write_text("auth:\n  default_sources: [unclosed\n", encoding="utf-8")

    monkeypatch.setenv("MAPPING_FILE", str(config_yaml))
    reset_auth_runtime()
    mark_stdio_transport()

    recording = RecordingMilvus()
    monkeypatch.setattr(mcp_server, "get_milvus_service", lambda: recording)
    monkeypatch.setattr(mcp_server, "get_embeddings_service", lambda: DummyEmbeddings())

    caplog.set_level(logging.ERROR, logger="opencrane.mcp.auth.runtime")
    try:
        with patch("mcp.server.auth.middleware.auth_context.get_access_token", return_value=None):
            for _ in range(2):
                await mcp_server._search_documentation_impl({
                    "query": "test",
                    "search_mode": "semantic",
                    "limit": 1,
                })
    finally:
        reset_auth_runtime()

    assert recording.calls == [None, None]
    errors = [
        r.getMessage() for r in caplog.records
        if r.name == "opencrane.mcp.auth.runtime" and r.levelno == logging.ERROR
    ]
    assert len(errors) == 1
    assert str(config_yaml) in errors[0]
    assert "default_sources" in errors[0]


@pytest.mark.anyio
async def test_stdio_valid_default_sources_still_restricts(tmp_path, monkeypatch):
    """Over stdio a valid config.yaml with default_sources still narrows the search."""
    from opencrane.mcp.auth.runtime import mark_stdio_transport

    config_yaml = tmp_path / "config.yaml"
    _write_config(
        config_yaml,
        "sources:\n"
        "  cgw:\n"
        "    url: https://github.com/org/cgw\n"
        "  glossary:\n"
        "    url: https://github.com/org/glossary\n"
        "auth:\n"
        "  type: none\n"
        "  default_sources: [glossary]\n",
    )

    monkeypatch.setenv("MAPPING_FILE", str(config_yaml))
    reset_auth_runtime()
    mark_stdio_transport()

    recording = RecordingMilvus()
    monkeypatch.setattr(mcp_server, "get_milvus_service", lambda: recording)
    monkeypatch.setattr(mcp_server, "get_embeddings_service", lambda: DummyEmbeddings())

    try:
        with patch("mcp.server.auth.middleware.auth_context.get_access_token", return_value=None):
            await mcp_server._search_documentation_impl({
                "query": "test",
                "search_mode": "semantic",
                "limit": 1,
            })
    finally:
        reset_auth_runtime()

    assert recording.calls == [["glossary"]]


# ---------------------------------------------------------------------------
# Per-endpoint access policy (named auth map)
# ---------------------------------------------------------------------------

_MULTI_ENDPOINT_CONFIG = (
    "sources:\n"
    "  cgw:\n"
    "    url: https://github.com/org/cgw\n"
    "  glossary:\n"
    "    url: https://github.com/org/glossary\n"
    "auth:\n"
    "  public:\n"
    "    type: none\n"
    "    scope_sources:\n"
    "      docs:public:\n"
    "        - glossary\n"
    "  private:\n"
    "    type: none\n"
    "    scope_sources:\n"
    "      docs:tp:\n"
    "        - cgw\n"
)


@pytest.mark.anyio
async def test_named_endpoints_resolve_distinct_policies(tmp_path, monkeypatch):
    """get_access_policy() returns the policy of the endpoint set for the request."""
    config_yaml = tmp_path / "config.yaml"
    _write_config(config_yaml, _MULTI_ENDPOINT_CONFIG)
    monkeypatch.setenv("MAPPING_FILE", str(config_yaml))
    reset_auth_runtime()

    from opencrane.mcp.auth.runtime import get_access_policy, set_current_endpoint

    set_current_endpoint("public")
    public_policy = get_access_policy()
    set_current_endpoint("private")
    private_policy = get_access_policy()

    assert public_policy is not private_policy
    # Each endpoint maps its own scope to its own sources.
    assert public_policy.authorize(("docs:public",), None) == ["glossary"]
    assert private_policy.authorize(("docs:tp",), None) == ["cgw"]
    # Cached: re-selecting an endpoint returns the same policy object.
    set_current_endpoint("public")
    assert get_access_policy() is public_policy


@pytest.mark.anyio
async def test_unknown_endpoint_denies_all_and_caches(tmp_path, monkeypatch):
    """An endpoint with no configured policy fails CLOSED (deny all), cached."""
    config_yaml = tmp_path / "config.yaml"
    _write_config(config_yaml, _MULTI_ENDPOINT_CONFIG)
    monkeypatch.setenv("MAPPING_FILE", str(config_yaml))
    reset_auth_runtime()

    from opencrane.mcp.auth.policies import ScopeSourcesPolicy
    from opencrane.mcp.auth.runtime import get_access_policy, set_current_endpoint

    set_current_endpoint("ghost")
    policy = get_access_policy()
    assert isinstance(policy, ScopeSourcesPolicy)
    # Deny-all: no source is ever permitted, regardless of scopes or request.
    assert policy.authorize(("docs:tp",), None) == []
    assert policy.authorize(("docs:tp",), ["cgw"]) == []
    assert get_access_policy() is policy  # cached on the miss key


@pytest.mark.anyio
async def test_reset_clears_current_endpoint(tmp_path, monkeypatch):
    """reset_auth_runtime() restores the default ("") endpoint selection."""
    from opencrane.mcp.auth.runtime import reset_auth_runtime as _reset
    from opencrane.mcp.auth.runtime import _current_endpoint, set_current_endpoint

    set_current_endpoint("private")
    assert _current_endpoint.get() == "private"
    _reset()
    assert _current_endpoint.get() == ""
