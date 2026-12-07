"""The inventory step of the ecoinvent import: the count, cancelling, the stall limit, and the folder the
user may pick.

A Windows installer once read its datasets in workers that never reached their task: the import showed a
sliding bar for an hour, offered no way to stop and never finished. The reader now counts, stops on
request and gives up when nothing finishes for a while; these tests hold it to that without a licensed
release. Most tests replace the worker task with a stand-in at module level, which reaches a forked worker
only; the tests of workers that never answer hang the pool's initializer instead, which a spawned worker
(Windows, macOS) runs as well.
"""

from __future__ import annotations

import functools
import multiprocessing
import threading
import time

import pytest
from test_setup import FLOWS, write_flow_list

from prism_lca.errors import PrismError


def _quick(job):
    return {"filename": job[1]}


#: A patched task reaches a worker only when it is forked from this process; a spawned one (Windows, macOS)
#: imports the module afresh and runs the real reader on the placeholder files.
_FORKED = pytest.mark.skipif(
    multiprocessing.get_start_method() != "fork", reason="a patched task reaches forked workers only"
)


def _broken(job):
    if job[1] == "b.spold":
        raise ValueError("not ecoSpold")
    return {"filename": job[1]}


def _datasets(tmp_path, names=("c.spold", "a.spold", "b.SPOLD", "notes.txt")):
    folder = tmp_path / "datasets"
    folder.mkdir()
    for name in names:
        (folder / name).write_text("x")
    return folder


def _workers_never_ready(monkeypatch):
    """Every worker hangs before it takes a task, as on the Windows installer. The pool hands its
    initializer to each worker it starts — pickled, for a spawned one — so unlike a patched task this hang
    runs in forked and spawned workers alike, and the outcome does not depend on how fast they start."""
    from prism_lca.engine import ecoinvent_inventory as inv

    monkeypatch.setattr(inv, "prepare_worker", functools.partial(time.sleep, 30))


def _extract(monkeypatch, folder, task=None, *, use_mp=True, cancelled=None, stall=60.0, seen=None):
    from prism_lca.engine import ecoinvent_inventory as inv

    if task is not None:
        monkeypatch.setattr(inv, "_read_one", task)
    seen = [] if seen is None else seen
    reader = inv.reader(lambda done, total: seen.append((done, total)), cancelled or threading.Event(), stall)
    return reader.extract(folder, "db", use_mp=use_mp)


@pytest.mark.parametrize("use_mp", [False, pytest.param(True, marks=_FORKED)])
def test_reads_every_dataset_in_one_order_and_counts(monkeypatch, tmp_path, use_mp):
    seen: list[tuple[int, int]] = []
    data = _extract(monkeypatch, _datasets(tmp_path), _quick, use_mp=use_mp, seen=seen)
    assert [d["filename"] for d in data] == ["a.spold", "b.SPOLD", "c.spold"]
    assert seen[0] == (0, 3) and seen[-1] == (3, 3)


def test_a_cancel_stops_the_workers_within_a_second(monkeypatch, tmp_path):
    from prism_lca.engine.ecoinvent_inventory import ImportCancelled

    _workers_never_ready(monkeypatch)
    cancelled = threading.Event()
    folder = _datasets(tmp_path, [f"{i:03}.spold" for i in range(200)])
    threading.Timer(0.5, cancelled.set).start()
    began = time.monotonic()
    with pytest.raises(ImportCancelled):
        _extract(monkeypatch, folder, cancelled=cancelled)
    assert time.monotonic() - began < 5


def test_workers_that_never_answer_end_in_an_error_not_a_wait(monkeypatch, tmp_path):
    _workers_never_ready(monkeypatch)
    with pytest.raises(PrismError) as excinfo:
        _extract(monkeypatch, _datasets(tmp_path), stall=1.5)
    assert excinfo.value.code == "import_stalled"
    assert "0 of 3 read" in str(excinfo.value)


@pytest.mark.parametrize("use_mp", [False, pytest.param(True, marks=_FORKED)])
def test_an_unreadable_file_is_named(monkeypatch, tmp_path, use_mp):
    with pytest.raises(PrismError) as excinfo:
        _extract(monkeypatch, _datasets(tmp_path, ["a.spold", "b.spold", "c.spold"]), _broken, use_mp=use_mp)
    assert excinfo.value.code == "dataset_unreadable"
    assert "b.spold" in str(excinfo.value)


def test_a_worker_finds_the_folder_bw2io_would_race_for(client, project):
    """Two spawned workers importing bw2io together race to create the workspace's ``unlinked`` folder;
    the initializer creates it first, and a worker that finds it already there carries on."""
    import shutil

    from prism_lca.engine.bootstrap import get_bd
    from prism_lca.engine.ecoinvent_inventory import prepare_worker

    folder = get_bd().projects.dir / "unlinked"
    shutil.rmtree(folder, ignore_errors=True)
    prepare_worker()
    prepare_worker()
    assert folder.is_dir()


def test_a_folder_without_datasets_says_to_extract_first(tmp_path):
    from prism_lca.engine.ecoinvent_inventory import dataset_files

    with pytest.raises(PrismError) as excinfo:
        dataset_files(tmp_path)
    assert excinfo.value.code == "no_datasets"
    assert "extracted" in excinfo.value.hint


def _release(tmp_path):
    root = tmp_path / "ecoinvent 3.12_cutoff_ecoSpold02"
    (root / "datasets").mkdir(parents=True)
    (root / "MasterData").mkdir()
    write_flow_list(root / "MasterData" / "ElementaryExchanges.xml", FLOWS)
    return root


def test_the_extracted_release_folder_is_taken_for_its_datasets(tmp_path):
    from prism_lca.engine.ecoinvent import datasets_folder

    root = _release(tmp_path)
    assert datasets_folder(root) == root / "datasets"
    assert datasets_folder(root / "datasets") == root / "datasets"
    assert datasets_folder(tmp_path) == tmp_path


def test_a_folder_holding_only_the_archive_is_refused_with_the_remedy(client, token, tmp_path):
    (tmp_path / "ecoinvent 3.12_cutoff_ecoSpold02.7z").write_bytes(b"7z")
    r = client.post("/api/v1/setup/background", json={"source": "ecoinvent", "path": str(tmp_path)}, headers=token)
    assert r.status_code == 400
    error = r.json()["error"]
    assert error["code"] == "flow_list_not_found"
    assert "Extract ecoinvent 3.12_cutoff_ecoSpold02.7z first" in error["hint"]


def test_cancel_needs_a_running_import(client, token):
    r = client.post("/api/v1/setup/cancel", headers=token)
    assert r.status_code == 409
    assert r.json()["error"]["code"] == "import_not_cancellable"


def test_a_cancelled_import_writes_nothing_and_says_so(client, token, project, tmp_path, monkeypatch):
    from prism_lca.engine import ecoinvent, ecoinvent_inventory
    from prism_lca.engine.bootstrap import get_bd

    def cancelled(*args, **kwargs):
        raise ecoinvent_inventory.ImportCancelled

    monkeypatch.setattr(ecoinvent_inventory, "import_inventory", cancelled)
    ecoinvent.start_import(str(_release(tmp_path)), project, "ei-cancelled", run_in_thread=False)
    st = ecoinvent.status()
    assert st.state is ecoinvent.JobState.cancelled
    assert not st.cancellable
    assert "ei-cancelled" not in get_bd().databases


def test_an_error_in_the_job_carries_its_hint(client, token, project, tmp_path, monkeypatch):
    from prism_lca.engine import ecoinvent, ecoinvent_inventory

    def stalled(*args, **kwargs):
        raise PrismError("Reading the datasets stalled.", code="import_stalled", hint="Start the import again.")

    monkeypatch.setattr(ecoinvent_inventory, "import_inventory", stalled)
    ecoinvent.start_import(str(_release(tmp_path)), project, "ei-stalled", run_in_thread=False)
    st = ecoinvent.status()
    assert st.state is ecoinvent.JobState.error
    assert st.detail == "Reading the datasets stalled. Start the import again."


def _cancel_during_biosphere(monkeypatch):
    """The user clicks Cancel while the first step builds the biosphere."""
    from prism_lca.engine import ecoinvent

    real = ecoinvent._ensure_biosphere

    def ensure(elementary):
        result = real(elementary)
        ecoinvent.cancel_import()
        return result

    monkeypatch.setattr(ecoinvent, "_ensure_biosphere", ensure)


def test_a_cancel_never_loses_the_rewrite_of_a_bafu_first_workspace(client, token, project, tmp_path, monkeypatch):
    """The first step replaces the bundled flow list's marker; the pending rewrite must outlive a cancel."""
    from prism_lca.engine import ecoinvent, ecoinvent_inventory
    from prism_lca.engine.backgrounds import sync
    from prism_lca.engine.bootstrap import get_bd

    bd = get_bd()
    bd.Database("biosphere3").write(
        {("biosphere3", "co2"): {"name": "Carbon dioxide", "type": "emission", "categories": ("air",), "unit": "kg"}}
    )
    bd.databases["biosphere3"][ecoinvent.BIO_SOURCE_KEY] = "bw2io ecoinvent 3.9 flow list"
    bd.databases.flush()
    release = _release(tmp_path)

    _cancel_during_biosphere(monkeypatch)
    ecoinvent.start_import(str(release), project, "ei-bafu-first", run_in_thread=False)
    assert ecoinvent.status().state is ecoinvent.JobState.cancelled
    assert not sync.has_bundled_biosphere()  # the marker is gone …
    assert bd.databases["biosphere3"].get(ecoinvent.SYNC_PENDING_KEY)  # … the pending rewrite is not

    monkeypatch.undo()
    rewrites = []

    def written(ecospold2_dir, database, **kwargs):
        kwargs["begin_writing"](step="writing")
        bd.Database(database).write(
            {(database, "a"): {"name": "a", "unit": "kg", "location": "GLO", "reference product": "a", "exchanges": []}}
        )
        return 1

    monkeypatch.setattr(ecoinvent_inventory, "import_inventory", written)
    monkeypatch.setattr(
        sync,
        "ecoinvent_master",
        lambda *a, **k: rewrites.append(k.get("reprocess"))
        or {"remapped": [], "lifted_flows": 0, "bundled_methods_removed": 0, "flows_removed": 0},
    )
    ecoinvent.start_import(str(release), project, "ei-bafu-first", run_in_thread=False)
    assert ecoinvent.status().state is ecoinvent.JobState.done, ecoinvent.status().detail
    assert rewrites == [True]  # a retry processes the databases even where nothing moves any more
    assert not bd.databases["biosphere3"].get(ecoinvent.SYNC_PENDING_KEY)


def test_a_retry_over_an_existing_inventory_honours_a_cancel_or_refuses_it(
    client, token, project, tmp_path, monkeypatch
):
    """Before its writes the retry stops on a cancel; once it writes methods, a cancel is refused, not
    accepted and then ignored."""
    from prism_lca.engine import ecoinvent
    from prism_lca.engine.bootstrap import get_bd

    get_bd().Database("ei-retry").write(
        {("ei-retry", "a"): {"name": "a", "unit": "kg", "location": "GLO", "reference product": "a", "exchanges": []}}
    )
    release = _release(tmp_path)
    workbook = tmp_path / "methods.xlsx"
    workbook.write_bytes(b"stand-in; the import is replaced below")

    _cancel_during_biosphere(monkeypatch)
    ecoinvent.start_import(str(release), project, "ei-retry", str(workbook), run_in_thread=False)
    assert ecoinvent.status().state is ecoinvent.JobState.cancelled

    monkeypatch.undo()
    refused = []

    def lcia(xlsx):
        with pytest.raises(PrismError) as excinfo:
            ecoinvent.cancel_import()
        refused.append(excinfo.value.code)
        return "Methods written."

    monkeypatch.setattr(ecoinvent, "_import_lcia", lcia)
    ecoinvent.start_import(str(release), project, "ei-retry", str(workbook), run_in_thread=False)
    assert ecoinvent.status().state is ecoinvent.JobState.done, ecoinvent.status().detail
    assert refused == ["import_not_cancellable"]


def test_a_retried_remap_processes_even_when_nothing_moves(client, token, project, monkeypatch):
    """An earlier run may have committed the exchanges and died in process(): nothing moves now, yet the
    calculation data is stale."""
    from prism_lca.engine.backgrounds import sync
    from prism_lca.engine.backgrounds.flow_mapping import TargetBiosphere
    from prism_lca.engine.bootstrap import get_bd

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
    processed = []
    backend = type(bd.Database("fg"))
    real = backend.process

    def spy(self, *a, **k):
        processed.append(self.name)
        return real(self, *a, **k)

    monkeypatch.setattr(backend, "process", spy)
    assert sync.remap_database("fg", target, origin="test")["moved"] == 0
    assert processed == []
    sync.remap_database("fg", target, origin="test", reprocess=True)
    assert processed == ["fg"]


def test_a_remap_that_moves_exchanges_marks_the_database_changed(client, token, project):
    """The re-mapping writes its exchanges past bw2data's bookkeeping. Whatever remembers a database by its
    registry entry (the model index's stamps) would take the old state for the current one, so the moved
    exchanges have to move the database's "modified" time — and its stamp with it."""
    from prism_lca.engine import fingerprint_witness
    from prism_lca.engine.backgrounds import sync
    from prism_lca.engine.backgrounds.flow_mapping import TargetBiosphere
    from prism_lca.engine.bootstrap import get_bd
    from prism_lca.engine.guardrails import set_read_only

    bd = get_bd()
    bd.Database("biosphere3").write({
        ("biosphere3", "old"): {"name": "Carbon dioxide", "type": "emission", "categories": ("air",), "unit": "kg"},
        ("biosphere3", "co2"): {"name": "Carbon dioxide", "type": "emission", "categories": ("air",), "unit": "kg"},
    })
    source = {"name": "Carbon dioxide", "category": "air", "subcategory": "unspecified", "unit": "kg", "amount": 1.0}
    bd.Database("fg").write(
        {("fg", "a"): {"name": "a", "unit": "kg", "location": "GLO", "reference product": "a", "exchanges": [
            {"input": ("biosphere3", "old"), "amount": 1.0, "type": "biosphere", "prism_source": source}]}}
    )
    set_read_only("fg", False)  # a model of the workspace
    target = TargetBiosphere.from_records(
        [{"code": "co2", "name": "Carbon dioxide", "categories": ("air",), "unit": "kg"}], "release"
    )
    before = fingerprint_witness.stamps(["fg"], {"fg": ["biosphere3"]})["fg"]
    modified = bd.databases["fg"]["modified"]
    assert sync.remap_database("fg", target, origin="test")["moved"] == 1
    assert bd.databases["fg"]["modified"] != modified
    assert not bd.databases["fg"].get("dirty")  # processed after all
    assert fingerprint_witness.stamps(["fg"], {"fg": ["biosphere3"]})["fg"] != before


def test_ecoinvent_after_bafu_links_every_factor_to_the_release_flow(client, token, project, tmp_path, monkeypatch):
    """A workspace that began with BAFU holds bw2io's 3.9 flow list, and a flow the release renamed keeps
    its 3.9 name under the same UUID until the lift. The workbook links by name, so the lift has to come
    before the methods, or hundreds of factors find no flow and the import writes no method at all.
    And a flow BAFU created under the name of a release flow must not take that flow's factor — the
    rewrite deletes it afterwards, factor and all."""
    from test_setup import write_lcia_workbook

    from prism_lca.engine import ecoinvent, ecoinvent_inventory
    from prism_lca.engine.bootstrap import get_bd

    renamed, dibromo, _co2 = FLOWS[0][0], FLOWS[1][0], FLOWS[2][0]
    bd = get_bd()
    bd.Database("biosphere3").write({
        ("biosphere3", renamed): {"name": "Flurochloridone, 3.9 spelling", "type": "emission", "unit": "kg",
                                  "categories": ("air", "non-urban air or from high stacks"), "prism_origin": "bw2io"},
        ("biosphere3", dibromo): {"name": "1,2-Dibromoethane", "type": "emission", "unit": "kg",
                                  "categories": ("water",), "prism_origin": "bw2io"},
        ("biosphere3", "bafu-new"): {"name": "1,2-Dibromoethane", "type": "emission", "unit": "kg",
                                     "categories": ("water",), "prism_origin": "bafu-2026-v1"},
    })
    bd.databases["biosphere3"][ecoinvent.BIO_SOURCE_KEY] = "bw2io ecoinvent 3.9 flow list"
    bd.databases.flush()
    workbook = write_lcia_workbook(
        tmp_path / "methods.xlsx",
        [("m", "c", "i", "Flurochloridone", "air", "non-urban air or from high stacks", 2.0),
         ("m", "c", "i", "1,2-Dibromoethane", "water", "unspecified", 3.0)],
        [("m", "c", "i", "kg")],
    )

    def written(ecospold2_dir, database, **kwargs):
        kwargs["begin_writing"](step="writing")
        bd.Database(database).write(
            {(database, "a"): {"name": "a", "unit": "kg", "location": "GLO", "reference product": "a", "exchanges": []}}
        )
        return 1

    monkeypatch.setattr(ecoinvent_inventory, "import_inventory", written)
    ecoinvent.start_import(str(_release(tmp_path)), project, "ei-after-bafu", str(workbook), run_in_thread=False)
    assert ecoinvent.status().state is ecoinvent.JobState.done, ecoinvent.status().detail

    code_of = {n.id: n["code"] for n in bd.Database("biosphere3")}
    assert sorted((code_of[k], v) for k, v in bd.Method(("m", "c", "i")).load()) == sorted([(renamed, 2.0), (dibromo, 3.0)])
    assert "bafu-new" not in code_of.values()  # orphaned and removed by the rewrite
