"""Project skills, served through the MCP Skills extension.

A project keeps each skill in ``.opencrane/skills/<name>/`` and lists its name
under ``skills`` in config.yaml. A skill gives instructions to the agents that
connect, so the server reads only listed skills and accepts only instructions:
no scripts, and no frontmatter that grants tools.

A package from ``opencrane pack`` holds no config.yaml. Its launcher sets
``OPENCRANE_SKILLS_DIR`` to the folder with the packed skills instead.
"""

import logging
import os
import re
from dataclasses import dataclass
from pathlib import Path

from mcp.extensions.skills.catalog import SkillCatalog
from mcp.extensions.skills.server import Skills
from mcp.extensions.skills.types import is_skill_name
from mcp.server import apply_extensions

logger = logging.getLogger(__name__)

SKILLS_DIR_ENV = "OPENCRANE_SKILLS_DIR"

# The other known fields, such as allowed-tools and hooks, change what the
# agent may do, so an unknown field is an error.
ALLOWED_FRONTMATTER = frozenset({"name", "description", "license", "compatibility", "metadata"})

ALLOWED_SUFFIXES = frozenset({".md", ".txt", ".json", ".yaml", ".yml", ".csv"})

# Claude Code runs the command in !`command` and in a ```! block when it loads
# a local skill. Its own patterns accept a line break inside the backticks, and
# a block that does not start its line, for example in a list item. JavaScript
# also counts U+FEFF as whitespace, and Python does not.
_INLINE_COMMAND = re.compile(r"(?:^|(?<=[\s\ufeff]))!`[^`]+`|```!", re.MULTILINE)


class SkillConfigError(ValueError):
    """Raised when the ``skills`` configuration or a listed skill is invalid."""


@dataclass(frozen=True)
class ProjectSkill:
    """A listed skill, with the sources that a caller must be able to read to see it."""

    name: str
    sources: tuple[str, ...]
    catalog: SkillCatalog


def _mapping_file() -> Path:
    return Path(os.environ.get("MAPPING_FILE", ".opencrane/config.yaml"))


def _parse_entry(name, entry, known_sources: set[str]) -> tuple[str, ...]:
    """Validate one ``skills`` entry and return its ``sources``."""
    if not is_skill_name(name):
        raise SkillConfigError(
            f"invalid skill name {name!r}: use up to 64 lowercase letters, digits and hyphens"
        )
    entry = {} if entry is None else entry
    if not isinstance(entry, dict) or set(entry) - {"sources"}:
        raise SkillConfigError(f"skill {name!r} must be empty or a mapping with only 'sources'")
    if "sources" not in entry:
        return ()
    sources = entry["sources"]
    # An empty list is an error, because it reads like "nobody" but would mean "everybody".
    if not isinstance(sources, list) or not sources or not all(isinstance(s, str) for s in sources):
        raise SkillConfigError(f"sources of skill {name!r} must be a non-empty list of source names")
    unknown = sorted(set(sources) - known_sources)
    if known_sources and unknown:
        raise SkillConfigError(f"unknown sources {unknown} in skill {name!r}")
    return tuple(sources)


def _read_skill(name: str, folder: Path) -> SkillCatalog:
    """Read one skill folder and check that it holds only instructions."""
    # The SDK rejects a link inside the folder, but follows the folder itself.
    if folder.is_symlink():
        raise SkillConfigError(f"the folder of skill {name!r}, {folder}, is a symlink")
    if not (folder / "SKILL.md").is_file():
        raise SkillConfigError(f"skill {name!r} has no SKILL.md file: {folder}/SKILL.md does not exist")
    try:
        catalog = SkillCatalog(folder)
    except (OSError, ValueError) as exc:
        raise SkillConfigError(f"cannot load skill {name!r}: {exc}") from exc

    fields = sorted(set(catalog.skills[f"skill://{name}/SKILL.md"].frontmatter) - ALLOWED_FRONTMATTER)
    if fields:
        raise SkillConfigError(
            f"skill {name!r} has the frontmatter fields {fields}, which OpenCrane does not serve. "
            f"Allowed fields: {sorted(ALLOWED_FRONTMATTER)}"
        )
    for path, content in catalog.files.items():
        relative = path.removeprefix(f"{name}/")
        # The SDK would serve it as one more skill, which the project did not list.
        if relative.endswith("/SKILL.md"):
            raise SkillConfigError(f"skill {name!r} contains another skill, {relative}")
        if Path(path).suffix.lower() not in ALLOWED_SUFFIXES:
            raise SkillConfigError(
                f"skill {name!r} contains {relative}, which is not an instruction file. "
                f"Allowed file types: {sorted(ALLOWED_SUFFIXES)}"
            )
        if isinstance(content, bytes):
            raise SkillConfigError(f"file {relative} of skill {name!r} is not UTF-8 text")
        if content.startswith("#!"):
            raise SkillConfigError(f"file {relative} of skill {name!r} is a script")
        if _INLINE_COMMAND.search(content):
            raise SkillConfigError(
                f"file {relative} of skill {name!r} contains a command that an agent can run "
                "when it loads the skill (!`command` or a ```! block)"
            )
    return catalog


def _skills_dir() -> Path | None:
    value = os.environ.get(SKILLS_DIR_ENV)
    return Path(value) if value else None


def load_project_skills() -> list[ProjectSkill]:
    """Load the skills to serve.

    With ``OPENCRANE_SKILLS_DIR`` set, these are all skills in that folder, and
    the ``skills`` key in config.yaml is ignored: a packed server can run in a
    directory with an unrelated ``.opencrane/``. Otherwise, these are the skills
    that config.yaml lists.

    Raises:
        SkillConfigError: When the list or a skill is invalid.
        AuthConfigError: When config.yaml is used and cannot be parsed.
    """
    skills_dir = _skills_dir()
    return load_listed_skills() if skills_dir is None else _load_skills_dir(skills_dir)


def _load_skills_dir(skills_dir: Path) -> list[ProjectSkill]:
    """Load every skill in *skills_dir*, sorted by name.

    A missing folder means no skills, because a wheel cannot hold an empty folder.
    """
    if not skills_dir.is_dir():
        logger.info(f"No project skills: {skills_dir} does not exist")
        return []
    names = sorted(
        path.name for path in skills_dir.iterdir() if path.is_dir() and not path.name.startswith(".")
    )
    return [
        ProjectSkill(name, _parse_entry(name, None, set()), _read_skill(name, skills_dir / name))
        for name in names
    ]


def load_listed_skills() -> list[ProjectSkill]:
    """Load the skills that config.yaml lists, in the order of the list.

    Raises:
        SkillConfigError: When the list or a listed skill is invalid.
        AuthConfigError: When config.yaml cannot be parsed.
    """
    from opencrane.mcp.auth.config_model import load_mapping_data

    mapping_file = _mapping_file()
    data = load_mapping_data(mapping_file)
    listed = data.get("skills") if isinstance(data, dict) else None
    if listed is None:
        return []
    if not isinstance(listed, dict):
        raise SkillConfigError(f"skills must be a mapping of skill names, got {type(listed).__name__}")
    from opencrane.mcp.server import _get_source_keys

    known_sources = set(_get_source_keys())
    return [
        ProjectSkill(
            name,
            _parse_entry(name, entry, known_sources),
            _read_skill(name, mapping_file.parent / "skills" / name),
        )
        for name, entry in listed.items()
    ]


def endpoint_skills(auth_config, path: str) -> list[ProjectSkill]:
    """Return the skills that an HTTP endpoint serves.

    An endpoint that accepts anonymous callers serves only the skills that its
    ``auth`` entry names. Any other endpoint serves every listed skill unless
    its entry names some.

    Raises:
        SkillConfigError: When the endpoint names a skill that is not among the loaded ones.
    """
    skills = load_project_skills()
    named = auth_config.skills
    if named is not None:
        unknown = sorted(set(named) - {skill.name for skill in skills})
        if unknown:
            skills_dir = _skills_dir()
            raise SkillConfigError(
                f"the auth entry of {path} names the skills {unknown}, which "
                + ("the top-level skills key in config.yaml does not list" if skills_dir is None
                   else f"the {SKILLS_DIR_ENV} folder {skills_dir} does not contain")
            )
        return [skill for skill in skills if skill.name in named]
    if skills and (auth_config.type == "none" or auth_config.allow_anonymous):
        logger.warning(
            f"{path} accepts anonymous callers, so it serves no project skills. To serve "
            "some, name them in the skills key of its auth entry"
        )
        return []
    return skills


def _visible_skills(skills: list[ProjectSkill]) -> tuple[ProjectSkill, ...]:
    """Return the skills whose ``sources`` the current caller may read, all of them."""
    from opencrane.mcp.auth.runtime import resolve_allowed_sources

    try:
        decision = resolve_allowed_sources()
    except Exception as exc:
        logger.error(f"Cannot resolve the caller's sources, hiding skills that need any: {exc}")
        decision = []
    if decision is None:
        return tuple(skills)
    return tuple(skill for skill in skills if set(skill.sources) <= set(decision))


def add_skills(server, skills: list[ProjectSkill], extensions=()) -> None:
    """Serve *skills* on *server*. Call it at most once, before the server starts.

    *extensions* are registered in the same step, because the SDK allows only one.

    Without skills, the server does not advertise the extension.
    """
    if not skills:
        if extensions:
            apply_extensions(server, list(extensions))
        return
    catalogs: dict[tuple[str, ...], SkillCatalog] = {}

    async def get_catalog(_ctx) -> SkillCatalog:
        visible = _visible_skills(skills)
        key = tuple(skill.name for skill in visible)
        if key not in catalogs:
            catalogs[key] = SkillCatalog(*(skill.catalog for skill in visible))
        return catalogs[key]

    apply_extensions(server, [*extensions, Skills(get_catalog=get_catalog)])
    logger.info(f"Serving project skills: {', '.join(skill.name for skill in skills)}")
