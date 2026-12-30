"""Each stdio server searches its own copy of a Milvus Lite index."""
import asyncio
import contextlib
import fcntl
import os
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest

from opencrane.mcp import server
from opencrane.mcp.services import index_copy
from opencrane.mcp.services.milvus_client import MilvusService


@pytest.fixture
def temp_root(tmp_path, monkeypatch):
    root = tmp_path / "tmp"
    root.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(root))
    registered = []
    monkeypatch.setattr(index_copy.atexit, "register", lambda f, *a: registered.append((f, a)))
    yield root
    for function, args in registered:
        function(*args)


@pytest.fixture
def index(tmp_path):
    db = tmp_path / "milvus.db"
    (db / "collections").mkdir(parents=True)
    (db / "collections" / "data").write_text("rows")
    (db / "LOCK").write_text("")
    return db


def _age(path, seconds=3600):
    old = time.time() - seconds
    os.utime(path, (old, old))


def test_copies_the_data_without_the_lock_file(temp_root, index):
    copy = Path(index_copy.copy_index(str(index)))
    assert copy != index and copy.name == "milvus.db"
    assert (copy / "collections" / "data").read_text() == "rows"
    assert not (copy / "LOCK").exists()


def test_copies_an_index_without_a_lock_file(temp_root, index):
    (index / "LOCK").unlink()
    assert (Path(index_copy.copy_index(str(index))) / "collections" / "data").exists()


def test_copy_of_a_read_only_index_is_writable(temp_root, index):
    (index / "collections").chmod(0o500)
    index.chmod(0o500)
    try:
        copy = Path(index_copy.copy_index(str(index)))
        (copy / "collections" / "new").write_text("x")
    finally:
        index.chmod(0o700)
        (index / "collections").chmod(0o700)


def test_several_servers_can_copy_at_once(temp_root, index):
    with open(index / "LOCK") as other:
        fcntl.flock(other, fcntl.LOCK_SH)
        assert index_copy.copy_index(str(index)) != index_copy.copy_index(str(index))


def test_an_index_in_use_is_not_copied(temp_root, index):
    with open(index / "LOCK") as writer:
        fcntl.flock(writer, fcntl.LOCK_EX)
        with pytest.raises(RuntimeError, match="Another process has the index"):
            index_copy.copy_index(str(index))
    assert list(temp_root.iterdir()) == []


def test_deletes_only_the_copies_of_dead_servers(temp_root, index):
    live = Path(index_copy.copy_index(str(index))).parent
    dead, recent, empty = (temp_root / f"opencrane-index-{n}" for n in ("dead", "recent", "empty"))
    for root in (dead, recent, empty):
        root.mkdir()
    (dead / "OWNER").write_text("")
    (recent / "OWNER").write_text("")
    for root in (live, dead, empty):
        _age(root)
    index_copy.copy_index(str(index))
    assert live.exists() and recent.exists()
    assert not dead.exists() and not empty.exists()


def test_deletes_the_rest_of_a_copy_that_lost_its_owner_file(temp_root, index):
    root = temp_root / "opencrane-index-half"
    (root / "milvus.db").mkdir(parents=True)
    _age(root)
    index_copy.copy_index(str(index))
    assert not root.exists()


class Service:
    """A Milvus service whose client is itself."""

    collection_name = "c"
    ready = True
    load_error = None

    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.client = self

    def has_collection(self, name):
        return self.ready

    def load_collection(self):
        if self.load_error:
            raise self.load_error


@pytest.fixture
def stdio(index, monkeypatch):
    """A stdio server on the index, with a fake Milvus service."""
    monkeypatch.setenv("MILVUS_DB_PATH", str(index))
    monkeypatch.setattr(server, "_copy_lite_index", True)
    monkeypatch.setattr(server, "_milvus_service", None)
    monkeypatch.setattr(server, "_chunk_types_cache", None)
    monkeypatch.setattr(server, "MilvusService", Service)
    return monkeypatch


def test_the_stdio_server_opens_a_copy(temp_root, stdio):
    assert server.get_milvus_service().kwargs["lite_path"].startswith(str(temp_root))


def test_other_transports_open_the_original(temp_root, stdio):
    stdio.setattr(server, "_copy_lite_index", False)
    assert server.get_milvus_service().kwargs == {}


def test_windows_opens_the_original(temp_root, stdio):
    stdio.setattr(index_copy, "fcntl", None)
    assert server.get_milvus_service().kwargs == {}


@pytest.mark.parametrize(
    "url", ["http://milvus:19530", "HTTPS://milvus", "tcp://milvus:19530", "grpc://milvus:19530", "unix:/milvus.sock"]
)
def test_a_server_url_in_milvus_db_path_is_not_a_local_index(temp_root, stdio, url):
    stdio.setenv("MILVUS_DB_PATH", url)
    assert server.get_milvus_service().kwargs == {}


def test_a_copy_that_does_not_load_is_deleted(temp_root, stdio):
    stdio.setattr(Service, "load_error", RuntimeError("load failed"))
    for _ in range(2):
        with pytest.raises(RuntimeError, match="load failed"):
            server.get_milvus_service()
    assert list(temp_root.iterdir()) == []


def test_an_index_without_the_collection_is_read_again(temp_root, stdio):
    stdio.setattr(Service, "ready", False)
    assert server._get_indexed_chunk_types() == set()
    with pytest.raises(RuntimeError, match="Run 'opencrane index' first"):
        server.get_milvus_service()
    assert list(temp_root.iterdir()) == []
    stdio.setattr(Service, "ready", True)
    assert server.get_milvus_service() is server.get_milvus_service()


def test_two_servers_open_their_copies_of_a_real_index(tmp_path, temp_root, monkeypatch):
    db = tmp_path / "real" / "milvus.db"
    db.parent.mkdir()
    build = (
        "from opencrane.mcp.services.milvus_client import MilvusService as M;"
        "s=M(collection_name='two'); s.create_collection(dim=4); s.client.close()"
    )
    env = {**os.environ, "MILVUS_DB_PATH": str(db)}
    env.pop("COVERAGE_PROCESS_START", None)
    subprocess.run([sys.executable, "-c", build], env=env, check=True, capture_output=True, timeout=120)
    first = MilvusService(collection_name="two", lite_path=index_copy.copy_index(str(db)))
    second = MilvusService(collection_name="two", lite_path=index_copy.copy_index(str(db)))
    assert first.client.has_collection("two") and second.client.has_collection("two")


def test_a_server_without_an_index_neither_creates_nor_locks_it(tmp_path, monkeypatch):
    db = tmp_path / "milvus.db"
    monkeypatch.setenv("MILVUS_DB_PATH", str(db))
    monkeypatch.setattr(server, "_copy_lite_index", True)
    monkeypatch.setattr(server, "_milvus_service", None)
    monkeypatch.setattr(server, "_chunk_types_cache", None)
    assert server._get_indexed_chunk_types() == set()
    with pytest.raises(RuntimeError, match="Run 'opencrane index' first"):
        server.get_milvus_service()
    assert not db.exists()


@pytest.mark.parametrize("error", [None, SystemExit(1)])
def test_main_copies_the_index_only_while_it_runs(monkeypatch, error):
    seen = []

    async def serve():
        seen.append(server._copy_lite_index)
        if error:
            raise error

    monkeypatch.setattr(server, "_serve_stdio", serve)
    with contextlib.suppress(SystemExit):
        asyncio.run(server.main())
    assert seen == [True] and server._copy_lite_index is False
