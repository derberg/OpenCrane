"""Tests for PROSE_MIN_CHUNK_TOKENS, full-stop lead-ins, YAML captions, and lead-in absorption."""

from pathlib import Path
from unittest.mock import Mock

import pytest

from opencrane.config import OpenCraneConfig
from opencrane.mcp import server
from opencrane.rag.services.base_strategy import ProcessingStrategy
from opencrane.rag.services.file_processor import FileProcessor
from opencrane.rag.services.list_chunker import ListChunkingStrategy
from opencrane.rag.services.prose_chunker import ProseChunkingStrategy
from opencrane.rag.services.utils.markdown_structure import (
    is_heading_and_lead_in_only,
    is_lead_in_only,
    lead_in_line,
)
from opencrane.shared.config import Config
from opencrane.shared.models.chunk import register_metadata_keys

URL = "https://github.com/org/repo/blob/main/a.md"


@pytest.fixture(autouse=True)
def _reset_registry():
    yield
    register_metadata_keys({})


def _prose_node(text: str, source_url: str | None = None):
    node = Mock(spec=[])
    node.node_type = "text"
    node.source_url = source_url
    node.text = text
    return node


def _chunks(tmp_path: Path, body: str, config=None):
    f = tmp_path / "llms-full.txt"
    f.write_text(f"### {URL}\n\n# Page\n\n## Install\n\n{body}\n", encoding="utf-8")
    return FileProcessor(config).process_file(f)


# --- Config --------------------------------------------------------------------


def test_config_prose_min_chunk_tokens_and_k8s_dedup_defaults(monkeypatch):
    monkeypatch.delenv("PROSE_MIN_CHUNK_TOKENS", raising=False)
    monkeypatch.delenv("YAML_DEDUP_K8S_SCHEMAS", raising=False)
    cfg = Config()
    assert cfg.prose_min_chunk_tokens == 0
    assert cfg.yaml_dedup_k8s_schemas == "per-source"


@pytest.mark.parametrize(
    "raw, expected",
    [
        ("false", "off"),
        ("off", "off"),
        ("0", "off"),
        ("per-source", "per-source"),
        ("per_source", "per-source"),
        ("true", "global"),
        ("global", "global"),
        ("1", "global"),
    ],
)
def test_config_k8s_dedup_modes(monkeypatch, raw, expected):
    monkeypatch.setenv("YAML_DEDUP_K8S_SCHEMAS", raw)
    assert Config().yaml_dedup_k8s_schemas == expected


def test_config_k8s_dedup_invalid_value(monkeypatch):
    monkeypatch.setenv("YAML_DEDUP_K8S_SCHEMAS", "bogus")
    with pytest.raises(ValueError, match="YAML_DEDUP_K8S_SCHEMAS"):
        Config()


# --- Full-stop lead-in detection -----------------------------------------------


@pytest.mark.parametrize(
    "text, expected",
    [
        ("Prerequisites:", "Prerequisites:"),
        ("The following prerequisites are required.", "The following prerequisites are required."),
        ("Complete the following steps.", "Complete the following steps."),
        ("The options are shown below.", "The options are shown below."),
        ("See the example below.", "See the example below."),
        ("The tool is fast and small.", None),
        ("No trailing punctuation", None),
        ("## The following section.", None),
    ],
)
def test_lead_in_line_colon_and_full_stop(text, expected):
    assert lead_in_line(text) == expected


def test_lead_in_only_and_heading_and_lead_in_only():
    assert is_lead_in_only("See the configuration example:") is True
    assert is_lead_in_only("The following options apply.") is True
    assert is_lead_in_only("## Heading\n\nSee the example:") is False
    assert is_lead_in_only("Sentence one.\n\nSee the example:") is False
    assert is_lead_in_only("Plain sentence.") is False

    assert is_heading_and_lead_in_only("## Example\n\nSee the example:") is True
    assert is_heading_and_lead_in_only("# A\n\n## B\n\nThe following items apply.") is True
    assert is_heading_and_lead_in_only("See the example:") is False
    assert is_heading_and_lead_in_only("## Example\n\nBody.\n\nSee the example:") is False
    assert is_heading_and_lead_in_only("## Example\n\n### Sub") is False


def test_list_items_carry_full_stop_lead_in(tmp_path):
    chunks = _chunks(tmp_path, "The following prerequisites are required.\n\n- python3\n- pyyaml")
    items = [c for c in chunks if c.chunk_type == "list_item"]
    assert [c.content for c in items] == [
        "# Page > Install\nThe following prerequisites are required.\npython3",
        "# Page > Install\nThe following prerequisites are required.\npyyaml",
    ]
    assert all(c.metadata["list_caption"] == "The following prerequisites are required." for c in items)


# --- YAML captions & reading order ---------------------------------------------


def test_yaml_chunk_carries_breadcrumb_and_caption(tmp_path):
    body = "See the configuration example:\n\n```yaml\napiVersion: example.com/v1\nkind: App\nmetadata:\n  name: demo\n```"
    chunks = _chunks(tmp_path, body)
    yaml_chunks = [c for c in chunks if c.chunk_type == "yaml_content"]
    assert len(yaml_chunks) == 1
    assert yaml_chunks[0].metadata["yaml_caption"] == "See the configuration example:"
    assert yaml_chunks[0].metadata["breadcrumb_path"] == "Page > Install"
    assert yaml_chunks[0].content.startswith("# Page > Install\nSee the configuration example:\n\n```yaml\n")


def test_small_file_yaml_extraction_preserves_order_and_lead_in(tmp_path):
    f = tmp_path / "doc.md"
    f.write_text(
        "# Config\n\nSee the configuration example:\n\n"
        "```yaml\nfoo: bar\nbaz: qux\n```\n\n"
        "Apply this file to the cluster.\n",
        encoding="utf-8",
    )
    chunks = FileProcessor().process_file(f)
    types = [c.chunk_type for c in chunks]
    assert types == ["prose", "yaml_content", "prose"]
    assert chunks[1].metadata["yaml_caption"] == "See the configuration example:"
    assert chunks[1].metadata["breadcrumb_path"] == "Config"


def test_code_block_text_for_yaml_caption_and_hidden_heading():
    chunk = {
        "chunk_type": "yaml_content",
        "content": "# Page > Example\nSee the example:\n\n```yaml\nfoo: bar\n```",
        "metadata": {"breadcrumb_path": "Page > Example", "yaml_caption": "See the example:"},
    }
    assert server._code_block_text(chunk, {"Page", "Example"}) == "```yaml\nfoo: bar\n```"
    assert server._code_block_text(chunk, {"Page"}) == "Location: Page > Example\n```yaml\nfoo: bar\n```"
    # Fallback when a chunk has yaml_caption metadata without fenced header
    raw_chunk = {
        "chunk_type": "yaml_content",
        "content": "foo: bar\n",
        "metadata": {"yaml_caption": "See the example:"},
    }
    assert server._code_block_text(raw_chunk, {"Page"}) == "```yaml\nfoo: bar\n```"


# --- PROSE_MIN_CHUNK_TOKENS on prose chunks ------------------------------------


def test_prose_min_chunk_tokens_merges_small_sections(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "40")
    text = (
        "## 1.4.0\n\nNotes: Backwards compatible: `yes`.\n\n"
        "## 1.3.0\n\nNotes: Backwards compatible: `yes`.\n\n"
        "## 1.2.0\n\nNotes: Backwards compatible: `yes`.\n\n"
        "## 1.1.0\n\nNotes: Backwards compatible: `yes`."
    )
    chunks = ProseChunkingStrategy().process(_prose_node(text), Path("changelog.md"))
    assert len(chunks) == 1
    for ver in ("## 1.4.0", "## 1.3.0", "## 1.2.0", "## 1.1.0"):
        assert ver in chunks[0].content


def test_prose_min_chunk_tokens_tail_merges_backward(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "30")
    long_body = " ".join(f"word{i}" for i in range(40))
    text = f"## First\n\n{long_body}.\n\n## Tiny tail\n\nShort trailing note here."
    chunks = ProseChunkingStrategy().process(_prose_node(text), Path("doc.md"))
    assert len(chunks) == 1
    assert "## First" in chunks[0].content
    assert "## Tiny tail" in chunks[0].content


def test_prose_min_chunk_tokens_never_crosses_h1_or_source_url(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "50")
    text = (
        "# Page One\n\nShort content on page one.\n\n"
        "# Page Two\n\nShort content on page two."
    )
    chunks = ProseChunkingStrategy().process(_prose_node(text), Path("doc.md"))
    assert len(chunks) == 2

    url_text = (
        "## https://github.com/org/repo/a.md Section A\n\nShort content for A.\n\n"
        "## https://github.com/org/repo/b.md Section B\n\nShort content for B."
    )
    url_chunks = ProseChunkingStrategy().process(_prose_node(url_text), Path("doc.md"))
    assert len(url_chunks) == 2


def test_prose_min_chunk_tokens_respects_max_chunk_tokens(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "40")
    monkeypatch.setenv("PROSE_MAX_CHUNK_TOKENS", "30")
    text = (
        "## Section A\n\n" + " ".join(f"word{i}" for i in range(10)) + "\n\n"
        "## Section B\n\n" + " ".join(f"term{i}" for i in range(10))
    )
    chunks = ProseChunkingStrategy().process(_prose_node(text), Path("doc.md"))
    assert len(chunks) == 2

    # When the combined text fits within max_tokens, merging succeeds.
    monkeypatch.setenv("PROSE_MAX_CHUNK_TOKENS", "80")
    merged = ProseChunkingStrategy().process(_prose_node(text), Path("doc.md"))
    assert len(merged) == 1


def test_prose_join_chunk_text_deduplicates_repeated_heading():
    joined = ProseChunkingStrategy._join_chunk_text(
        "## Big\n\nFirst part.", "## Big\n\nSecond part."
    )
    assert joined == "## Big\n\nFirst part.\n\nSecond part."
    assert ProseChunkingStrategy._join_chunk_text("## Big\n\nFirst part.", "## Big") == "## Big\n\nFirst part."


# --- Standalone lead-in absorption with PROSE_MIN_CHUNK_TOKENS -----------------


def test_lead_in_before_yaml_and_code_absorbed_when_min_tokens_set(tmp_path, monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "30")
    body = (
        "Configure the cluster with enough explanation to exceed thirty tokens "
        "so this introductory paragraph stays as its own prose chunk for search.\n\n"
        "```bash\nkubectl get nodes\n```\n\n"
        "See the configuration example:\n\n"
        "```yaml\napiVersion: example.com/v1\nkind: App\nmetadata:\n  name: demo\n```\n\n"
        "### Quick check\n\n"
        "Run this command:\n\n"
        "```bash\nkubectl get pods\n```"
    )
    chunks = _chunks(tmp_path, body)
    prose_contents = [c.content for c in chunks if c.chunk_type == "prose"]
    assert not any(c.strip() == "See the configuration example:" for c in prose_contents)
    assert not any("Run this command:" in c for c in prose_contents)
    yaml_chunk = next(c for c in chunks if c.chunk_type == "yaml_content")
    assert yaml_chunk.metadata["yaml_caption"] == "See the configuration example:"
    code_chunks = [c for c in chunks if c.chunk_type == "code_snippet"]
    assert code_chunks[-1].metadata["code_caption"] == "Run this command:"
    assert "### Quick check" in code_chunks[-1]._preceding_headings


class _PanelOwner(ProcessingStrategy):
    block_tags = ("Panel",)

    def can_process(self, node) -> bool:
        return False

    def process(self, node, source_file: Path):
        return []


class _PanelConfig(OpenCraneConfig):
    chunking_strategies = [_PanelOwner(), *OpenCraneConfig.chunking_strategies]


def test_code_strategy_mixed_node_absorbs_lead_in_when_min_tokens_set(tmp_path, monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "30")
    body = (
        "<Panel>\n\n"
        "```bash\necho init\n```\n\n"
        "Check the status:\n\n"
        "```bash\nkubectl get jobs\n```\n\n"
        "</Panel>"
    )
    chunks = _chunks(tmp_path, body, _PanelConfig())
    assert not any(c.chunk_type == "prose" and "Check the status:" in c.content for c in chunks)
    code_chunks = [c for c in chunks if c.chunk_type == "code_snippet"]
    assert len(code_chunks) == 2
    assert code_chunks[1].metadata["code_caption"] == "Check the status:"


# --- List sub-item folding & small sibling merging -----------------------------


def test_list_folds_small_sub_items_and_absorbs_lead_in(tmp_path, monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "40")
    body = (
        "Follow these steps to deploy UPF in HA mode:\n\n"
        "1. Configure UPF in high availability mode:\n"
        "   - Set `replicaCount: 2`\n"
        "   - Enable pod anti-affinity\n"
        "     - Use preferred topology spread\n"
        "2. Apply the Helm chart and verify all pods become ready in the target namespace.\n"
    )
    chunks = _chunks(tmp_path, body)
    # The heading + lead-in prose chunk is below 40 tokens, so it is absorbed.
    assert [c.chunk_type for c in chunks] == ["list_item"]
    item = chunks[0]
    assert "Set `replicaCount: 2`" in item.content
    assert "Use preferred topology spread" in item.content
    assert item.metadata["list_caption"] == "Follow these steps to deploy UPF in HA mode:"
    assert item.metadata["depth"] == 0
    assert item.metadata["total_siblings"] == 1


def test_list_merges_small_changelog_siblings_and_recomputes_metadata(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "35")
    text = (
        "## 1.4.0\n\n"
        "- Added feature alpha.\n"
        "- Fixed bug beta.\n"
        "- Updated dependency gamma.\n"
        "- Notes: Backwards compatible: `yes`.\n"
    )
    node = _prose_node(text)
    chunks = ListChunkingStrategy().process(node, Path("changelog.md"))
    items = [c for c in chunks if c.chunk_type == "list_item"]
    assert len(items) == 1
    assert "Added feature alpha." in items[0].content
    assert "Notes: Backwards compatible: `yes`." in items[0].content
    assert items[0].metadata["position"] == 1
    assert items[0].metadata["total_siblings"] == 1
    assert items[0].metadata["sibling_ids"] == []


def test_list_tail_sibling_merges_backward_and_respects_max_tokens(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "30")
    monkeypatch.setenv("PROSE_MAX_CHUNK_TOKENS", "60")
    long_item = "Configure " + " ".join(f"setting{i}" for i in range(25))
    text = (
        "## Settings\n\n"
        f"- {long_item}\n"
        "- Short option A.\n"
        "- Short option B.\n"
        "- Tiny tail.\n"
    )
    chunks = ListChunkingStrategy().process(_prose_node(text), Path("doc.md"))
    items = [c for c in chunks if c.chunk_type == "list_item"]
    assert len(items) == 2
    assert items[0].metadata["position"] == 1
    assert items[1].metadata["position"] == 2
    assert items[0].metadata["total_siblings"] == 2
    assert items[0].metadata["sibling_ids"] == [items[1].chunk_id]
    assert "Tiny tail." in items[1].content


def test_list_does_not_fold_when_exceeding_max_tokens_or_all_children_large(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "30")
    monkeypatch.setenv("PROSE_MAX_CHUNK_TOKENS", "25")
    text = (
        "## Steps\n\n"
        "1. Configure the main deployment parameters with full validation.\n"
        "   - Set replicaCount to two.\n"
        "   - Set anti-affinity rules.\n"
    )
    chunks = ListChunkingStrategy().process(_prose_node(text), Path("doc.md"))
    items = [c for c in chunks if c.chunk_type == "list_item"]
    # Folded subtree exceeds max_tokens=25, so parent stays separate from children
    assert any(c.metadata["depth"] == 1 for c in items)

    # When all children are already >= min_tokens, do not fold
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "10")
    monkeypatch.setenv("PROSE_MAX_CHUNK_TOKENS", "0")
    big_child = "Detailed child step " + " ".join(f"detail{i}" for i in range(15))
    text2 = f"## Steps\n\n1. Parent step.\n   - {big_child}\n"
    chunks2 = ListChunkingStrategy().process(_prose_node(text2), Path("doc.md"))
    items2 = [c for c in chunks2 if c.chunk_type == "list_item"]
    assert len(items2) == 2
    assert items2[1].metadata["depth"] == 1


def test_list_has_small_descendant_nested_deep(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "30")
    continuation = " ".join(f"detail{i}" for i in range(25))
    text = (
        "## Deep\n\n"
        "1. Parent step.\n"
        "   - Middle item\n"
        f"     {continuation}\n"
        "     - tiny leaf\n"
    )
    chunks = ListChunkingStrategy().process(_prose_node(text), Path("doc.md"))
    items = [c for c in chunks if c.chunk_type == "list_item"]
    assert len(items) == 1
    assert "tiny leaf" in items[0].content


def test_list_backward_tail_merge_with_large_first_item(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "20")
    monkeypatch.setenv("PROSE_MAX_CHUNK_TOKENS", "100")
    first = "First detailed item " + " ".join(f"word{i}" for i in range(20))
    text = f"## List\n\n- {first}\n- Tiny tail.\n"
    chunks = ListChunkingStrategy().process(_prose_node(text), Path("doc.md"))
    items = [c for c in chunks if c.chunk_type == "list_item"]
    assert len(items) == 1
    assert "Tiny tail." in items[0].content


def test_list_single_item_with_min_tokens(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "30")
    chunks = ListChunkingStrategy().process(_prose_node("## One\n\n- solo\n"), Path("doc.md"))
    items = [c for c in chunks if c.chunk_type == "list_item"]
    assert len(items) == 1


def test_list_standalone_lead_in_only_absorbed(monkeypatch):
    monkeypatch.setenv("PROSE_MIN_CHUNK_TOKENS", "30")
    text = (
        "## Section\n\n"
        "- item one with enough words to fill out the first list chunk nicely here\n\n"
        "See the next items:\n\n"
        "- item two with enough words to fill out the second list chunk nicely here\n"
    )
    chunks = ListChunkingStrategy().process(_prose_node(text), Path("doc.md"))
    assert all(c.chunk_type == "list_item" for c in chunks)
    assert chunks[1].metadata["list_caption"] == "See the next items:"
