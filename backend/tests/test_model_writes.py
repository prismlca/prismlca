"""A write of many rows and another writer (engine/model_writes.py): a copy of a model is made although somebody else
keeps writing into the same files, and a scenario window writes its values as one step under the project lock.

Both failed together in a batch run: one worker compared scenarios, every parameter of every scenario a commit of
its own, while a copy of another model saved its rows with a read still open, which SQLite refuses at once.
"""
from __future__ import annotations

import sqlite3
import threading
from contextlib import closing
from pathlib import Path

import pytest
from test_scenario_formula_overrides import DB, METHOD, _model, _sid

from prism_lca.engine import commands, param_window, params, scenarios
from prism_lca.engine.bootstrap import get_bd

FILES = {
    "lci/databases.db": "UPDATE activitydataset SET name = name WHERE id = (SELECT MIN(id) FROM activitydataset)",
    "parameters.db": "UPDATE group_table SET fresh = fresh WHERE id = (SELECT MIN(id) FROM group_table)",
}


@pytest.fixture(autouse=True)
def _no_leftover_marker():
    yield
    param_window.reset_for_tests()


@pytest.mark.parametrize("file", FILES)
def test_a_model_is_copied_while_another_writer_keeps_committing(client, token, project, file):
    _model(client, token)
    stop, commits = threading.Event(), []

    def write() -> None:
        with closing(sqlite3.connect(Path(get_bd().projects.dir) / file, timeout=30, isolation_level=None)) as con:
            while not stop.wait(0.0005):
                con.execute(FILES[file])
                commits.append(1)

    other = threading.Thread(target=write)
    other.start()
    try:
        answers = [client.post("/api/v1/databases/foreground/duplicate", headers=token,
                               json={"source": DB, "name": f"Copy {n}"}) for n in range(8)]
    finally:
        stop.set()
        other.join(timeout=60)
    assert commits
    assert [a.status_code for a in answers] == [200] * 8, [a.text for a in answers if a.status_code != 200]
    assert params.snapshot_all("Copy 7") == params.snapshot_all(DB)
    assert params.snapshot_formulas("Copy 7") == params.snapshot_formulas(DB)


def test_a_scenario_writes_its_values_as_one_step_under_the_project_lock(client, token, project):
    """While an edit holds the lock the window waits with its write, and what it writes is one commit per file."""
    _model(client, token)
    done = threading.Event()
    before = params.snapshot_all(DB)
    name = next(n for n, f in params.snapshot_formulas(DB).items() if not f)

    def window() -> None:
        params.apply_values(DB, {**before, name: before[name] + 1})
        done.set()

    with commands.PROJECT_LOCK:
        t = threading.Thread(target=window)
        t.start()
        assert not done.wait(0.5) and params.snapshot_all(DB) == before
    t.join(timeout=60)
    assert done.is_set() and params.snapshot_all(DB)[name] == before[name] + 1

    def version(file: str) -> int:
        with closing(sqlite3.connect(Path(get_bd().projects.dir) / file)) as con:
            con.execute("SELECT 1 FROM sqlite_master").fetchone()
        # The change counter in the file's header goes up by one with every commit that wrote.
        return int.from_bytes((Path(get_bd().projects.dir) / file).read_bytes()[24:28], "big")

    was = {f: version(f) for f in FILES}
    params.apply_values(DB, before)
    assert {f: version(f) - n for f, n in was.items()} == dict.fromkeys(FILES, 1)
    assert params.snapshot_all(DB) == before


def test_a_step_that_fails_leaves_nothing_of_itself(client, token, project):
    from prism_lca.engine import model_writes

    _model(client, token)
    before = params.snapshot_all(DB)
    name = next(iter(before))
    with pytest.raises(RuntimeError), model_writes.one_step():
        row = params._get_row(DB, name)
        row.amount = 99.0
        row.save()
        raise RuntimeError("stopped half-way")
    assert params.snapshot_all(DB) == before


def test_an_inventory_commit_a_reader_refuses_keeps_no_parameter_either(client, token, project):
    """The parameters alone would be marked evaluated over the amounts of before."""
    from bw2data.backends import sqlite3_lci_db
    from bw2data.parameters import Group

    _model(client, token)
    before = params.snapshot_all(DB)
    fresh = {g.name: g.fresh for g in Group.select()}
    lci = sqlite3_lci_db.db
    waits = lci.timeout
    with closing(sqlite3.connect(Path(get_bd().projects.dir) / "lci/databases.db")) as reader:
        rows = reader.execute("SELECT id FROM activitydataset")
        rows.fetchone()
        lci.timeout = 0.1
        try:
            with pytest.raises(Exception, match="database is locked"):
                params.apply_values(DB, {next(iter(before)): 99.0})
        finally:
            lci.timeout = waits
        rows.close()
    assert params.snapshot_all(DB) == before
    # Nothing is marked evaluated that was not before.
    assert not [g.name for g in Group.select() if g.fresh and not fresh.get(g.name)]


def test_a_copy_of_a_model_in_a_scenario_waits_for_its_own_values(client, token, project):
    """Another model's copy does not wait; this one's holds the baseline, not the scenario."""
    _model(client, token)
    before = params.snapshot_all(DB)
    name = next(n for n, f in params.snapshot_formulas(DB).items() if not f)
    sid = _sid(client, token, {name: before[name] + 5}, "S")
    done = threading.Event()
    codes: list[int] = []

    def copy(source: str, target: str) -> None:
        codes.append(client.post("/api/v1/databases/foreground/duplicate", headers=token,
                                 json={"source": source, "name": target}).status_code)

    copy(DB, "Another")

    def inside() -> None:
        copy(DB, "Inside")
        done.set()

    t = threading.Thread(target=inside)
    with scenarios.applied(scenarios.ScenarioStore(), DB, sid):
        t.start()
        copy("Another", "Beside")
        assert not done.wait(0.5)
    t.join(timeout=60)
    assert codes == [200] * 3
    assert params.snapshot_all("Inside") == params.snapshot_all("Beside") == params.snapshot_all(DB) == before


def test_a_comparison_and_copies_at_once(client, token, project):
    """The two together, as in the run: every copy is made, and the comparison leaves the baseline as it was."""
    _model(client, token)
    before = params.snapshot_all(DB)
    name = next(n for n, f in params.snapshot_formulas(DB).items() if not f)
    sids = [_sid(client, token, {name: before[name] + i}, f"S{i}") for i in (1, 2, 3)]
    failed: list[Exception] = []
    stop = threading.Event()

    def compare() -> None:
        while not stop.is_set():
            try:
                scenarios.compare(scenarios.ScenarioStore(), DB, "bottle", METHOD, sids)
            except Exception as exc:  # noqa: BLE001 - reported below
                failed.append(exc)
                return

    t = threading.Thread(target=compare)
    t.start()
    try:
        codes = [client.post("/api/v1/databases/foreground/duplicate", headers=token,
                             json={"source": DB, "name": f"Beside {n}"}).status_code for n in range(5)]
    finally:
        stop.set()
        t.join(timeout=60)
    assert codes == [200] * 5 and not failed
    assert [params.snapshot_all(f"Beside {n}") for n in range(5)] == [before] * 5
    assert params.snapshot_all(DB) == before
