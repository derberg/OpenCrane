"""Pages that start with YAML front matter keep their text."""

from opencrane.rag.services.file_processor import FileProcessor
from opencrane.rag.services.llms_index import IndexEntry, LlmsIndex, render_llms_txt

FRONT_MATTER = '---\ntitle: "Using"\nweight: 180\n---'


def _chunk(tmp_path, text, index=None):
    path = tmp_path / "llms-full.txt"
    path.write_text(text, encoding="utf-8")
    return FileProcessor().process_file(path, index=index)


def test_page_with_front_matter_keeps_its_prose(tmp_path):
    text = f"{FRONT_MATTER}\n\nOnly text with several words follows here."

    chunks = _chunk(tmp_path, f"{text}\n")

    assert [(c.chunk_type, c.content) for c in chunks] == [("prose", text)]


def test_indexed_page_with_front_matter_keeps_its_prose_and_url(tmp_path):
    entries = [IndexEntry("docs", "Using", "https://x.io/using")]
    index = LlmsIndex.parse(render_llms_txt("Docs", [("docs", entries)]))
    text = f"{FRONT_MATTER}\n\n# Using\n\nThe text of the page has several words.\n"
    # The page separator keeps the front matter and the heading on one page.
    other = "# Other\n\nAnother page with several words.\n"
    chunks = _chunk(tmp_path, f"{text}\n\n<!-- opencrane:page -->\n\n{other}", index)

    assert [(c.chunk_type, c.content, c.metadata.get("source_url")) for c in chunks] == [
        ("prose", FRONT_MATTER, "https://x.io/using"),
        ("prose", "# Using\n\nThe text of the page has several words.", "https://x.io/using"),
        ("prose", "# Other\n\nAnother page with several words.", None),
    ]


def test_unfenced_yaml_documents_stay_yaml(tmp_path):
    chunks = _chunk(tmp_path, "---\napiVersion: v1\nkind: A\n---\napiVersion: v1\nkind: B\n")

    assert [(c.chunk_type, c.content) for c in chunks] == [
        ("yaml_content", "apiVersion: v1\nkind: A"),
        ("yaml_content", "apiVersion: v1\nkind: B"),
    ]


def test_page_with_front_matter_keeps_its_list(tmp_path):
    chunks = _chunk(tmp_path, f"{FRONT_MATTER}\n\n# Using\n\n- Restart the gateway first.\n- Then check the logs.\n")

    assert [(c.chunk_type, c.content) for c in chunks] == [
        ("prose", FRONT_MATTER),
        ("list_item", "# Using\nRestart the gateway first."),
        ("list_item", "# Using\nThen check the logs."),
    ]


def test_fenced_yaml_with_a_text_document_stays_yaml(tmp_path):
    chunks = _chunk(tmp_path, "# T\n\n```yaml\na: 1\nb: 2\n---\nplain words\n```\n")

    assert ("yaml_content", "a: 1\nb: 2") in [(c.chunk_type, c.content) for c in chunks]
