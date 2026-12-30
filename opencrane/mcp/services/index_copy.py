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

# The open owner file of each copy that this process uses, by the path of the copy.
_owners: dict = {}


def can_copy() -> bool:
    """Whether this system has the file locks that a safe copy needs.

    Windows has no ``flock``. Without it, a copy could hold a half-written index.
    """
    return fcntl is not None


def copy_index(path: str) -> str:
    """Copy the database at *path* to a temporary directory and return the path of the copy.

    The copy is deleted when the process exits. A killed process leaves its
    copy, and a later call deletes it. Raises ``RuntimeError`` while another
    process has the database open, because a copy of a database that
    ``opencrane index`` writes would be incomplete.
    """
    _remove_stale_copies()
    root = Path(tempfile.mkdtemp(prefix=_PREFIX))
    copy = str(root / Path(path).name)
    owner = open(root / _OWNER_FILE, "w")
    fcntl.flock(owner, fcntl.LOCK_EX)
    _owners[copy] = owner
    try:
        _copy_unlocked(Path(path), Path(copy))
    except BaseException:
        _remove(copy)
        raise
    atexit.register(_remove, copy)
    logger.info(f"Serving a private copy of {path} from {copy}")
    return copy


def discard_copy(copy: str) -> None:
    """Stop the Milvus Lite server of a copy that cannot be used, and delete the copy."""
    # Closing the client leaves the in-process server running.
    from milvus_lite.server_manager import server_manager_instance

    server_manager_instance.release_server(copy)
    _remove(copy)


def _copy_unlocked(source: Path, target: Path) -> None:
    """Copy *source* while no other process has it open."""
    lock_path = source / _LOCK_FILE
    lock = open(lock_path) if lock_path.exists() else None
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


def _remove(copy: str) -> None:
    """Delete a copy of this process, if it is not deleted yet."""
    owner = _owners.pop(copy, None)
    if owner is None:
        return
    shutil.rmtree(Path(copy).parent, ignore_errors=True)
    owner.close()


def _remove_stale_copies() -> None:
    """Delete the copies of this user whose process no longer runs."""
    for root in Path(tempfile.gettempdir()).glob(f"{_PREFIX}*"):
        try:
            info = root.lstat()
            if info.st_uid != os.getuid() or time.time() - info.st_mtime < _MIN_STALE_SECONDS:
                continue
            # Append mode creates the file again when a killed process had
            # already deleted it, but not the rest of its copy.
            with open(root / _OWNER_FILE, "a") as owner:
                fcntl.flock(owner, fcntl.LOCK_EX | fcntl.LOCK_NB)
                shutil.rmtree(root, ignore_errors=True)
        except OSError:
            continue  # In use, or another server deleted it first.
