"""A workspace backup holds every writer back while the archive is written.

bw2data writes its SQLite files in place (rollback journal). An edit that commits while tar copies
``lci/databases.db`` leaves pages from before and after it in the archive, a copy that restores to a corrupt
workspace. Edits from the window, the chat and MCP clients run under the project lock, and the backup holds it for
the whole archive. These tests stop the archive in the middle of ``databases.db``, send an edit through its route,
and look at both: the edit waits for the archive, and the archived database is whole and holds the state from
before the edit.

Nothing here decides on wall-clock time: whether the edit had to wait for the project lock is read off the lock
itself, at the moment the edit asks for it.
"""
from __future__ import annotations

import json
import sqlite3
import tarfile
import threading
import uuid
from pathlib import Path

import pytest

from prism_lca.engine import commands, ecoinvent, lca

#: How long a paused archive waits for the test if the test never gets to release it (only on broken code).
PAUSE_AT_MOST_S = 30
#: Enough rows that the model fills pages in both halves of the file.
ROWS = 3000

ROUTES = (
    ("/api/v1/system/backup", "directory"),
    ("/api/v1/projects/backup", "dir_backup"),
)


class _LockSpy:
    """Stands in for the project lock's inner lock and reports, for the first thread other than ``owner`` that
    asks for it after ``armed`` is set, whether it got the lock at once or had to wait for it."""

    def __init__(self, inner, armed: threading.Event) -> None:
        self._inner = inner
        self._armed = armed
        self.owner: int | None = None
        self.had_to_wait = threading.Event()
        self.got_it_at_once = threading.Event()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        watched = (self._armed.is_set() and threading.get_ident() != self.owner
                   and not (self.had_to_wait.is_set() or self.got_it_at_once.is_set()))
        if watched and blocking:
            if self._inner.acquire(False):
                self.got_it_at_once.set()
                return True
            self.had_to_wait.set()
        return self._inner.acquire(blocking, timeout)

    def release(self) -> None:
        self._inner.release()

    def _is_owned(self) -> bool:
        return self._inner._is_owned()


def _pause_in_the_middle_of(name: str, monkeypatch) -> tuple[threading.Event, threading.Event, list[int]]:
    """tar copies the file ending in ``name`` half, then waits for the returned release event."""
    paused, release, archiving_thread = threading.Event(), threading.Event(), []
    copy = tarfile.copyfileobj

    def halting_copy(src, dst, length=None, exception=OSError, bufsize=None):
        if not str(getattr(src, "name", "")).replace("\\", "/").endswith(name) or not length:
            return copy(src, dst, length, exception, bufsize)
        half = length // 2
        copy(src, dst, half, exception, bufsize)
        archiving_thread.append(threading.get_ident())
        paused.set()
        release.wait(PAUSE_AT_MOST_S)
        return copy(src, dst, length - half, exception, bufsize)

    monkeypatch.setattr(tarfile, "copyfileobj", halting_copy)
    return paused, release, archiving_thread


def _archived_database(archive: Path, database: str, into: Path) -> tuple[str, int]:
    """``PRAGMA integrity_check`` of the archived ``lci/databases.db`` and how many activities ``database`` has
    there. A torn copy may fail the count outright ("database disk image is malformed")."""
    with tarfile.open(archive) as tar:
        member = next(m for m in tar.getmembers() if m.name.endswith("lci/databases.db"))
        tar.extract(member, into, filter="data")
    con = sqlite3.connect(into / member.name)
    try:
        check = "\n".join(r[0] for r in con.execute("PRAGMA integrity_check"))
        count = con.execute("select count(*) from activitydataset where database = ?", (database,)).fetchone()[0]
    finally:
        con.close()
    return check, count


@pytest.mark.parametrize(("route", "field"), ROUTES)
def test_an_edit_waits_for_the_archive_and_the_archived_database_is_whole(
    client, token, project, tmp_path, monkeypatch, route, field
):
    """The edit deletes a model, which changes pages all over the file and shrinks it: let through in the middle
    of the copy, it fails the backup ("unexpected end of data") or leaves a database in the archive that SQLite
    reports as malformed."""
    del project
    from prism_lca.engine.bootstrap import get_bd

    db = "fg-" + uuid.uuid4().hex[:6]
    assert client.post("/api/v1/databases/foreground", json={"name": db}, headers=token).status_code == 200
    get_bd().Database(db).write({
        (db, f"p{i}"): {"name": f"process {i} " + "x" * 400, "unit": "kg", "exchanges": []} for i in range(ROWS)
    })

    paused, release, archiving_thread = _pause_in_the_middle_of("lci/databases.db", monkeypatch)
    spy = _LockSpy(commands.PROJECT_LOCK._lock, paused)
    monkeypatch.setattr(commands.PROJECT_LOCK, "_lock", spy)
    out_dir = tmp_path / "out"
    out_dir.mkdir()
    answers: dict[str, object] = {}

    def backup() -> None:
        try:
            answers["backup"] = client.post(route, json={field: str(out_dir)}, headers=token)
        except Exception as exc:  # noqa: BLE001 — the test client re-raises what the route raised
            answers["backup"] = exc

    def edit() -> None:
        answers["edit"] = client.post("/api/v1/databases/foreground/delete", json={"database": db}, headers=token)

    archiver = threading.Thread(target=backup, daemon=True)
    editor = threading.Thread(target=edit, daemon=True)
    archiver.start()
    try:
        assert paused.wait(PAUSE_AT_MOST_S), "the archive never reached databases.db"
        spy.owner = archiving_thread[0]
        editor.start()
        for _ in range(PAUSE_AT_MOST_S * 100):
            if spy.had_to_wait.wait(0.01) or spy.got_it_at_once.is_set():
                break
        assert spy.had_to_wait.is_set() or spy.got_it_at_once.is_set(), "the edit never asked for the project lock"
        if spy.got_it_at_once.is_set():
            editor.join(PAUSE_AT_MOST_S)  # it commits inside the copy, as it would without the test's pause
    finally:
        release.set()
        archiver.join(PAUSE_AT_MOST_S + 30)
    editor.join(PAUSE_AT_MOST_S + 30)

    backup_answer, edit_answer = answers["backup"], answers["edit"]
    assert not isinstance(backup_answer, Exception), f"the backup failed: {backup_answer!r}"
    assert backup_answer.status_code == 200, backup_answer.text
    assert edit_answer.status_code == 200, edit_answer.text
    check, archived = _archived_database(Path(backup_answer.json()["path"]), db, tmp_path / "unpacked")
    assert check == "ok", check[:500]
    assert archived == ROWS
    assert not spy.got_it_at_once.is_set(), "the edit got the project lock while the archive was copying databases.db"
    assert db not in get_bd().databases


@pytest.mark.parametrize(("route", "field"), ROUTES)
def test_no_backup_while_a_background_import_writes(client, token, project, tmp_path, monkeypatch, route, field):
    """A background import writes for minutes without the project lock; an archive taken meanwhile would hold
    it half-written. The backup is refused with the reason, and nothing is written."""
    monkeypatch.setattr(ecoinvent._status, "state", ecoinvent.JobState.running)
    monkeypatch.setattr(ecoinvent._status, "project", project)
    r = client.post(route, json={field: str(tmp_path)}, headers=token)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "import_running"
    assert "half-written" in r.json()["error"]["message"]
    assert list(tmp_path.iterdir()) == []
    monkeypatch.setattr(ecoinvent._status, "state", ecoinvent.JobState.done)
    assert client.post(route, json={field: str(tmp_path)}, headers=token).status_code == 200


class _AskedFor:
    """Stands in for the LCA lock and says when a thread other than its holder asks for it."""

    def __init__(self, inner) -> None:
        self._inner = inner
        self.holder: int | None = None
        self.asked = threading.Event()

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if threading.get_ident() != self.holder:
            self.asked.set()
        return self._inner.acquire(blocking, timeout)

    def release(self) -> None:
        self._inner.release()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *_exc: object) -> None:
        self.release()


def test_the_archive_is_of_the_workspace_active_when_it_is_taken(client, token, project, tmp_path, monkeypatch):
    """A switch lands between the request and the archive: the archive, the stores held for it and bw2io's metadata
    all belong to the workspace active once the locks are taken, never to the one active when the request came."""
    from prism_lca.engine.bootstrap import get_bd

    other = "other-" + uuid.uuid4().hex[:6]
    assert client.post("/api/v1/projects", json={"name": other}, headers=token).status_code == 200
    assert client.post(f"/api/v1/projects/{project}/activate", headers=token).status_code == 200
    spy = _AskedFor(lca._LCA_LOCK)
    monkeypatch.setattr(lca, "_LCA_LOCK", spy)
    held = threading.Event()

    def switch_while_holding() -> None:
        spy.holder = threading.get_ident()
        with spy:
            held.set()
            spy.asked.wait(PAUSE_AT_MOST_S)
            get_bd().projects.set_current(other)

    holder = threading.Thread(target=switch_while_holding, daemon=True)
    holder.start()
    assert held.wait(PAUSE_AT_MOST_S)
    r = client.post("/api/v1/system/backup", json={"directory": str(tmp_path)}, headers=token)
    holder.join(PAUSE_AT_MOST_S)
    assert spy.asked.is_set(), "the backup never asked for the LCA lock"
    assert r.status_code == 200, r.text
    assert r.json()["project"] == other
    with tarfile.open(r.json()["path"]) as tar:
        member = next(m for m in tar.getmembers() if m.name.endswith(".project-name.json"))
        assert json.load(tar.extractfile(member))["name"] == other
