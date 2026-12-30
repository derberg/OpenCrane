"""Private copy of a Milvus Lite database for one stdio server process.

Milvus Lite 3 holds an exclusive lock on the database directory while it is
open. Each MCP client starts its own stdio server, so with one shared directory
only the first server could search.
"""

import atexit
import logging
import os
import shutil
import tempfile
import time
from pathlib import Path

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None

logger = logging.getLogger(__name__)

_LOCK_FILE = "LOCK"  # The lock file of Milvus Lite, in the database directory.
_OWNER_FILE = "OWNER"  # Locked by the process that uses the copy.
_PREFIX = "opencrane-index-"
# A new copy has no owner lock for a moment, so the cleanup skips recent ones.
_MIN_STALE_SECONDS = 60


def copy_index(path: str) -> str:
    """Copy the database at *path* to a temporary directory and return the path of the copy.

    The copy is deleted when the process exits. A killed process leaves its
    copy, and the next call deletes it. Raises ``RuntimeError`` while another
    process has the database open, because a copy of a database that
    ``opencrane index`` writes would be incomplete.
    """
    _remove_stale_copies()
    root = Path(tempfile.mkdtemp(prefix=_PREFIX))
    owner = open(root / _OWNER_FILE, "w")
    if fcntl is not None:
        fcntl.flock(owner, fcntl.LOCK_EX)
    copy = root / Path(path).name
    try:
        _copy_unlocked(Path(path), copy)
    except BaseException:
        _remove(root, owner)
        raise
    atexit.register(_remove, root, owner)
    logger.info(f"Serving a private copy of {path} from {copy}")
    return str(copy)


def _copy_unlocked(source: Path, target: Path) -> None:
    """Copy *source* while no other process has it open."""
    lock_path = source / _LOCK_FILE
    lock = open(lock_path) if fcntl is not None and lock_path.exists() else None
    try:
        if lock is not None:
            try:
                # Shared, so that several servers can copy at the same time.
                fcntl.flock(lock, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError(
                    f"Another process has the index at {source} open, for example "
                    "'opencrane index' or an HTTP server. Try again when it is done."
                ) from exc
        shutil.copytree(
            source, target, ignore=shutil.ignore_patterns(_LOCK_FILE), copy_function=shutil.copyfile
        )
    finally:
        if lock is not None:
            lock.close()
    # copytree keeps the mode of the directories, and Milvus Lite writes to them.
    for directory, _, _ in os.walk(target):
        os.chmod(directory, 0o700)


def _remove(root: Path, owner) -> None:
    owner.close()
    shutil.rmtree(root, ignore_errors=True)


def _remove_stale_copies() -> None:
    """Delete the copies of this user whose process no longer runs."""
    if fcntl is None:
        return
    for root in Path(tempfile.gettempdir()).glob(f"{_PREFIX}*"):
        try:
            info = root.lstat()
            if info.st_uid != os.getuid() or time.time() - info.st_mtime < _MIN_STALE_SECONDS:
                continue
            with open(root / _OWNER_FILE) as owner:
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                shutil.rmtree(root, ignore_errors=True)
        except OSError:
            continue  # In use, or another server deleted it first.
