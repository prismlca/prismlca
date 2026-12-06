"""Where the orchestration data lives, how a request opens it, and how it is removed.

One SQLite file per workspace: ``prism_meta/orchestration/orchestration.db`` (WAL, foreign keys on), with
``sources/`` beside it for the original files of every import. The path is the active workspace's,
resolved once when a request opens the file — a whole request reads and writes one workspace even if the
user switches to another while it runs (``pinned`` holds one folder across several steps).

Every connection, reading or writing, is opened under the file's lock and closed before the lock is
released; SQLite checkpoints the WAL on that last close. Whoever holds the lock therefore finds one
complete file and no connection on it: two requests from the server's thread pool never meet halfway,
and a workspace backup (a tar of the project folder) takes the lock first (``project_backup``), so it never
catches the file, or an original being moved into ``sources/``, in the middle of a write.
"""
from __future__ import annotations

import shutil
import sqlite3
import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from prism_lca.engine import project_backup, workspace_gate
from prism_lca.engine._store import now_iso, prism_meta_dir
from prism_lca.errors import PrismError
from prism_lca.orchestration import schema

DIRNAME = "orchestration"
DB_NAME = "orchestration.db"

_locks: dict[str, threading.RLock] = {}
_locks_guard = threading.Lock()


def data_dir() -> Path:
    """The active workspace's orchestration folder — everything the mode keeps, and nothing else."""
    return prism_meta_dir() / DIRNAME


def _lock_for(path: Path) -> threading.RLock:
    with _locks_guard:
        return _locks.setdefault(str(path), threading.RLock())


def _open(path: Path) -> sqlite3.Connection:
    conn = sqlite3.connect(path, timeout=10, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


def exists() -> bool:
    return (data_dir() / DB_NAME).exists()


@contextmanager
def pinned() -> Iterator[Path]:
    """The active workspace's folder, resolved once and locked: for a request whose steps must all meet
    the same workspace — a database write and the files that go with it. Pass the folder on to
    ``reading``/``writing``; the lock is re-entrant. Inside the workspace gate, like every other store, and
    resolved inside it: no switch, and no backup restored over the workspace, comes before the block ends."""
    with workspace_gate.one_workspace():
        folder = data_dir()
        with _lock_for(folder / DB_NAME):
            yield folder


@contextmanager
def held() -> Iterator[None]:
    """No connection open and none opened until the block ends — what a workspace backup waits for."""
    with pinned():
        yield


project_backup.hold_while_archiving(held)


@contextmanager
def reading(folder: Path | None = None) -> Iterator[sqlite3.Connection | None]:
    """A connection for reading, or None while the workspace has no orchestration data at all.

    Reading never creates the file: opening the Orchestration page in a workspace leaves no trace there.
    A file from an older build is brought up to date first (migrating writes, hence the lock).
    """
    with workspace_gate.one_workspace():
        path = (folder or data_dir()) / DB_NAME
        if not path.exists():
            yield None
            return
        with _lock_for(path):
            conn = _open(path)
            try:
                schema.migrate(conn)
                yield conn
            finally:
                conn.close()


@contextmanager
def writing(folder: Path | None = None) -> Iterator[sqlite3.Connection]:
    """A connection inside one write transaction, creating the file on first use. Commits when the block
    ends, rolls back when it raises."""
    with workspace_gate.one_workspace():
        folder = folder or data_dir()
        path = folder / DB_NAME
        with _lock_for(path):
            folder.mkdir(parents=True, exist_ok=True)
            conn = _open(path)
            try:
                schema.migrate(conn)
                if conn.execute("SELECT 1 FROM meta WHERE key = 'created_at'").fetchone() is None:
                    conn.execute("INSERT INTO meta (key, value) VALUES ('created_at', ?)", (now_iso(),))
                conn.execute("BEGIN IMMEDIATE")
                try:
                    yield conn
                except BaseException:
                    conn.execute("ROLLBACK")
                    raise
                conn.execute("COMMIT")
            finally:
                conn.close()


def remove_data() -> dict:
    """Delete ``prism_meta/orchestration/`` of the active workspace — and nothing else.

    Models, chats, studies, reports and the audit log live elsewhere and are not looked at. Waits for a
    write that is under way to finish, so no request is left writing into a folder that is gone.
    """
    with pinned() as folder:
        if not folder.exists():
            return {"removed": False}
        # A reader's connection may still be open on some platforms for a moment; one short retry covers
        # it, a second failure is reported rather than leaving half a folder silently.
        for attempt in range(3):
            try:
                shutil.rmtree(folder)
                break
            except OSError as exc:
                if attempt == 2:
                    raise PrismError(
                        "The orchestration data could not be removed completely.",
                        code="orchestration_remove_failed",
                        hint=f"Close other programs that may hold files in {folder} and try again. ({exc})",
                        status_code=409,
                    ) from exc
                time.sleep(0.2)
    return {"removed": True}
