"""Tests for deduplicating repeated standard Kubernetes schemas across CRDs."""

import json
from pathlib import Path

import pytest
import yaml

from opencrane.rag.chunker import main as chunker_main
from opencrane.rag.services.k8s_schema_dedup import (
    deduplicate_k8s_schemas,
    identify_k8s_schema_type,
)
from opencrane.shared.models.chunk import Chunk


def _crd_chunk(
    chunk_id: str,
    crd_kind: str,
    prop_path: str,
    content: dict,
    *,
    source_name: str | None = "docs",
    source_url: str | None = "https://docs.example.com/crd",
    neighbors: list[str] | None = None,
) -> Chunk:
    meta = {
        "original_format": "yaml",
        "schema_type": "k8s_crd",
        "breadcrumb_path": f"spec.versions[0].schema.openAPIV3Schema.properties.{prop_path}",
        "logical_parent": "spec.versions[0].schema.openAPIV3Schema.properties.spec.properties",
        "neighbor_chunks": list(neighbors or []),
        "crd_kind": crd_kind,
        "crd_api_version": "cennso.io/v1",
        "crd_version": "v1",
        "crd_property_path": prop_path,
    }
    if source_url:
        meta["source_url"] = source_url
    return Chunk(
        chunk_id=chunk_id,
        content=content,
        source_file="llms-full.txt",
        source_name=source_name,
        chunk_type="crd_definition",
        metadata=meta,
        token_count=20,
    )


AFFINITY_SCHEMA = {
    "type": "object",
    "description": "Affinity is a group of affinity scheduling rules.",
    "properties": {
        "nodeAffinity": {"type": "object"},
        "podAffinity": {"type": "object"},
        "podAntiAffinity": {"type": "object"},
    },
}

OBJECT_REF_SCHEMA = {
    "type": "object",
    "description": "ObjectReference contains enough information to let you inspect or modify the referred object.",
    "properties": {
        "apiVersion": {"type": "string"},
        "fieldPath": {"type": "string"},
        "kind": {"type": "string"},
        "name": {"type": "string"},
        "namespace": {"type": "string"},
        "resourceVersion": {"type": "string"},
        "uid": {"type": "string"},
    },
}

MATCH_LABELS_SCHEMA = {
    "type": "object",
    "description": "matchLabels is a map of {key,value} pairs.",
    "additionalProperties": {"type": "string"},
}


@pytest.mark.parametrize(
    "prop_path, content, expected",
    [
        ("spec.affinity", AFFINITY_SCHEMA, ("core.v1.Affinity", "Affinity")),
        (
            "spec.affinity.nodeAffinity",
            {"type": "object", "properties": {"requiredDuringSchedulingIgnoredDuringExecution": {"type": "object"}}},
            ("core.v1.NodeAffinity", "NodeAffinity"),
        ),
        (
            "spec.affinity.podAffinity",
            {"type": "object", "properties": {"preferredDuringSchedulingIgnoredDuringExecution": {"type": "array"}}},
            ("core.v1.PodAffinity", "PodAffinity"),
        ),
        (
            "spec.affinity.podAntiAffinity",
            {"type": "object", "properties": {"requiredDuringSchedulingIgnoredDuringExecution": {"type": "array"}}},
            ("core.v1.PodAntiAffinity", "PodAntiAffinity"),
        ),
        (
            "spec.selector",
            {"type": "object", "properties": {"matchExpressions": {"type": "array"}, "matchLabels": {"type": "object"}}},
            ("meta.v1.LabelSelector", "LabelSelector"),
        ),
        ("spec.selector.matchLabels", MATCH_LABELS_SCHEMA, ("meta.v1.LabelSelector.matchLabels", "LabelSelector")),
        (
            "spec.selector.matchExpressions",
            {
                "type": "array",
                "items": {"type": "object", "properties": {"key": {"type": "string"}, "operator": {"type": "string"}}},
            },
            ("meta.v1.LabelSelector.matchExpressions", "LabelSelector"),
        ),
        (
            "spec.selector.matchExpressions.items",
            {
                "type": "object",
                "required": ["key", "operator"],
                "properties": {"key": {"type": "string"}, "operator": {"type": "string"}, "values": {"type": "array"}},
            },
            ("meta.v1.LabelSelectorRequirement", "LabelSelectorRequirement"),
        ),
        ("spec.targetRef", OBJECT_REF_SCHEMA, ("core.v1.ObjectReference", "ObjectReference")),
        (
            "spec.dataSource",
            {"type": "object", "properties": {"apiGroup": {"type": "string"}, "kind": {"type": "string"}, "name": {"type": "string"}}},
            ("core.v1.TypedLocalObjectReference", "TypedLocalObjectReference"),
        ),
        (
            "spec.secretRef",
            {"type": "object", "properties": {"name": {"type": "string"}, "namespace": {"type": "string"}}},
            ("core.v1.SecretReference", "SecretReference"),
        ),
        (
            "spec.imagePullSecrets",
            {"type": "object", "description": "Name of the referent.", "properties": {"name": {"type": "string"}}},
            ("core.v1.LocalObjectReference", "LocalObjectReference"),
        ),
        (
            "spec.tolerations",
            {
                "type": "array",
                "items": {"type": "object", "properties": {"effect": {"type": "string"}, "key": {"type": "string"}, "operator": {"type": "string"}}},
            },
            ("core.v1.Toleration", "Toleration"),
        ),
        (
            "spec.topologySpreadConstraints",
            {
                "type": "array",
                "items": {
                    "type": "object",
                    "properties": {
                        "maxSkew": {"type": "integer"},
                        "topologyKey": {"type": "string"},
                        "whenUnsatisfiable": {"type": "string"},
                    },
                },
            },
            ("core.v1.TopologySpreadConstraint", "TopologySpreadConstraint"),
        ),
        (
            "spec.resources",
            {"type": "object", "properties": {"limits": {"type": "object"}, "requests": {"type": "object"}}},
            ("core.v1.ResourceRequirements", "ResourceRequirements"),
        ),
        (
            "spec.podSecurityContext",
            {
                "type": "object",
                "properties": {"fsGroup": {"type": "integer"}, "runAsUser": {"type": "integer"}, "runAsNonRoot": {"type": "boolean"}},
            },
            ("core.v1.PodSecurityContext", "PodSecurityContext"),
        ),
        (
            "spec.securityContext",
            {
                "type": "object",
                "properties": {"privileged": {"type": "boolean"}, "readOnlyRootFilesystem": {"type": "boolean"}, "runAsUser": {"type": "integer"}},
            },
            ("core.v1.SecurityContext", "SecurityContext"),
        ),
        (
            "spec.livenessProbe",
            {
                "type": "object",
                "properties": {"httpGet": {"type": "object"}, "initialDelaySeconds": {"type": "integer"}, "periodSeconds": {"type": "integer"}},
            },
            ("core.v1.Probe", "Probe"),
        ),
        (
            "spec.env",
            {
                "type": "array",
                "items": {"type": "object", "properties": {"name": {"type": "string"}, "value": {"type": "string"}, "valueFrom": {"type": "object"}}},
            },
            ("core.v1.EnvVar", "EnvVar"),
        ),
        (
            "spec.volumeMounts",
            {
                "type": "array",
                "items": {"type": "object", "properties": {"mountPath": {"type": "string"}, "name": {"type": "string"}, "readOnly": {"type": "boolean"}}},
            },
            ("core.v1.VolumeMount", "VolumeMount"),
        ),
        ("spec.replicas", {"type": "integer", "description": "Number of replicas"}, None),
    ],
)
def test_identify_k8s_schema_types(prop_path, content, expected):
    chunk = _crd_chunk("c1", "UPF", prop_path, content)
    assert identify_k8s_schema_type(chunk) == expected


def test_identify_skips_non_crd_chunks():
    prose = Chunk(chunk_id="p1", content="hello world", source_file="a.md", chunk_type="prose", metadata={}, token_count=2)
    assert identify_k8s_schema_type(prose) is None


def test_dedup_off_and_empty():
    c1 = _crd_chunk("a1", "UPF", "spec.affinity", AFFINITY_SCHEMA)
    c2 = _crd_chunk("a2", "SMF", "spec.affinity", AFFINITY_SCHEMA)
    assert deduplicate_k8s_schemas([c1, c2], mode="off") == [c1, c2]
    assert deduplicate_k8s_schemas([], mode="per-source") == []


def test_single_occurrence_is_not_rewritten():
    c1 = _crd_chunk("r1", "UPF", "spec.replicas", {"type": "integer"}, neighbors=["a1"])
    c2 = _crd_chunk("a1", "UPF", "spec.affinity", AFFINITY_SCHEMA, neighbors=["r1"])
    result = deduplicate_k8s_schemas([c1, c2], mode="per-source")
    assert result == [c1, c2]


def test_dedup_collapses_repeated_k8s_schemas_and_updates_neighbors():
    prose = Chunk(chunk_id="p1", content="Intro paragraph.", source_file="llms-full.txt", chunk_type="prose", metadata={}, token_count=3)
    upf_rep = _crd_chunk("upf_r", "UPF", "spec.replicas", {"type": "integer"}, neighbors=["upf_a", "upf_o"])
    upf_aff = _crd_chunk("upf_a", "UPF", "spec.affinity", AFFINITY_SCHEMA, neighbors=["upf_r", "upf_o"])
    upf_obj = _crd_chunk("upf_o", "UPF", "spec.objectRef", OBJECT_REF_SCHEMA, neighbors=["upf_r", "upf_a"])
    smf_lim = _crd_chunk("smf_l", "SMF", "spec.sessionLimit", {"type": "integer"}, neighbors=["smf_a", "smf_o"])
    smf_aff = _crd_chunk("smf_a", "SMF", "spec.affinity", AFFINITY_SCHEMA, neighbors=["smf_l", "smf_o"])
    smf_obj = _crd_chunk("smf_o", "SMF", "spec.objectRef", OBJECT_REF_SCHEMA, neighbors=["smf_l", "smf_a"])
    standalone = _crd_chunk("solo", "AMF", "spec.custom", {"type": "string"}, neighbors=[])

    result = deduplicate_k8s_schemas([prose, upf_rep, upf_aff, upf_obj, smf_lim, smf_aff, smf_obj, standalone], mode="per-source")

    # 2 affinity + 2 objectRef collapsed into 1 affinity + 1 objectRef (total 8 -> 6 chunks)
    assert len(result) == 6
    aff_chunks = [c for c in result if c.metadata.get("shared_k8s_type") == "core.v1.Affinity"]
    obj_chunks = [c for c in result if c.metadata.get("shared_k8s_type") == "core.v1.ObjectReference"]
    assert len(aff_chunks) == 1
    assert len(obj_chunks) == 1
    assert aff_chunks[0].metadata["crd_kind"] == "Affinity"
    assert aff_chunks[0].metadata["breadcrumb_path"] == "k8s.core.v1.Affinity"
    assert aff_chunks[0].metadata["logical_parent"] == "k8s.core.v1"
    assert aff_chunks[0].metadata["referenced_by_crds"] == ["SMF", "UPF"]

    # Every neighbor_chunk reference points to an existing chunk (no dangling IDs)
    all_ids = {c.chunk_id for c in result}
    for c in result:
        if c.chunk_type == "crd_definition":
            for nid in c.metadata["neighbor_chunks"]:
                assert nid in all_ids
    assert aff_chunks[0].chunk_id in upf_rep.metadata["neighbor_chunks"]
    assert aff_chunks[0].chunk_id in smf_lim.metadata["neighbor_chunks"]


def test_dedup_per_source_vs_global_isolation():
    c_a1 = _crd_chunk("a1", "UPF", "spec.affinity", AFFINITY_SCHEMA, source_name="src-a")
    c_a2 = _crd_chunk("a2", "SMF", "spec.affinity", AFFINITY_SCHEMA, source_name="src-a")
    c_b1 = _crd_chunk("b1", "AMF", "spec.affinity", AFFINITY_SCHEMA, source_name="src-b")
    c_b2 = _crd_chunk("b2", "AUSF", "spec.affinity", AFFINITY_SCHEMA, source_name="src-b")

    per_src = deduplicate_k8s_schemas([c_a1, c_a2, c_b1, c_b2], mode="per-source")
    assert len(per_src) == 2
    assert {c.source_name: c.metadata["referenced_by_crds"] for c in per_src} == {
        "src-a": ["SMF", "UPF"],
        "src-b": ["AMF", "AUSF"],
    }

    glob = deduplicate_k8s_schemas([c_a1, c_a2, c_b1, c_b2], mode="global")
    assert len(glob) == 1
    assert glob[0].metadata["referenced_by_crds"] == ["AMF", "AUSF", "SMF", "UPF"]


def test_dedup_distinct_schema_variants_get_distinct_breadcrumbs():
    v1_schema = dict(MATCH_LABELS_SCHEMA, description="v1 matchLabels")
    v2_schema = dict(MATCH_LABELS_SCHEMA, description="v2 matchLabels")
    chunks = [
        _crd_chunk("a1", "A", "spec.matchLabels", v1_schema, source_url=None),
        _crd_chunk("a2", "B", "spec.matchLabels", v1_schema, source_url=None),
        _crd_chunk("b1", "C", "spec.matchLabels", v2_schema, source_url=None),
        _crd_chunk("b2", "D", "spec.matchLabels", v2_schema, source_url=None),
    ]
    result = deduplicate_k8s_schemas(chunks, mode="global")
    assert len(result) == 2
    breadcrumbs = [c.metadata["breadcrumb_path"] for c in result]
    assert len(set(breadcrumbs)) == 2
    assert all(b.startswith("k8s.meta.v1.LabelSelector.matchLabels#") for b in breadcrumbs)
    assert all("source_url" not in c.metadata for c in result)


def test_chunker_main_runs_k8s_dedup_end_to_end(tmp_path, monkeypatch):
    def _crd_yaml(kind: str, field_name: str) -> str:
        return yaml.safe_dump({
            "apiVersion": "apiextensions.k8s.io/v1",
            "kind": "CustomResourceDefinition",
            "metadata": {"name": f"{kind.lower()}s.cennso.io"},
            "spec": {
                "group": "cennso.io",
                "names": {"kind": kind, "plural": f"{kind.lower()}s"},
                "versions": [{
                    "name": "v1",
                    "schema": {
                        "openAPIV3Schema": {
                            "type": "object",
                            "properties": {
                                "spec": {
                                    "type": "object",
                                    "properties": {
                                        field_name: {"type": "integer"},
                                        "affinity": AFFINITY_SCHEMA,
                                    },
                                }
                            },
                        }
                    },
                }],
            },
        })

    llms_dir = tmp_path / "llmstxt"
    llms_dir.mkdir()
    (llms_dir / "llms-full.txt").write_text(
        f"# UPF\n\n```yaml\n{_crd_yaml('UPF', 'replicas')}```\n\n"
        f"<!-- opencrane:page -->\n\n"
        f"# SMF\n\n```yaml\n{_crd_yaml('SMF', 'sessions')}```\n",
        encoding="utf-8",
    )
    (llms_dir / "llms.txt").write_text(
        "# Docs\n## cennso\n"
        "- [UPF](https://docs.example.com/upf)\n"
        "- [SMF](https://docs.example.com/smf)\n",
        encoding="utf-8",
    )
    out = tmp_path / "chunks.json"
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("YAML_DEDUP_K8S_SCHEMAS", raising=False)
    chunker_main(llmstxt_dir=llms_dir, chunks_file=out)

    chunks = json.loads(out.read_text())
    crd_chunks = [c for c in chunks if c["chunk_type"] == "crd_definition"]
    assert len(crd_chunks) == 3  # UPF.replicas, SMF.sessions, 1 canonical Affinity
    shared = [c for c in crd_chunks if c["metadata"].get("shared_k8s_type") == "core.v1.Affinity"]
    assert len(shared) == 1
    assert shared[0]["metadata"]["referenced_by_crds"] == ["SMF", "UPF"]
