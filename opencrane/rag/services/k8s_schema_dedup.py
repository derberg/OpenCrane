"""Deduplicate repeated standard Kubernetes schemas across CRD chunks.

Many CRDs embed identical standard Kubernetes types such as ``Affinity``,
``LabelSelector`` (``matchLabels`` / ``matchExpressions``), ``ObjectReference``,
``Toleration``, ``ResourceRequirements``, ``SecurityContext`` and ``Probe``.
When the same known Kubernetes schema repeats across multiple CRDs, search
results fill with near-identical copies.

This pass collapses repeated known Kubernetes schemas into a single canonical
``crd_definition`` chunk indexed under its own ``k8s.<group>.<version>.<Type>``
path, records the referencing CRD kinds in ``referenced_by_crds``, and rewrites
surviving CRD chunks' ``neighbor_chunks`` so no dangling IDs remain.
"""

import hashlib
import json
from collections import defaultdict
from typing import Any, Dict, List, Optional, Tuple

from opencrane.rag.services.utils.chunk_id_generator import generate_unique_chunk_id
from opencrane.shared.models.chunk import Chunk

_AFFINITY_KEYS = frozenset({"nodeAffinity", "podAffinity", "podAntiAffinity"})
_SCHEDULING_RULE_KEYS = frozenset({
    "preferredDuringSchedulingIgnoredDuringExecution",
    "requiredDuringSchedulingIgnoredDuringExecution",
})
_OBJECT_REF_CORE_KEYS = frozenset({"apiVersion", "kind", "name", "namespace"})
_OBJECT_REF_ALL_KEYS = frozenset({
    "apiVersion", "fieldPath", "kind", "name", "namespace", "resourceVersion", "uid",
})
_SECURITY_CONTEXT_KEYS = frozenset({
    "runAsUser", "runAsGroup", "runAsNonRoot", "fsGroup", "fsGroupChangePolicy",
    "seccompProfile", "seLinuxOptions", "capabilities", "allowPrivilegeEscalation",
    "readOnlyRootFilesystem", "privileged", "procMount", "sysctls",
})
_POD_SECURITY_ONLY_KEYS = frozenset({"fsGroup", "fsGroupChangePolicy", "sysctls"})
_PROBE_KEYS = frozenset({
    "exec", "grpc", "httpGet", "tcpSocket",
    "initialDelaySeconds", "periodSeconds", "timeoutSeconds",
    "successThreshold", "failureThreshold", "terminationGracePeriodSeconds",
})
_VOLUME_MOUNT_EXTRA_KEYS = frozenset({
    "mountPropagation", "readOnly", "recursiveReadOnly", "subPath", "subPathExpr",
})


def _dict_keys(schema: Any) -> set[str]:
    if isinstance(schema, dict) and isinstance(schema.get("properties"), dict):
        return set(schema["properties"].keys())
    return set()


def _items_dict_keys(schema: Any) -> set[str]:
    if isinstance(schema, dict) and isinstance(schema.get("items"), dict):
        return _dict_keys(schema["items"])
    return set()


def identify_k8s_schema_type(chunk: Chunk) -> Optional[Tuple[str, str]]:
    """Return ``(type_path, kind)`` when *chunk* holds a known Kubernetes type schema.

    ``type_path`` is a dot-separated path such as ``core.v1.Affinity`` or
    ``meta.v1.LabelSelector.matchLabels``; ``kind`` is the Kubernetes type name
    used as ``crd_kind`` on the canonical chunk. Returns ``None`` for custom
    CRD fields.
    """
    if chunk.chunk_type != "crd_definition" or not isinstance(chunk.content, dict):
        return None

    content = chunk.content
    prop_path = str((chunk.metadata or {}).get("crd_property_path") or "")
    prop_name = prop_path.rsplit(".", 1)[-1] if prop_path else ""
    prop_keys = _dict_keys(content)
    items_keys = _items_dict_keys(content)
    desc = str(content.get("description") or "").lower()

    # Affinity and its scheduling sub-schemas
    if prop_keys and prop_keys <= _AFFINITY_KEYS and (len(prop_keys) >= 2 or prop_name == "affinity"):
        return ("core.v1.Affinity", "Affinity")
    if prop_name == "nodeAffinity" and (prop_keys & _SCHEDULING_RULE_KEYS):
        return ("core.v1.NodeAffinity", "NodeAffinity")
    if prop_name == "podAffinity" and (prop_keys & _SCHEDULING_RULE_KEYS):
        return ("core.v1.PodAffinity", "PodAffinity")
    if prop_name == "podAntiAffinity" and (prop_keys & _SCHEDULING_RULE_KEYS):
        return ("core.v1.PodAntiAffinity", "PodAntiAffinity")

    # LabelSelector, matchLabels, matchExpressions, LabelSelectorRequirement
    if prop_keys == {"matchExpressions", "matchLabels"} or (
        prop_name in ("labelSelector", "namespaceSelector", "selector")
        and prop_keys
        and prop_keys <= {"matchExpressions", "matchLabels"}
    ):
        return ("meta.v1.LabelSelector", "LabelSelector")
    if (
        prop_name == "matchLabels"
        and content.get("type") == "object"
        and isinstance(content.get("additionalProperties"), dict)
        and content["additionalProperties"].get("type") == "string"
    ):
        return ("meta.v1.LabelSelector.matchLabels", "LabelSelector")
    if prop_name == "matchExpressions" and content.get("type") == "array" and {"key", "operator"} <= items_keys:
        return ("meta.v1.LabelSelector.matchExpressions", "LabelSelector")
    if prop_keys == {"key", "operator", "values"} and {"key", "operator"} <= set(content.get("required") or []):
        return ("meta.v1.LabelSelectorRequirement", "LabelSelectorRequirement")

    # Object references
    if _OBJECT_REF_CORE_KEYS <= prop_keys and prop_keys <= _OBJECT_REF_ALL_KEYS:
        return ("core.v1.ObjectReference", "ObjectReference")
    if prop_keys == {"apiGroup", "kind", "name"}:
        return ("core.v1.TypedLocalObjectReference", "TypedLocalObjectReference")
    if prop_keys == {"name", "namespace"} and ("secret" in desc or "secret" in prop_name.lower()):
        return ("core.v1.SecretReference", "SecretReference")
    if prop_keys == {"name"} and (
        "referent" in desc
        or "reference" in desc
        or prop_name.lower().endswith(("ref", "reference", "imagepullsecrets"))
    ):
        return ("core.v1.LocalObjectReference", "LocalObjectReference")

    # Scheduling / workload standard types
    if {"effect", "key", "operator"} <= prop_keys or {"effect", "key", "operator"} <= items_keys:
        return ("core.v1.Toleration", "Toleration")
    if {"maxSkew", "topologyKey", "whenUnsatisfiable"} <= prop_keys or {
        "maxSkew", "topologyKey", "whenUnsatisfiable",
    } <= items_keys:
        return ("core.v1.TopologySpreadConstraint", "TopologySpreadConstraint")
    if {"limits", "requests"} <= prop_keys and prop_keys <= {"claims", "limits", "requests"}:
        return ("core.v1.ResourceRequirements", "ResourceRequirements")
    if len(prop_keys & _SECURITY_CONTEXT_KEYS) >= 3:
        if prop_keys & _POD_SECURITY_ONLY_KEYS:
            return ("core.v1.PodSecurityContext", "PodSecurityContext")
        return ("core.v1.SecurityContext", "SecurityContext")
    if len(prop_keys & _PROBE_KEYS) >= 3:
        return ("core.v1.Probe", "Probe")
    if prop_keys == {"name", "value", "valueFrom"} or items_keys == {"name", "value", "valueFrom"}:
        return ("core.v1.EnvVar", "EnvVar")
    if ({"mountPath", "name"} <= prop_keys and (prop_keys & _VOLUME_MOUNT_EXTRA_KEYS)) or (
        {"mountPath", "name"} <= items_keys and (items_keys & _VOLUME_MOUNT_EXTRA_KEYS)
    ):
        return ("core.v1.VolumeMount", "VolumeMount")

    return None


def _content_fingerprint(content: Dict[str, Any]) -> str:
    canonical = json.dumps(content, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def deduplicate_k8s_schemas(chunks: List[Chunk], mode: str = "per-source") -> List[Chunk]:
    """Collapse repeated known Kubernetes schema chunks into one canonical chunk each.

    Args:
        chunks: Full list of chunks produced for the corpus.
        mode: ``"off"`` returns *chunks* unchanged; ``"per-source"`` deduplicates
            within each ``source_name`` (preserving source authorization
            boundaries); ``"global"`` deduplicates across all sources.
    """
    if mode == "off" or not chunks:
        return chunks

    # Group candidate chunks by (scope, k8s_type_path, content_fingerprint).
    groups: Dict[Tuple[Any, ...], List[Tuple[int, str, str, Chunk]]] = defaultdict(list)
    for idx, chunk in enumerate(chunks):
        identified = identify_k8s_schema_type(chunk)
        if identified is None:
            continue
        type_path, k8s_kind = identified
        fp = _content_fingerprint(chunk.content)
        key = (chunk.source_name, type_path, fp) if mode == "per-source" else (type_path, fp)
        groups[key].append((idx, type_path, k8s_kind, chunk))

    # Only collapse groups that actually repeat (>= 2 chunks).
    first_index_to_canonical: Dict[int, Chunk] = {}
    dropped_indices: set[int] = set()
    id_remap: Dict[str, str] = {}

    # Track how many distinct variants of each (scope, type_path) collapse so
    # two different versions of the same K8s type never share a breadcrumb.
    variants_per_type: Dict[Tuple[Any, ...], List[Tuple[Any, ...]]] = defaultdict(list)
    for key, entries in groups.items():
        if len(entries) < 2:
            continue
        scope_type = (key[0], key[1]) if mode == "per-source" else (key[0],)
        variants_per_type[scope_type].append(key)

    for key, entries in groups.items():
        if len(entries) < 2:
            continue
        first_idx, type_path, k8s_kind, first_chunk = entries[0]
        scope_type = (key[0], key[1]) if mode == "per-source" else (key[0],)
        variant_keys = variants_per_type[scope_type]
        breadcrumb = f"k8s.{type_path}"
        if len(variant_keys) > 1:
            breadcrumb = f"{breadcrumb}#{key[-1][:8]}"
        logical_parent = f"k8s.{type_path}".rsplit(".", 1)[0]

        referenced_by = sorted({
            str(c.metadata["crd_kind"])
            for _, _, _, c in entries
            if c.metadata and c.metadata.get("crd_kind")
        })
        metadata: Dict[str, Any] = {
            "original_format": "yaml",
            "schema_type": "k8s_crd",
            "breadcrumb_path": breadcrumb,
            "logical_parent": logical_parent,
            "neighbor_chunks": [],
            "crd_kind": k8s_kind,
            "crd_api_version": "k8s.io/v1",
            "crd_version": "v1",
            "crd_property_path": breadcrumb,
            "shared_k8s_type": type_path,
            "referenced_by_crds": referenced_by,
        }
        if first_chunk.metadata and first_chunk.metadata.get("source_url"):
            metadata["source_url"] = first_chunk.metadata["source_url"]

        canonical_id = generate_unique_chunk_id(
            content=first_chunk.content,
            source_file=first_chunk.source_file,
            chunk_type="crd_definition",
            metadata=metadata,
        )
        canonical = Chunk(
            chunk_id=canonical_id,
            content=first_chunk.content,
            source_file=first_chunk.source_file,
            source_name=first_chunk.source_name,
            chunk_type="crd_definition",
            metadata=metadata,
            token_count=first_chunk.token_count,
        )
        first_index_to_canonical[first_idx] = canonical
        for idx, _, _, member in entries:
            if member.chunk_id:
                id_remap[member.chunk_id] = canonical_id
            if idx != first_idx:
                dropped_indices.add(idx)

    if not first_index_to_canonical:
        return chunks

    result: List[Chunk] = []
    for idx, chunk in enumerate(chunks):
        if idx in dropped_indices:
            continue
        if idx in first_index_to_canonical:
            result.append(first_index_to_canonical[idx])
        else:
            result.append(chunk)

    # Rewrite neighbor_chunks on surviving CRD chunks so no dangling IDs remain.
    for chunk in result:
        if chunk.chunk_type != "crd_definition":
            continue
        neighbors = chunk.metadata.get("neighbor_chunks")
        if not neighbors:
            continue
        updated: List[str] = []
        seen: set[str] = set()
        for nid in neighbors:
            mapped = id_remap.get(nid, nid)
            if mapped != chunk.chunk_id and mapped not in seen:
                seen.add(mapped)
                updated.append(mapped)
        chunk.metadata["neighbor_chunks"] = updated

    return result
