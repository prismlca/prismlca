"""The backup a work order takes of each model before it changes it, and the one a restore takes before it puts a
model back.

A backup is a restore point (engine/restore_point.py) in a file under ``backups/`` of the orchestration folder,
and a row that says which task it belongs to and what stood beside the model then: the whole binding record, the
model's current results (``idx_result``), its assumptions as they stood (a later worker may drop or replace one
of an earlier task) and the knowledge it used, at which version. Together they are what a restore puts back
(maintenance.py).

**Immutable, one per task and kind.** The file is written gzip-compressed (``bk-<id>.json.gz``) to a temporary
name, flushed, and renamed into place; the sha256 of the restore point's JSON — the bytes before compression — and
the file's size go into the row, and only then does the row exist. A retry of the task finds the row and reuses it
— never a second backup of a model it may already have changed. Every read checks the checksum first: a file whose
JSON does not match is refused, never restored from. A backup written before compression is a plain
``bk-<id>.json``; its checksum is over the same JSON bytes, so one check holds for both forms.

**Freed, not forgotten.** Under the storage limit (storage.py) a backup's file may be deleted while its row stays,
marked ``freed_at``: the work order still says what was backed up, and a restore of it answers ``backup_expired``
instead of failing on a missing file.

Reading the model happens under ``reservation.still()``: one consistent state, not a scenario's temporary
parameter values.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import os
import uuid
import zlib
from pathlib import Path
from typing import Any

from prism_lca.engine import model_fingerprint, reservation, restore_point
from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import store

KINDS = ("before_task", "before_restore")
#: How long a backup's file is kept at least; the newest backup of a model is kept longer (storage.py).
KEEP_DAYS = 30
SUFFIX = ".json.gz"
#: The form of a backup written before backups were compressed.
PLAIN_SUFFIX = ".json"


def folder(base: Path | None = None) -> Path:
    return (base or store.data_dir()) / "backups"


def paths(backup_id: str, base: Path | None = None) -> tuple[Path, Path]:
    """Where a backup's file is: compressed, as written now, or plain, as written before."""
    if not backup_id.startswith("bk-") or not backup_id[3:].replace("-", "").isalnum():
        raise PrismError("That is not a backup id.", code="backup_missing", status_code=404)
    where = folder(base)
    return where / f"{backup_id}{SUFFIX}", where / f"{backup_id}{PLAIN_SUFFIX}"


def remove(backup_id: str, base: Path | None = None) -> int:
    """Delete a backup's file, in whichever form it has; the bytes that freed."""
    freed = 0
    for path in paths(backup_id, base):
        try:
            size = path.stat().st_size
            path.unlink()
        except OSError:  # not there, or held open for a moment: a later sweep finds it again (storage.py)
            continue
        freed += size
    return freed


def expired() -> PrismError:
    return PrismError(
        "This backup's file was removed to save space, so the model cannot be put back from it.",
        code="backup_expired", status_code=410,
        hint=f"Backups are kept for {KEEP_DAYS} days, and the newest one of each model for as long as it is the "
             "newest.",
    )


def _write_atomically(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".part")
    with open(tmp, "wb") as fh:
        fh.write(data)
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, path)


def row(conn: Any, task_id: str, kind: str) -> dict | None:
    r = conn.execute("SELECT * FROM backup WHERE task_id = ? AND kind = ?", (task_id, kind)).fetchone()
    return dict(r) if r else None


def _beside(conn: Any, binding: dict) -> tuple[list[dict], list[dict], list[dict], list[dict]]:
    results = [dict(r) for r in conn.execute("SELECT * FROM idx_result WHERE model = ?", (binding["database"],))]
    assumptions = [dict(r) for r in conn.execute(
        "SELECT a.id, a.state, a.body FROM assumption a JOIN task t ON t.id = a.task_id WHERE t.binding_id = ? "
        "ORDER BY a.id", (binding["id"],))]
    knowledge = [dict(r) for r in conn.execute(
        "SELECT * FROM knowledge_use WHERE binding_id = ? ORDER BY knowledge_id", (binding["id"],))]
    seen = [dict(r) for r in conn.execute(
        "SELECT * FROM knowledge_seen WHERE binding_id = ? ORDER BY knowledge_id, version", (binding["id"],))]
    return results, assumptions, knowledge, seen


def take(task_id: str, kind: str = "before_task") -> dict:
    """The task's backup of its model, taken now — or the one it took before."""
    if kind not in KINDS:
        raise ValueError(kind)
    with store.reading() as conn:
        found = row(conn, task_id, kind) if conn else None
        if found:
            return found
        task = conn.execute("SELECT binding_id FROM task WHERE id = ?", (task_id,)).fetchone() if conn else None
        binding = conn.execute("SELECT * FROM binding WHERE id = ? AND state != 'deleted'",
                               (task["binding_id"],)).fetchone() if task and task["binding_id"] else None
    if binding is None:
        raise PrismError("The task has no model to back up.", code="backup_no_model", status_code=409)
    binding = dict(binding)
    with reservation.still():
        point = restore_point.capture(binding["database"])
        fingerprint = model_fingerprint.compute(binding["database"])["model"]
    if point.get("birth") != binding["birth"]:
        raise PrismError(f"'{binding['database']}' is not the model this product was bound to.",
                         code="backup_other_model", status_code=409)
    data = json.dumps(point, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    packed = gzip.compress(data, mtime=0)
    backup_id = f"bk-{uuid.uuid4()}"
    path = paths(backup_id)[0]
    _write_atomically(path, packed)
    with store.writing() as conn:
        found = row(conn, task_id, kind)
        if found:  # another call of the same task got there first: its backup stands
            path.unlink(missing_ok=True)
            return found
        results, assumptions, knowledge, seen = _beside(conn, binding)
        conn.execute(
            "INSERT INTO backup (id, kind, task_id, binding_id, model, birth, content, fingerprint, sha256, binding, "
            "results, assumptions, knowledge, seen, created_at, bytes) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (backup_id, kind, task_id, binding["id"], binding["database"], binding["birth"], point["content"],
             fingerprint, hashlib.sha256(data).hexdigest(), json.dumps(binding, ensure_ascii=False),
             json.dumps(results, ensure_ascii=False), json.dumps(assumptions, ensure_ascii=False),
             json.dumps(knowledge, ensure_ascii=False), json.dumps(seen, ensure_ascii=False), now_iso(), len(packed)),
        )
        return row(conn, task_id, kind)  # type: ignore[return-value]


def get(backup_id: str) -> dict:
    with store.reading() as conn:
        r = conn.execute("SELECT * FROM backup WHERE id = ?", (backup_id,)).fetchone() if conn else None
    if r is None:
        raise PrismError("That backup no longer exists.", code="backup_missing", status_code=404)
    return dict(r)


def _corrupt() -> PrismError:
    return PrismError("The backup's file was changed since it was written, so it is not restored from.",
                      code="backup_corrupt", status_code=409)


def _json_bytes(backup_id: str) -> bytes:
    """The restore point's JSON as written, from the compressed file or the plain one."""
    packed, plain = paths(backup_id)
    try:
        raw = packed.read_bytes()
    except FileNotFoundError:
        raw = None
    if raw is not None:
        try:
            return gzip.decompress(raw)
        except (OSError, EOFError, zlib.error) as exc:  # a broken gzip stream fails its own CRC or ends early
            raise _corrupt() from exc
    try:
        return plain.read_bytes()
    except FileNotFoundError as exc:
        raise PrismError("The backup's file is missing.", code="backup_missing", status_code=409,
                         hint="It cannot be restored from.") from exc


def point(backup: dict) -> dict:
    """The backup's restore point as JSON data, after its checksum held."""
    if backup.get("freed_at"):
        raise expired()
    data = _json_bytes(backup["id"])
    if hashlib.sha256(data).hexdigest() != backup["sha256"]:
        raise _corrupt()
    return json.loads(data)
