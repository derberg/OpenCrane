# get_section Code Block Fixtures

Golden files for the text that the `get_section` MCP tool returns for a page
whose sections hold fenced code blocks.

Test: `tests/unit/mcp/test_get_section_code_output_golden.py`

## Input

`page.md` is the page as an author wrote it. Compare the expected output with
it to check that `get_section` returns each code block in its place.

`chunks.json` holds the chunks that `opencrane chunk` makes from `page.md`, as
they sit in Milvus. The chunk IDs are renamed to readable names
(`kubeconfig`, `kubeconfig-code`), and every chunk has the `source_name`
`agent-docs` and the `source_file` `agent/install.md`. The test builds Milvus
rows from them the same way as the test in `get_section_output`.

| Chunks | Section | Purpose |
|---|---|---|
| `page-intro` | Install the agent | Page title and intro |
| `kubeconfig`, `kubeconfig-2` | Set the kubeconfig | Prose of the section, split around its code block |
| `kubeconfig-code` | Set the kubeconfig | Code block with a lead-in sentence |
| `version`, `version-2` | Check the version | Sub-section prose, split around its code block |
| `version-code` | Check the version | Code block of the sub-section |
| `remove` | Remove the agent | Next section |

## Expected output

| File | Renders |
|---|---|
| `expected/get_section_kubeconfig.txt` | `get_section(chunk_id="kubeconfig")` |
| `expected/get_section_kubeconfig_with_subsections.txt` | `get_section(chunk_id="kubeconfig", include_subsections=true)` |
| `expected/get_section_from_code_block.txt` | `get_section(chunk_id="version-code")`, a code snippet chunk ID |

## Regenerate

After a change to the output format, rewrite the expected files and review
their diff before you commit:

```bash
REGEN=1 ./pytest.sh tests/unit/mcp/test_get_section_code_output_golden.py --no-cov -v
```

After a change to the chunker, chunk `page.md` again, rename the IDs as
described in [Input](#input), and replace `chunks.json`.
