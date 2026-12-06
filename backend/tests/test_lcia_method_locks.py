"""A custom LCIA method is written only while no calculation reads it and no other writer touches the workspace.

bw2data rewrites a method's processed file in place, and calculations read it under the LCA lock; the method
registry, ``methods.json``, is written by everyone else under the project lock (``engine/registry_writes.py``),
which a workspace backup or restore holds as well. Method writes used to take neither: with calculations switching
between two methods while a factor was written over and over, about half of them failed on the torn file
(``BadZipFile``) within a few seconds.

The background imports that write shipped methods — the LCIA workbook, BAFU's bundled methods — rewrite the same
files, a re-import over methods a calculation may be using: they write each method under the same two locks.

Nothing here decides on wall-clock time except the one-sided "has it finished yet?" while a lock is held: on
broken code the write goes through at once, on fixed code it cannot finish before the lock is released.
"""
from __future__ import annotations

import asyncio
import threading
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path

import anyio.to_thread
import httpx
import pytest
from test_lcia_methods import _seed
from test_setup import write_lcia_workbook

from prism_lca.engine import commands, ecoinvent, hygiene, lca, lca_generation, lcia_methods
from prism_lca.engine.bootstrap import get_bd

MINE = ["My methods", "GWP x2"]
#: How long a holder keeps a lock if the test never gets to release it (only on broken code).
HOLD_AT_MOST_S = 30


def _ok(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


def _custom_method(client, token) -> str:
    """The seeded system, a copy of its shipped method as the user's own; returns the CO2 flow's ref."""
    _seed(get_bd())
    dup = _ok(client.post("/api/v1/lcia/duplicate", json={"src": ["ecoinvent", "GWP"], "family": MINE[0],
                                                           "name": MINE[1]}, headers=token))
    return next(f["ref"] for f in dup["flows"] if f["flow"] == "Carbon dioxide")


def _factor(client, token) -> float:
    flows = _ok(client.post("/api/v1/lcia/method-flows", json={"method": MINE}, headers=token))["flows"]
    return next(f["cf"] for f in flows if f["flow"] == "Carbon dioxide")


def _processed_file() -> bytes:
    return Path(get_bd().Method(tuple(MINE)).filepath_processed()).read_bytes()


# --------------------------------------------------------------------------- #
# Every write, at every place it writes, holds both locks
# --------------------------------------------------------------------------- #
WRITES: dict[str, tuple[str, Callable[[str], dict]]] = {
    "duplicate": ("/api/v1/lcia/duplicate", lambda co2: {"src": MINE, "family": MINE[0], "name": "copy"}),
    "create": ("/api/v1/lcia/method", lambda co2: {"family": MINE[0], "name": "empty", "unit": "kg"}),
    "rename": ("/api/v1/lcia/method/rename", lambda co2: {"method": MINE, "name": "renamed"}),
    "set factor": ("/api/v1/lcia/factor", lambda co2: {"method": MINE, "ref": co2, "cf": 3.0}),
    "remove flow": ("/api/v1/lcia/flow/remove", lambda co2: {"method": MINE, "ref": co2}),
    "delete": ("/api/v1/lcia/delete", lambda co2: {"method": MINE}),
    "family description": ("/api/v1/lcia/family", lambda co2: {"family": MINE[0], "description": "ours"}),
    "rename family": ("/api/v1/lcia/family/edit", lambda co2: {"old": MINE[0], "name": "Renamed", "description": ""}),
    "delete family": ("/api/v1/lcia/family/delete", lambda co2: {"family": MINE[0]}),
}


@pytest.fixture
def locks_at_each_write(monkeypatch) -> list[tuple[str, bool, bool]]:
    """For every write a method edit makes from now on — the method registry, a method's processed file, a
    removed method's files, the family store — and for the cache invalidation: what it was, and whether the LCA
    lock and the project lock were held."""
    seen: list[tuple[str, bool, bool]] = []

    def note(what: str) -> None:
        seen.append((what, lca._LCA_LOCK._is_owned(), commands.PROJECT_LOCK._is_owned()))

    def noting(what: str, real):
        def wrapper(*args, **kwargs):
            note(what)
            return real(*args, **kwargs)

        return wrapper

    bd = get_bd()
    registry = type(bd.methods)
    monkeypatch.setattr(registry, "serialize", noting("methods.json", registry.serialize))
    monkeypatch.setattr(bd.Method, "process", noting("processed file", bd.Method.process))
    monkeypatch.setattr(hygiene, "remove_files", noting("removed files", hygiene.remove_files))
    monkeypatch.setattr(lcia_methods.LciaFamilyStore, "_write", noting("family store", lcia_methods.LciaFamilyStore._write))
    monkeypatch.setattr(lca, "invalidate_lca_cache", noting("cache invalidation", lca.invalidate_lca_cache))
    return seen


@pytest.mark.parametrize("write", list(WRITES))
def test_every_method_write_holds_the_lca_lock_and_the_project_lock(client, token, project, locks_at_each_write, write):
    co2 = _custom_method(client, token)
    path, body = WRITES[write]
    locks_at_each_write.clear()
    _ok(client.post(path, json=body(co2), headers=token))
    assert locks_at_each_write, "no write noted — the test no longer exercises this path"
    unlocked = [what for what, calculation_out, project_locked in locks_at_each_write
                if not (calculation_out and project_locked)]
    assert not unlocked, f"{write}: written without both locks: {unlocked} ({locks_at_each_write})"


# --------------------------------------------------------------------------- #
# What that means while someone else holds a lock
# --------------------------------------------------------------------------- #
@contextmanager
def _held_elsewhere(lock, then: Callable[[], object] | None = None) -> Iterator[threading.Event]:
    """``lock``, held by a thread of the test's own until the event it yields is set; ``then`` runs in that
    thread just before it lets go, so it lands before anything that waits for the lock."""
    taken, release = threading.Event(), threading.Event()

    def hold() -> None:
        with lock:
            taken.set()
            release.wait(HOLD_AT_MOST_S)
            if then is not None:
                then()

    holder = threading.Thread(target=hold, daemon=True)
    holder.start()
    assert taken.wait(10), "the holder never got the lock"
    try:
        yield release
    finally:
        release.set()
        holder.join(HOLD_AT_MOST_S + 5)


def _set_factor(client, token, co2: str, cf: float, release: threading.Event, while_held: Callable[[], None]):
    """Send a factor edit while the holder has its lock, run ``while_held`` once the edit has had time to go
    through, then release the lock and return the edit's answer."""

    async def drive() -> httpx.Response:
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://prism") as ac:
            edit = asyncio.create_task(ac.post("/api/v1/lcia/factor", json={"method": MINE, "ref": co2, "cf": cf},
                                               headers=token, timeout=60))
            await asyncio.sleep(0.3)
            assert not edit.done(), f"the edit went through while the lock was held elsewhere: {edit.result().text}"
            while_held()
            release.set()
            return await edit

    return asyncio.run(drive())


@pytest.mark.parametrize(
    "holder", ["a calculation (the LCA lock)", "a workspace backup or another writer (the project lock)"]
)
def test_a_factor_edit_waits_for_a_calculation_and_for_a_backup(client, token, project, holder):
    co2 = _custom_method(client, token)
    lock = lca._LCA_LOCK if "LCA" in holder else commands.PROJECT_LOCK
    before = _processed_file()

    def untouched() -> None:
        assert _processed_file() == before, "the method's processed file was rewritten under the lock's holder"

    with _held_elsewhere(lock) as release:
        answer = _set_factor(client, token, co2, 7.0, release, while_held=untouched)
    _ok(answer)
    assert _factor(client, token) == 7.0


def _twins(client, token, project: str) -> tuple[str, str]:
    """The user's method under one name in the test's workspace and in a second one, the test's workspace
    active. Returns the CO2 ref in the test's workspace and the second workspace's name."""
    other = project + "-b"
    _ok(client.post("/api/v1/projects", json={"name": other}, headers=token))
    _custom_method(client, token)
    _ok(client.post(f"/api/v1/projects/{project}/activate", headers=token))
    return _custom_method(client, token), other


def _refused_and_both_untouched(client, token, answer: httpx.Response, project: str, other: str) -> None:
    assert answer.status_code == 409, answer.text
    assert answer.json()["error"]["code"] == "project_changed", answer.text
    assert get_bd().projects.current == other
    assert _factor(client, token) == 1.0, "the edit changed the other workspace's method of the same name"
    get_bd().projects.set_current(project)
    assert _factor(client, token) == 1.0


def test_a_factor_edit_waiting_for_the_locks_while_the_workspace_switches_is_refused(client, token, project):
    """The method was meant for the workspace the request was sent in; one of the same name in the workspace
    that is active once the edit gets the locks must stay untouched."""
    co2, other = _twins(client, token, project)
    try:
        with _held_elsewhere(lca._LCA_LOCK, then=lambda: get_bd().projects.set_current(other)) as release:
            answer = _set_factor(client, token, co2, 7.0, release, while_held=lambda: None)
        _refused_and_both_untouched(client, token, answer, project, other)
    finally:
        get_bd().projects.set_current(project)


def test_a_factor_edit_waiting_for_a_free_thread_while_the_workspace_switches_is_refused(client, token, project):
    """The write runs in the thread pool the calculations share, and with that pool busy it waits for a thread
    before it runs at all. The workspace is pinned when the request arrives, not when a thread is free."""
    co2, other = _twins(client, token, project)

    async def drive() -> httpx.Response:
        limiter = anyio.to_thread.current_default_thread_limiter()
        limiter.total_tokens = 1  # this loop's pool: one thread, taken by the blocker below
        busy = threading.Event()
        blocker = asyncio.create_task(anyio.to_thread.run_sync(busy.wait, HOLD_AT_MOST_S))
        transport = httpx.ASGITransport(app=client.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://prism") as ac:
            edit = asyncio.create_task(ac.post("/api/v1/lcia/factor", json={"method": MINE, "ref": co2, "cf": 7.0},
                                               headers=token, timeout=60))
            for _ in range(1000):
                if limiter.statistics().tasks_waiting == 1:
                    break
                await asyncio.sleep(0.01)
            assert limiter.statistics().tasks_waiting == 1, "the edit never queued for a thread"
            get_bd().projects.set_current(other)  # a switch lands while the edit waits for a thread
            busy.set()
            await blocker
            return await edit

    try:
        _refused_and_both_untouched(client, token, asyncio.run(drive()), project, other)
    finally:
        get_bd().projects.set_current(project)


# --------------------------------------------------------------------------- #
# The background sync trims custom methods under the same two locks
# --------------------------------------------------------------------------- #
def test_the_background_sync_trims_a_custom_method_only_under_both_locks(client, token, project, locks_at_each_write):
    """A sync with a new release drops the factors of the user's methods that sat on flows the release lacks: a
    load → filter → write of the whole method, which an edit landing in between would lose, and a rewrite of its
    processed file in place, under a calculation that may be reading it."""
    from prism_lca.engine.backgrounds import sync
    from prism_lca.engine.backgrounds.flow_mapping import TargetBiosphere

    bd = get_bd()
    bd.Database("biosphere3").write({
        ("biosphere3", "co2"): {"name": "Carbon dioxide", "type": "emission", "categories": ("air",), "unit": "kg"},
        ("biosphere3", "gone"): {"name": "Gone", "type": "emission", "categories": ("air",), "unit": "kg",
                                 "prism_origin": "bafu"},
    })
    _ok(client.post("/api/v1/lcia/method", json={"family": MINE[0], "name": MINE[1], "unit": "kg"}, headers=token))
    for code in ("co2", "gone"):
        node = bd.get_node(database="biosphere3", code=code)
        _ok(client.post("/api/v1/lcia/factor", json={"method": MINE, "ref": str(node.id), "cf": 1.0}, headers=token))
    target = TargetBiosphere.from_records(
        [{"code": "co2", "name": "Carbon dioxide", "categories": ("air",), "unit": "kg"}], "release"
    )
    locks_at_each_write.clear()
    assert sync.prune_orphans(target) == {"flows_removed": 1, "methods_trimmed": 1}
    trims = [entry for entry in locks_at_each_write if entry[0] in ("processed file", "cache invalidation")]
    assert trims, "no method trimmed — the test no longer exercises this path"
    assert all(calculation_out and project_locked for _, calculation_out, project_locked in trims), trims
    assert [f["flow"] for f in _ok(client.post("/api/v1/lcia/method-flows", json={"method": MINE},
                                               headers=token))["flows"]] == ["Carbon dioxide"]


# --------------------------------------------------------------------------- #
# The background imports write shipped methods under the same two locks
# --------------------------------------------------------------------------- #
IMPORTED = [("Imported", "climate", "GWP"), ("Imported", "climate", "GWP x10")]


def _workbook(path: Path, cf: float) -> Path:
    """An LCIA workbook with the two IMPORTED methods on CO2, ``cf`` and ten times that."""
    rows = [(*m, "Carbon dioxide", "air", "unspecified", cf * k)
            for m, k in zip(IMPORTED, (1, 10), strict=True)]
    return write_lcia_workbook(path, rows, [(*m, "kg CO2-Eq") for m in IMPORTED])


def _biosphere3(origin: str | None = None) -> None:
    flow = {"name": "Carbon dioxide", "type": "emission", "categories": ("air",), "unit": "kg"}
    if origin:
        flow["prism_origin"] = origin
    get_bd().Database("biosphere3").write({("biosphere3", "co2"): flow})


def _all_under_both_locks(seen: list[tuple[str, bool, bool]], methods: int) -> None:
    files = [entry for entry in seen if entry[0] == "processed file"]
    assert len(files) == methods, f"expected {methods} methods written — the test no longer exercises this path: {seen}"
    assert any(entry[0] == "cache invalidation" for entry in seen), seen
    unlocked = [what for what, calculation_out, project_locked in seen if not (calculation_out and project_locked)]
    assert not unlocked, f"written without both locks: {unlocked} ({seen})"


@pytest.mark.parametrize("run", ["first import", "re-import over the same methods"])
def test_the_lcia_workbook_import_writes_each_method_only_under_both_locks(project, tmp_path, locks_at_each_write, run):
    """A re-import rewrites methods a calculation may be using — also bundled 3.9 methods of the same name."""
    _biosphere3()
    if run.startswith("re-import"):
        ecoinvent._import_lcia(_workbook(tmp_path / "before.xlsx", 1.0))
    locks_at_each_write.clear()
    assert "Wrote 2 LCIA methods" in ecoinvent._import_lcia(_workbook(tmp_path / "lcia.xlsx", 2.0))
    _all_under_both_locks(locks_at_each_write, methods=2)


def test_bafus_bundled_methods_are_registered_and_written_only_under_both_locks(project, tmp_path, monkeypatch,
                                                                              locks_at_each_write):
    """A method is listed from its registration on; a calculation must not open its file before it is whole."""
    import json
    import zipfile

    from prism_lca.engine.backgrounds import bafu

    _biosphere3(origin="bw2io")
    sample = tmp_path / "lcia_sample.zip"
    with zipfile.ZipFile(sample, "w") as archive:
        archive.writestr("data.json", json.dumps([
            {"name": list(m), "unit": "kg CO2-Eq", "exchanges": [{"input": ["biosphere3", "co2"], "amount": k}]}
            for m, k in zip(IMPORTED, (1.0, 10.0), strict=True)
        ]))
    monkeypatch.setattr(bafu, "BW2IO_METHODS_39", sample)  # absolute: bw2io_path keeps it as it is
    locks_at_each_write.clear()
    assert bafu.ensure_bundled_methods().startswith("Wrote 2 bundled LCIA methods")
    _all_under_both_locks(locks_at_each_write, methods=2)


@pytest.mark.parametrize("holder", ["a calculation (the LCA lock)", "a split calculation reading (the project lock)"])
def test_a_reimport_does_not_rewrite_a_method_under_a_calculation(project, tmp_path, holder):
    """The full path reads a method's file under the LCA lock, the split path (engine/lca_split.py) under the
    project lock: the import's rewrite waits for both, and goes through once they are free."""
    _biosphere3()
    ecoinvent._import_lcia(_workbook(tmp_path / "before.xlsx", 1.0))
    after = _workbook(tmp_path / "after.xlsx", 2.0)
    path = Path(get_bd().Method(IMPORTED[0]).filepath_processed())
    before = path.read_bytes()
    lock = lca._LCA_LOCK if "LCA" in holder else commands.PROJECT_LOCK
    errors: list[BaseException] = []

    def reimport() -> None:
        try:
            ecoinvent._import_lcia(after)
        except BaseException as exc:  # noqa: BLE001 - reported by the test, not lost in the thread
            errors.append(exc)

    with _held_elsewhere(lock) as release:
        importer = threading.Thread(target=reimport, daemon=True)
        importer.start()
        importer.join(1.0)  # a tiny workbook: on broken code the import is long done by now
        assert importer.is_alive(), f"the import went through while {holder} held its lock"
        assert path.read_bytes() == before, f"a method's file was rewritten under {holder}"
        release.set()
    importer.join(HOLD_AT_MOST_S)
    assert not importer.is_alive() and not errors, errors
    assert dict(get_bd().Method(IMPORTED[0]).load()) == {get_bd().get_node(database="biosphere3", code="co2").id: 2.0}


# --------------------------------------------------------------------------- #
# The calculation cache: dropped also when a write fails half-way, not when it is refused
# --------------------------------------------------------------------------- #
def test_a_write_that_fails_half_way_drops_the_cached_systems_and_a_refused_one_keeps_them(
    client, token, project, monkeypatch
):
    co2 = _custom_method(client, token)
    _ok(client.post("/api/v1/calc/lcia", json={"database": "cfg", "code": "bottle", "method": MINE}, headers=token))

    epoch = lca_generation._FACTOR_EPOCH
    refused = client.post("/api/v1/lcia/flow/remove", json={"method": MINE, "ref": ["biosphere", "nope"]},
                          headers=token)
    assert refused.status_code == 404, refused.text
    assert lca_generation._FACTOR_EPOCH == epoch, "a refused write dropped every cached system"

    def torn(self, **_kwargs):
        Path(self.filepath_processed()).write_bytes(b"PK")  # the file already truncated, then the disk is full
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(get_bd().Method, "process", torn)
    with pytest.raises(OSError):
        lcia_methods.set_factor(MINE, co2, 5.0)
    assert lca_generation._FACTOR_EPOCH != epoch, (
        "a write that failed after rewriting the method's file left the cached systems standing: the next "
        "calculation would be served the factors from before"
    )
