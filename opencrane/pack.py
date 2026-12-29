"""Core packing logic for the opencrane pack command."""

import importlib.metadata
import importlib.resources
import logging
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path

import click

from opencrane.templates import PACK_MAIN_PY, PACK_PYPROJECT, PACK_README

logger = logging.getLogger(__name__)

_PEP508_NAME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9._-]*$")


def _pkg_name(dep: str) -> str:
    """Normalise a PEP 508 specifier to a bare package name for comparison."""
    return re.split(r"[>=<!;\[ ]", dep)[0].strip().lower().replace("-", "_")


def _preserve_extra_deps(pyproject_path: Path, managed_deps: list[str]) -> str:
    """Return extra dependency lines from an existing pyproject.toml.

    Only deps not already covered by *managed_deps* are returned, formatted
    as indented TOML lines ready to splice into the template.
    """
    if not pyproject_path.exists():
        return ""
    try:
        with open(pyproject_path, "rb") as f:
            existing = tomllib.load(f)
    except Exception:
        return ""
    existing_deps = existing.get("project", {}).get("dependencies", [])
    managed_names = {_pkg_name(d) for d in managed_deps}
    extras = [d for d in existing_deps if _pkg_name(d) not in managed_names]
    if not extras:
        return ""
    return "".join(f'    "{dep}",\n' for dep in extras)


def _is_pack_output(output: Path) -> bool:
    """Return whether ``output`` is missing, empty, or an earlier ``opencrane pack`` output.

    The pyproject.toml that pack writes has a description that ends with
    "built with OpenCrane", so only such a folder has its build/, dist/ and
    *.egg-info folders removed.
    """
    if not output.exists() or (output.is_dir() and not any(output.iterdir())):
        return True
    try:
        with open(output / "pyproject.toml", "rb") as f:
            description = tomllib.load(f).get("project", {}).get("description", "")
    except Exception:
        return False
    return isinstance(description, str) and description.endswith("built with OpenCrane")


def _find_wheel(output: Path) -> Path | None:
    dist = output / "dist"
    if dist.exists():
        wheels = list(dist.glob("*.whl"))
        if wheels:
            return wheels[0]
    return None


def _load_packable_skills() -> list:
    """Load the listed skills that a package may hold.

    Every listed skill is validated, so an invalid one fails the pack. A skill
    with ``sources`` is left out: a package has no source policy, so every user
    of the package could read the skill.
    """
    from opencrane.mcp.auth.config_model import AuthConfigError
    from opencrane.mcp.skills import SkillConfigError, load_listed_skills

    try:
        skills = load_listed_skills()
    except (AuthConfigError, SkillConfigError) as exc:
        raise click.ClickException(f"Cannot pack the project skills: {exc}") from exc
    restricted = [skill.name for skill in skills if skill.sources]
    if restricted:
        logger.warning(
            "Skills left out of the package: %s. They have 'sources' in config.yaml, and a "
            "package cannot limit who reads a skill.",
            ", ".join(restricted),
        )
    return [skill for skill in skills if not skill.sources]


def _remove(path: Path) -> None:
    """Remove the file, link or folder that an earlier pack left at *path*, if any."""
    if path.is_symlink() or path.is_file():
        path.unlink()
    elif path.is_dir():
        shutil.rmtree(path)


def pack(
    name: str, version: str = "1.0.0", output: Path | None = None
) -> tuple[Path, Path | None]:
    """Generate a standalone MCP server package from built OpenCrane data.

    Returns a tuple of (output_directory, wheel_path_or_none).
    """
    # 1. Validate name against PEP 508
    if not _PEP508_NAME_RE.match(name):
        raise click.BadParameter(
            f"Invalid package name '{name}'. "
            "Must start with a letter and contain only letters, digits, hyphens, underscores, or dots.",
            param_hint="'--name'",
        )

    # 2. Validate required data files exist
    milvus_db = Path(".opencrane/milvus.db")
    chunks_json = Path(".opencrane/chunks.json")
    if not milvus_db.exists() or not chunks_json.exists():
        raise click.ClickException(
            "Required data files not found. Run 'opencrane build' first."
        )
    if not milvus_db.is_dir():
        from opencrane.mcp.services.milvus_client import lite2_database_error

        raise click.ClickException(lite2_database_error(milvus_db))

    # 3. Resolve output directory
    if output is None:
        output = Path(".opencrane/pack/")
    if not _is_pack_output(output):
        raise click.ClickException(
            f"{output} is not an 'opencrane pack' output folder. Choose an empty or new "
            "folder with --output, because pack removes build/, dist/ and *.egg-info in it."
        )

    skills = _load_packable_skills()

    # 4. Derive module_name (hyphens and dots to underscores)
    module_name = re.sub(r"[-.]", "_", name)

    # 5. Get opencrane version
    opencrane_version = importlib.metadata.version("opencrane")

    # 6. Create the package structure
    module_dir = output / module_name
    data_dir = module_dir / "data"
    data_dir.mkdir(parents=True, exist_ok=True)

    # Write pyproject.toml — preserve any user-added deps from a prior run
    managed_deps = [f"opencrane>={opencrane_version}"]
    extra_deps = _preserve_extra_deps(output / "pyproject.toml", managed_deps)
    (output / "pyproject.toml").write_text(
        PACK_PYPROJECT.format(
            name=name,
            module_name=module_name,
            version=version,
            opencrane_version=opencrane_version,
            extra_deps=extra_deps,
        )
    )

    # Write module files
    (module_dir / "__init__.py").write_text("")
    (module_dir / "__main__.py").write_text(PACK_MAIN_PY)

    # Copy data files
    # Remove the database an earlier pack left, so no stale segment is packed.
    # A pack from before Milvus Lite 3 left a single file there.
    packed_db = data_dir / "milvus.db"
    _remove(packed_db)
    shutil.copytree(milvus_db, packed_db)
    shutil.copy2(chunks_json, data_dir / "chunks.json")

    # An earlier pack under another --name left its skills in another module folder.
    # The database next to them tells such a folder from one that the user added.
    for earlier_db in output.glob("*/data/milvus.db"):
        _remove(earlier_db.parent / "skills")
    # Write the validated content instead of copying the folder, which can also
    # hold hidden files, such as .env, that the server never serves.
    packed_skills = data_dir / "skills"
    for skill in skills:
        for path, content in skill.catalog.files.items():
            target = packed_skills / path
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content.encode("utf-8"))

    # Copy metadata-schema.md from the installed package
    try:
        schema_content = (
            importlib.resources.files("opencrane.mcp")
            .joinpath("metadata-schema.md")
            .read_text(encoding="utf-8")
        )
        (data_dir / "metadata-schema.md").write_text(schema_content, encoding="utf-8")
    except Exception:
        pass  # Non-critical — tool will read from package at runtime

    # Write README.md
    (output / "README.md").write_text(PACK_README.format(name=name))

    # 7. Build the wheel (optional)
    # Remove setuptools' in-tree build/ from an earlier pack: a stale
    # build/lib copy can break the build or leak old files into the wheel.
    # A stale *.egg-info SOURCES.txt still lists milvus.db as a file, and an
    # old dist/ would let _find_wheel report an earlier wheel.
    shutil.rmtree(output / "build", ignore_errors=True)
    shutil.rmtree(output / "dist", ignore_errors=True)
    for egg_info in output.glob("*.egg-info"):
        shutil.rmtree(egg_info, ignore_errors=True)
    wheel_path = None
    try:
        subprocess.run(
            [sys.executable, "-m", "build", "--wheel", str(output)],
            check=True,
            capture_output=True,
        )
        wheel_path = _find_wheel(output)
    except Exception as exc:
        if str(exc):
            logger.warning("Wheel build failed: %s", exc)

    # 8. Return output directory and wheel path
    return output, wheel_path
