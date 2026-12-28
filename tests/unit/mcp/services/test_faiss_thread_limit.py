"""faiss runs on one thread on macOS, where its OpenMP copy clashes with torch's."""

import os
import subprocess
import sys
import types
from unittest.mock import patch

import pytest

from opencrane.mcp.services import milvus_client


@pytest.fixture
def fake_faiss(monkeypatch):
    """A faiss that records OMP_NUM_THREADS each time its OpenMP runtime is started."""
    seen = []
    module = types.ModuleType("faiss")
    module.omp_get_max_threads = lambda: seen.append(os.environ.get("OMP_NUM_THREADS"))
    monkeypatch.setitem(sys.modules, "faiss", module)
    return seen


@pytest.mark.parametrize("original", [None, "4"])
def test_macos_starts_faiss_with_one_thread_and_restores_the_variable(monkeypatch, fake_faiss, original):
    monkeypatch.setattr(milvus_client.sys, "platform", "darwin")
    if original is None:
        monkeypatch.delenv("OMP_NUM_THREADS", raising=False)
    else:
        monkeypatch.setenv("OMP_NUM_THREADS", original)

    milvus_client._limit_faiss_threads()

    assert fake_faiss == ["1"]
    assert os.environ.get("OMP_NUM_THREADS") == original


def test_other_platforms_keep_the_faiss_default(monkeypatch, fake_faiss):
    monkeypatch.setattr(milvus_client.sys, "platform", "linux")

    milvus_client._limit_faiss_threads()

    assert fake_faiss == []


@pytest.mark.parametrize("db_path, expected", [("lite.db", ["limit", "connect"]), ("", ["connect"])])
def test_only_a_milvus_lite_connection_limits_faiss_before_it_connects(monkeypatch, tmp_path, db_path, expected):
    monkeypatch.setenv("MILVUS_DB_PATH", str(tmp_path / db_path) if db_path else "")
    calls = []
    with patch.object(milvus_client, "MilvusClient", side_effect=lambda **_: calls.append("connect")), \
         patch.object(milvus_client, "_limit_faiss_threads", side_effect=lambda: calls.append("limit")):
        milvus_client.MilvusService()

    assert calls == expected


@pytest.mark.skipif(sys.platform != "darwin", reason="needs the macOS faiss wheel with its own libomp")
def test_limit_reaches_threads_started_later():
    """Milvus Lite builds the index on its own thread, not on the one that connects."""
    code = (
        "import threading\n"
        "from opencrane.mcp.services import milvus_client\n"
        "milvus_client._limit_faiss_threads()\n"
        "import faiss\n"
        "t = threading.Thread(target=lambda: print(faiss.omp_get_max_threads()))\n"
        "t.start(); t.join()\n"
    )
    env = {**os.environ, "OMP_NUM_THREADS": "4"}
    result = subprocess.run([sys.executable, "-c", code], env=env, capture_output=True, text=True)

    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "1"
