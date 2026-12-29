"""Tests for the pack module."""

import runpy
from pathlib import Path
from unittest.mock import patch

import click
import pytest
import yaml

from opencrane.pack import (
    pack,
    _PEP508_NAME_RE,
    _preserve_extra_deps,
    _pkg_name,
    _find_wheel,
)
from opencrane.templates import PACK_PYPROJECT


@pytest.fixture()
def pack_dir(tmp_path, monkeypatch):
    """Create a minimal workspace with required data files and chdir into it."""
    monkeypatch.chdir(tmp_path)
    opencrane_dir = tmp_path / ".opencrane"
    opencrane_dir.mkdir()
    (opencrane_dir / "milvus.db").mkdir()
    (opencrane_dir / "chunks.json").write_text("[]")
    return tmp_path


def _earlier_pack_pyproject(out: Path) -> None:
    """Write the pyproject.toml that an earlier ``opencrane pack`` left in ``out``."""
    out.mkdir(parents=True, exist_ok=True)
    (out / "pyproject.toml").write_text(PACK_PYPROJECT.format(
        name="test-mcp", module_name="test_mcp", version="1.0.0",
        opencrane_version="0.17.0", extra_deps="",
    ))


# === Name validation ===


@pytest.mark.unit
@pytest.mark.parametrize("name", ["my-docs-mcp", "docs.mcp", "a1_test"])
def test_valid_names(name):
    assert _PEP508_NAME_RE.match(name) is not None


@pytest.mark.unit
@pytest.mark.parametrize("name", ["123-bad", "-bad", "bad name", ""])
def test_invalid_names(name):
    assert _PEP508_NAME_RE.match(name) is None


@pytest.mark.unit
def test_pack_raises_on_invalid_name(pack_dir):
    with pytest.raises(click.BadParameter, match="Invalid package name"):
        pack(name="123-bad")


# === Missing data files ===


@pytest.mark.unit
def test_missing_both_data_files(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    (tmp_path / ".opencrane").mkdir()
    with pytest.raises(click.ClickException, match="Required data files not found"):
        pack(name="test-mcp")


@pytest.mark.unit
def test_missing_chunks_json(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    opencrane_dir = tmp_path / ".opencrane"
    opencrane_dir.mkdir()
    (opencrane_dir / "milvus.db").write_bytes(b"fake")
    with pytest.raises(click.ClickException, match="Required data files not found"):
        pack(name="test-mcp")


@pytest.mark.unit
def test_missing_milvus_db(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    opencrane_dir = tmp_path / ".opencrane"
    opencrane_dir.mkdir()
    (opencrane_dir / "chunks.json").write_text("[]")
    with pytest.raises(click.ClickException, match="Required data files not found"):
        pack(name="test-mcp")


# === Successful pack (happy path) ===


@pytest.mark.unit
def test_successful_pack(pack_dir, monkeypatch):
    monkeypatch.setattr(
        "opencrane.pack.importlib.metadata.version", lambda _pkg: "0.1.0"
    )
    monkeypatch.setattr(
        "opencrane.pack.subprocess.run",
        lambda *args, **kwargs: None,
    )

    output_dir, wheel_path = pack(name="test-mcp", version="2.0.0")

    assert output_dir == Path(".opencrane/pack")
    assert output_dir.exists()

    # pyproject.toml contains both distribution name and module name
    pyproject = (output_dir / "pyproject.toml").read_text()
    assert "test-mcp" in pyproject
    assert "test_mcp" in pyproject

    # Module files
    assert (output_dir / "test_mcp" / "__init__.py").exists()
    main_py = (output_dir / "test_mcp" / "__main__.py").read_text()
    assert "MCP server" in main_py

    # Data files copied
    assert (output_dir / "test_mcp" / "data" / "milvus.db").exists()
    assert (output_dir / "test_mcp" / "data" / "chunks.json").exists()

    # README
    readme = (output_dir / "README.md").read_text()
    assert "test-mcp" in readme


# === Custom output path ===


@pytest.mark.unit
def test_custom_output_path(pack_dir, tmp_path, monkeypatch):
    monkeypatch.setattr(
        "opencrane.pack.importlib.metadata.version", lambda _pkg: "0.1.0"
    )
    monkeypatch.setattr(
        "opencrane.pack.subprocess.run",
        lambda *args, **kwargs: None,
    )

    custom_output = tmp_path / "custom-output"
    output_dir, _ = pack(name="test-mcp", output=custom_output)

    assert output_dir == custom_output
    assert (custom_output / "pyproject.toml").exists()
    assert (custom_output / "test_mcp" / "__init__.py").exists()


# === Module name derivation ===


@pytest.mark.unit
def test_module_name_from_hyphens(pack_dir, monkeypatch):
    monkeypatch.setattr(
        "opencrane.pack.importlib.metadata.version", lambda _pkg: "0.1.0"
    )
    monkeypatch.setattr(
        "opencrane.pack.subprocess.run",
        lambda *args, **kwargs: None,
    )

    output_dir, _ = pack(name="my-docs-mcp")
    assert (output_dir / "my_docs_mcp" / "__init__.py").exists()


@pytest.mark.unit
def test_module_name_from_dots(pack_dir, monkeypatch):
    monkeypatch.setattr(
        "opencrane.pack.importlib.metadata.version", lambda _pkg: "0.1.0"
    )
    monkeypatch.setattr(
        "opencrane.pack.subprocess.run",
        lambda *args, **kwargs: None,
    )

    output_dir, _ = pack(name="my.docs.mcp")
    assert (output_dir / "my_docs_mcp" / "__init__.py").exists()


# === metadata-schema.md handling ===


@pytest.mark.unit
def test_metadata_schema_copied_from_package(pack_dir, monkeypatch):
    """metadata-schema.md is copied from the installed opencrane package."""
    monkeypatch.setattr(
        "opencrane.pack.importlib.metadata.version", lambda _pkg: "0.1.0"
    )
    monkeypatch.setattr(
        "opencrane.pack.subprocess.run",
        lambda *args, **kwargs: None,
    )

    output_dir, _ = pack(name="test-mcp")
    schema = output_dir / "test_mcp" / "data" / "metadata-schema.md"
    assert schema.exists()
    assert "Chunk Metadata Schema" in schema.read_text()


@pytest.mark.unit
def test_metadata_schema_package_read_failure(pack_dir, monkeypatch):
    """Pack succeeds even if package resource read fails (non-critical)."""
    monkeypatch.setattr(
        "opencrane.pack.importlib.metadata.version", lambda _pkg: "0.1.0"
    )
    monkeypatch.setattr(
        "opencrane.pack.subprocess.run",
        lambda *args, **kwargs: None,
    )
    monkeypatch.setattr(
        "importlib.resources.files",
        lambda _pkg: (_ for _ in ()).throw(Exception("Resource not found")),
    )

    output_dir, _ = pack(name="test-mcp")
    assert not (output_dir / "test_mcp" / "data" / "metadata-schema.md").exists()


# === Dependency preservation ===


@pytest.mark.unit
def test_preserve_extra_deps_no_existing_file(tmp_path):
    assert _preserve_extra_deps(tmp_path / "pyproject.toml", ["opencrane>=0.17.0"]) == ""


@pytest.mark.unit
def test_preserve_extra_deps_no_extras(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text('[project]\ndependencies = ["opencrane>=0.17.0"]\n')
    assert _preserve_extra_deps(pyproject, ["opencrane>=0.17.0"]) == ""


@pytest.mark.unit
def test_preserve_extra_deps_returns_user_additions(tmp_path):
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\ndependencies = ["opencrane>=0.17.0", "milvus-lite>=2.4.0,<3.0.0"]\n'
    )
    result = _preserve_extra_deps(pyproject, ["opencrane>=0.17.0"])
    assert 'milvus-lite>=2.4.0,<3.0.0' in result
    assert "opencrane" not in result


@pytest.mark.unit
def test_preserve_extra_deps_normalises_names(tmp_path):
    """milvus-lite and milvus_lite should be treated as the same package."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text(
        '[project]\ndependencies = ["milvus-lite>=2.4.0,<3.0.0"]\n'
    )
    # When the managed list already contains milvus_lite (underscore form), no extra should appear
    result = _preserve_extra_deps(pyproject, ["milvus_lite>=2.4.0,<3.0.0"])
    assert result == ""


@pytest.mark.unit
def test_pack_preserves_user_deps_on_rerun(pack_dir, monkeypatch):
    """Re-running pack keeps user-added dependencies in pyproject.toml."""
    monkeypatch.setattr(
        "opencrane.pack.importlib.metadata.version", lambda _pkg: "0.17.0"
    )
    monkeypatch.setattr("opencrane.pack.subprocess.run", lambda *a, **kw: None)

    # First run
    output_dir, _ = pack(name="test-mcp")

    # User adds a dep manually
    pyproject_path = output_dir / "pyproject.toml"
    content = pyproject_path.read_text()
    pyproject_path.write_text(
        content.replace(
            '    "opencrane>=0.17.0",\n',
            '    "opencrane>=0.17.0",\n    "milvus-lite>=2.4.0,<3.0.0",\n',
        )
    )

    # Second run — should preserve the user dep
    pack(name="test-mcp")
    result = pyproject_path.read_text()
    assert "milvus-lite>=2.4.0,<3.0.0" in result


@pytest.mark.unit
def test_pack_copies_milvus_lite_3_db_directory(tmp_path, monkeypatch):
    """Milvus Lite 3 stores the database as a directory; a re-pack drops stale files."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("opencrane.pack.importlib.metadata.version", lambda _pkg: "0.17.0")
    monkeypatch.setattr("opencrane.pack.subprocess.run", lambda *a, **kw: None)
    db_dir = tmp_path / ".opencrane" / "milvus.db"
    (db_dir / "collections").mkdir(parents=True)
    (db_dir / "collections" / "segment").write_bytes(b"v1")
    (tmp_path / ".opencrane" / "chunks.json").write_text("[]")

    output_dir, _ = pack(name="test-mcp")
    packed = output_dir / "test_mcp" / "data" / "milvus.db"
    assert (packed / "collections" / "segment").read_bytes() == b"v1"

    (db_dir / "collections" / "segment").unlink()
    (db_dir / "collections" / "segment2").write_bytes(b"v2")
    pack(name="test-mcp")
    assert not (packed / "collections" / "segment").exists()
    assert (packed / "collections" / "segment2").read_bytes() == b"v2"


@pytest.mark.unit
def test_pack_rejects_milvus_lite_2_db_file(tmp_path, monkeypatch):
    """A Milvus Lite 2 database is one file, which Milvus Lite 3 cannot open."""
    monkeypatch.chdir(tmp_path)
    opencrane_dir = tmp_path / ".opencrane"
    opencrane_dir.mkdir()
    (opencrane_dir / "milvus.db").write_bytes(b"fake-milvus")
    (opencrane_dir / "chunks.json").write_text("[]")
    with pytest.raises(click.ClickException, match="Milvus Lite 2 database") as exc:
        pack(name="test-mcp")
    assert "Delete it and run 'opencrane index'" in exc.value.message


@pytest.mark.unit
def test_pack_replaces_old_milvus_db_file_in_output(tmp_path, monkeypatch):
    """A pack from an older release left milvus.db as a file in the output."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("opencrane.pack.importlib.metadata.version", lambda _pkg: "0.17.0")
    monkeypatch.setattr("opencrane.pack.subprocess.run", lambda *a, **kw: None)
    db_dir = tmp_path / ".opencrane" / "milvus.db"
    (db_dir / "collections").mkdir(parents=True)
    (db_dir / "collections" / "segment").write_bytes(b"v3")
    (tmp_path / ".opencrane" / "chunks.json").write_text("[]")
    old_db = tmp_path / ".opencrane" / "pack" / "test_mcp" / "data" / "milvus.db"
    old_db.parent.mkdir(parents=True)
    old_db.write_bytes(b"lite-2-file")
    _earlier_pack_pyproject(tmp_path / ".opencrane" / "pack")

    output_dir, _ = pack(name="test-mcp")
    packed = output_dir / "test_mcp" / "data" / "milvus.db"
    assert packed.is_dir()
    assert (packed / "collections" / "segment").read_bytes() == b"v3"


@pytest.mark.unit
def test_pack_removes_stale_build_dir_before_wheel_build(tmp_path, monkeypatch):
    """An earlier pack left setuptools' build/ with milvus.db as a file in build/lib."""
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr("opencrane.pack.importlib.metadata.version", lambda _pkg: "0.17.0")
    db_dir = tmp_path / ".opencrane" / "milvus.db"
    (db_dir / "collections").mkdir(parents=True)
    (db_dir / "collections" / "segment").write_bytes(b"v3")
    (tmp_path / ".opencrane" / "chunks.json").write_text("[]")
    build_dir = tmp_path / ".opencrane" / "pack" / "build"
    stale_db = build_dir / "lib" / "test_mcp" / "data" / "milvus.db"
    stale_db.parent.mkdir(parents=True)
    stale_db.write_bytes(b"lite-2-file")
    _earlier_pack_pyproject(tmp_path / ".opencrane" / "pack")
    seen = []

    def _fake_run(*args, **kwargs):
        seen.append(build_dir.exists())

    monkeypatch.setattr("opencrane.pack.subprocess.run", _fake_run)

    pack(name="test-mcp")
    assert seen == [False]


@pytest.mark.unit
def test_pack_removes_stale_egg_info_and_dist_before_wheel_build(pack_dir, monkeypatch):
    """A stale SOURCES.txt lists milvus.db as a file; an old dist/ holds an older wheel."""
    monkeypatch.setattr("opencrane.pack.importlib.metadata.version", lambda _pkg: "0.17.0")
    out = pack_dir / ".opencrane" / "pack"
    egg_info = out / "test_mcp.egg-info"
    egg_info.mkdir(parents=True)
    (egg_info / "SOURCES.txt").write_text("test_mcp/data/milvus.db\n")
    dist = out / "dist"
    dist.mkdir()
    (dist / "test_mcp-1.0.0-py3-none-any.whl").write_bytes(b"old")
    _earlier_pack_pyproject(out)
    seen = []

    def _fake_run(*args, **kwargs):
        seen.append((egg_info.exists(), dist.exists()))

    monkeypatch.setattr("opencrane.pack.subprocess.run", _fake_run)

    _, wheel_path = pack(name="test-mcp", version="2.0.0")
    assert seen == [(False, False)]
    assert wheel_path is None


@pytest.mark.unit
def test_pack_refuses_a_folder_it_did_not_create(pack_dir, monkeypatch):
    """pack --output . must not delete a project's own build/ and dist/."""
    monkeypatch.setattr("opencrane.pack.importlib.metadata.version", lambda _pkg: "0.17.0")
    monkeypatch.setattr("opencrane.pack.subprocess.run", lambda *a, **kw: None)
    (pack_dir / "pyproject.toml").write_text('[project]\nname = "mine"\n')
    (pack_dir / "dist").mkdir()
    (pack_dir / "build").mkdir()

    with pytest.raises(click.ClickException, match="not an 'opencrane pack' output folder"):
        pack(name="test-mcp", output=Path("."))
    assert (pack_dir / "dist").is_dir()
    assert (pack_dir / "build").is_dir()
    assert (pack_dir / "pyproject.toml").read_text() == '[project]\nname = "mine"\n'

    (pack_dir / "pyproject.toml").unlink()
    with pytest.raises(click.ClickException, match="not an 'opencrane pack' output folder"):
        pack(name="test-mcp", output=Path("."))
    assert (pack_dir / "dist").is_dir()


# === Wheel build failure (graceful) ===


@pytest.mark.unit
def test_wheel_build_failure_returns_none(pack_dir, monkeypatch, caplog):
    monkeypatch.setattr(
        "opencrane.pack.importlib.metadata.version", lambda _pkg: "0.1.0"
    )

    def _raise(*args, **kwargs):
        raise RuntimeError("build tool not found")

    monkeypatch.setattr("opencrane.pack.subprocess.run", _raise)

    output_dir, wheel_path = pack(name="test-mcp")
    assert output_dir.exists()
    assert wheel_path is None
    assert "Wheel build failed: build tool not found" in caplog.text


@pytest.mark.unit
def test_preserve_extra_deps_malformed_toml(tmp_path):
    """A pyproject.toml that fails to parse yields no extra deps (returns '')."""
    pyproject = tmp_path / "pyproject.toml"
    pyproject.write_text("this is not = valid toml [[[\n")
    assert _preserve_extra_deps(pyproject, ["opencrane>=0.17.0"]) == ""


@pytest.mark.unit
def test_find_wheel_returns_first_wheel(tmp_path):
    """_find_wheel returns the first .whl when dist/ contains wheels."""
    dist = tmp_path / "dist"
    dist.mkdir()
    wheel = dist / "test_mcp-1.0.0-py3-none-any.whl"
    wheel.write_bytes(b"fake-wheel")
    assert _find_wheel(tmp_path) == wheel


@pytest.mark.unit
def test_find_wheel_no_dist_dir(tmp_path):
    """_find_wheel returns None when no dist/ directory exists."""
    assert _find_wheel(tmp_path) is None


@pytest.mark.unit
def test_find_wheel_empty_dist_dir(tmp_path):
    """_find_wheel returns None when dist/ exists but has no wheels."""
    (tmp_path / "dist").mkdir()
    assert _find_wheel(tmp_path) is None


# === Project skills ===


@pytest.fixture()
def skills_project(pack_dir, monkeypatch):
    """Write config.yaml and skill folders in the workspace, without building wheels."""
    monkeypatch.setattr("opencrane.pack.subprocess.run", lambda *a, **kw: None)
    monkeypatch.delenv("MAPPING_FILE", raising=False)
    monkeypatch.delenv("OPENCRANE_SKILLS_DIR", raising=False)

    def write(skills, names=("docs",)):
        config = {"sources": {"alpha": {"local": True}}, "skills": skills}
        (pack_dir / ".opencrane" / "config.yaml").write_text(yaml.safe_dump(config), encoding="utf-8")
        for name in names:
            folder = pack_dir / ".opencrane" / "skills" / name
            (folder / "references").mkdir(parents=True)
            (folder / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: Use for {name}.\n---\n\nBody é.\n", encoding="utf-8"
            )
            (folder / "references" / "a.md").write_bytes(b"line\r\n")
        return pack_dir / ".opencrane" / "skills"

    return write


def _packed_files(output_dir: Path) -> list[str]:
    root = output_dir / "test_mcp" / "data" / "skills"
    return sorted(p.relative_to(root).as_posix() for p in root.rglob("*") if p.is_file())


@pytest.mark.unit
def test_pack_copies_only_listed_skills_and_served_files(skills_project):
    source = skills_project({"docs": None}, names=("docs", "draft"))
    (source / "docs" / ".env").write_text("TOKEN=secret")

    output_dir, _ = pack(name="test-mcp")

    assert _packed_files(output_dir) == ["docs/SKILL.md", "docs/references/a.md"]
    for name in ("SKILL.md", "references/a.md"):
        packed = output_dir / "test_mcp" / "data" / "skills" / "docs" / name
        assert packed.read_bytes() == (source / "docs" / name).read_bytes()


@pytest.mark.unit
def test_pack_without_skills_writes_no_skills_folder(skills_project):
    skills_project(None)
    output_dir, _ = pack(name="test-mcp")
    assert not (output_dir / "test_mcp" / "data" / "skills").exists()


@pytest.mark.unit
def test_pack_leaves_out_skills_with_sources(skills_project, caplog):
    skills_project({"docs": None, "secret": {"sources": ["alpha"]}}, names=("docs", "secret"))
    output_dir, _ = pack(name="test-mcp")
    assert _packed_files(output_dir) == ["docs/SKILL.md", "docs/references/a.md"]
    assert "Skills left out of the package: secret." in caplog.text


@pytest.mark.unit
@pytest.mark.parametrize("entry", [None, {"sources": ["alpha"]}])
def test_invalid_skill_fails_the_pack_before_it_writes(skills_project, entry):
    source = skills_project({"docs": entry})
    (source / "docs" / "run.sh").write_text("ls")
    with pytest.raises(click.ClickException, match="not an instruction file"):
        pack(name="test-mcp")
    assert not Path(".opencrane/pack").exists()


@pytest.mark.unit
def test_unparseable_config_fails_the_pack(skills_project):
    skills_project({"docs": None})
    Path(".opencrane/config.yaml").write_text("skills: [", encoding="utf-8")
    with pytest.raises(click.ClickException, match="cannot parse"):
        pack(name="test-mcp")


@pytest.mark.unit
def test_repack_drops_a_skill_that_is_no_longer_listed(skills_project):
    skills_project({"docs": None, "old": None}, names=("docs", "old"))
    pack(name="test-mcp")
    skills_project({"docs": None}, names=())
    output_dir, _ = pack(name="test-mcp")
    assert _packed_files(output_dir) == ["docs/SKILL.md", "docs/references/a.md"]

    skills_project(None, names=())
    pack(name="test-mcp")
    assert not (output_dir / "test_mcp" / "data" / "skills").exists()


@pytest.mark.unit
def test_repack_under_another_name_drops_the_earlier_skills(skills_project):
    skills_project({"docs": None, "old": None}, names=("docs", "old"))
    output_dir, _ = pack(name="earlier-mcp")
    user_folder = output_dir / "tests" / "data" / "skills"
    user_folder.mkdir(parents=True)
    skills_project({"docs": None}, names=())
    pack(name="test-mcp")
    assert user_folder.is_dir()
    assert not (output_dir / "earlier_mcp" / "data" / "skills").exists()
    assert _packed_files(output_dir) == ["docs/SKILL.md", "docs/references/a.md"]


@pytest.mark.unit
@pytest.mark.parametrize("listed, expected", [({"docs": None}, ["docs"]), (None, [])])
def test_packed_server_serves_only_its_own_skills(
    skills_project, tmp_path_factory, monkeypatch, listed, expected
):
    """The launcher ignores the .opencrane/ folder and the variable of the user."""
    from opencrane.mcp.skills import load_project_skills

    skills_project(listed)
    output_dir, _ = pack(name="test-mcp")
    launcher = (output_dir / "test_mcp" / "__main__.py").resolve()

    user_dir = tmp_path_factory.mktemp("user")
    skill = user_dir / ".opencrane" / "skills" / "other"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text("---\nname: other\ndescription: d\n---\n", encoding="utf-8")
    (user_dir / ".opencrane" / "config.yaml").write_text("skills: {other: }\n", encoding="utf-8")
    monkeypatch.chdir(user_dir)
    # Set through monkeypatch, so that it restores what the launcher writes.
    monkeypatch.setenv("OPENCRANE_SKILLS_DIR", str(user_dir / ".opencrane" / "skills"))
    monkeypatch.setenv("MILVUS_DB_PATH", "unused")
    monkeypatch.setenv("AI_DOCS_CHUNKS_FILE", "unused")

    served = []

    async def serve():
        served.extend(skill.name for skill in load_project_skills())

    monkeypatch.setattr("opencrane.mcp.server.main", serve)
    runpy.run_path(str(launcher), run_name="__main__")
    assert served == expected
