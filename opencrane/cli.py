"""OpenCrane CLI entry point."""

import re
import sys
import click


# ── CLI output helpers ──────────────────────────────────────────────────────
def _step(msg: str) -> None:
    """Print a pipeline step (bold cyan)."""
    click.secho(msg, fg="cyan", bold=True)

def _success(msg: str) -> None:
    """Print a success message (green)."""
    click.secho(msg, fg="green")

def _warn(msg: str) -> None:
    """Print a warning (yellow)."""
    click.secho(msg, fg="yellow")

def _error(msg: str) -> None:
    """Print an error (red, to stderr)."""
    click.secho(msg, fg="red", err=True)

def _info(msg: str, **kwargs) -> None:
    """Print informational text (dim)."""
    click.secho(msg, dim=True, **kwargs)

def _hint(msg: str) -> None:
    """Print a hint/command the user should run (bright white)."""
    click.secho(msg, fg="bright_white")


def _read_config_yaml() -> dict:
    """Parse ``.opencrane/config.yaml`` into a dict; ``{}`` if missing/unreadable."""
    from pathlib import Path

    config_yaml = Path(".opencrane/config.yaml")
    if not config_yaml.exists():
        return {}
    import yaml

    try:
        return yaml.safe_load(config_yaml.read_text(encoding="utf-8")) or {}
    except Exception:
        return {}


def _apply_config_yaml_settings(cfg) -> None:
    """Apply plain-data settings from ``.opencrane/config.yaml`` onto *cfg*.

    Currently ``section_anchor_style`` and ``section_clause_pattern``, so
    anchors and clause ids can be tuned (or turned off with ``none``) from
    config.yaml without writing a Config subclass. A missing file/key leaves
    the class default in place.
    """
    data = _read_config_yaml()
    style = data.get("section_anchor_style")
    if style is not None:
        cfg.section_anchor_style = str(style)
    clause_pattern = data.get("section_clause_pattern")
    if clause_pattern is not None:
        cfg.section_clause_pattern = str(clause_pattern)


def load_config(config_arg: str | None):
    """Load an ``OpenCraneConfig`` instance and apply config.yaml settings.

    The config class is resolved by :func:`_resolve_config`; plain-data settings
    from ``.opencrane/config.yaml`` (e.g. ``section_anchor_style``) are then
    layered on so they apply regardless of how the class was loaded.
    """
    cfg = _resolve_config(config_arg)
    _apply_config_yaml_settings(cfg)
    return cfg


def _resolve_config(config_arg: str | None):
    """Resolve the OpenCraneConfig class from a module:Class string, or auto-discover from config.yaml.

    Resolution order:
    1. Explicit ``--config`` flag or ``OPENCRANE_CONFIG`` env var
    2. Auto-discovery: ``.opencrane/config.yaml`` with an ``extensions`` key
    3. Base ``OpenCraneConfig`` (no customisation)
    """
    import os
    from opencrane.config import OpenCraneConfig

    if config_arg is None:
        config_arg = os.environ.get("OPENCRANE_CONFIG")

    # Auto-discover extensions from .opencrane/config.yaml
    if config_arg is None:
        from pathlib import Path
        extensions = _read_config_yaml().get("extensions")
        if extensions:
            ext_path = Path(".opencrane") / extensions
            if ext_path.exists():
                import importlib.util
                opencrane_dir = str(ext_path.parent.resolve())
                if opencrane_dir not in sys.path:
                    sys.path.insert(0, opencrane_dir)
                spec = importlib.util.spec_from_file_location("_opencrane_extensions", ext_path.resolve())
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)
                return getattr(module, "Config")()
        return OpenCraneConfig()

    if ":" in config_arg:
        # Python class: "module.path:ClassName"
        module_path, class_name = config_arg.rsplit(":", 1)
        import importlib
        module = importlib.import_module(module_path)
        cls = getattr(module, class_name)
        return cls()
    else:
        # Treat as path to Python file
        from pathlib import Path
        import importlib.util
        ext_path = Path(config_arg)
        if ext_path.exists():
            opencrane_dir = str(ext_path.parent.resolve())
            if opencrane_dir not in sys.path:
                sys.path.insert(0, opencrane_dir)
            spec = importlib.util.spec_from_file_location("_opencrane_config", ext_path.resolve())
            module = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(module)
            return getattr(module, "Config")()
        return OpenCraneConfig()


def _colorize_help(text: str, is_group: bool = False) -> str:
    """Post-process Click help text to add ANSI colors."""
    import re
    lines = text.split("\n")
    result = []

    if is_group:
        result.append(
            click.style("OpenCrane", fg="cyan", bold=True)
            + click.style(" — RAG/MCP pipeline for AI-powered documentation search", dim=True)
        )
        result.append("")

    in_commands = False
    in_options = False

    for line in lines:
        # Color section headings
        if re.match(r"^(Usage|Options|Commands):", line):
            result.append(click.style(line, fg="cyan", bold=True))
            in_commands = line.startswith("Commands:")
            in_options = line.startswith("Options:")
            continue

        # Color command names in Commands section
        if in_commands and line.startswith("  "):
            m = re.match(r"^(\s{2})(\S+)(\s+)(.*)", line)
            if m:
                result.append(
                    m.group(1)
                    + click.style(m.group(2), fg="green", bold=True)
                    + m.group(3)
                    + m.group(4)
                )
                continue

        # Color option names in Options section
        if in_options and line.startswith("  "):
            m = re.match(r"^(\s{2})(--\S+(?:\s\S+)?)(.*)", line)
            if m:
                result.append(
                    m.group(1)
                    + click.style(m.group(2), fg="green")
                    + m.group(3)
                )
                continue

        # Reset section tracking on blank lines
        if not line.strip():
            in_commands = False
            in_options = False

        result.append(line)

    return "\n".join(result)


class _ColorMixin:
    """Mixin that colorizes help output."""

    def get_help(self, ctx):
        text = super().get_help(ctx)
        is_group = isinstance(self, click.Group)
        return _colorize_help(text, is_group=is_group)


class _ColorGroup(_ColorMixin, click.Group):
    pass


class _ColorCommand(_ColorMixin, click.Command):
    pass


@click.group(cls=_ColorGroup)
@click.version_option()
def main():
    """Pipeline: add → fetch → llms → chunk → embed → index → serve"""


@main.command(cls=_ColorCommand)
@click.option("--config", "config_path", default=None,
              help="Config class as module:Class, or path to a Python file defining Config")
@click.option("--org", default=None,
              help="GitHub organization name (overrides ORG_NAME env var)")
@click.option("--source", "--repo", "source", default=None,
              help="Fetch only these sources by their path key in "
                   ".opencrane/config.yaml. Accepts a single name or a "
                   "comma-separated list (e.g. --source likec4,cgw). "
                   "Overrides FETCH_REPO env var. `--repo` is kept as an "
                   "alias for backward compatibility.")
def fetch(config_path, org, source):
    """Fetch documentation from GitHub."""
    try:
        load_config(config_path)
        from opencrane.shared.config import get_config
        from opencrane.rag.fetch_docs import main as fetch_main
        config = get_config()
        if org:
            config.org_name = org
            if org not in config.auto_discovery_orgs:
                config.auto_discovery_orgs.append(org)
        if source:
            config.fetch_repo = source
        fetch_main(config=config)
    except Exception as e:
        _error(f"Error: {e}")
        sys.exit(1)


@main.command(cls=_ColorCommand)
@click.option("--config", "config_path", default=None,
              help="Config class as module:Class, or path to a Python file defining Config")
@click.option("--sources-dir", "sources_dirs", multiple=True, type=click.Path(), default=None,
              help="Source directory to process (repeatable; overrides AI_DOCS_SOURCES_DIRS)")
@click.option("--llmstxt-dir", default=None, type=click.Path(),
              help="Output directory for llms-full.txt files (overrides AI_DOCS_LLMSTXT_DIR)")
@click.option("--force", is_flag=True, default=False,
              help="Regenerate even if no git changes are detected in source directories")
def llms(config_path, sources_dirs, llmstxt_dir, force):
    """Generate llms-full.txt files."""
    try:
        from pathlib import Path
        cfg = load_config(config_path)
        from opencrane.rag.generate_llms_txt import generate_outputs
        generate_outputs(
            config=cfg,
            sources_dirs=[Path(p) for p in sources_dirs] if sources_dirs else None,
            llmstxt_dir=Path(llmstxt_dir) if llmstxt_dir else None,
            force=force,
        )
    except Exception as e:
        _error(f"Error: {e}")
        sys.exit(1)


@main.command(cls=_ColorCommand)
@click.option("--config", "config_path", default=None,
              help="Config class as module:Class, or path to a Python file defining Config")
@click.option("--llmstxt-dir", default=None, type=click.Path(),
              help="Directory containing llms-full.txt (overrides AI_DOCS_LLMSTXT_DIR)")
@click.option("--chunks-file", default=None, type=click.Path(),
              help="Output path for rag-chunks.json (overrides AI_DOCS_CHUNKS_FILE)")
@click.option("--force", is_flag=True, default=False,
              help="Accepted for CLI compatibility (chunking always regenerates)")
def chunk(config_path, llmstxt_dir, chunks_file, force):
    """Generate rag-chunks.json from documentation."""
    try:
        from pathlib import Path
        cfg = load_config(config_path)
        from opencrane.rag.chunker import main as chunk_main
        chunk_main(
            config=cfg,
            llmstxt_dir=Path(llmstxt_dir) if llmstxt_dir else None,
            chunks_file=Path(chunks_file) if chunks_file else None,
        )
    except Exception as e:
        _error(f"Error: {e}")
        sys.exit(1)


@main.command(cls=_ColorCommand)
@click.option("--config", "config_path", default=None,
              help="Config class as module:Class, or path to a Python file defining Config")
@click.option("--chunks-file", default=None, type=click.Path(),
              help="Input chunks JSON file (overrides AI_DOCS_CHUNKS_FILE)")
@click.option("--embeddings-file", default=None, type=click.Path(),
              help="Output embeddings JSON file (overrides AI_DOCS_EMBEDDINGS_FILE)")
@click.option("--force", is_flag=True, default=False,
              help="Regenerate even if chunks haven't changed since last embedding")
def embed(config_path, chunks_file, embeddings_file, force):
    """Generate embeddings from rag-chunks.json."""
    try:
        from pathlib import Path
        load_config(config_path)
        from opencrane.rag.generate_embeddings import main as embed_main
        embed_main(
            chunks_file=Path(chunks_file) if chunks_file else None,
            embeddings_file=Path(embeddings_file) if embeddings_file else None,
            force=force,
        )
    except Exception as e:
        _error(f"Error: {e}")
        sys.exit(1)


@main.command(cls=_ColorCommand)
@click.option("--source-dir", default=None, type=click.Path(),
              help="Directory containing llmstxt output to count (overrides TOKEN_SOURCE_DIR)")
@click.option("--output-file", default=None, type=click.Path(),
              help="Output path for the markdown report (overrides TOKEN_OUTPUT_FILE)")
def tokens(source_dir, output_file):
    """Generate token count report for llms-full.txt files."""
    try:
        from pathlib import Path
        from opencrane.rag.token_count import main as tokens_main
        tokens_main(
            source_dir=Path(source_dir) if source_dir else None,
            output_file=Path(output_file) if output_file else None,
        )
    except Exception as e:
        _error(f"Error: {e}")
        sys.exit(1)


@main.command(cls=_ColorCommand)
@click.option("--config", "config_path", default=None,
              help="Config class as module:Class, or path to a Python file defining Config")
@click.option("--chunks-file", default=None, type=click.Path(),
              help="Input chunks JSON file (overrides AI_DOCS_CHUNKS_FILE)")
@click.option("--embeddings-file", default=None, type=click.Path(),
              help="Input embeddings JSON file (overrides AI_DOCS_EMBEDDINGS_FILE)")
def index(config_path, chunks_file, embeddings_file):
    """Initialize vector database (Milvus) with chunks and embeddings."""
    try:
        from pathlib import Path
        load_config(config_path)  # validate config; init_vector_db uses env-based config internally
        from opencrane.mcp.init_vector_db import main as index_main
        index_main(
            chunks_file=Path(chunks_file) if chunks_file else None,
            embeddings_file=Path(embeddings_file) if embeddings_file else None,
        )
    except Exception as e:
        _error(f"Error: {e}")
        sys.exit(1)


@main.command(name="eval", cls=_ColorCommand)
@click.argument("questions_file", type=click.Path(exists=True, dir_okay=False))
@click.option("--config", "config_path", default=None,
              help="Config class as module:Class, or path to a Python file defining Config")
@click.option("--mode", "modes", multiple=True,
              type=click.Choice(["semantic", "keyword", "hybrid"], case_sensitive=False),
              help="Search mode to measure; repeat for more (default: all three)")
@click.option("--k", "ks", multiple=True, type=click.IntRange(1, 50),
              help="Number of results to score recall at; repeat for more (default: 1, 5, 10)")
@click.option("--json", "json_file", default=None, type=click.Path(dir_okay=False, allow_dash=True),
              help="Write the report as JSON to this file, or to stdout with - (replaces the text report)")
@click.option("--baseline", default=None, type=click.Path(exists=True, dir_okay=False),
              help="Report from an earlier --json run to print side by side")
@click.option("--min", "minimums", multiple=True, metavar="RUN.METRIC=VALUE",
              help="Exit with an error below this score, e.g. hybrid.recall@5=0.8; repeat for more")
def eval_command(questions_file, config_path, modes, ks, json_file, baseline, minimums):
    """Score retrieval against a file of labeled questions."""
    try:
        import json
        import logging
        import os
        from pathlib import Path
        from opencrane import evaluate as ev

        load_config(config_path)
        if config_path:
            # The server module resolves the project reranker itself, see serve.
            os.environ["OPENCRANE_CONFIG"] = config_path

        modes = list(dict.fromkeys(modes)) or ["semantic", "keyword", "hybrid"]
        ks = sorted(set(ks)) or list(ev.DEFAULT_KS)
        if baseline and json_file == "-":
            raise ev.EvalError("--baseline changes only the text report, which --json - replaces. Write the JSON to a file.")
        # Everything that can be wrong in the arguments is checked before the
        # models load.
        if json_file and not Path(json_file).parent.is_dir():
            raise ev.EvalError(f"The directory of {json_file} does not exist")
        questions = ev.load_questions(Path(questions_file))
        thresholds = [ev.parse_threshold(text) for text in minimums]
        ev.check_threshold_names(thresholds, ks, modes, questions)
        before = ev.load_baseline(Path(baseline), questions, ks) if baseline else None

        import opencrane.mcp.server  # noqa: F401 - configures logging on import
        if not os.environ.get("LOG_LEVEL"):
            # The server logs several INFO lines for every search.
            logging.getLogger().setLevel(logging.WARNING)

        report = ev.evaluate(questions, ks, modes, progress=lambda text: _info(text, err=True))
        if json_file != "-":
            click.echo(ev.format_report(report, before))
        if json_file:
            with click.open_file(json_file, "w", encoding="utf-8") as out:
                out.write(json.dumps(report, indent=2, ensure_ascii=False) + "\n")
        failures = ev.failed_thresholds(report, thresholds)
        for failure in failures:
            _error(f"Below the minimum: {failure}")
    except Exception as e:
        _error(f"Error: {e}")
        sys.exit(1)
    if failures:
        sys.exit(1)


@main.command(cls=_ColorCommand)
@click.option("--config", "config_path", default=None,
              help="Config class as module:Class, or path to a Python file defining Config")
@click.option("--transport", "transport",
              type=click.Choice(["stdio", "http"], case_sensitive=False),
              default="stdio",
              help="Transport mode: stdio (default, for local MCP clients) or http (for Docker/Podman, port 8000)")
def serve(config_path, transport):
    """Start the MCP server (stdio or HTTP transport)."""
    try:
        import asyncio
        load_config(config_path)
        if config_path:
            # The server modules resolve the config class themselves (for
            # extra_tools, middleware, custom auth); OPENCRANE_CONFIG is how
            # --config reaches them.
            __import__("os").environ["OPENCRANE_CONFIG"] = config_path

        if transport == "http":
            port = __import__("os").environ.get("MCP_HTTP_PORT", "8000")
            click.secho("OpenCrane MCP server starting (HTTP transport)...", fg="cyan", bold=True, err=True)
            click.echo("", err=True)
            _info(f"  MCP endpoint:  http://localhost:{port}/mcp", err=True)
            _info(f"  Health check:  http://localhost:{port}/health", err=True)
            click.echo("", err=True)
            _info("  Claude Code (HTTP):", err=True)
            click.secho(f"    claude mcp add myopencranemcp --transport http http://localhost:{port}/mcp", fg="bright_white", err=True)
            click.echo("", err=True)
            from opencrane.mcp.http_server import main as http_main
            asyncio.run(http_main())
        else:
            # All output MUST go to stderr — stdout is reserved for MCP JSON-RPC messages
            click.secho("OpenCrane MCP server starting (stdio transport)...", fg="cyan", bold=True, err=True)
            click.echo("", err=True)
            _info("  Add to your agentic tool:", err=True)
            click.echo("", err=True)
            _info("  Claude Code:", err=True)
            click.secho("    claude mcp add myopencranemcp -- opencrane serve", fg="bright_white", err=True)
            click.echo("", err=True)
            _info("  Cursor / Windsurf / VS Code (mcp.json):", err=True)
            click.secho('    { "mcpServers": { "myopencranemcp": { "command": "opencrane", "args": ["serve"] } } }', fg="bright_white", err=True)
            click.echo("", err=True)
            _info("  Zed (settings.json):", err=True)
            click.secho('    { "context_servers": { "myopencranemcp": { "command": { "path": "opencrane", "args": ["serve"] } } } }', fg="bright_white", err=True)
            click.echo("", err=True)
            _info("  Amazon Q / any MCP-compatible tool:", err=True)
            click.secho("    command: opencrane serve", fg="bright_white", err=True)
            click.echo("", err=True)
            _info("  Or serve over HTTP via Docker:", err=True)
            click.secho("    docker-compose -f .opencrane/docker-compose.yml up --build   (after: opencrane init)", fg="bright_white", err=True)
            _info("  Or with Podman:", err=True)
            click.secho("    podman-compose -f .opencrane/docker-compose.yml up --build   (after: opencrane init --podman)", fg="bright_white", err=True)
            click.echo("", err=True)
            from opencrane.mcp.server import main as serve_main
            asyncio.run(serve_main())
    except Exception as e:
        _error(f"Error: {e}")
        sys.exit(1)


@main.command(cls=_ColorCommand)
@click.option("--config", "config_path", default=None,
              help="Config class as module:Class, or path to a Python file defining Config")
@click.option("--sources-dir", "sources_dirs", multiple=True, type=click.Path(), default=None,
              help="Source directory to process (repeatable; overrides AI_DOCS_SOURCES_DIRS)")
@click.option("--llmstxt-dir", default=None, type=click.Path(),
              help="Output directory for llms-full.txt files (overrides AI_DOCS_LLMSTXT_DIR)")
@click.option("--chunks-file", default=None, type=click.Path(),
              help="Output path for rag-chunks.json (overrides AI_DOCS_CHUNKS_FILE)")
@click.option("--embeddings-file", default=None, type=click.Path(),
              help="Output path for rag-embeddings.json (overrides AI_DOCS_EMBEDDINGS_FILE)")
def build(config_path, sources_dirs, llmstxt_dir, chunks_file, embeddings_file):
    """Run the full pipeline: fetch → llms → chunk → embed → index."""
    try:
        from pathlib import Path
        cfg = load_config(config_path)

        _step("Step 1/5: Fetching documentation...")
        from opencrane.rag.fetch_docs import main as fetch_main
        fetch_main()

        _step("Step 2/5: Generating llms-full.txt files...")
        from opencrane.rag.generate_llms_txt import generate_outputs
        generate_outputs(
            config=cfg,
            sources_dirs=[Path(p) for p in sources_dirs] if sources_dirs else None,
            llmstxt_dir=Path(llmstxt_dir) if llmstxt_dir else None,
        )

        # Check if there's anything to chunk
        # Same resolution as the llms step: --llmstxt-dir, then AI_DOCS_LLMSTXT_DIR.
        import os
        effective_llmstxt_dir = Path(
            llmstxt_dir or os.environ.get("AI_DOCS_LLMSTXT_DIR") or ".opencrane/llmstxt"
        )
        if not (effective_llmstxt_dir / "llms-full.txt").exists():
            click.echo("")
            _warn("Nothing to process — no llms-full.txt was generated.")
            _hint("  Add sources with: opencrane add")
            return

        _step("Step 3/5: Chunking documentation...")
        from opencrane.rag.chunker import main as chunk_main
        chunk_main(
            config=cfg,
            llmstxt_dir=Path(llmstxt_dir) if llmstxt_dir else None,
            chunks_file=Path(chunks_file) if chunks_file else None,
        )

        _step("Step 4/5: Generating embeddings...")
        from opencrane.rag.generate_embeddings import main as embed_main
        embed_main(
            chunks_file=Path(chunks_file) if chunks_file else None,
            embeddings_file=Path(embeddings_file) if embeddings_file else None,
        )

        _step("Step 5/5: Initializing vector database...")
        from opencrane.mcp.init_vector_db import main as index_main
        index_main(
            chunks_file=Path(chunks_file) if chunks_file else None,
            embeddings_file=Path(embeddings_file) if embeddings_file else None,
        )

        _success("Build complete.")
    except Exception as e:
        _error(f"Error: {e}")
        sys.exit(1)


@main.command(cls=_ColorCommand)
@click.option("--config", "config_path", default=None,
              help="Config class as module:Class, or path to a Python file defining Config")
def inspect(config_path):
    """Launch MCP Inspector connected to the server via stdio (no Docker needed)."""
    import shutil
    import subprocess

    if not shutil.which("npx"):
        _error("npx is not installed or not in PATH. Install Node.js to use this command.")
        sys.exit(1)

    config_args = ["--config", config_path] if config_path else []
    serve_cmd = ["opencrane", "serve"] + config_args

    _step("Starting MCP Inspector (stdio transport)...")
    # MCP Inspector serves its web UI on CLIENT_PORT, default 6274.
    import os
    client_port = os.environ.get("CLIENT_PORT") or "6274"
    _info(f"Web UI will be available at http://localhost:{client_port}", err=True)

    result = subprocess.run(
        ["npx", "@modelcontextprotocol/inspector@0.20.0", "--transport", "stdio"] + serve_cmd
    )
    sys.exit(result.returncode)


@main.command(cls=_ColorCommand)
@click.option("--text", default=None,
              help="Paragraph text to place on the map (inline).")
@click.option("--file", "file_", default=None, type=click.Path(),
              help="Path to a text file containing the paragraph "
                   "(alternative to --text; stdin also supported).")
@click.option("--embeddings-file", default=None, type=click.Path(),
              help="Input embeddings JSON  [default: .opencrane/embeddings.json]")
@click.option("--chunks-file", default=None, type=click.Path(),
              help="Input chunks JSON  [default: .opencrane/chunks.json]")
@click.option("--output", default=None, type=click.Path(),
              help="Output HTML file  [default: .opencrane/visualization.html]")
@click.option("--method", type=click.Choice(["pca", "umap", "tsne"]), default="umap",
              show_default=True,
              help="Dimensionality-reduction algorithm for the global scatter. "
                   "PCA is fastest (linear); UMAP best preserves local neighborhoods; "
                   "t-SNE gives cleanest clusters but is slowest.")
@click.option("--dim", type=click.Choice(["2", "3"]), default="3",
              show_default=True, help="2D or 3D scatter for the global view.")
@click.option("--viz", type=click.Choice(["scatter", "neighbors", "sources", "all"]),
              default="all", show_default=True,
              help="Which views to render: scatter (global map), neighbors (local PCA on "
                   "paragraph + top-K), sources (per-repo bar chart), or all three.")
@click.option("--sample", type=int, default=0, show_default=True,
              help="Cap the scatter chart at N randomly-sampled chunks "
                   "(top-K neighbors are always included so they stay "
                   "visible). Default 0 = render the full corpus. Use a "
                   "smaller N (e.g. 4000) if your browser is slow with "
                   "many points or UMAP / t-SNE is taking too long. "
                   "Neighbor finding always runs on the full corpus "
                   "regardless of this flag.")
@click.option("--neighbors", type=int, default=12, show_default=True,
              help="How many nearest neighbors to highlight + show in the local map.")
@click.option("--seed", type=int, default=42, show_default=True,
              help="Random seed for corpus sampling and reducers (deterministic output).")
@click.option("--no-open", "no_open", is_flag=True, default=False,
              help="Don't auto-open the resulting HTML in a web browser.")
def visualize(text, file_, embeddings_file, chunks_file, output, method, dim, viz,
              sample, neighbors, seed, no_open):
    """Render an interactive HTML showing where a paragraph lands in the embedding space.

    Encodes the paragraph with the same model as the indexed corpus, projects everything
    into low dimensions, and writes an HTML with three views: a global scatter
    (PCA/UMAP/t-SNE), a local neighborhood map (PCA on paragraph + top-K), and a per-
    source alignment bar chart.

    Useful for spotting duplicates, finding which repo new content belongs to, and
    sanity-checking whether a paragraph fits the indexed docs at all.

    Requires the optional `viz` extras: `pip install 'opencrane[viz]'`.

    Examples:

      opencrane visualize --text "your paragraph here"
      opencrane visualize --file paragraph.txt --method umap --viz neighbors
      echo "your user query" | opencrane visualize --method tsne --dim 2
    """
    try:
        from pathlib import Path
        from opencrane.visualize import main as viz_main
        viz_main(
            text=text,
            file=file_,
            embeddings_file=Path(embeddings_file) if embeddings_file else None,
            chunks_file=Path(chunks_file) if chunks_file else None,
            output=Path(output) if output else None,
            method=method,
            dim=int(dim),
            viz=viz,
            sample=sample,
            neighbors=neighbors,
            seed=seed,
            open_browser=not no_open,
        )
    except SystemExit:
        raise
    except Exception as e:
        _error(f"Error: {e}")
        sys.exit(1)


@main.command(cls=_ColorCommand)
def add():
    """Interactively add documentation sources to the project."""
    from pathlib import Path

    opencrane_dir = Path(".opencrane")
    if not opencrane_dir.exists():
        _warn("No .opencrane/ directory found.")
        _hint("  Run: opencrane init")
        sys.exit(1)

    _add_sources_interactive()


def _add_sources_interactive():
    """Run the interactive source addition loop."""
    from opencrane.add_source import add_github_source, add_llmstxt_source

    while True:
        click.echo("")
        _step("What type of source do you want to add?")
        click.echo("  " + click.style("1.", fg="green", bold=True) + " GitHub repository (fetch markdown docs)")
        click.echo("  " + click.style("2.", fg="green", bold=True) + " Existing llms.txt file (URL or local path)")
        choice = click.prompt(click.style("Choice", fg="cyan"), type=click.IntRange(1, 2), default=1)

        if choice == 1:
            github_url = click.prompt(click.style("GitHub repository URL", fg="cyan"))
            docs_path = click.prompt(click.style("Path to docs within the repo", fg="cyan"), default="docs")
            docs_url = click.prompt(click.style("Published docs URL (optional, for source links)", fg="cyan"), default="")

            # Suggest a name derived from the URL
            parts = github_url.rstrip("/").split("/")
            suggested = f"{parts[-2]}/{parts[-1]}" if len(parts) >= 2 else parts[-1]
            name = click.prompt(click.style("Source name", fg="cyan"), default=suggested)

            # Optional ref pinning
            ref_kwargs = {}
            click.echo("")
            _step("Pin to a specific git ref? (leave blank for auto: latest release / default branch)")
            click.echo("  " + click.style("1.", fg="green", bold=True) + " branch")
            click.echo("  " + click.style("2.", fg="green", bold=True) + " tag")
            click.echo("  " + click.style("3.", fg="green", bold=True) + " release (by tag name)")
            click.echo("  " + click.style("4.", fg="green", bold=True) + " commit SHA")
            ref_choice = click.prompt(click.style("Choice", fg="cyan"), default="", show_default=False)

            if ref_choice == "1":
                ref_kwargs["branch"] = click.prompt(click.style("Branch name", fg="cyan"))
            elif ref_choice == "2":
                ref_kwargs["tag"] = click.prompt(click.style("Tag name", fg="cyan"))
            elif ref_choice == "3":
                ref_kwargs["release"] = click.prompt(click.style("Release tag name", fg="cyan"))
            elif ref_choice == "4":
                ref_kwargs["sha"] = click.prompt(click.style("Commit SHA", fg="cyan"))

            try:
                add_github_source(
                    name=name,
                    url=github_url,
                    docs_path=docs_path,
                    docs_url=docs_url,
                    **ref_kwargs,
                )
                _success(f"Added GitHub source '{name}' to .opencrane/config.yaml")
            except Exception as e:
                _error(f"Error: {e}")

        elif choice == 2:
            name = click.prompt(click.style("Name for this source (used as directory name)", fg="cyan"))
            location = click.prompt(click.style("llms.txt URL or local file path", fg="cyan"))
            docs_url = click.prompt(click.style("Published docs URL (optional, for source links)", fg="cyan"), default="")
            try:
                add_llmstxt_source(name=name, url=location, docs_url=docs_url)
                _success(f"Added llmstxt source '{name}' to .opencrane/config.yaml")
            except Exception as e:
                _error(f"Error: {e}")

        if not click.confirm(click.style("Add another source?", fg="cyan"), default=False):
            break

    click.echo("")
    _info("Next steps:")
    _hint("  Run: opencrane build")


@main.command(cls=_ColorCommand)
@click.option("--name", "name", default=None,
              help="Package name (e.g. my-docs-mcp)")
@click.option("--output", "output", default=None, type=click.Path(),
              help="Output directory (default: .opencrane/pack/)")
@click.option("--version", "version", default="1.0.0",
              help="Package version (default: 1.0.0)")
def pack(name, output, version):
    """Package the MCP server for distribution via uvx."""
    from pathlib import Path
    from opencrane.pack import pack as do_pack

    if name is None:
        name = click.prompt(click.style("Package name (e.g. my-docs-mcp)", fg="cyan"))

    output_path = Path(output) if output else None
    output_dir, wheel_path = do_pack(name=name, version=version, output=output_path)

    _success(f"Packed MCP server to {output_dir}/")
    if wheel_path:
        _info(f"Wheel built: {wheel_path}")
    else:
        _warn("Wheel not built: the wheel build failed. Build it by hand:")
        _hint(f"  pip install build && python -m build --wheel {output_dir}")
    click.echo("")
    _info("Share it:")
    click.echo("")
    _info("  1. Push to GitHub, then others run:")
    _hint(f'     claude mcp add {name} -- uvx --from "git+https://github.com/you/{name}" {name}')
    click.echo("")
    _info("  2. Or publish to PyPI:")
    _hint(f"     pip install build twine && python -m build {output_dir} && twine upload {output_dir}/dist/*")
    _info("     Then others run:")
    _hint(f"     claude mcp add {name} -- uvx {name}")
    click.echo("")
    _info("  3. Or use locally:")
    _hint(f"     claude mcp add {name} -- uvx --from {output_dir} {name}")


@main.command(cls=_ColorCommand)
@click.option("--podman", is_flag=True, default=False,
              help="Generate Containerfile instead of Dockerfile")
@click.option("--force", is_flag=True, default=False,
              help="Overwrite existing files")
@click.option("--no-add", is_flag=True, default=False,
              help="Skip the interactive source addition prompt")
@click.option("--extensions", "with_extensions", is_flag=True, default=False,
              help="Generate extensions.py for custom Python extensions")
def init(podman, force, no_add, with_extensions):
    """Scaffold a new OpenCrane project with .opencrane/ directory and container files."""
    from pathlib import Path
    from opencrane.templates import EXTENSIONS_PY, config_yaml, docker_compose, dockerfile, readme

    created = []
    skipped = []
    protected = []

    def write_file(path: Path, content: str, user_managed: bool = False):
        if path.exists():
            if user_managed:
                protected.append(str(path))
                return
            if not force:
                skipped.append(str(path))
                return
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        created.append(str(path))

    opencrane_dir = Path(".opencrane")
    config_path = opencrane_dir / "config.yaml"
    config_lacks_extensions = config_path.exists() and not re.search(
        r"^extensions:", config_path.read_text(), re.MULTILINE
    )
    write_file(config_path, config_yaml(extensions=with_extensions), user_managed=True)
    if with_extensions:
        write_file(opencrane_dir / "extensions.py", EXTENSIONS_PY)
    write_file(opencrane_dir / "README.md", readme(podman=podman))

    dockerfile_name = "Containerfile" if podman else "Dockerfile"
    write_file(opencrane_dir / dockerfile_name, dockerfile())
    write_file(opencrane_dir / "docker-compose.yml", docker_compose(dockerfile_name))

    if created:
        _success("Created:")
        for f in created:
            click.echo(f"  {f}")
    if skipped:
        _warn("Skipped (already exist — use --force to overwrite):")
        for f in skipped:
            click.echo(f"  {f}")
    if protected:
        _info("Protected (user-managed, never overwritten):")
        for f in protected:
            click.echo(f"  {f}")
    if with_extensions and config_lacks_extensions:
        _hint(f"To load extensions.py, add `extensions: extensions.py` to {config_path}.")

    click.echo("")
    if no_add:
        _info("Next steps:")
        _hint("  1. Add sources: opencrane add")
        _hint("  2. Run: opencrane build")
        _hint("  3. Run: opencrane serve")
    elif click.confirm(click.style("Would you like to add documentation sources now?", fg="cyan"), default=True):
        _add_sources_interactive()
    else:
        click.echo("")
        _info("Next steps:")
        _hint("  1. Add sources: opencrane add")
        _hint("  2. Run: opencrane build")
        _hint("  3. Run: opencrane serve")


if __name__ == "__main__":  # pragma: no cover
    main()
