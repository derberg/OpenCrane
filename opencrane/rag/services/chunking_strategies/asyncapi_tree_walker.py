"""AsyncAPI tree walker for chunking AsyncAPI specifications."""

from typing import Any, Dict, List
from urllib.parse import unquote

from opencrane.rag.services.chunking_strategies.yaml_tree_walker import YamlTreeWalker
from opencrane.shared.models.chunk import Chunk

# Keys of the Components Object in AsyncAPI 2.6.0 and 3.1.0 together.
_COMPONENT_TYPES = (
    "schemas", "messages", "securitySchemes", "servers", "serverVariables",
    "channels", "operations", "parameters", "correlationIds", "replies",
    "replyAddresses", "externalDocs", "tags", "operationTraits",
    "messageTraits", "serverBindings", "channelBindings", "operationBindings",
    "messageBindings",
)

# Root fields that get chunks of their own, or that every chunk has as metadata.
_EXTRACTED_ROOT_FIELDS = {"asyncapi", "info", "tags", "servers", "channels", "operations", "components"}

# Component types whose name also gets a metadata key of its own.
_COMPONENT_NAME_KEYS = {
    "schemas": "schema_name",
    "messages": "message_name",
    "securitySchemes": "security_scheme_name",
}


def _named_items(container: Any) -> List[tuple[str, Dict[str, Any]]]:
    """The non-empty objects of a map. Leaves out boolean schemas and nulls,
    which have no content to embed."""
    if not isinstance(container, dict):
        return []
    return [(name, item) for name, item in container.items() if isinstance(item, dict) and item]


def _nested_properties(schema: Dict[str, Any]) -> tuple[List[str], Dict[str, Any]] | None:
    """The properties to split a schema into, with the path that leads to them."""
    for path, node in (([], schema), (["items"], schema.get("items"))):
        properties = node.get("properties") if isinstance(node, dict) else None
        if _named_items(properties):
            return path, properties
    return None


def _reference_name(node: Any, prefix: str) -> str | None:
    """The name that a local ``$ref`` adds to ``prefix``, or None for any other node."""
    ref = node.get("$ref") if isinstance(node, dict) else None
    if not isinstance(ref, str) or not ref.startswith(prefix):
        return None
    # RFC 6901 escapes, in a URI fragment.
    return unquote(ref[len(prefix):]).replace("~1", "/").replace("~0", "~")


class AsyncAPITreeWalker(YamlTreeWalker):
    """Walk AsyncAPI 2.x and 3.x specification trees and generate element-based chunks."""

    def __init__(self, yaml_dict: Dict[str, Any], source_url: str, source_file=None, original_yaml_file: str | None = None):
        """Initialize AsyncAPI tree walker.

        Args:
            yaml_dict: Parsed AsyncAPI document as Python dict
            source_url: GitHub URL of the markdown page
            source_file: Local file path (Path object or str)
            original_yaml_file: Optional original YAML file path
        """
        super().__init__(self._sanitize_yaml_content(yaml_dict), source_url, source_file, original_yaml_file)
        self.asyncapi_version = str(self.yaml_dict.get("asyncapi", "unknown"))

    @classmethod
    def can_handle(cls, doc: dict) -> bool:
        """Return True if this walker can process an AsyncAPI 2.x or 3.x document."""
        from opencrane.shared.utils.metadata_helpers import is_asyncapi_spec
        return is_asyncapi_spec(doc)

    def walk(self) -> List[Chunk]:
        """Walk AsyncAPI tree and generate element-based chunks.

        Returns:
            List of Chunk objects with dict or list content
        """
        self.chunks = []

        # The other root fields, such as id and defaultContentType, share one chunk.
        root_fields = {
            key: value for key, value in self.yaml_dict.items()
            if key not in _EXTRACTED_ROOT_FIELDS and value not in (None, "", {}, [])
        }
        if root_fields:
            self._add_chunk(root_fields, "root", "root", "root")

        # AsyncAPI 3.x moved the root tags into info.
        for element in ("info", "tags"):
            content = self.yaml_dict.get(element)
            if content and isinstance(content, (dict, list)):
                self._add_chunk(content, element, "root", element)

        self._extract_servers()
        self._extract_channels()
        self._extract_operations()
        self._extract_components()
        self._assign_neighbor_relationships()
        return self.chunks

    def _extract_servers(self) -> None:
        """Extract each server as a separate chunk."""
        for name, server in _named_items(self.yaml_dict.get("servers")):
            extra = {"server_name": name}
            # AsyncAPI 2.x has url. AsyncAPI 3.x split it into host and pathname.
            url = server.get("url") or f"{server.get('host') or ''}{server.get('pathname') or ''}"
            if url:
                extra["server_url"] = str(url)
            if server.get("protocol"):
                extra["server_protocol"] = str(server["protocol"])
            self._add_chunk(server, f"servers.{name}", "servers", "servers", **extra)

    def _extract_channels(self) -> None:
        """Extract each channel, and in AsyncAPI 2.x each of its operations."""
        for name, channel in _named_items(self.yaml_dict.get("channels")):
            path = f"channels.{name}"
            extra = self._channel_metadata(name)

            # Only AsyncAPI 2.x nests operations in the channel.
            operations = [
                (action, operation) for action, operation in _named_items(channel)
                if action in ("publish", "subscribe")
            ] if self._is_v2() else []
            for action, operation in operations:
                if operation.get("operationId"):
                    operation_extra = {**extra, "operation_id": str(operation["operationId"])}
                else:
                    operation_extra = extra
                self._add_chunk(
                    operation, f"{path}.{action}", path, "channels",
                    operation_action=action, **operation_extra,
                )

            # The operations have their own chunks, so the channel chunk keeps
            # the rest: description, parameters, servers, bindings, messages.
            extracted = {action for action, _ in operations}
            remainder = {key: value for key, value in channel.items() if key not in extracted}
            if remainder:
                self._add_chunk(remainder, path, "channels", "channels", **extra)

    def _extract_operations(self) -> None:
        """Extract each AsyncAPI 3.x operation as a separate chunk."""
        for name, operation in _named_items(self.yaml_dict.get("operations")):
            extra = {"operation_id": name}
            if operation.get("action"):
                extra["operation_action"] = str(operation["action"])
            channel_name = _reference_name(operation.get("channel"), "#/channels/")
            if channel_name:
                extra.update(self._channel_metadata(channel_name))
            self._add_chunk(operation, f"operations.{name}", "operations", "operations", **extra)

    def _extract_components(self) -> None:
        """Extract components (schemas, messages, etc.) as separate chunks."""
        components = self.yaml_dict.get("components")
        if not isinstance(components, dict):
            return
        for component_type in _COMPONENT_TYPES:
            for name, item in _named_items(components.get(component_type)):
                path = ["components", component_type, name]
                extra = {"component_type": component_type}
                if component_type in _COMPONENT_NAME_KEYS:
                    extra[_COMPONENT_NAME_KEYS[component_type]] = name

                if component_type == "schemas":
                    schema, schema_path = item, path
                    # A Multi Format Schema Object wraps the schema.
                    if "schemaFormat" in item and isinstance(item.get("schema"), dict):
                        schema, schema_path = item["schema"], path + ["schema"]
                    if self._split_schema(schema, schema_path, name, extra):
                        continue
                self._add_chunk(item, ".".join(path), f"components.{component_type}", "components", **extra)

    def _split_schema(self, schema: Dict[str, Any], path: List[str], property_path: str, extra: Dict[str, Any]) -> bool:
        """Split a schema over the token limit into one chunk per property.

        Returns False, and adds nothing, when the schema stays whole.
        """
        nested = _nested_properties(schema)
        if nested is None or not self._should_chunk_recursively(schema, self._calculate_token_count(schema)):
            return False

        sub_path, properties = nested
        parent = path + sub_path
        for name, item in _named_items(properties):
            item_path = parent + ["properties", name]
            item_property_path = ".".join([property_path, *sub_path, name])
            if self._split_schema(item, item_path, item_property_path, extra):
                continue
            self._add_chunk(
                item, self._generate_breadcrumb(item_path), self._generate_breadcrumb(parent), "components",
                **extra, property_name=name, property_path=item_property_path,
            )
        return True

    def _is_v2(self) -> bool:
        return self.asyncapi_version.startswith("2.")

    def _channel_metadata(self, name: str) -> Dict[str, str]:
        """Name and address of a channel in the root ``channels`` map.

        In AsyncAPI 2.x the map key is the address. In AsyncAPI 3.x it is an
        identifier, and the optional ``address`` field holds the address. The
        channel can be a reference to a channel in ``components``.
        """
        if self._is_v2():
            return {"channel_name": name, "channel_address": name}
        channel = dict(_named_items(self.yaml_dict.get("channels"))).get(name, {})
        component_name = _reference_name(channel, "#/components/channels/")
        if component_name:
            components = self.yaml_dict.get("components")
            component_channels = components.get("channels") if isinstance(components, dict) else None
            channel = dict(_named_items(component_channels)).get(component_name, {})
        address = channel.get("address")
        return {"channel_name": name, **({"channel_address": str(address)} if address else {})}

    def _assign_neighbor_relationships(self) -> None:
        """Set the neighbors of each chunk: the chunks with the same logical_parent."""
        groups: Dict[str, List[Chunk]] = {}
        for chunk in self.chunks:
            groups.setdefault(chunk.metadata["logical_parent"], []).append(chunk)
        for siblings in groups.values():
            for chunk in siblings:
                chunk.metadata["neighbor_chunks"] = [s.chunk_id for s in siblings if s is not chunk]

    def _add_chunk(
        self,
        content: Dict[str, Any] | list,
        breadcrumb_path: str,
        logical_parent: str,
        asyncapi_element: str,
        **extra_metadata,
    ) -> None:
        """Add a chunk with AsyncAPI-specific metadata.

        Args:
            content: Chunk content (dict or list)
            breadcrumb_path: Full path in AsyncAPI tree
            logical_parent: Parent path
            asyncapi_element: Top-level element (root, info, servers, channels, etc.)
            **extra_metadata: Additional metadata fields
        """
        metadata = {
            "source_url": self.source_url,
            "breadcrumb_path": breadcrumb_path,
            "logical_parent": logical_parent,
            "neighbor_chunks": [],  # Populated by _assign_neighbor_relationships
            "original_format": "yaml",
            "schema_type": "asyncapi",
            "asyncapi_version": self.asyncapi_version,
            "asyncapi_element": asyncapi_element,
            **extra_metadata,
        }
        if self.original_yaml_file:
            metadata["original_yaml_file"] = self.original_yaml_file

        source_file = self.source_file or self.source_url
        self.chunks.append(Chunk(
            chunk_id=self._generate_chunk_id(
                content=content, chunk_type="asyncapi_spec", metadata=metadata, source_file=source_file,
            ),
            content=content,
            source_file=source_file,
            chunk_type="asyncapi_spec",
            metadata=metadata,
            token_count=self._calculate_token_count(content),
        ))
