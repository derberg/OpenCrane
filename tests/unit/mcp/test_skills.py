"""Project skills: the allow-list, the content rules, and what each caller sees."""

from unittest.mock import AsyncMock, Mock, patch

import pytest
import yaml
from mcp import Client, MCPError
from mcp.extensions.skills.types import (
    EXTENSION_ID,
    GET_SKILL,
    LIST_SKILLS,
    GetSkillRequestParams,
    ListSkillsRequestParams,
)

from opencrane.mcp import http_server
from opencrane.mcp import server as s
from opencrane.mcp import skills as sk
from opencrane.mcp.auth import runtime
from opencrane.mcp.auth.config_model import AuthConfigError, parse_auth_endpoints

SOURCES = {"alpha": {"local": True}, "beta": {"local": True}}


@pytest.fixture(autouse=True)
def clean_auth_runtime():
    runtime.reset_auth_runtime()
    yield
    runtime.reset_auth_runtime()


@pytest.fixture
def project(tmp_path, monkeypatch):
    """Write config.yaml and skill folders in a temp project."""

    def write(names=("docs",), **config):
        path = tmp_path / "config.yaml"
        path.write_text(yaml.safe_dump({"sources": SOURCES, **config}, sort_keys=False), encoding="utf-8")
        monkeypatch.setenv("MAPPING_FILE", str(path))
        for name in names:
            folder = tmp_path / "skills" / name
            (folder / "references").mkdir(parents=True)
            (folder / "SKILL.md").write_text(
                f"---\nname: {name}\ndescription: Use for {name}.\n---\n\nRead references/a.md.\n",
                encoding="utf-8",
            )
            (folder / "references" / "a.md").write_text(f"ref {name}", encoding="utf-8")
        return tmp_path / "skills"

    return write


def _endpoint(name=""):
    """Build the server of one endpoint from config.yaml, without an index."""
    from opencrane.mcp.auth.config_model import load_mapping_data

    endpoints = parse_auth_endpoints(load_mapping_data(sk._mapping_file()), set(SOURCES))
    runtime.set_current_endpoint(name)
    with patch.object(s, "_get_indexed_chunk_types", return_value=set()), \
            patch.object(s, "_has_prose_navigation", return_value=False):
        mcp, _ = http_server._build_mcp(endpoints[name], "/mcp", http_server._noop_lifespan)
    return mcp._server


async def _served(server):
    """The names in ``skills/list``, or ``None`` when the extension is not advertised."""
    async with Client(server) as client:
        if EXTENSION_ID not in (client.server_capabilities.extensions or {}):
            return None
        result = await client.request(LIST_SKILLS, ListSkillsRequestParams())
        assert result.cache_scope == "private"
        return [skill.name for skill in result.skills]


# --- The skills key in config.yaml ---------------------------------------------------


def test_no_skills_key_loads_nothing(project):
    project()
    assert sk.load_project_skills() == []


def test_config_that_is_not_a_mapping_loads_nothing(project, tmp_path):
    project()
    (tmp_path / "config.yaml").write_text("- a\n", encoding="utf-8")
    assert sk.load_project_skills() == []


def test_loads_only_listed_skills_in_order(project):
    project(names=("a", "b", "c"), skills={"c": None, "a": {"sources": ["alpha"]}})
    assert [(x.name, x.sources) for x in sk.load_project_skills()] == [("c", ()), ("a", ("alpha",))]


@pytest.mark.parametrize("skills, message", [
    (["docs"], "must be a mapping"),
    ({"../docs": None}, "invalid skill name"),
    ({"docs": ["alpha"]}, "only 'sources'"),
    ({"docs": {"source": ["alpha"]}}, "only 'sources'"),
    ({"docs": {"sources": "alpha"}}, "non-empty list"),
    ({"docs": {"sources": []}}, "non-empty list"),
    ({"docs": {"sources": None}}, "non-empty list"),
    ({"docs": {"sources": ["gamma"]}}, "unknown sources"),
    ({"missing": None}, "does not exist"),
])
def test_invalid_list_is_an_error(project, skills, message):
    project(skills=skills)
    with pytest.raises(sk.SkillConfigError, match=message):
        sk.load_project_skills()


# --- Instruction-only content --------------------------------------------------------


@pytest.mark.parametrize("path, content, message", [
    ("run.sh", "ls", "not an instruction file"),
    ("Makefile", "all:", "not an instruction file"),
    ("a.txt", b"\xff\x00", "not UTF-8"),
    ("a.txt", "#!/bin/sh\nls", "is a script"),
    ("a.md", "Status:\n!`git status`\n", "a command"),
    ("a.md", "Status: !`git status`\n", "a command"),
    ("a.md", "```!\ngit status\n```\n", "a command"),
    ("a.md", "- ```!\n  git status\n  ```\n", "a command"),
    ("a.md", "> ```!\n> git status\n> ```\n", "a command"),
    ("a.md", "Run ```!\ngit status\n```\n", "a command"),
    ("a.md", "Status: !`git status\n--short`\n", "a command"),
    ("a.md", "Status:\ufeff!`git status`\n", "a command"),
    ("inner/SKILL.md", "---\nname: inner\ndescription: d\n---\n", "another skill"),
    ("SKILL.md", "no frontmatter", "cannot load"),
    ("SKILL.md", "---\nname: docs\ndescription: d\nallowed-tools: Bash\n---\n", "allowed-tools"),
    ("SKILL.md", "---\nname: docs\ndescription: d\nhooks: {}\n---\n", "hooks"),
])
def test_content_that_is_not_instructions_is_rejected(project, path, content, message):
    target = project(skills={"docs": None}) / "docs" / path
    target.parent.mkdir(exist_ok=True)
    target.write_bytes(content if isinstance(content, bytes) else content.encode())
    with pytest.raises(sk.SkillConfigError, match=message):
        sk.load_project_skills()


def test_symlink_is_rejected(project, tmp_path):
    folder = project(skills={"docs": None}) / "docs"
    (folder / "link.md").symlink_to(tmp_path / "config.yaml")
    with pytest.raises(sk.SkillConfigError, match="symlink"):
        sk.load_project_skills()


def test_symlinked_folder_is_rejected(project):
    folder = project(names=("docs", "other"), skills={"docs": None}) / "docs"
    folder.rename(folder.with_name("moved"))
    folder.symlink_to(folder.with_name("moved"))
    with pytest.raises(sk.SkillConfigError, match="symlink"):
        sk.load_project_skills()


def test_ordinary_code_and_optional_fields_are_accepted(project):
    folder = project(skills={"docs": None}) / "docs"
    (folder / "SKILL.md").write_text(
        "---\nname: docs\ndescription: d\nlicense: MIT\nmetadata: {team: docs}\n---\n\n"
        "Stop! `ls` lists files.\n\n```bash\nls\n```\n",
        encoding="utf-8",
    )
    (folder / "data.yaml").write_text("a: 1\n", encoding="utf-8")
    assert len(sk.load_project_skills()[0].catalog.files) == 3


# --- The skills key of an auth entry -------------------------------------------------


@pytest.mark.parametrize("value", ["docs", {"docs": None}, [1]])
def test_auth_skills_must_be_a_list_of_names(value):
    with pytest.raises(AuthConfigError, match="list of skill names"):
        parse_auth_endpoints({"auth": {"skills": value}}, set())


@pytest.mark.anyio
@pytest.mark.parametrize("auth", [{}, {"type": "none"}, {"type": "none", "default_sources": ["alpha"]}])
async def test_open_endpoint_serves_none_by_default(project, auth, caplog):
    project(skills={"docs": None}, auth=auth)
    assert await _served(_endpoint()) is None
    assert "serves no project skills" in caplog.text


@pytest.mark.anyio
async def test_open_endpoint_serves_the_named_skills(project):
    project(names=("docs", "other"), skills={"docs": None, "other": None},
            auth={"type": "none", "skills": ["docs"]})
    assert await _served(_endpoint()) == ["docs"]


@pytest.mark.anyio
async def test_empty_names_serve_none(project, caplog):
    project(skills={"docs": None}, auth={"type": "none", "skills": []})
    assert await _served(_endpoint()) is None
    assert "serves no project skills" not in caplog.text


def _oauth(**extra):
    return parse_auth_endpoints(
        {"auth": {"type": "oauth", "oidc": {"issuer": "https://i.example.com", "audience": "a"}, **extra}},
        set(),
    )[""]


@pytest.mark.parametrize("extra, expected", [
    ({}, ["docs", "other"]),
    ({"skills": ["other"]}, ["other"]),
    ({"allow_anonymous": True}, []),
    ({"allow_anonymous": True, "skills": ["docs"]}, ["docs"]),
])
def test_oauth_endpoint(project, extra, expected):
    project(names=("docs", "other"), skills={"docs": None, "other": None})
    assert [x.name for x in sk.endpoint_skills(_oauth(**extra), "/mcp")] == expected


def test_endpoint_cannot_name_an_unlisted_skill(project):
    project(auth={"type": "none", "skills": ["docs"]})
    with pytest.raises(sk.SkillConfigError, match="does not list"):
        _endpoint()


# --- The skills folder of a package ---------------------------------------------------


@pytest.fixture
def skills_dir(project, monkeypatch):
    """Point the server at a folder with the skills ``a`` and ``b``, which config.yaml does not list."""
    def write(**config):
        folder = project(names=("b", "a"), **config)
        (folder / ".hidden").mkdir()
        (folder / "notes.txt").write_text("not a skill", encoding="utf-8")
        monkeypatch.setenv("OPENCRANE_SKILLS_DIR", str(folder))
        return folder

    return write


def test_skills_dir_replaces_the_list_in_config(skills_dir):
    skills_dir(skills={"missing": None})
    assert [(skill.name, skill.sources) for skill in sk.load_project_skills()] == [("a", ()), ("b", ())]


def test_missing_skills_dir_serves_nothing(project, tmp_path, monkeypatch):
    project(skills={"docs": None})
    monkeypatch.setenv("OPENCRANE_SKILLS_DIR", str(tmp_path / "none"))
    assert sk.load_project_skills() == []


def test_empty_skills_dir_variable_uses_config(project, monkeypatch):
    project(skills={"docs": None})
    monkeypatch.setenv("OPENCRANE_SKILLS_DIR", "")
    assert [skill.name for skill in sk.load_project_skills()] == ["docs"]


def test_skills_dir_is_validated(skills_dir):
    (skills_dir() / "a" / "run.sh").write_text("ls", encoding="utf-8")
    with pytest.raises(sk.SkillConfigError, match="not an instruction file"):
        sk.load_project_skills()


@pytest.mark.anyio
@pytest.mark.parametrize("config, expected", [
    ({}, None),
    ({"auth": {"type": "none"}}, None),
    ({"auth": {"type": "none", "skills": ["a"]}}, ["a"]),
])
async def test_open_endpoint_serves_only_named_skills_of_the_skills_dir(skills_dir, config, expected):
    skills_dir(**config)
    assert await _served(_endpoint()) == expected


def test_endpoint_cannot_name_a_skill_missing_from_the_skills_dir(skills_dir):
    skills_dir(auth={"type": "none", "skills": ["docs"]})
    with pytest.raises(sk.SkillConfigError, match="OPENCRANE_SKILLS_DIR folder .* does not contain"):
        _endpoint()


# --- The source policy ---------------------------------------------------------------


@pytest.mark.anyio
async def test_each_named_endpoint_applies_its_own_sources(project):
    skills = {"docs": None, "secret": {"sources": ["alpha", "beta"]}}
    names = ["docs", "secret"]
    project(names=names, skills=skills, auth={
        "public": {"type": "none", "default_sources": ["alpha"], "skills": names},
        "full": {"type": "none", "default_sources": ["alpha", "beta"], "skills": names},
    })
    assert await _served(_endpoint("public")) == ["docs"]
    assert await _served(_endpoint("full")) == ["docs", "secret"]


@pytest.mark.anyio
async def test_same_server_filters_for_each_caller(project):
    project(names=("docs", "secret"), skills={"docs": None, "secret": {"sources": ["beta"]}},
            auth={"type": "none", "skills": ["docs", "secret"]})
    server = _endpoint()
    for allowed, expected in [(["alpha"], ["docs"]), (["alpha", "beta"], ["docs", "secret"]),
                              ([], ["docs"]), (["alpha"], ["docs"])]:
        runtime.set_allowed_sources(allowed)
        assert await _served(server) == expected


@pytest.mark.anyio
async def test_policy_error_hides_skills_with_sources(project):
    project(names=("docs", "secret"), skills={"docs": None, "secret": {"sources": ["beta"]}},
            auth={"type": "none", "skills": ["docs", "secret"]})
    server = _endpoint()
    with patch.object(runtime, "resolve_allowed_sources", side_effect=RuntimeError("no policy")):
        assert await _served(server) == ["docs"]


@pytest.mark.anyio
async def test_hidden_skill_looks_like_a_missing_one(project):
    project(names=("docs", "secret"), skills={"docs": None, "secret": {"sources": ["beta"]}},
            auth={"type": "none", "default_sources": ["alpha"], "skills": ["docs", "secret"]})
    async with Client(_endpoint()) as client:
        listed = await client.list_resources()
        assert [r.uri for r in listed.resources] == [
            "skill://docs/SKILL.md", "skill://docs/references/a.md"]
        read = await client.read_resource("skill://docs/references/a.md")
        assert read.contents[0].text == "ref docs"

        async def error(call, name):
            with pytest.raises(MCPError) as info:
                await call(f"skill://{name}/SKILL.md")
            return info.value.error.code, info.value.error.message.replace(name, "X")

        async def get(uri):
            return await client.request(GET_SKILL, GetSkillRequestParams(uri=uri))

        for call in (client.read_resource, get):
            assert await error(call, "secret") == await error(call, "missing")


# --- The stdio transport -------------------------------------------------------------


@pytest.fixture
def stdio_app(monkeypatch):
    """A new stdio server, because skills can be added to a server only once."""
    app = s.create_mcp_server(AsyncMock(return_value=[]), AsyncMock(), validate_input=False)
    monkeypatch.setattr(s, "app", app)
    return app


@pytest.mark.anyio
async def test_main_adds_skills_before_the_server_runs(project, stdio_app, monkeypatch):
    project(names=("docs", "secret"), skills={"docs": None, "secret": {"sources": ["beta"]}},
            auth={"type": "none", "default_sources": ["alpha"]})
    transport = Mock()
    transport.__aenter__ = AsyncMock(return_value=(Mock(), Mock()))
    transport.__aexit__ = AsyncMock(return_value=None)
    monkeypatch.setattr(s, "_extra_tools", {})
    with patch.object(s, "load_extra_tools", return_value={}), \
            patch.object(s, "check_embedding_settings"), \
            patch.object(s, "stdio_server", return_value=transport), \
            patch.object(stdio_app, "run", AsyncMock()):
        await s.main()
    assert await _served(stdio_app) == ["docs"]


@pytest.mark.anyio
async def test_stdio_serves_no_skills_with_an_unparseable_config(project, stdio_app, tmp_path, caplog):
    project()
    (tmp_path / "config.yaml").write_text("skills: [", encoding="utf-8")
    s._add_stdio_skills()
    assert await _served(stdio_app) is None
    assert "Serving no project skills" in caplog.text


def test_stdio_stops_on_an_invalid_skill(project, stdio_app):
    project(skills={"missing": None})
    with pytest.raises(sk.SkillConfigError):
        s._add_stdio_skills()
