"""Taking background data over from another workspace (engine/background_copy.py)."""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest

from prism_lca.engine import background_copy, ecoinvent
from prism_lca.engine.bootstrap import get_bd
from prism_lca.errors import PrismError
from prism_lca.search.index import VectorIndex

BACKGROUNDS = ("ecoinvent-3.12-cutoff", "bafu-2026-v1")
METHOD = ("EF v3.1", "climate change", "GWP100")
OWN_METHOD = ("Mine", "climate change", "half")


def _dir() -> Path:
    return Path(get_bd().projects.dir)


def _open(client, token, name: str | None = None) -> str:
    """Open workspace ``name``, or a new one."""
    if name:
        r = client.post(f"/api/v1/projects/{name}/activate", headers=token)
    else:
        name = "copy-" + uuid.uuid4().hex[:8]
        r = client.post("/api/v1/projects", json={"name": name}, headers=token)
    assert r.status_code == 200, r.text
    return name


def _score(database: str) -> float:
    import bw2calc

    bd = get_bd()
    demand, objs, _ = bd.prepare_lca_inputs({(database, "power"): 1.0}, method=METHOD)
    lca = bw2calc.LCA(demand, data_objs=objs)
    lca.lci()
    lca.lcia()
    return float(lca.score)


@pytest.fixture
def source(client, token, project) -> str:
    """A workspace with both backgrounds, a model, a method of the user's and indexes for all but BAFU."""
    bd = get_bd()
    bd.Database("biosphere3").write(
        {("biosphere3", "co2"): {"name": "Carbon dioxide", "categories": ("air",), "unit": "kg",
                                 "type": "emission", "exchanges": []}},
        searchable=False,
    )
    for i, name in enumerate(BACKGROUNDS, 1):
        bd.Database(name).write(
            {
                (name, "coal"): {"name": "coal", "unit": "kg", "location": "RER", "exchanges": [
                    {"input": (name, "coal"), "amount": 1, "type": "production"},
                    {"input": ("biosphere3", "co2"), "amount": i, "type": "biosphere"}]},
                (name, "power"): {"name": "power", "unit": "kWh", "location": "CA-QC", "exchanges": [
                    {"input": (name, "power"), "amount": 1, "type": "production"},
                    {"input": (name, "coal"), "amount": 0.5, "type": "technosphere"}]},
            },
            searchable=False,
        )
        bd.databases[name][ecoinvent.COMPLETE_KEY] = True
        ecoinvent.set_read_only(name, True)
    ecoinvent.set_read_only("biosphere3", True)
    for method, factor in ((METHOD, 1.0), (OWN_METHOD, 0.5)):
        bd.Method(method).register(unit="kg CO2-Eq", **({"prism_custom": True} if method == OWN_METHOD else {}))
        bd.Method(method).write([(("biosphere3", "co2"), factor)])
    bd.Database("my model").write(
        {("my model", "bottle"): {"name": "bottle", "unit": "unit", "location": "secret site", "exchanges": [
            {"input": ("my model", "bottle"), "amount": 1, "type": "production"},
            {"input": (BACKGROUNDS[0], "power"), "amount": 2, "type": "technosphere"}]}},
        searchable=False,
    )
    ecoinvent.set_read_only("my model", False)
    (_dir() / "prism_meta").mkdir(exist_ok=True)
    (_dir() / "prism_meta" / "geographies.json").write_text('{"CA-QC": "Québec"}', encoding="utf-8")
    (_dir() / "prism_meta" / "tags.json").write_text("{}", encoding="utf-8")
    for name in (BACKGROUNDS[0], "biosphere3"):
        client.app.state.search.builds.build(name)
    return project


def _copy(client, source: str, databases, **kw) -> ecoinvent.ImportStatus:
    return background_copy.start_copy(source, list(databases), run_in_thread=False, **kw)


def test_the_sources_are_the_workspaces_with_background_data(client, token, source) -> None:
    def offered() -> dict:
        r = client.get("/api/v1/setup/background/sources", headers=token)
        assert r.status_code == 200, r.text
        return {s["workspace"]: s for s in r.json()}

    assert source in offered()  # also while it is the active one: a new workspace is made from there
    empty = _open(client, token)
    _open(client, token)
    found = offered()
    assert empty not in found
    parts = ("lci", "processed", "prism_search")
    folder = background_copy._folder(source)
    assert found[source]["max_bytes"] >= sum(f.stat().st_size for p in parts for f in (folder / p).rglob("*"))
    assert found[source]["databases"] == [
        {"name": "bafu-2026-v1", "label": "BAFU:2026 v1", "activities": 2, "indexed": False},
        {"name": "ecoinvent-3.12-cutoff", "label": "ecoinvent 3.12 cut-off", "activities": 2, "indexed": True},
    ]


def test_a_copy_calculates_the_same_and_holds_nothing_of_the_models(client, token, source) -> None:
    from bw2data.backends import ActivityDataset, ExchangeDataset

    bd = get_bd()
    scores = {name: _score(name) for name in BACKGROUNDS}
    entries = {name: dict(bd.databases[name]) for name in ("biosphere3", *BACKGROUNDS)}
    ids = {(a.database, a.code): a.id for a in ActivityDataset.select() if a.database != "my model"}
    _open(client, token)

    copied: list[list[str]] = []
    st = _copy(client, source, BACKGROUNDS, on_done=copied.append)
    assert st.state == ecoinvent.JobState.done, st.detail
    assert st.copied_from == source
    assert copied == [["biosphere3", *BACKGROUNDS]]

    assert {name: dict(bd.databases[name]) for name in bd.databases} == entries
    assert {(a.database, a.code): a.id for a in ActivityDataset.select()} == ids
    assert {e.output_database for e in ExchangeDataset.select()} == set(BACKGROUNDS)
    assert {name: _score(name) for name in BACKGROUNDS} == scores
    assert list(bd.methods) == [METHOD]
    assert bd.Method(METHOD).load()
    assert [p.name for p in (_dir() / "prism_meta").iterdir() if p.name in ("geographies.json", "tags.json")] == [
        "geographies.json"
    ]
    search = client.app.state.search
    assert search.index_info(BACKGROUNDS[0])["indexed"] and search.index_info("biosphere3")["indexed"]
    assert not search.index_info(BACKGROUNDS[1])["indexed"]
    # Brightway creates its SQLite indexes only with a large write: here there was none, the copy has them.
    from bw2data.backends import sqlite3_lci_db

    def indexes() -> set:
        found = sqlite3_lci_db.execute_sql("SELECT name, sql FROM sqlite_master WHERE type='index'")
        return {(name, sql) for name, sql in found}

    ours = indexes()
    assert len(ours) == 3
    db = bd.Database(BACKGROUNDS[0])
    db._drop_indices()
    db._add_indices()
    assert indexes() == ours  # the same definitions as Brightway's own

    # What is in memory is also on disk, and the two workspaces do not share anything.
    copy = bd.projects.current
    node = bd.Database(BACKGROUNDS[0]).get("power")
    node["name"] = "changed"
    node.save()
    _open(client, token, source)
    assert bd.Database(BACKGROUNDS[0]).get("power")["name"] == "power"
    assert "my model" in bd.databases and OWN_METHOD in bd.methods
    _open(client, token, copy)
    assert set(BACKGROUNDS) < set(bd.databases)
    assert bd.Database(BACKGROUNDS[0]).get("power")["name"] == "changed"


def test_one_database_can_be_chosen_and_the_route_builds_the_missing_index(client, token, source) -> None:
    import time

    _open(client, token)
    r = client.post(
        "/api/v1/setup/background/copy",
        json={"workspace": source, "databases": ["bafu-2026-v1"]},
        headers=token,
    )
    assert r.status_code == 200, r.text
    assert r.json()["copied_from"] == source
    deadline = time.monotonic() + 30
    search = client.app.state.search
    while time.monotonic() < deadline:
        st = client.get("/api/v1/setup/status", headers=token).json()
        if st["state"] != "running" and search.index_info("bafu-2026-v1")["indexed"]:
            break
        time.sleep(0.05)
    assert st["state"] == "done", st
    assert set(get_bd().databases) == {"biosphere3", "bafu-2026-v1"}
    assert search.index_info("bafu-2026-v1")["indexed"]


def test_only_an_empty_workspace_is_filled(client, token, source) -> None:
    other = _open(client, token)
    _open(client, token, source)
    with pytest.raises(PrismError) as refused:
        _copy(client, other, BACKGROUNDS)
    assert refused.value.code == "workspace_not_empty"


@pytest.mark.parametrize("chosen", [["my model"], ["biosphere3"], ["nothing"], []])
def test_only_offered_databases_are_copied(client, token, source, chosen) -> None:
    _open(client, token)
    with pytest.raises(PrismError) as refused:
        _copy(client, source, chosen)
    assert refused.value.code == "background_not_found"
    assert not len(get_bd().databases)


def test_a_database_that_draws_on_another_one_is_not_offered(client, token, source) -> None:
    bd = get_bd()
    bd.databases[BACKGROUNDS[1]]["depends"] = ["biosphere3", BACKGROUNDS[0]]
    bd.databases.flush()
    _open(client, token)
    assert [d["name"] for d in background_copy._offered(background_copy._folder(source))] == [BACKGROUNDS[0]]


@pytest.mark.parametrize("how", ["cancelled", "failed in the rows", "failed in the files"])
def test_a_copy_that_does_not_finish_leaves_the_workspace_empty_and_can_be_repeated(
    client, token, source, monkeypatch, how
) -> None:
    from bw2data.backends import ActivityDataset, ExchangeDataset

    _open(client, token)
    with monkeypatch.context() as broken:
        if how == "cancelled":
            broken.setattr(background_copy, "_assert_room", lambda *a: ecoinvent.cancel_import())
            broken.setattr(background_copy, "_CHUNK", 1)
        elif how == "failed in the rows":
            broken.setattr(background_copy, "RESERVE", 1 << 62)
        else:
            broken.setattr(background_copy.shutil, "copyfile", lambda *a: (_ for _ in ()).throw(OSError("full")))
        st = _copy(client, source, BACKGROUNDS)
        expected = ecoinvent.JobState.cancelled if how == "cancelled" else ecoinvent.JobState.error
        assert st.state == expected, st.detail
    assert not len(get_bd().databases) and not len(get_bd().methods)
    assert not ActivityDataset.select().count() and not ExchangeDataset.select().count()

    assert _copy(client, source, BACKGROUNDS).state == ecoinvent.JobState.done
    assert _score(BACKGROUNDS[0]) == pytest.approx(0.5)


def test_what_the_source_lacks_is_made_again_or_left_behind(client, token, source) -> None:
    bd = get_bd()
    here = _dir()
    (here / background_copy._arrays_file(BACKGROUNDS[0])).unlink()
    broken = ("EF v3.1", "interrupted", "x")
    bd.Method(broken).register(unit="kg")
    _open(client, token)
    leftover = _dir() / "prism_search" / "bafu-2026-v1.npz"  # of a copy from elsewhere that failed
    leftover.parent.mkdir(parents=True)
    leftover.write_bytes(b"old")
    assert _copy(client, source, BACKGROUNDS).state == ecoinvent.JobState.done
    assert list(bd.methods) == [METHOD]
    assert _score(BACKGROUNDS[0]) == pytest.approx(0.5)
    assert not leftover.exists()


def test_the_follow_up_runs_while_no_switch_can_happen(client, token, source) -> None:
    _open(client, token)
    states = []
    _copy(client, source, BACKGROUNDS, on_done=lambda _names: states.append(ecoinvent.status().state))
    assert states == [ecoinvent.JobState.running]


def test_an_import_drops_the_methods_of_a_copy_that_was_cut_off(client, token, source) -> None:
    """The engine ended between the two registries: methods there, databases not."""
    _open(client, token)
    _copy(client, source, BACKGROUNDS)
    bd = get_bd()
    bd.databases.data = {}
    bd.databases.flush()
    fixture = Path(__file__).parent / "fixtures" / "import" / "bafu-mini"
    seen = []
    from prism_lca.engine.backgrounds import bafu

    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(bafu, "run_import", lambda *a, **k: seen.append(len(bd.methods)) or {"database": "x"})
        ecoinvent.start_bafu_import(str(fixture), run_in_thread=False)
    assert seen == [0]


def test_an_import_after_a_copy_is_no_copy(client, token, source, tmp_path) -> None:
    """The status names the workspace copied from only for a copy: the window tells the two apart by it."""
    _open(client, token)
    _copy(client, source, BACKGROUNDS)
    workbook = tmp_path / "x.xlsx"
    workbook.write_bytes(b"")
    assert ecoinvent.start_lcia_import(str(workbook), run_in_thread=False).copied_from is None


def test_indexes_are_true_copies(client, token, source) -> None:
    before = _dir() / "prism_search"
    _open(client, token)
    _copy(client, source, BACKGROUNDS)
    after = _dir() / "prism_search"
    for file in ("ecoinvent-3.12-cutoff.npz", "ecoinvent-3.12-cutoff.json"):
        assert (before / file).read_bytes() == (after / file).read_bytes()
        assert (before / file).stat().st_ino != (after / file).stat().st_ino
    assert VectorIndex.exists(after / "biosphere3")
