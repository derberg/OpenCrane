"""Code fences shown inside other fenced blocks, and where a fence closes."""

import pytest

from opencrane.config import OpenCraneConfig
from opencrane.fences import inline_file
from opencrane.rag.generate_llms_txt import _synthesize_entries_from_full, process_fence_blocks
from opencrane.rag.services.file_processor import FileProcessor
from opencrane.rag.services.llms_index import IndexEntry, LlmsIndex, render_llms_txt
from opencrane.rag.services.utils.markdown_structure import fence_roles

CRD = """\
apiVersion: apiextensions.k8s.io/v1
kind: CustomResourceDefinition
spec:
  group: x.io
  names: {kind: Foo}
  versions:
  - name: v1
    schema:
      openAPIV3Schema:
        properties:
          spec:
            properties:
              a:
                description: |
                  Example:

                  ```
                  a: 1
                  ```
                type: string
              b:
                type: integer
"""


@pytest.fixture
def chunk(tmp_path):
    """Chunk Markdown text and return ``(chunk_type, content)`` pairs."""

    def _chunk(text):
        path = tmp_path / "llms-full.txt"
        path.write_text(text, encoding="utf-8")
        return [(c.chunk_type, c.content) for c in FileProcessor().process_file(path)]

    return _chunk


@pytest.mark.parametrize("fence", ["```", "````", "~~~"])
@pytest.mark.parametrize("marker", ["", "### https://x.io/foo.md\n\n"])
def test_crd_with_a_fenced_example_in_a_description_stays_whole(chunk, fence, marker):
    chunks = chunk(f"# Foo\n\n{marker}{fence}yaml\n{CRD}{fence}\n\nAfter.\n")

    assert [c for c in chunks if c[0] == "crd_definition"] == [
        ("crd_definition", {"description": "Example:\n\n```\na: 1\n```\n", "type": "string"}),
        ("crd_definition", {"type": "integer"}),
    ]
    assert not [c for c in chunks if c[0] == "code_snippet"]


def test_indented_block_in_a_list_item_keeps_its_nested_fence(chunk):
    block = (
        "    ```yaml\n    d: |\n        x\n\n        ```\n        a\n        ```\n"
        "    t: 1\n    ```"
    )

    chunks = chunk(f"# T\n\n1. Step one:\n\n{block}\n\n2. Step two\n")

    assert chunks == [
        ("list_item", f"# T\n1. Step one:\n\n{block}"),
        ("list_item", "# T\n2. Step two"),
    ]


def test_fence_on_a_list_marker_line_does_not_hide_the_next_yaml_block(chunk):
    chunks = chunk("# T\n\n- ```bash\n  ls\n  ```\n- two\n\n```yaml\na: 1\nb: 2\n```\n")

    assert ("yaml_content", "a: 1\nb: 2") in chunks
    assert ("list_item", "# T\n```bash\n  ls\n  ```") in chunks
    assert ("list_item", "# T\ntwo") in chunks


def test_unclosed_fence_on_a_list_marker_line_ends_with_its_item(chunk):
    chunks = chunk("# T\n\n1. a\n2. ```\n3. b\n\n## H\n\ntext here\n")

    assert chunks == [
        ("list_item", "# T\n1. a"),
        ("list_item", "# T\n2. ```"),
        ("list_item", "# T\n3. b"),
        ("prose", "## H\n\ntext here"),
    ]


def test_tilde_block_with_backtick_fences_is_one_code_chunk(chunk):
    code = "```yaml\na: 1\n```\n# no heading"

    chunks = chunk(f"# T\n\nText here:\n\n~~~md\n{code}\n~~~\n")

    # The chunk gets a longer fence, so the code cannot close it.
    assert chunks == [
        ("prose", "# T\n\nText here:"),
        ("code_snippet", f"# T\nText here:\n\n````md\n{code}\n````"),
    ]


def test_hash_line_after_a_nested_fence_does_not_start_a_page(tmp_path):
    text = (
        "# One\n\nFirst page.\n\n"
        "```yaml\nd: |\n    ```\n    x\n    ```\n# a comment\nt: 1\n```\n\n"
        "# Two\n\nSecond page.\n"
    )
    entries = _synthesize_entries_from_full("docs", text, "https://x.io")
    assert [e.title for e in entries] == ["One", "Two"]

    path = tmp_path / "llms-full.txt"
    path.write_text(text, encoding="utf-8")
    pages = [IndexEntry("docs", t, f"https://x.io/{t}") for t in ("One", "Two")]
    (tmp_path / "llms.txt").write_text(render_llms_txt("Docs", [("docs", pages)]), encoding="utf-8")
    index = LlmsIndex.parse((tmp_path / "llms.txt").read_text(encoding="utf-8"))
    chunks = FileProcessor().process_file(path, index=index)

    urls = {c.chunk_type + ":" + str(c.content).split("\n")[0]: c.metadata["source_url"] for c in chunks}
    assert urls == {
        "prose:# One": "https://x.io/One",
        "yaml_content:d: |": "https://x.io/One",
        "prose:# Two": "https://x.io/Two",
    }


@pytest.mark.parametrize("label", ["", "json"])
def test_inlined_file_with_a_fenced_example_does_not_hide_the_text_after_it(chunk, tmp_path, label):
    schema = f"title: X\ndescription: |\n  Example:\n\n  ```{label}\n  {{}}\n  ```\ntype: object"
    (tmp_path / "schema.yaml").write_text(schema, encoding="utf-8")
    inlined = inline_file("schema.yaml", tmp_path / "page.md", tmp_path, "project")

    chunks = chunk(f"# T\n\n{inlined}\n## After\n\nSome prose here.\n\n- one\n")

    assert chunks == [
        ("yaml_content", schema),
        ("prose", "## After\n\nSome prose here."),
        ("list_item", "# T > After\none"),
    ]


@pytest.mark.parametrize("fence", ["```", "````"])
def test_file_inlined_from_a_longer_fence_does_not_hide_the_text_after_it(chunk, tmp_path, fence):
    (tmp_path / "schema.yaml").write_text("a: 1\nb: 2\n", encoding="utf-8")
    page = f"# T\n\n{fence}crd\nschema.yaml\n{fence}\n\n## After\n\nSome prose here.\n"

    text = process_fence_blocks(
        page, tmp_path / "page.md", tmp_path, "project", fence_types=OpenCraneConfig().fence_types
    )

    assert chunk(text) == [
        ("yaml_content", "a: 1\nb: 2"),
        ("prose", "## After\n\nSome prose here."),
    ]


@pytest.mark.parametrize("indent", ["    ", "\t"], ids=["4 spaces", "tab"])
def test_details_block_that_starts_with_an_indented_fence_keeps_its_text(chunk, indent):
    chunks = chunk(
        "# T\n\n<details>\n<summary>Show</summary>\n\n"
        f"{indent}```bash\n{indent}ls\n{indent}```\n\n"
        "Then check the output.\n\n- one\n\n</details>\n"
    )

    assert chunks == [
        ("code_snippet", "# T > Show\n\n```bash\nls\n```"),
        ("prose", "Then check the output."),
        ("list_item", "# T > Show\none"),
    ]


def test_indented_fence_after_a_table_in_a_list_item_keeps_the_next_items(chunk):
    chunks = chunk(
        "# T\n\n1.  Set the ports:\n\n"
        "    | Port | Use |\n    |------|-----|\n    | 80 | http |\n\n"
        "    ```bash\n    ls\n    ```\n\n"
        "2.  Check the pods.\n3.  Open the page.\n"
    )

    assert [content for kind, content in chunks if kind == "list_item"] == [
        "# T\n1. Set the ports:",
        "# T\n2. Check the pods.",
        "# T\n3. Open the page.",
    ]


def test_unclosed_fence_on_a_list_marker_line_gives_a_code_chunk(chunk):
    chunks = chunk("# T\n\n- ```bash\n  ls\n\nText after the list.\n\n```sh\npwd\n```\n")

    assert chunks == [
        ("code_snippet", "# T\n\n```bash\nls\n```"),
        ("prose", "Text after the list."),
        ("code_snippet", "# T\n\n```sh\npwd\n```"),
    ]


@pytest.mark.parametrize(
    "lines, roles",
    [
        (["```", "~~~", "```"], ["open", "code", "close"]),
        (["````", "```", "`````"], ["open", "code", "close"]),
        (["```", "   ```"], ["open", "close"]),
        (["```", "    ```", "```"], ["open", "code", "close"]),
        (["    ```", "```"], ["open", "close"]),
        (["```", "\t```", "```"], ["open", "code", "close"]),
        (["```", "```yaml", "```"], ["open", "code", "close"]),
        (["```code``` text", "text"], [None, None]),
        (["- ```", "", "  x", "text"], ["open", "code", "code", None]),
        (["- ```", "```sh", "x", "```"], ["open", "open", "code", "close"]),
    ],
    ids=[
        "other character", "shorter run", "indent 3", "indent 4", "smaller indent",
        "tab indent", "text after the run", "inline code", "end of list item",
        "new fence after list item",
    ],
)
def test_fence_roles(lines, roles):
    assert fence_roles(lines) == roles
