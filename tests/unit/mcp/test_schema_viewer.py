"""The experimental ``show_schema`` tool and its MCP Apps page."""

import json
from unittest.mock import patch

import pytest
import yaml
from mcp import Client
from mcp.extensions.skills.types import EXTENSION_ID as SKILLS_EXTENSION_ID
from mcp.server.apps import APP_MIME_TYPE, EXTENSION_ID

from opencrane.mcp import http_server
from opencrane.mcp import schema_viewer as sv
from opencrane.mcp import server as s
from opencrane.mcp.auth import runtime
from opencrane.mcp.auth.config_model import AuthConfig
from opencrane.mcp.extra_tools import ExtraTool
from opencrane.rag.services.chunking_strategies.k8s_crd_tree_walker import K8sCRDTreeWalker
from opencrane.rag.services.chunking_strategies.openapi_tree_walker import OpenAPITreeWalker

URL = "https://docs.example.com/schema"


@pytest.fixture(autouse=True)
def clean_auth_runtime():
    runtime.reset_auth_runtime()
    yield
    runtime.reset_auth_runtime()


@pytest.fixture
def viewer_on(monkeypatch):
    monkeypatch.setenv("SCHEMA_VIEWER", "true")


class FakeMilvus:
    def __init__(self, rows):
        self.rows = rows

    def get_chunk(self, chunk_id):
        return next((r for r in self.rows if r["chunk_id"] == chunk_id), None)

    def query_by_field(self, field, value, limit, source_names=None):
        found = [r for r in self.rows if r[field] == value]
        if source_names is not None:
            found = [r for r in found if r["source_name"] in source_names]
        return found[:limit]


def _rows(chunks, source="docs"):
    """Store walker chunks the way the index does."""
    return [
        {
            "chunk_id": c.chunk_id,
            "source_name": source,
            "chunk_type": c.chunk_type,
            "content": json.dumps(c.content),
            "metadata_json": json.dumps(c.metadata),
        }
        for c in chunks
    ]


def _long(name):
    """A field that is large enough to make the walker split its parent."""
    return {"type": "string", "description": f"{name} " + "word " * 500}


def _crd(kind="Route", versions=("v1",)):
    spec = {
        "description": "Lost, because the walker splits spec.",
        "required": ["replicas"],
        "properties": {
            "replicas": {"type": "integer", "minimum": 1},
            "rules": {
                "type": "array",
                "items": {"type": "object", "properties": {"a": _long("a"), "b": _long("b")}},
            },
            "config": {"type": "object", "properties": {"c": _long("c"), "d": _long("d")}},
        },
    }
    schema = {"openAPIV3Schema": {"properties": {"spec": spec}}}
    return {
        "apiVersion": "apiextensions.k8s.io/v1",
        "kind": "CustomResourceDefinition",
        "spec": {
            "group": "example.com",
            "names": {"kind": kind},
            "versions": [{"name": v, "schema": schema} for v in versions],
        },
    }


OPENAPI = {
    "openapi": "3.0.1",
    "info": {"title": "Shop", "version": "2"},
    "servers": [{"url": "https://a.example.com"}, {"url": "https://b.example.com"}],
    "paths": {"/v1.0/items": {"get": {"summary": "List items"}, "post": {"operationId": "add"}}},
    "components": {
        "schemas": {
            "com.shop.Item": {"type": "object", "properties": {"id": {"type": "string"}}},
            "com.shop.Order": {"type": "object", "properties": {"e": _long("e"), "f": _long("f")}},
        },
        "securitySchemes": {"my.key": {"type": "apiKey"}},
    },
}


def _crd_rows(source="docs", **kwargs):
    return _rows(K8sCRDTreeWalker(_crd(**kwargs), URL).walk(), source)


def _openapi_rows():
    return _rows(OpenAPITreeWalker(OPENAPI, URL).walk())


def _id(rows, **metadata):
    return next(
        r["chunk_id"] for r in rows if metadata.items() <= json.loads(r["metadata_json"]).items()
    )


async def _show(rows, chunk_id):
    with patch.object(s, "get_milvus_service", return_value=FakeMilvus(rows)):
        return await sv.show_schema({"chunk_id": chunk_id})


# --- Building the document -----------------------------------------------------------


@pytest.mark.anyio
async def test_crd_is_put_together_from_its_chunks():
    rows = _crd_rows()
    result = await _show(rows, _id(rows, crd_property_path="spec.rules.items.b"))
    view = result.structured

    assert (view["format"], view["title"], view["subtitle"]) == ("crd", "Route", "example.com/v1")
    assert view["source_url"] == URL
    assert view["focus"] == ["properties", "spec", "properties", "rules", "items", "properties", "b"]
    assert view["skipped"] == 0 and view["incomplete"] is False

    source = _crd()["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]
    spec = view["document"]["properties"]["spec"]
    fields = spec["properties"]
    assert fields["replicas"] == source["properties"]["replicas"]
    assert fields["rules"]["items"]["properties"] == source["properties"]["rules"]["items"]["properties"]
    assert fields["config"]["properties"] == source["properties"]["config"]["properties"]
    # Split objects have no chunk of their own, and the viewer must say so.
    assert spec[sv.SPLIT_KEY] and "required" not in spec
    assert fields["rules"][sv.SPLIT_KEY] and fields["rules"]["type"] == "array"
    assert fields["config"][sv.SPLIT_KEY] and fields["config"]["type"] == "object"
    assert sv.SPLIT_KEY not in fields["replicas"]
    assert sv.SPLIT_KEY not in fields and sv.SPLIT_KEY not in fields["config"]["properties"]

    text = result[0].text
    assert text.startswith(f"Route (example.com/v1)\nSource: {URL}\n")
    assert "- replicas (integer)" in text and "- rules (array)" in text


@pytest.mark.anyio
async def test_only_chunks_of_the_same_document_are_used():
    rows = _crd_rows(versions=("v1", "v2")) + _crd_rows(kind="Other") + _crd_rows(source="mirror")
    chunk = _id(rows, crd_property_path="spec.replicas", crd_version="v2")
    with patch.object(sv, "build_view", wraps=sv.build_view) as build:
        await _show(rows, chunk)
    used = [r["metadata"] | {"source": r["source_name"]} for r in [build.call_args.args[0], *build.call_args.args[1]]]
    assert {(m["crd_kind"], m["crd_version"], m["source"]) for m in used} == {("Route", "v2", "docs")}


FIELD_NAMES = ["items", "properties", "odata.nextLink", "a.items.b"]


@pytest.mark.anyio
@pytest.mark.parametrize("name", FIELD_NAMES)
@pytest.mark.parametrize("nested", [False, True])
async def test_crd_field_names_stay_whole(name, nested):
    fields = {name: _long("x"), "other": _long("y")}
    crd = _crd()
    schema = crd["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]
    schema["properties"] = {"config": {"type": "object", "properties": fields}} if nested else fields
    rows = _rows(K8sCRDTreeWalker(crd, URL).walk())
    spec = (await _show(rows, rows[0]["chunk_id"])).structured["document"]["properties"]["spec"]
    assert (spec["properties"]["config"] if nested else spec)["properties"] == fields


@pytest.mark.anyio
async def test_a_split_array_named_items_directly_under_spec():
    crd = _crd()
    schema = crd["spec"]["versions"][0]["schema"]["openAPIV3Schema"]["properties"]["spec"]
    schema["properties"] = {"items": schema["properties"]["rules"]}
    rows = _rows(K8sCRDTreeWalker(crd, URL).walk())
    spec = (await _show(rows, rows[0]["chunk_id"])).structured["document"]["properties"]["spec"]
    assert spec["type"] == "object"
    assert set(spec["properties"]["items"]["items"]["properties"]) == {"a", "b"}


@pytest.mark.anyio
@pytest.mark.parametrize("schema_name", ["Item", "items", "properties", "com.shop.Item"])
@pytest.mark.parametrize("name", FIELD_NAMES)
async def test_openapi_names_stay_whole(schema_name, name):
    fields = {name: _long("x"), "other": _long("y")}
    deep = {
        "in.object": {"type": "object", "properties": fields},
        "in.array": {"type": "array", "items": {"type": "object", "properties": fields}},
        "properties": {"type": "object", "properties": fields},
    }
    spec = OPENAPI | {"components": {"schemas": {
        schema_name: {"type": "object", "properties": deep},
        "List": {"type": "array", "items": {"type": "object", "properties": fields}},
    }}}
    rows = _rows(OpenAPITreeWalker(spec, URL).walk())
    schemas = (await _show(rows, rows[0]["chunk_id"])).structured["document"]["components"]["schemas"]
    assert set(schemas) == {schema_name, "List"}
    assert schemas["List"]["type"] == "array"
    assert schemas["List"]["items"]["properties"] == fields
    shown = schemas[schema_name]["properties"]
    assert set(shown) == set(deep)
    assert shown["in.object"]["properties"] == shown["properties"]["properties"] == fields
    assert shown["in.array"]["items"]["properties"] == fields


@pytest.mark.anyio
@pytest.mark.parametrize("requested", ["Billing", "Users"])
async def test_two_documents_that_the_index_cannot_tell_apart_are_reported(requested):
    def spec(title, order):
        return {
            "openapi": "3.0.1",
            "info": {"title": title, "version": "1"},
            "paths": {"/health": {"get": {"summary": title}}},
            "components": {"schemas": {"Order": order, "Same": {"type": "string"}}},
        }

    whole = {"type": "object", "properties": {"id": {"type": "string"}}}
    split = {"type": "object", "properties": {"e": _long("e"), "f": _long("f")}}
    rows = {
        "Billing": _rows(OpenAPITreeWalker(spec("Billing", whole), URL).walk()),
        "Users": _rows(OpenAPITreeWalker(spec("Users", split), URL).walk()),
    }
    both = rows["Billing"] + rows["Users"]
    result = await _show(both, _id(rows[requested], endpoint_path="/health"))
    view = result.structured
    assert view["mixed"] is True and sv.MIXED_NOTE in result[0].text
    assert view["document"]["paths"]["/health"]["get"] == {"summary": requested}
    assert view["title"] == "OpenAPI"

    field = _id(rows["Users"], property_name="e")
    order = (await _show(both, field)).structured["document"]["components"]["schemas"]["Order"]
    assert order["properties"] == split["properties"]
    alone = await _show(rows[requested], rows[requested][0]["chunk_id"])
    assert alone.structured["mixed"] is False and sv.MIXED_NOTE not in alone[0].text


@pytest.mark.anyio
async def test_a_query_that_misses_the_requested_chunk_is_reported():
    rows = _crd_rows()
    with patch.object(FakeMilvus, "query_by_field", return_value=[]):
        result = await _show(rows, _id(rows, crd_property_path="spec.replicas"))
    assert result.structured["incomplete"] is True
    assert set(result.structured["document"]["properties"]["spec"]["properties"]) == {"replicas"}


@pytest.mark.anyio
async def test_openapi_is_put_together_from_its_chunks():
    rows = _openapi_rows()
    result = await _show(rows, _id(rows, endpoint_path="/v1.0/items", http_method="post"))
    view = result.structured

    assert (view["title"], view["subtitle"]) == ("Shop", "2 · OpenAPI 3.0.1")
    assert view["focus"] == ["paths", "/v1.0/items", "post"]
    document = view["document"]
    assert document["paths"] == OPENAPI["paths"]
    assert document["servers"] == {"0": OPENAPI["servers"][0], "1": OPENAPI["servers"][1]}
    assert document["components"]["securitySchemes"] == OPENAPI["components"]["securitySchemes"]
    schemas = document["components"]["schemas"]
    assert schemas["com.shop.Item"] == OPENAPI["components"]["schemas"]["com.shop.Item"]
    order = schemas["com.shop.Order"]
    assert order["properties"] == OPENAPI["components"]["schemas"]["com.shop.Order"]["properties"]
    assert order[sv.SPLIT_KEY] is True

    assert "- GET /v1.0/items List items" in result[0].text
    assert "- POST /v1.0/items\n" in result[0].text + "\n"


@pytest.mark.anyio
async def test_a_summary_that_yaml_reads_as_a_number():
    spec = OPENAPI | {"paths": {"/missing": {"get": {"summary": 404}}}}
    rows = _rows(OpenAPITreeWalker(spec, URL).walk())
    assert "- GET /missing 404" in (await _show(rows, rows[0]["chunk_id"]))[0].text


@pytest.mark.anyio
async def test_openapi_without_an_info_chunk_still_has_a_title():
    rows = [r for r in _openapi_rows() if json.loads(r["metadata_json"])["breadcrumb_path"] != "info"]
    view = (await _show(rows, rows[0]["chunk_id"])).structured
    assert (view["title"], view["subtitle"]) == ("OpenAPI", "OpenAPI 3.0.1")


@pytest.mark.anyio
async def test_unreadable_chunks_are_counted():
    rows = _crd_rows()
    chunk = _id(rows, crd_property_path="spec.replicas")
    cut = next(r for r in rows if r["chunk_id"] == _id(rows, crd_property_path="spec.config.c"))
    cut["content"] = cut["content"][:20]
    lost = next(r for r in rows if r["chunk_id"] == _id(rows, crd_property_path="spec.config.d"))
    lost["metadata_json"] = json.dumps(
        {k: v for k, v in json.loads(lost["metadata_json"]).items() if k != "crd_property_path"}
    )
    result = await _show(rows, chunk)
    assert result.structured["skipped"] == 2
    assert "could not be read from the index: 2." in result[0].text
    assert "config" not in result.structured["document"]["properties"]["spec"]["properties"]


def test_openapi_chunk_without_a_path_has_none():
    assert sv._openapi_path({}) is None


@pytest.mark.anyio
async def test_a_query_at_the_row_cap_is_reported(monkeypatch):
    rows = _crd_rows()
    monkeypatch.setattr(sv, "_ROW_CAP", len(rows) - 1)
    result = await _show(rows, rows[0]["chunk_id"])
    assert result.structured["incomplete"] is True
    assert sv.INCOMPLETE_NOTE in result[0].text


@pytest.mark.anyio
async def test_a_long_outline_is_cut(monkeypatch):
    monkeypatch.setattr(sv, "_OUTLINE_ENTRIES", 1)
    rows = _crd_rows()
    text = (await _show(rows, rows[0]["chunk_id"]))[0].text
    assert "- config (object)\n- and 2 more" in text
    assert "replicas" not in text


@pytest.mark.anyio
async def test_a_chunk_without_a_source_name_is_shown():
    rows = _crd_rows(source="")
    view = (await _show(rows, rows[0]["chunk_id"])).structured
    assert set(view["document"]["properties"]["spec"]["properties"]) == {"replicas", "rules", "config"}


# --- Refusals ------------------------------------------------------------------------


@pytest.mark.anyio
async def test_a_denied_chunk_gets_the_answer_of_a_missing_one():
    rows = _crd_rows(source="private")
    runtime.set_allowed_sources(["public"])
    denied = await _show(rows, rows[0]["chunk_id"])
    missing = await _show([], rows[0]["chunk_id"])
    assert [b.text for b in denied] == [b.text for b in missing]
    assert denied[0].text == f"Chunk not found: {rows[0]['chunk_id']}"
    assert not hasattr(denied, "structured")


@pytest.mark.anyio
async def test_another_chunk_type_is_an_error():
    row = {"chunk_id": "p", "source_name": "docs", "chunk_type": "prose", "content": "x", "metadata_json": "{}"}
    result = await _show([row], "p")
    assert isinstance(result, s.ToolFailure)
    assert "has the type prose" in result[0].text


# --- Registration on both transports ---------------------------------------------------


def _index(types):
    return patch.object(s, "_get_indexed_chunk_types", return_value=set(types))


def _http_server():
    with patch.object(s, "_has_prose_navigation", return_value=False):
        mcp, _ = http_server._build_mcp(AuthConfig(), "/mcp", http_server._noop_lifespan)
    return mcp._server


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Point the server at a temp project with one skill."""
    folder = tmp_path / "skills" / "docs"
    folder.mkdir(parents=True)
    (folder / "SKILL.md").write_text("---\nname: docs\ndescription: Use it.\n---\n\nSearch.\n", encoding="utf-8")

    def write(**config):
        path = tmp_path / "config.yaml"
        path.write_text(yaml.safe_dump({"sources": {}, **config}), encoding="utf-8")
        monkeypatch.setenv("MAPPING_FILE", str(path))

    write()
    return write


@pytest.fixture
def stdio_app(monkeypatch):
    """A fresh stdio server, because the module's own one can be extended only once."""
    app = s.create_mcp_server(lambda: s.list_tools(), lambda n, a: s.call_tool(n, a), validate_input=True)
    monkeypatch.setattr(s, "app", app)
    return app


async def _offered(server):
    """The viewer's tool, extension and page as a client sees them."""
    async with Client(server) as client:
        tools = {t.name: t for t in (await client.list_tools()).tools}
        extensions = client.server_capabilities.extensions or {}
        page = None
        if EXTENSION_ID in extensions:
            page = (await client.read_resource(sv.RESOURCE_URI)).contents[0]
        return tools.get(sv.TOOL_NAME), set(extensions), page


def _assert_offered(tool, page):
    assert tool.meta["ui"]["resourceUri"] == sv.RESOURCE_URI
    assert tool.annotations.read_only_hint is True
    assert page.mime_type == APP_MIME_TYPE
    assert "ui/initialize" in page.text


@pytest.mark.anyio
@pytest.mark.parametrize("value", [None, "", "false"])
async def test_off_by_default(project, stdio_app, monkeypatch, value):
    monkeypatch.delenv("SCHEMA_VIEWER", raising=False)
    if value is not None:
        monkeypatch.setenv("SCHEMA_VIEWER", value)
    with _index({"crd_definition"}):
        s._add_stdio_skills()
        for server in (stdio_app, _http_server()):
            assert await _offered(server) == (None, set(), None)
        with pytest.raises(ValueError, match="Unknown tool"):
            await s.call_tool(sv.TOOL_NAME, {"chunk_id": "x"})


@pytest.mark.anyio
async def test_on_over_both_transports(project, stdio_app, viewer_on):
    rows = _crd_rows()
    with _index({"crd_definition"}), patch.object(s, "get_milvus_service", return_value=FakeMilvus(rows)):
        s._add_stdio_skills()
        for server in (stdio_app, _http_server()):
            tool, extensions, page = await _offered(server)
            _assert_offered(tool, page)
            assert extensions == {EXTENSION_ID}
            async with Client(server) as client:
                result = await client.call_tool(sv.TOOL_NAME, {"chunk_id": rows[0]["chunk_id"]})
            assert result.structured_content["title"] == "Route"


@pytest.mark.anyio
async def test_works_next_to_project_skills(project, stdio_app, viewer_on):
    project(skills={"docs": None})
    with _index({"openapi_spec"}):
        s._add_stdio_skills()
        tool, extensions, page = await _offered(stdio_app)
    _assert_offered(tool, page)
    assert extensions == {EXTENSION_ID, SKILLS_EXTENSION_ID}


@pytest.mark.anyio
async def test_an_unparseable_config_does_not_stop_the_viewer(project, stdio_app, viewer_on, tmp_path):
    (tmp_path / "config.yaml").write_text("skills: [", encoding="utf-8")
    with _index({"crd_definition"}):
        s._add_stdio_skills()
        _assert_offered(*(await _offered(stdio_app))[::2])


@pytest.mark.anyio
async def test_not_listed_without_schema_chunks(project, stdio_app, viewer_on):
    with _index({"asyncapi_spec", "json_schema"}):
        s._add_stdio_skills()
        for server in (stdio_app, _http_server()):
            assert (await _offered(server))[0] is None


def test_the_tool_name_is_reserved_only_while_the_viewer_is_on(monkeypatch):
    class Config:
        extra_tools = [ExtraTool(sv.TOOL_NAME, "mine", {"type": "object"}, lambda a, c: "x")]

    monkeypatch.delenv("SCHEMA_VIEWER", raising=False)
    with patch("opencrane.cli.load_config", return_value=Config()):
        assert list(s.load_extra_tools()) == [sv.TOOL_NAME]
        monkeypatch.setenv("SCHEMA_VIEWER", "true")
        with pytest.raises(ValueError, match="collides"):
            s.load_extra_tools()
