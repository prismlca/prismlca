"""The routes that change the workspace run in the edit lane: off the event loop, one at a time, in admission order.

They used to run on the loop, and waited there for the project lock whenever someone else held it — a
calculation preparing its inputs, a parameter change recalculating the model — while the loop answered no other
request: not a health poll, not a calculation's abort, not the stop a quitting app asks for. These tests hold the
lock in a thread of their own and watch what the loop does meanwhile.

Nothing here decides on wall-clock time. Where a wait has to be bounded, the bound is one-sided: on broken code
the loop is blocked, nothing it would have answered arrives, and the bound only ends the test.

Every other route is covered by ``tests/conftest.py``: the project lock and the bus's lock note being taken on the
event loop (``engine/off_loop_lock.py``), and any test that drives such a route fails.
"""
from __future__ import annotations

import asyncio
import threading
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager

import httpx
import pytest

from prism_lca.api import edit_lane
from prism_lca.api.v1 import bundle
from prism_lca.engine import commands, off_loop_lock
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.view_store import ViewStore

#: How long a holder keeps the lock if the test never gets to release it (only on broken code).
HOLD_AT_MOST_S = 30


def _fg(client, token) -> str:
    db = "fg-" + uuid.uuid4().hex[:6]
    assert client.post("/api/v1/databases/foreground", json={"name": db}, headers=token).status_code == 200
    return db


@contextmanager
def _project_lock_held_elsewhere(then: Callable[[], object] | None = None) -> Iterator[threading.Event]:
    """The project lock, held by a thread of the test's own until the event it yields is set; `then` runs in
    that thread just before it lets go, so it lands before anything that waits for the lock."""
    taken, release = threading.Event(), threading.Event()

    def hold() -> None:
        with commands.PROJECT_LOCK:
            taken.set()
            release.wait(HOLD_AT_MOST_S)
            if then is not None:
                then()

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert taken.wait(10), "the holder never got the project lock"
    try:
        yield release
    finally:
        release.set()
        holder.join(HOLD_AT_MOST_S + 5)


async def _lane_holds(running: int, waiting: int) -> None:
    """Wait until the lane of this loop has `running` edits in a worker and `waiting` queued behind them."""
    for _ in range(1000):
        stats = edit_lane._lane().statistics()
        if (stats.borrowed_tokens, stats.tasks_waiting) == (running, waiting):
            return
        await asyncio.sleep(0.01)
    stats = edit_lane._lane().statistics()
    raise AssertionError(
        f"the lane holds {stats.borrowed_tokens} running and {stats.tasks_waiting} waiting, "
        f"not {running} and {waiting} — the edit did not go through the lane"
    )


def _create(ac: httpx.AsyncClient, token, db: str, name: str):
    body = {"database": db, "name": name, "unit": "kg"}
    return asyncio.create_task(ac.post("/api/v1/model/activities", json=body, headers=token, timeout=60))


def test_while_an_edit_waits_for_the_project_lock_the_loop_answers_everything_else(client, token, project):
    db = _fg(client, token)

    async def drive() -> None:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://prism") as ac:
            with _project_lock_held_elsewhere() as release:
                edit = _create(ac, token, db, "steel")
                await _lane_holds(running=1, waiting=0)

                health = await ac.get("/api/v1/system/health")
                listing = await ac.get("/api/v1/databases", headers=token)
                assert health.status_code == 200, health.text
                assert listing.status_code == 200, listing.text
                # Answered while the edit still waits — so from the loop, not after the edit was done.
                assert not edit.done(), "the edit did not wait for the project lock"

                release.set()
                r = await edit
            assert r.status_code == 200, r.text

    asyncio.run(drive())


def test_a_quitting_app_is_answered_while_an_edit_waits(client, token, project):
    """The app gives the backend two seconds to accept the stop and ends the process after that; on Windows that
    cuts a write off mid-way. Accepted here at once, the edit already admitted still finishes."""
    db = _fg(client, token)

    async def drive() -> None:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://prism") as ac:
            with _project_lock_held_elsewhere() as release:
                edit = _create(ac, token, db, "steel")
                await _lane_holds(running=1, waiting=0)

                stop = await ac.post("/api/v1/system/shutdown", json={"force": True}, headers=token)
                assert stop.status_code == 200, stop.text
                assert stop.json()["accepted"] is True
                assert not edit.done(), "the edit did not wait for the project lock"

                release.set()
                r = await edit
            assert r.status_code == 200, r.text

    asyncio.run(drive())


def test_waiting_edits_queue_in_the_lane_and_run_in_the_order_they_were_admitted(client, token, project):
    """The second and third edit wait in the lane, holding no thread, rather than in threads racing for the
    lock — so they run after the first, in the order they came."""
    db = _fg(client, token)
    names = ["first", "second", "third"]

    async def drive() -> None:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://prism") as ac:
            with _project_lock_held_elsewhere() as release:
                edits = []
                for i, name in enumerate(names):
                    edits.append(_create(ac, token, db, name))
                    await _lane_holds(running=1, waiting=i)
                release.set()
                answers = await asyncio.gather(*edits)
            assert [r.status_code for r in answers] == [200, 200, 200], [r.text for r in answers]

    asyncio.run(drive())
    audit = client.get("/api/v1/model/audit", params={"database": db}, headers=token).json()
    created = [e["summary"] for e in audit if e["action"] == "create_activity"]
    assert created == [f"Create process '{n}', unit kg in {db}" for n in names]


def test_a_view_is_read_with_the_revision_it_belongs_to(client, token, project, monkeypatch):
    """A tag group merged in the edit lane rewrites the model's view and counts its revision up, while the view
    is read on the loop. Read apart, the reader could get the old view with the new revision, and its next write
    would pass the revision check and put the old view back."""
    db = _fg(client, token)
    editors = _an_edit_lands_after(monkeypatch, db, "get")
    r = client.get(f"/api/v1/views/{db}", headers=token)
    assert r.status_code == 200, r.text
    _assert_belongs_together(db, r.json(), editors)


def test_a_written_view_is_answered_with_the_revision_it_belongs_to(client, token, project, monkeypatch):
    db = _fg(client, token)
    editors = _an_edit_lands_after(monkeypatch, db, "put")
    r = client.put(f"/api/v1/views/{db}", json={"view": {"detailed": {"groupBy": "old"}}}, headers=token)
    assert r.status_code == 200, r.text
    _assert_belongs_together(db, r.json(), editors)


def _an_edit_lands_after(monkeypatch, db: str, method: str) -> list[threading.Thread]:
    """Let the store's `method` start an `edit` from another thread once it has read or written, and give that
    edit the chance to land before the revision is read: with nothing holding the store's lock it lands at once.
    Returns the list the editing thread is put into."""
    ViewStore().put(db, {"detailed": {"groupBy": "old"}})
    real = getattr(ViewStore, method)
    editors: list[threading.Thread] = []
    landed = threading.Event()

    def edit() -> None:
        ViewStore().edit(db, lambda entry: entry.update(detailed={"groupBy": "new"}) is None)
        landed.set()

    def and_meanwhile_an_edit(self, database, *args, **kwargs):
        entry = real(self, database, *args, **kwargs)
        if not editors:
            editors.append(threading.Thread(target=edit, daemon=True))
            editors[0].start()
            landed.wait(0.5)  # an edit that finds the lock free lands well within it; one that waits, never
        return entry

    monkeypatch.setattr(ViewStore, method, and_meanwhile_an_edit)
    return editors


def _assert_belongs_together(db: str, answer: dict, editors: list[threading.Thread]) -> None:
    assert editors, "the store was never read"
    editors[0].join(10)
    now = ViewStore().revision(db)
    group = answer["view"]["detailed"]["groupBy"]
    # The edit came after the read: the old view with the revision before the edit, never with the one after.
    assert (group, answer["rev"]) == ("old", now - 1), (
        f"the view says {group!r} at revision {answer['rev']}, and the edit made it revision {now}"
    )


def test_the_project_lock_notes_being_taken_on_the_event_loop():
    """What the suite-wide check in conftest.py rests on: a blocking take on a thread with a running loop is
    noted; a take that waits for nothing, and one in a worker thread, are not."""
    lock = commands.PROJECT_LOCK

    def in_a_worker() -> None:
        with lock:
            pass

    async def on_the_loop() -> None:
        with lock:
            pass
        assert lock.acquire(blocking=False)
        lock.release()
        await asyncio.to_thread(in_a_worker)

    asyncio.run(on_the_loop())
    taken = list(off_loop_lock.taken_on_the_loop)
    off_loop_lock.taken_on_the_loop.clear()
    assert len(taken) == 1, taken
    assert taken[0].startswith("project lock: test_edit_lane.py:"), taken
    assert "on_the_loop" in taken[0], taken


def _twins(client, token, project: str) -> tuple[str, str]:
    """A model of one name in the test's workspace and in a second one, with the test's workspace active.
    Returns the model's name and the second workspace."""
    twin, other = _fg(client, token), project + "-b"
    assert client.post("/api/v1/projects", json={"name": other}, headers=token).status_code == 200
    assert client.post("/api/v1/databases/foreground", json={"name": twin}, headers=token).status_code == 200
    assert client.post(f"/api/v1/projects/{project}/activate", headers=token).status_code == 200
    return twin, other


def _in_workspace(name: str, read: Callable[[], object]) -> object:
    get_bd().projects.set_current(name)
    return read()


def _refused_as_switched(r: httpx.Response) -> None:
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "project_changed", r.text


def test_an_edit_waiting_while_the_workspace_switches_is_refused_not_written_into_the_other(client, token, project):
    """The switch does not wait in the lane, so it can land while an edit waits there. The edit was meant for a
    model in the workspace it was sent in; one of the same name in the other workspace must stay untouched."""
    twin, other = _twins(client, token, project)

    async def drive() -> httpx.Response:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://prism") as ac:
            with _project_lock_held_elsewhere(then=lambda: get_bd().projects.set_current(other)) as release:
                edit = _create(ac, token, twin, "steel")
                await _lane_holds(running=1, waiting=0)
                release.set()
                return await edit

    try:
        _refused_as_switched(asyncio.run(drive()))
        assert _in_workspace(other, lambda: len(get_bd().Database(twin))) == 0
        assert _in_workspace(project, lambda: len(get_bd().Database(twin))) == 0
    finally:
        get_bd().projects.set_current(project)


@pytest.mark.parametrize(
    ("path", "body"),
    [
        ("/api/v1/model/tag-groups", {"name": "Supplier"}),
        ("/api/v1/model/tag-groups/values", {"group": "Origin", "value": "Imported"}),
    ],
)
def test_a_vocabulary_change_for_a_named_workspace_is_refused_once_another_is_active(
    client, token, project, path, body
):
    """A tag group or a value is no bus command; the route checks the workspace itself, under the project lock.
    Here the request names its workspace (an MCP session) and waits in the lane while the app switches."""
    twin, other = _twins(client, token, project)
    for workspace in (project, other):  # the group a value goes into, in both
        get_bd().projects.set_current(workspace)
        r = client.post("/api/v1/model/tag-groups", json={"database": twin, "name": "Origin"}, headers=token)
        assert r.status_code == 200, r.text
    get_bd().projects.set_current(project)
    pinned = {**token, "X-Prism-Project": project}

    def vocabulary() -> dict:
        r = client.get("/api/v1/model/tag-groups", params={"database": twin}, headers=token)
        assert r.status_code == 200, r.text
        return {g["name"]: sorted(g["values"]) for g in r.json()["groups"]}

    async def drive() -> httpx.Response:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://prism") as ac:
            with _project_lock_held_elsewhere(then=lambda: get_bd().projects.set_current(other)) as release:
                change = asyncio.create_task(ac.post(path, json={"database": twin, **body}, headers=pinned))
                await _lane_holds(running=1, waiting=0)
                release.set()
                return await change

    try:
        _refused_as_switched(asyncio.run(drive()))
        assert _in_workspace(other, vocabulary) == {"Origin": []}
        assert _in_workspace(project, vocabulary) == {"Origin": []}
    finally:
        get_bd().projects.set_current(project)


def test_a_bundle_read_while_the_workspace_switches_is_refused_not_imported_into_the_other(
    client, token, project, monkeypatch
):
    """The bundle is read and its references resolved before the import enters the lane, against the
    workspace active when it began; a switch during that read must not take the import elsewhere."""
    db = _fg(client, token)
    assert _create_now(client, token, db, "steel").status_code == 200
    exported = client.post("/api/v1/bundle/export", json={"database": db}, headers=token)
    assert exported.status_code == 200, exported.text
    other = project + "-b"
    assert client.post("/api/v1/projects", json={"name": other}, headers=token).status_code == 200
    assert client.post(f"/api/v1/projects/{project}/activate", headers=token).status_code == 200
    real = bundle._import_command

    def read_while_switching(payload):
        command = real(payload)
        get_bd().projects.set_current(other)
        return command

    monkeypatch.setattr(bundle, "_import_command", read_while_switching)
    content = exported.json()["base64"]
    try:
        r = client.post("/api/v1/bundle/import", json={"content": content, "name": "Imported"}, headers=token)
        _refused_as_switched(r)
        assert "Imported" not in _in_workspace(other, lambda: set(get_bd().databases))
        assert "Imported" not in _in_workspace(project, lambda: set(get_bd().databases))
    finally:
        get_bd().projects.set_current(project)


def _create_now(client, token, db: str, name: str):
    return client.post("/api/v1/model/activities", json={"database": db, "name": name, "unit": "kg"}, headers=token)
