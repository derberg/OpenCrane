"""Unit tests for the AsyncAPI tree walker."""

import copy
import json
from pathlib import Path

import pytest
import yaml

from opencrane.config import OpenCraneConfig
from opencrane.rag.services.code_chunker import CodeChunkingStrategy
from opencrane.rag.services.file_processor import FileProcessor
from opencrane.rag.services.llms_index import LlmsIndex
from opencrane.rag.services.yaml_chunker import YamlChunkingStrategy
from opencrane.shared.models.chunk import Chunk
from opencrane.shared.utils.metadata_helpers import is_asyncapi_spec, is_json_schema
from opencrane.walkers import (
    AsyncAPITreeWalker, JsonSchemaTreeWalker, K8sCRDTreeWalker, OpenAPITreeWalker, YamlTreeWalker,
)

pytestmark = pytest.mark.unit

URL = "https://example.com/events"

SPEC_V2 = {
    "asyncapi": "2.6.0",
    "info": {"title": "Accounts", "version": "1.0.0"},
    "tags": [{"name": "accounts"}],
    "servers": {
        "production": {"url": "broker.example.com:9092", "protocol": "kafka"},
        "bare": {"description": "No address"},
    },
    "channels": {
        "user/signedup": {
            "description": "Sign-up events",
            "subscribe": {"operationId": "onSignUp", "message": {"$ref": "#/components/messages/SignedUp"}},
            "publish": {"summary": "Send a sign-up"},
        },
        "user/deleted": {"subscribe": {"summary": "A user left"}},
    },
}

SPEC_V3 = {
    "asyncapi": "3.0.0",
    "info": {"title": "Accounts", "version": "1.0.0", "tags": [{"name": "accounts"}]},
    "servers": {"production": {"host": "broker.example.com:9092", "pathname": "/v1", "protocol": "kafka"}},
    "channels": {
        "userSignedUp": {"address": "user.signedup", "messages": {"SignedUp": {"payload": {"type": "object"}}}},
        "reply/to": {"address": None, "description": "Address known at runtime"},
    },
    "operations": {
        "onSignUp": {"action": "receive", "channel": {"$ref": "#/channels/userSignedUp"}},
        "sendReply": {"action": "send", "channel": {"$ref": "#/channels/reply~1to"}},
        "external": {"$ref": "./operations.yaml#/external"},
    },
}


def _walk(spec, **kwargs):
    chunks = AsyncAPITreeWalker(copy.deepcopy(spec), URL, **kwargs).walk()
    by_path = {c.metadata["breadcrumb_path"]: c for c in chunks}
    assert len(by_path) == len(chunks)
    return by_path


def _large_properties(prefix):
    return {f"{prefix}{i}": {"type": "string", "description": "word " * 60} for i in range(20)}


def _fenced(doc):
    class Node:
        text = f"```yaml\n{yaml.safe_dump(doc, sort_keys=False)}```"
        source_url = URL

    return Node()


class TestVersion2:
    def test_elements(self):
        chunks = _walk(SPEC_V2)
        assert list(chunks) == [
            "info", "tags", "servers.production", "servers.bare",
            "channels.user/signedup.subscribe", "channels.user/signedup.publish", "channels.user/signedup",
            "channels.user/deleted.subscribe",
        ]
        assert {c.chunk_type for c in chunks.values()} == {"asyncapi_spec"}
        assert chunks["tags"].content == [{"name": "accounts"}]
        assert chunks["info"].metadata == {
            "source_url": URL,
            "breadcrumb_path": "info",
            "logical_parent": "root",
            "neighbor_chunks": [chunks["tags"].chunk_id],
            "original_format": "yaml",
            "schema_type": "asyncapi",
            "asyncapi_version": "2.6.0",
            "asyncapi_element": "info",
        }

    def test_server_metadata(self):
        chunks = _walk(SPEC_V2)
        metadata = chunks["servers.production"].metadata
        assert metadata["logical_parent"] == "servers"
        assert metadata["server_name"] == "production"
        assert metadata["server_url"] == "broker.example.com:9092"
        assert metadata["server_protocol"] == "kafka"
        assert not {"server_url", "server_protocol"} & chunks["servers.bare"].metadata.keys()

    def test_operation_is_split_from_its_channel(self):
        chunks = _walk(SPEC_V2)
        subscribe = chunks["channels.user/signedup.subscribe"].metadata
        assert subscribe["asyncapi_element"] == "channels"
        assert subscribe["logical_parent"] == "channels.user/signedup"
        assert subscribe["operation_action"] == "subscribe"
        assert subscribe["operation_id"] == "onSignUp"
        assert subscribe["channel_name"] == subscribe["channel_address"] == "user/signedup"
        assert subscribe["neighbor_chunks"] == [chunks["channels.user/signedup.publish"].chunk_id]
        assert "operation_id" not in chunks["channels.user/signedup.publish"].metadata
        assert chunks["channels.user/signedup"].content == {"description": "Sign-up events"}


class TestVersion3:
    def test_channels_and_operations_have_their_own_chunks(self):
        chunks = _walk(SPEC_V3)
        assert list(chunks) == [
            "info", "servers.production", "channels.userSignedUp", "channels.reply/to",
            "operations.onSignUp", "operations.sendReply", "operations.external",
        ]
        assert chunks["channels.userSignedUp"].content == SPEC_V3["channels"]["userSignedUp"]
        assert chunks["servers.production"].metadata["server_url"] == "broker.example.com:9092/v1"

    def test_operation_gets_the_address_of_its_channel(self):
        metadata = _walk(SPEC_V3)["operations.onSignUp"].metadata
        assert metadata["asyncapi_element"] == metadata["logical_parent"] == "operations"
        assert metadata["operation_id"] == "onSignUp"
        assert metadata["operation_action"] == "receive"
        assert metadata["channel_name"] == "userSignedUp"
        assert metadata["channel_address"] == "user.signedup"

    def test_escaped_reference_and_unknown_address(self):
        metadata = _walk(SPEC_V3)["operations.sendReply"].metadata
        assert metadata["channel_name"] == "reply/to"
        assert "channel_address" not in metadata

    def test_channel_reference_gets_the_address_of_the_component(self):
        chunks = _walk({
            "asyncapi": "3.0.0",
            "channels": {
                "signedUp": {"$ref": "#/components/channels/user~1signedup"},
                "unknown": {"$ref": "#/components/channels/missing"},
            },
            "operations": {"onSignUp": {"action": "receive", "channel": {"$ref": "#/channels/signedUp"}}},
            "components": {"channels": {"user/signedup": {"address": "user.signedup"}}},
        })
        for path in ("channels.signedUp", "operations.onSignUp"):
            assert chunks[path].metadata["channel_name"] == "signedUp"
            assert chunks[path].metadata["channel_address"] == "user.signedup"
        assert "channel_address" not in chunks["channels.unknown"].metadata

    def test_operation_reference_has_no_channel(self):
        metadata = _walk(SPEC_V3)["operations.external"].metadata
        assert not {"operation_action", "channel_name", "channel_address"} & metadata.keys()


class TestComponents:
    @staticmethod
    def _components(components):
        return _walk({"asyncapi": "3.0.0", "components": components})

    def test_name_metadata(self):
        chunks = self._components({
            "schemas": {"User": {"type": "object"}},
            "messages": {"SignedUp": {"summary": "A user signed up"}},
            "securitySchemes": {"sasl": {"type": "scramSha256"}},
            "replies": {"Ack": {"description": "Acknowledgement"}},
        })
        assert chunks["components.schemas.User"].metadata["schema_name"] == "User"
        assert chunks["components.messages.SignedUp"].metadata["message_name"] == "SignedUp"
        assert chunks["components.securitySchemes.sasl"].metadata["security_scheme_name"] == "sasl"
        reply = chunks["components.replies.Ack"].metadata
        assert reply["component_type"] == "replies"
        assert reply["logical_parent"] == "components.replies"
        assert reply["asyncapi_element"] == "components"

    def test_items_without_content_are_skipped(self):
        chunks = self._components({"schemas": {"Any": True, "Empty": {}, "Null": None, "Id": {"type": "string"}}, "messages": None})
        assert list(chunks) == ["components.schemas.Id"]

    def test_sections_without_content_are_skipped(self):
        assert _walk({"asyncapi": "3.0.0", "info": None, "servers": None, "channels": {}, "components": None}) == {}

    def test_large_schema_splits_into_properties(self):
        chunks = self._components({"schemas": {"User": {
            "type": "object",
            "properties": {"id": {"type": "string"}, "profile": {"type": "object", "properties": _large_properties("p")}},
        }}})
        assert "components.schemas.User" not in chunks
        assert chunks["components.schemas.User.properties.id"].metadata["logical_parent"] == "components.schemas.User"
        nested = chunks["components.schemas.User.properties.profile.properties.p0"].metadata
        assert nested["logical_parent"] == "components.schemas.User.properties.profile"
        assert nested["schema_name"] == "User"
        assert nested["property_name"] == "p0"
        assert nested["property_path"] == "User.profile.p0"

    def test_large_array_schema_splits_into_item_properties(self):
        chunks = self._components({"schemas": {"Users": {"type": "array", "items": {"properties": _large_properties("p")}}}})
        metadata = chunks["components.schemas.Users.items.properties.p0"].metadata
        assert metadata["logical_parent"] == "components.schemas.Users.items"
        assert metadata["property_path"] == "Users.items.p0"

    def test_large_multi_format_schema_splits_the_wrapped_schema(self):
        chunks = self._components({"schemas": {"User": {
            "schemaFormat": "application/schema+json;version=draft-07",
            "schema": {"type": "object", "properties": _large_properties("p")},
        }}})
        assert len(chunks) == 20
        assert chunks["components.schemas.User.schema.properties.p0"].metadata["property_path"] == "User.p0"

    def test_large_schema_without_properties_stays_whole(self):
        assert list(self._components({"schemas": {"Codes": {"type": "string", "enum": [f"code-{i}" for i in range(400)]}}})) == [
            "components.schemas.Codes"
        ]


def test_original_yaml_file_is_recorded():
    chunks = _walk(SPEC_V3, source_file="events.md", original_yaml_file="events.yaml")
    assert chunks["info"].metadata["original_yaml_file"] == "events.yaml"
    assert chunks["info"].source_file == "events.md"


def test_other_root_fields_share_one_chunk():
    root_fields = {
        "id": "urn:example:accounts",
        "defaultContentType": "application/json",
        "externalDocs": {"url": "https://example.com"},
        "x-team": "accounts",
    }
    chunks = _walk({**SPEC_V2, **root_fields, "x-empty": None})
    assert chunks["root"].content == root_fields
    assert chunks["root"].metadata["asyncapi_element"] == "root"
    assert "root" not in _walk(SPEC_V2)


@pytest.mark.parametrize("walker, text, path, keys", [
    (
        AsyncAPITreeWalker,
        "asyncapi: 3.0.0\ncomponents:\n  schemas:\n    Switch:\n      properties:\n"
        "        off: {type: string}\n        name: {type: string}\n        2024-01-01: {type: string}\n        ~: {type: string}\n",
        "components.schemas.Switch",
        {"false", "name", "2024-01-01", "null"},
    ),
    (
        OpenAPITreeWalker,
        "openapi: 3.0.0\npaths:\n  /accounts:\n    get:\n      responses:\n"
        "        200: {description: OK}\n        default: {description: Error}\n",
        "paths./accounts.get",
        {"200", "default"},
    ),
])
def test_yaml_keys_that_are_not_strings(walker, text, path, keys):
    chunks = {c.metadata["breadcrumb_path"]: c for c in walker(yaml.safe_load(text), URL).walk()}
    content = chunks[path].content
    assert set(content.get("properties") or content["responses"]) == keys


# YAML reads an unquoted off key as False.
_OFF_PROPERTIES = {False: {"type": "string"}, "name": {"type": "string"}}


@pytest.mark.parametrize("walker, doc, path", [
    (
        K8sCRDTreeWalker,
        {"spec": {"versions": [{"name": "v1", "schema": {"openAPIV3Schema": {"properties": {
            "spec": {"properties": _OFF_PROPERTIES},
        }}}}]}},
        "spec.versions[0].schema.openAPIV3Schema.properties.spec.false",
    ),
    (JsonSchemaTreeWalker, {"properties": _OFF_PROPERTIES}, "properties.false"),
    (
        OpenAPITreeWalker,
        {"openapi": "3.0.0", "components": {"schemas": {
            False: {"properties": {**_OFF_PROPERTIES, **_large_properties("p")}},
        }}},
        "components.schemas.false.properties.false",
    ),
])
def test_name_that_is_not_a_string(walker, doc, path):
    chunks = walker(doc, URL).walk()
    assert path in {c.metadata["breadcrumb_path"] for c in chunks}


@pytest.mark.parametrize("language, dump", [("yaml", yaml.safe_dump), ("json", json.dumps)])
def test_file_processor_chunks_a_fenced_document(tmp_path, language, dump):
    path = tmp_path / "llms-full.txt"
    path.write_text(f"# Events\n\nThe events of the API.\n\n```{language}\n{dump(SPEC_V3)}\n```\n\nMore text.\n")
    index = LlmsIndex.parse(f"# Docs\n\n- [Events]({URL})\n")

    chunks = FileProcessor(config=OpenCraneConfig()).process_file(path, index)

    spec_chunks = [c for c in chunks if c.chunk_type == "asyncapi_spec"]
    assert {c.metadata["breadcrumb_path"] for c in spec_chunks} == set(_walk(SPEC_V3))
    assert {c.metadata["source_url"] for c in spec_chunks} == {URL}
    assert {c.chunk_type for c in chunks} == {"asyncapi_spec", "prose"}


class TestDetection:
    @pytest.mark.parametrize("version", ["2.0.0", "2.6.0", "3.0.0", "3.1.0"])
    def test_supported_versions(self, version):
        assert is_asyncapi_spec({"asyncapi": version}) is True
        assert AsyncAPITreeWalker.can_handle({"asyncapi": version}) is True

    @pytest.mark.parametrize("doc", [{}, {"asyncapi": "1.2.0"}, {"asyncapi": 3.0}, {"openapi": "3.0.0"}])
    def test_other_documents(self, doc):
        assert is_asyncapi_spec(doc) is False

    def test_json_schema_look_alike_goes_to_the_asyncapi_walker(self):
        doc = {**SPEC_V3, "$schema": "https://json-schema.org/draft/2020-12/schema"}
        assert is_json_schema(doc) is True
        for walkers in (None, OpenCraneConfig.yaml_tree_walkers):
            chunks = YamlChunkingStrategy(yaml_tree_walkers=walkers).process(_fenced(doc), Path("a.md"))
            assert {c.chunk_type for c in chunks} == {"asyncapi_spec"}

    def test_code_strategy_uses_the_asyncapi_walker(self):
        chunks = CodeChunkingStrategy().process(_fenced(SPEC_V3), Path("a.md"))
        assert {c.chunk_type for c in chunks} == {"asyncapi_spec"}
        assert "operations.onSignUp" in {c.metadata["breadcrumb_path"] for c in chunks}


class ProjectWalker(YamlTreeWalker):
    """A walker that a project wrote before AsyncAPI support was built in."""

    @classmethod
    def can_handle(cls, doc):
        return "asyncapi" in doc

    def walk(self):
        return [Chunk(content="summary of the API", source_file=self.source_file, chunk_type="asyncapi_spec",
                      metadata={"team": "accounts"}, token_count=4)]


class TestProjectWalker:
    @pytest.mark.parametrize("walkers", [
        [*OpenCraneConfig.yaml_tree_walkers, ProjectWalker],
        [ProjectWalker, *OpenCraneConfig.yaml_tree_walkers],
    ])
    def test_project_walker_wins_and_keeps_its_metadata(self, walkers):
        chunks = YamlChunkingStrategy(yaml_tree_walkers=walkers).process(_fenced(SPEC_V3), Path("a.md"))
        assert [c.metadata for c in chunks] == [{"team": "accounts"}]

    def test_list_order_still_decides_for_other_formats(self):
        class AnyWalker(ProjectWalker):
            @classmethod
            def can_handle(cls, doc):
                return True

        strategy = YamlChunkingStrategy(yaml_tree_walkers=[*OpenCraneConfig.yaml_tree_walkers, AnyWalker])
        assert strategy._select_walker({"$schema": "https://json-schema.org/draft/2020-12/schema"}) is JsonSchemaTreeWalker
