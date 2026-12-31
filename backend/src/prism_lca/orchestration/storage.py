"""What the orchestration mode keeps on disk beside its database, how much that is, and freeing what is no longer
needed.

Two kinds of files grow with use: the backups a work order takes of each model before it changes it (backups.py,
``backups/``) and the originals of imported product lists (importer.py, ``sources/``). Without a limit both grow
with every work order and every delivery of a list, for good.

**Backups.** A backup's file stays while it is the newest backup of its model — by birth, so a renamed model is still
one model — or younger than ``backups.KEEP_DAYS`` days. Never freed, whatever its age: a backup of a task or a run
that has not ended (a retry reuses it, and the person deciding about a paused run may need it) and one a planned
restore refers to (the retry of that restore reads it again). Freeing deletes the file and keeps the row, marked
``freed_at``: the work order still says what was backed up, and a restore of it answers ``backup_expired``.

**Originals.** The newest ``KEEP_ORIGINALS`` snapshots of each source keep their file; older ones lose it and keep
their rows. Nothing reads an older original: a product's history and every preview compare the normalized revisions
in the database. The newest is the one a re-import with a corrected mapping opens again by its upload id; the two
before it let a person look at the deliveries a bad one replaced. A file is named by its hash and shared by every
snapshot that imported the same bytes, so it stays while any snapshot still needs it.

**Versions** a person saved (versions.py) stand in the database and are never freed here; the summary says what part of
it they are.

**Photos** saved of the products (photos.py) stay as long as their portfolio and are never freed here either.

**Pending uploads** nobody imported go after a day (importer.py).

**When.** Each time a work order starts a run (:func:`tidy`, bounded to ``AUTO_LIMIT`` files of each kind, so a start
never waits on a backlog) and on request (``POST /storage/free``), which also takes the leftovers of interrupted
writes. The summary (``GET /storage``) reads sizes with ``os.stat`` only, never a file's content.

All of it happens under the orchestration file's lock (``store.pinned``): an import moving its original into place,
a restore being planned and a portfolio being deleted never meet a sweep halfway.
"""
from __future__ import annotations

import json
import os
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

from prism_lca import _log
from prism_lca.engine._store import now_iso
from prism_lca.orchestration import backups, importer, photos, store, version_rows
from prism_lca.orchestration.runs import FINAL

#: How many snapshots of each source keep their original file (why three: see the module docstring).
KEEP_ORIGINALS = 3
#: At most this many files of each kind go when a work order starts.
AUTO_LIMIT = 200
#: A file in ``backups/`` without a row is a backup being written — its row follows within moments — or one whose
#: writer stopped before the row. Only the second kind is this old.
STRAY_AGE_S = 24 * 3600
#: Run states nothing more happens in.
RUN_ENDED = ("done", "cancelled")

_EXPIRED = f"""
    SELECT b.id FROM backup b JOIN task t ON t.id = b.task_id JOIN run r ON r.id = t.run_id
    WHERE b.freed_at IS NULL AND b.created_at < ?
      AND r.state IN ({','.join('?' * len(RUN_ENDED))}) AND t.state IN ({','.join('?' * len(FINAL))})
      AND EXISTS (SELECT 1 FROM backup n WHERE n.birth = b.birth AND n.created_at > b.created_at)
      AND NOT EXISTS (SELECT 1 FROM operation o WHERE o.task_id = b.task_id AND o.kind = 'restore'
                      AND o.state = 'planned' AND json_extract(o.payload, '$.backup') = b.id)
    ORDER BY b.created_at LIMIT ?
"""


@dataclass
class _Plan:
    #: Backups whose file goes; their rows are marked freed.
    backups: list[str] = field(default_factory=list)
    #: Files in ``backups/`` no backup needs (see :func:`_strays`).
    strays: list[Path] = field(default_factory=list)
    originals: list[Path] = field(default_factory=list)
    pending: list[Path] = field(default_factory=list)


def _files(folder: Path) -> list[os.DirEntry]:
    try:
        return [e for e in os.scandir(folder) if e.is_file()]
    except FileNotFoundError:
        return []


def _size(path: Path) -> int:
    try:
        return path.stat().st_size
    except OSError:
        return 0


def _lists(paths: list[Path]) -> int:
    """How many product lists the files are: a list's original comes with a ``.json`` that names it."""
    return sum(1 for p in paths if p.suffix != ".json")


def _first(paths: list[Path], limit: int | None) -> list[Path]:
    """The files of the first ``limit`` lists, a list's ``.json`` with it."""
    if limit is None:
        return paths
    stems = sorted({p.stem for p in paths})[:limit]
    return [p for p in paths if p.stem in stems]


def _strays(conn: sqlite3.Connection, base: Path) -> list[Path]:
    """Files in ``backups/`` that no backup needs: of a freed row (its deletion failed or was cut short), and of no
    row at all — a write that stopped before its row, or its temporary file — once no writer can still be at it."""
    rows = dict(conn.execute("SELECT id, freed_at IS NOT NULL FROM backup").fetchall())
    cutoff = time.time() - STRAY_AGE_S
    out = []
    for entry in _files(backups.folder(base)):
        freed = rows.get(entry.name.split(".", 1)[0])
        try:
            if freed or (freed is None and entry.stat().st_mtime < cutoff):
                out.append(Path(entry.path))
        except OSError:
            continue
    return out


def _old_originals(conn: sqlite3.Connection, base: Path) -> list[Path]:
    """Originals no snapshot among its source's newest ``KEEP_ORIGINALS`` refers to."""
    needed = {json.loads(origin).get("sha256") for (origin,) in conn.execute(
        "SELECT origin FROM (SELECT origin, ROW_NUMBER() OVER (PARTITION BY source_id ORDER BY taken_at DESC) AS n "
        "FROM source_snapshot) WHERE n <= ?", (KEEP_ORIGINALS,))}
    return [Path(e.path) for e in _files(importer.sources_dir(base)) if Path(e.name).stem not in needed]


def _plan(conn: sqlite3.Connection, base: Path, limit: int | None) -> _Plan:
    cutoff = (datetime.now(UTC) - timedelta(days=backups.KEEP_DAYS)).isoformat()
    ids = [r[0] for r in conn.execute(_EXPIRED, (cutoff, *RUN_ENDED, *FINAL, -1 if limit is None else limit))]
    return _Plan(
        backups=ids,
        # Only on request: leftovers come from interrupted writes, and finding them lists every backup there is.
        strays=_strays(conn, base) if limit is None else [],
        originals=_first(_old_originals(conn, base), limit),
        pending=_first(importer.stale_uploads(base), limit),
    )


def _nothing() -> dict:
    return {"bytes": 0, "backups": 0, "originals": 0, "pending": 0, "leftovers": 0}


def free(limit: int | None = None) -> dict:
    """Delete what the rules allow, at most ``limit`` files of each kind; what that freed, in bytes and counts."""
    out = _nothing()
    with store.pinned() as base:
        with store.reading(base) as conn:
            if conn is None:  # no orchestration data: nothing to free, and no file created for it
                return out
        with store.writing(base) as conn:
            plan = _plan(conn, base, limit)
            now = now_iso()
            conn.executemany("UPDATE backup SET freed_at = ? WHERE id = ? AND freed_at IS NULL",
                             [(now, backup_id) for backup_id in plan.backups])
        # The rows are marked first: a file gone under a row that still offered it would fail a restore as
        # "missing" rather than "expired". A file that cannot be deleted now is a leftover the next free takes.
        out["bytes"] += sum(backups.remove(backup_id, base) for backup_id in plan.backups)
        out["backups"] = len(plan.backups)
        for key, paths in (("leftovers", plan.strays), ("originals", plan.originals), ("pending", plan.pending)):
            gone = []
            for path in paths:
                size = _size(path)
                try:
                    path.unlink()
                except OSError:
                    continue
                out["bytes"] += size
                gone.append(path)
            out[key] = len(gone) if key == "leftovers" else _lists(gone)
    return out


def tidy() -> None:
    """The automatic occasion, a work order's start: a bounded :func:`free` that never fails its caller."""
    try:
        free(AUTO_LIMIT)
    except Exception as exc:  # housekeeping: the start it follows has happened and stands
        _log.swallowed(exc, "storage.tidy")


def summary() -> dict:
    """What the orchestration data takes on disk, and what :func:`free` would release now. Sizes by ``os.stat``."""
    rules = {"backup_days": backups.KEEP_DAYS, "originals_per_source": KEEP_ORIGINALS,
             "pending_hours": importer.PENDING_TTL_S // 3600}
    with store.pinned() as base:
        with store.reading(base) as conn:
            if conn is None:
                return {"exists": False, "total_bytes": 0, "database": {"bytes": 0},
                        "backups": {"bytes": 0, "count": 0, "freed": 0}, "sources": {"bytes": 0, "count": 0},
                        "pending": {"bytes": 0, "count": 0}, "versions": {"bytes": 0, "count": 0}, "photos": {"bytes": 0, "count": 0},
                        "free": _nothing(), "rules": rules}
            kept, freed = conn.execute("SELECT COUNT(*) - COUNT(freed_at), COUNT(freed_at) FROM backup").fetchone()
            plan = _plan(conn, base, None)
            versions = version_rows.stored_bytes(conn)
        database = sum(_size(base / f"{store.DB_NAME}{suffix}") for suffix in ("", "-wal", "-shm"))
        backup_bytes = sum(_size(Path(e.path)) for e in _files(backups.folder(base)))
        originals = [Path(e.path) for e in _files(importer.sources_dir(base))]
        pending = [Path(e.path) for e in _files(importer.sources_dir(base) / "pending")]
        sources_bytes, pending_bytes = sum(_size(p) for p in originals), sum(_size(p) for p in pending)
        pictures = [_size(Path(e.path)) for e in _files(photos.folder(base))]
        would = _nothing()
        would.update(backups=len(plan.backups), leftovers=len(plan.strays), originals=_lists(plan.originals),
                     pending=_lists(plan.pending))
        would["bytes"] = (sum(_size(p) for backup_id in plan.backups for p in backups.paths(backup_id, base))
                          + sum(_size(p) for p in [*plan.strays, *plan.originals, *plan.pending]))
    return {
        "exists": True,
        "total_bytes": database + backup_bytes + sources_bytes + pending_bytes + sum(pictures),
        "database": {"bytes": database},
        "backups": {"bytes": backup_bytes, "count": kept, "freed": freed},
        "sources": {"bytes": sources_bytes, "count": _lists(originals)},
        "pending": {"bytes": pending_bytes, "count": _lists(pending)},
        "photos": {"bytes": sum(pictures), "count": len(pictures)},
        "versions": versions,  # part of the database's bytes
        "free": would,
        "rules": rules,
    }
