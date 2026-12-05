"""bw2data's registry (``databases.json``) stays whole when a calculation and an edit write it at once.

Two defects together broke it. bw2data writes the file through a temporary file in the system's temp
directory and ``os.replace``; with ``/tmp`` on a tmpfs the replace fails across file systems and the
fallback copies over the target, which is not atomic (``engine/temp_dir.py``). And a calculation writes
the registry while bw2calc prepares its inputs, under the LCA lock only, while commands write it under
the project lock (``commands.PROJECT_LOCK``). Four parallel product builds broke the file on disk, and
the workspace no longer opened.

The tmpfs is simulated: ``os.replace`` fails whenever source and target lie on different sides of the
Brightway directory, as it does between two file systems. On Windows the replace also fails while another
handle holds the target open; the last section keeps bw2data from reading a registry while it writes it.
"""
from __future__ import annotations

import errno
import json
import os
import pickle
import shutil
import sys
import tempfile
from pathlib import Path

import pytest
from test_import_api import FIXTURES, biosphere  # noqa: F401 - the library import's fixture
from test_scenario_formula_overrides import DB, METHOD, _model, _sid

from prism_lca.engine import commands, lca, param_window, registry_writes, temp_dir
from prism_lca.engine.bootstrap import get_bd


@pytest.fixture(autouse=True)
def _no_leftover_marker():
    yield
    param_window.reset_for_tests()


# --------------------------------------------------------------------------- #
# The write itself: atomic once the temp directory shares the workspaces' file system
# --------------------------------------------------------------------------- #
@pytest.fixture
def tmpfs_split(tmp_path, monkeypatch):
    """A Brightway directory, and a system temp directory on "another file system": ``os.replace`` between
    the two fails with EXDEV. Returns the Brightway directory and the list of targets bw2data had to copy
    over instead of replacing."""
    get_bd()
    from bw2data import fatomic

    workspaces = (tmp_path / "brightway").resolve()
    (workspaces / "workspace").mkdir(parents=True)
    system_tmp = tmp_path / "tmpfs"
    system_tmp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(system_tmp))

    def on_workspace_fs(path) -> bool:
        return Path(path).resolve().is_relative_to(workspaces)

    real_replace, real_move = fatomic.replace, shutil.move

    def replace(src, dst):
        if on_workspace_fs(src) != on_workspace_fs(dst):
            raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
        real_replace(src, dst)

    copied: list[str] = []

    def move(src, dst, *args, **kwargs):
        copied.append(str(dst))
        return real_move(src, dst, *args, **kwargs)

    monkeypatch.setattr(fatomic, "replace", replace)
    monkeypatch.setattr(shutil, "move", move)
    return workspaces, copied


def _registry(folder: Path):
    from bw2data.serialization import SerializedDict

    class Registry(SerializedDict):
        filename = "databases.json"

    return Registry(folder)


def test_the_registry_is_replaced_not_copied_over_with_the_temp_dir_beside_the_workspaces(tmpfs_split):
    workspaces, copied = tmpfs_split
    target = workspaces / "workspace" / "databases.json"

    # The defect, as the simulation reproduces it: the temp file in the system's temp directory, the
    # replace refused, the target copied over — truncated first, then written.
    _registry(workspaces / "workspace")["before"] = {"depends": []}
    assert str(target) in copied
    copied.clear()

    folder = temp_dir.use_beside(workspaces)
    assert folder.parent == workspaces
    assert tempfile.gettempdir() == str(folder)
    registry = _registry(workspaces / "workspace")
    registry["after"] = {"depends": []}
    assert copied == []
    assert json.loads(target.read_text(encoding="utf-8")) == {"before": {"depends": []}, "after": {"depends": []}}
    assert list(folder.iterdir()) == []  # nothing left behind by the replace


def test_the_temp_dir_starts_empty(tmp_path, monkeypatch):
    monkeypatch.setattr(tempfile, "tempdir", tempfile.gettempdir())
    leftover = tmp_path / temp_dir.FOLDER / "databases.jsonabc.tmp"
    leftover.parent.mkdir()
    leftover.write_text("{", encoding="utf-8")  # a killed run's half-written temp file
    folder = temp_dir.use_beside(tmp_path)
    assert folder.is_dir() and list(folder.iterdir()) == []


# --------------------------------------------------------------------------- #
# The writers outside the bus: a short step holds the project lock, a long one ends under it
# --------------------------------------------------------------------------- #
@pytest.fixture
def lock_at_each_write(monkeypatch):
    """For every write of bw2data's database registry from now on: whether the project lock was held."""
    cls = type(get_bd().databases)
    real = cls.serialize
    held: list[bool] = []

    def serialize(self, *args, **kwargs):
        held.append(commands.PROJECT_LOCK._is_owned())
        return real(self, *args, **kwargs)

    monkeypatch.setattr(cls, "serialize", serialize)
    return held


def _ok(response) -> dict:
    assert response.status_code == 200, response.text
    return response.json()


def _writes_of(held: list[bool], call) -> list[bool]:
    held.clear()
    call()
    seen = list(held)
    assert seen, "no registry write — the test no longer exercises this path"
    return seen


def test_a_calculation_writes_the_registry_only_under_the_project_lock(client, token, project, lock_at_each_write):
    """Processing a changed database and clearing its mark is one step: an edit between the two would be
    cleared with the mark, and the next calculation would not see it."""
    _model(client, token)
    bd = get_bd()
    bd.Method(("test", "gwp-other")).write([(("biosphere", "co2"), 2.0)])
    subject = {"database": DB, "code": "bottle"}
    _ok(client.post("/api/v1/calc/lcia", json={**subject, "method": METHOD}, headers=token))

    def calculate(method) -> dict:
        return _ok(client.post("/api/v1/calc/lcia", json={**subject, "method": method}, headers=token))

    paths = {
        # A new factorisation: bw2calc processes the changed model while it builds the LCA.
        "build": lambda: (lca.invalidate_lca_cache(), calculate(METHOD)),
        # The cached factorisation, another method: switching it prepares inputs as well.
        "switch_method": lambda: calculate(["test", "gwp-other"]),
        "monte_carlo": lambda: _ok(client.post(
            "/api/v1/calc/montecarlo", json={**subject, "method": METHOD, "iterations": 3}, headers=token)),
    }
    for name, call in paths.items():
        bd.databases.set_dirty(DB)  # as an edit leaves it: the next preparation processes it
        seen = _writes_of(lock_at_each_write, call)
        assert all(seen), f"{name}: bw2data's registry was written without the project lock ({seen})"


def test_a_parameter_recalculation_ends_with_the_registry_written_under_the_lock(
    client, token, project, lock_at_each_write
):
    """Seconds long on a real study, so it does not hold the lock an edit waits for on the event loop — its
    last write is the settling one."""
    _model(client, token)
    sid = _sid(client, token, {"b": 6})
    subject = {"database": DB, "code": "bottle", "method": METHOD}
    paths = {
        # A scenario window writes its values and then the baseline back: two recalculations.
        "scenario": lambda: _ok(client.post("/api/v1/scenarios/compute", json={**subject, "scenario_id": sid},
                                            headers=token)),
        "recalculate": lambda: _ok(client.post(f"/api/v1/params/recalculate?database={DB}", headers=token)),
    }
    for name, call in paths.items():
        seen = _writes_of(lock_at_each_write, call)
        assert seen[-1], f"{name}: the registry was not settled under the project lock ({seen})"


@pytest.mark.usefixtures("biosphere")
def test_a_library_import_keeps_calculations_out_and_ends_with_the_registry_written_under_the_lock(
    client, token, lock_at_each_write, monkeypatch
):
    """The library is written row by row, each row marking it changed for the next calculation to process. A
    calculation preparing in between would process it and clear the mark over arrays without the rows still
    to come — so every mark is set under the LCA lock, under which each preparation runs."""
    cls = type(get_bd().databases)
    real_set_dirty = cls.set_dirty
    calculations_out: list[bool] = []

    def set_dirty(self, database):
        calculations_out.append(lca._LCA_LOCK._is_owned())
        return real_set_dirty(self, database)

    monkeypatch.setattr(cls, "set_dirty", set_dirty)
    commit = {"label": "settled", "unmatched": "park"}
    _ok(client.post("/api/v1/import/start", json={"path": str(FIXTURES / "ilcd-unitprocess")}, headers=token))
    calls = {
        "commit": lambda: _ok(client.post("/api/v1/import/commit", json=commit, headers=token)),
        "delete": lambda: _ok(client.post("/api/v1/import/batches/delete", json={"batch": batch}, headers=token)),
    }
    for name, call in calls.items():
        if name == "delete":
            batch = _ok(client.get("/api/v1/import/batches", headers=token))["batches"][0]["batch"]
        calculations_out.clear()
        seen = _writes_of(lock_at_each_write, call)
        assert seen[-1], f"{name}: the registry was not settled under the project lock ({seen})"
        assert calculations_out, f"{name}: marked nothing changed — the test no longer exercises the race"
        assert all(calculations_out), f"{name}: marked the library changed while a calculation could prepare"


def test_a_stale_snapshot_of_a_long_writer_does_not_outlive_it(client, token, project):
    """The lost update a long writer can cause: it serializes the registry, a command changes and writes it
    meanwhile, and the long writer's replace lands last. On disk the command's change is gone — until the
    settling write at the writer's end puts back what memory holds."""
    bd = get_bd()
    target = Path(bd.projects.dir) / "databases.json"
    with registry_writes.settled():
        stale = target.read_text(encoding="utf-8")  # the long writer's snapshot
        with commands.PROJECT_LOCK:  # a command, meanwhile
            bd.databases["made meanwhile"] = {"depends": [], "backend": "sqlite"}
        target.write_text(stale, encoding="utf-8")  # the long writer's replace, last
        assert "made meanwhile" not in json.loads(target.read_text(encoding="utf-8"))
    assert "made meanwhile" in json.loads(target.read_text(encoding="utf-8"))
    del bd.databases["made meanwhile"]


def test_a_stale_snapshot_of_the_location_registry_does_not_outlive_a_long_writer(client, token, project):
    """The same for ``geomapping.pickle``: a long writer writes it whenever a record or method it writes brings a
    location the registry does not know yet."""
    bd = get_bd()
    target = Path(bd.projects.dir) / "geomapping.pickle"
    with registry_writes.settled():
        stale = target.read_bytes()  # the long writer's snapshot
        with commands.PROJECT_LOCK:  # a command, meanwhile
            bd.geomapping.add(["made meanwhile"])
        target.write_bytes(stale)  # the long writer's replace, last
        assert "made meanwhile" not in pickle.loads(target.read_bytes())
    assert "made meanwhile" in pickle.loads(target.read_bytes())
    bd.geomapping.delete(["made meanwhile"])


def test_settling_leaves_another_workspace_alone(client, token, project):
    bd = get_bd()
    target = Path(bd.projects.dir) / "databases.json"
    before = target.read_text(encoding="utf-8")
    bd.databases.data["only in memory"] = {"depends": []}  # no write of its own
    try:
        registry_writes.settle("some other workspace")
        assert target.read_text(encoding="utf-8") == before
        registry_writes.settle(bd.projects.current)
        assert "only in memory" in json.loads(target.read_text(encoding="utf-8"))
    finally:
        del bd.databases["only in memory"]


# --------------------------------------------------------------------------- #
# A background import claims its workspace: it settles before it lets go
# --------------------------------------------------------------------------- #
@pytest.fixture
def state_at_settle(monkeypatch):
    """The import job's state at each settle. Its end frees the workspace for a switch, and after a switch
    the registries in memory are another workspace's — nothing of this one is left to settle from."""
    from prism_lca.engine import ecoinvent

    states: list = []
    monkeypatch.setattr(registry_writes, "settle", lambda project: states.append(ecoinvent.status().state))
    return states


def _ecoinvent(tmp_path, monkeypatch, project, outcome):
    from test_ecoinvent_inventory import _release

    from prism_lca.engine import ecoinvent, ecoinvent_inventory

    def import_inventory(folder, database, **kwargs):
        outcome()
        get_bd().Database(database).write(
            {(database, "a"): {"name": "a", "unit": "kg", "location": "GLO", "exchanges": []}}
        )
        return 1

    monkeypatch.setattr(ecoinvent_inventory, "import_inventory", import_inventory)
    ecoinvent.start_import(str(_release(tmp_path)), project, "ei-settled", run_in_thread=False)


def _bafu(tmp_path, monkeypatch, project, outcome):
    from prism_lca.engine import ecoinvent
    from prism_lca.engine.backgrounds import bafu

    def run_import(folder, database, progress):
        outcome()
        return {"database": database}

    monkeypatch.setattr(bafu, "run_import", run_import)
    ecoinvent.start_bafu_import(str(tmp_path), project, "BAFU-settled", run_in_thread=False)


def _lcia(tmp_path, monkeypatch, project, outcome):
    from prism_lca.engine import ecoinvent

    def import_lcia(workbook):
        outcome()
        return "Methods written."

    monkeypatch.setattr(ecoinvent, "_import_lcia", import_lcia)
    workbook = tmp_path / "LCIA Implementation.xlsx"
    workbook.write_bytes(b"")
    ecoinvent.start_lcia_import(str(workbook), project, run_in_thread=False)


def _stopped():
    raise RuntimeError("stopped")


@pytest.mark.parametrize("end", ["done", "error"])
@pytest.mark.parametrize("run", [_ecoinvent, _bafu, _lcia], ids=["ecoinvent", "bafu", "lcia"])
def test_a_background_import_settles_before_it_lets_go_of_its_workspace(
    client, token, project, tmp_path, monkeypatch, state_at_settle, run, end
):
    """Also a failed one, which may have written half of what it meant to — and that one retires the cached
    calculations as well, as the successful ones do: a method overwritten before the next one failed would
    otherwise keep its old factors."""
    from prism_lca.engine import ecoinvent

    generation = lca._CACHE_GEN
    run(tmp_path, monkeypatch, project, _stopped if end == "error" else lambda: None)
    assert ecoinvent.status().state is ecoinvent.JobState(end), ecoinvent.status().detail
    assert state_at_settle, "no settle — the import's writes could leave a stale registry on disk"
    assert all(state is ecoinvent.JobState.running for state in state_at_settle), state_at_settle
    if end == "error":
        assert lca._CACHE_GEN > generation, "the cached calculations outlived a failed import"


# --------------------------------------------------------------------------- #
# Explicit processing outside a calculation, and the cache after a failed library write
# --------------------------------------------------------------------------- #
def test_the_background_sync_processes_a_model_only_under_both_locks(client, token, project, monkeypatch):
    """bw2data clears a database's "changed" mark when its processing ends. The sync processes the models and
    the library it re-mapped while edits (project lock) and library imports (LCA lock) go on, so a change
    landing during that read would be cleared with it."""
    from prism_lca.engine.backgrounds import sync
    from prism_lca.engine.backgrounds.flow_mapping import TargetBiosphere

    bd = get_bd()
    bd.Database("biosphere3").write(
        {("biosphere3", "co2"): {"name": "Carbon dioxide", "type": "emission", "categories": ("air",), "unit": "kg"}}
    )
    bd.Database("fg").write(
        {("fg", "a"): {"name": "a", "unit": "kg", "location": "GLO", "reference product": "a", "exchanges": [
            {"input": ("biosphere3", "co2"), "amount": 1.0, "type": "biosphere"}]}}
    )
    target = TargetBiosphere.from_records(
        [{"code": "co2", "name": "Carbon dioxide", "categories": ("air",), "unit": "kg"}], "release"
    )
    backend = type(bd.Database("fg"))
    real = backend.process
    held: list[tuple[bool, bool]] = []

    def process(self, *args, **kwargs):
        held.append((lca._LCA_LOCK._is_owned(), commands.PROJECT_LOCK._is_owned()))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(backend, "process", process)
    sync.remap_database("fg", target, origin="test", reprocess=True)
    assert held == [(True, True)]


@pytest.mark.usefixtures("biosphere")
def test_a_failed_library_write_still_retires_the_cached_calculations(client, token, monkeypatch):
    """A commit that stops halfway has replaced datasets all the same, and a deletion has removed them; a
    cached factorisation of a model drawing on them would otherwise go on answering from before."""
    start = {"path": str(FIXTURES / "ilcd-unitprocess")}
    commit = {"label": "failed", "unmatched": "park"}
    _ok(client.post("/api/v1/import/start", json=start, headers=token))
    _ok(client.post("/api/v1/import/commit", json=commit, headers=token))
    batch = _ok(client.get("/api/v1/import/batches", headers=token))["batches"][0]["batch"]
    _ok(client.post("/api/v1/import/start", json=start, headers=token))

    def settle_fails(project):
        raise OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))

    monkeypatch.setattr(registry_writes, "settle", settle_fails)
    calls = {
        "commit": lambda: client.post("/api/v1/import/commit", json=commit, headers=token),
        "delete": lambda: client.post("/api/v1/import/batches/delete", json={"batch": batch}, headers=token),
    }
    for name, call in calls.items():
        generation = lca._CACHE_GEN
        with pytest.raises(OSError):  # the test client raises what the route raised
            call()
        assert lca._CACHE_GEN > generation, f"{name}: the cached calculations outlived a failed library write"


@pytest.mark.parametrize("run", [_ecoinvent, _bafu, _lcia], ids=["ecoinvent", "bafu", "lcia"])
def test_a_background_import_does_not_reload_the_workspace_it_runs_in(
    client, token, project, tmp_path, monkeypatch, run
):
    """bw2data's set_current reloads every registry from disk, also for the workspace already current: a
    command writing in another thread meanwhile would lose its "changed" mark in memory, and the import's
    settle would write that loss over the file."""
    projects = type(get_bd().projects)
    real = projects.set_current
    reloads: list[str] = []

    def set_current(self, name, *args, **kwargs):
        reloads.append(name)
        return real(self, name, *args, **kwargs)

    monkeypatch.setattr(projects, "set_current", set_current)
    assert get_bd().projects.current == project
    run(tmp_path, monkeypatch, project, lambda: None)
    assert reloads == []


# --------------------------------------------------------------------------- #
# Windows: nothing in the process reads a registry while it can be written
# --------------------------------------------------------------------------- #
WHY_NO_READ = (
    "On Windows a reader holding the file open makes the writer's os.replace fail, and bw2data's fatomic then "
    "copies over the file (not atomic) or the write fails: a long writer outside the project lock and a command "
    "can break the registry that way. bw2data 4.8 does not read it in a workspace without a revision log, as "
    "PrismLCA creates them. Find the reader before changing this test: a bw2data update that brought the read "
    "back (keep bw2data below that version until it is fixed there), PrismLCA code reading the file during the "
    "write (move the read out), or workspaces now created with a revision log (revisit that change). "
    "See engine/registry_writes.py."
)

_WATCH: dict[str, list[str] | None] = {"into": None}  # the list file openings go into while a test watches


def _record_opening(event: str, args: tuple) -> None:
    # Called for every audited event of every thread: one read of the slot, nothing that can raise.
    into = _WATCH["into"]
    if into is not None and event == "open" and isinstance(args[0], str | bytes | os.PathLike):
        into.append(os.fsdecode(args[0]))


@pytest.fixture
def openings():
    """Every file the process opens from now on — through ``open``, ``os.open`` or Python's file objects from
    C, so a read that bypasses bw2data's own helpers is seen as well. An audit hook stays for the life of the
    process once added; it records nothing while no test watches."""
    if not getattr(_record_opening, "added", False):
        sys.addaudithook(_record_opening)
        _record_opening.added = True
    _WATCH["into"] = []
    try:
        yield _WATCH["into"]
    finally:
        _WATCH["into"] = None


def _was_opened(target, openings: list[str]) -> bool:
    """Whether ``target`` is among the files opened, compared as the files behind the paths: aliases resolved,
    case folded where the file system ignores it, so a reader that reaches the file another way counts too."""
    same = os.path.normcase(os.path.realpath(target))
    return any(os.path.normcase(os.path.realpath(path)) == same for path in openings)


def test_the_guard_sees_a_registry_read_however_it_reaches_the_file(client, token, project, openings, tmp_path):
    """The guard's own control: one that cannot see reads stays green for ever."""
    target = Path(get_bd().databases.filepath)
    ways = {
        "open": lambda: open(target, encoding="utf-8").close(),
        "pathlib": lambda: target.read_text(encoding="utf-8"),
        "os.open": lambda: os.close(os.open(target, os.O_RDONLY)),
    }
    alias = tmp_path / "alias"
    try:
        alias.symlink_to(target.parent, target_is_directory=True)
        ways["a directory alias"] = lambda: (alias / target.name).read_text(encoding="utf-8")
    except OSError:  # Windows without the right to create symbolic links
        pass
    if os.name == "nt":  # the same file under another case
        ways["another case"] = lambda: Path(str(target).swapcase()).read_text(encoding="utf-8")
    for way, read in ways.items():
        openings.clear()
        read()
        assert _was_opened(target, openings), f"the guard missed a read through {way}: {openings}"


@pytest.mark.parametrize("name", ["databases", "methods", "geomapping"])
def test_writing_a_registry_does_not_read_it(client, token, project, openings, name):
    """``databases`` is the registry bw2data 4.7 read before every write of it, to announce the change to its
    revision log; ``methods`` and ``geomapping`` announce nothing and never did, they stay as regressions.

    A workspace restored from a Brightway backup that keeps a revision log still reads first under 4.8. It is
    left out on purpose: PrismLCA does not create such workspaces, and changing a restored workspace's
    metadata to avoid the read would alter someone else's project."""
    bd = get_bd()
    assert not bd.projects.dataset.is_sourced, f"the workspace was created with a revision log. {WHY_NO_READ}"
    registry = getattr(bd, name)
    registry.flush()  # with the revision signal, as bw2data's own writes send it
    target = registry.filepath
    assert not _was_opened(target, openings), f"{Path(target).name} was opened while it was written. {WHY_NO_READ}"


def test_saving_a_record_does_not_read_the_database_registry(client, token, project, openings, lock_at_each_write):
    """What every edit does: saving a record marks its database changed and modified, a write of
    ``databases.json`` each time."""
    _model(client, token)
    bd = get_bd()
    activity = bd.get_activity((DB, "bottle"))
    activity["comment"] = "saved again"
    openings.clear()
    _writes_of(lock_at_each_write, activity.save)
    assert not _was_opened(bd.databases.filepath, openings), (
        f"databases.json was opened while a record was saved. {WHY_NO_READ}"
    )


def test_a_broken_database_registry_on_disk_gives_way_to_the_next_write(client, token, project):
    """The damage overlapping copies leave: whole JSON with a rest behind it. bw2data 4.7 read the file before
    writing it, failed on the rest and so refused the writes that followed; without the read, the next write
    puts the registry back from memory."""
    bd = get_bd()
    bd.databases["kept"] = {"depends": [], "backend": "sqlite"}
    target = Path(bd.databases.filepath)
    target.write_text(target.read_text(encoding="utf-8") + "}", encoding="utf-8")
    try:
        bd.databases.flush()
    except ValueError as error:
        pytest.fail(f"the broken databases.json was read before it was replaced ({error!r}). {WHY_NO_READ}")
    on_disk = json.loads(target.read_text(encoding="utf-8"))
    assert "kept" in on_disk and on_disk == json.loads(json.dumps(bd.databases.data))
