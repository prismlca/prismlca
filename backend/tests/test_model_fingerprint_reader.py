"""Many models' fingerprints read at once (engine/model_fingerprint.py, ``Reader``) hash exactly as each did alone.

The rule under test: reading the files, counts and library processes several models share once never moves a
hash. A moved hash would index every model of a workspace again and part each stored result from the model hash
it was computed on. So every case compares with the reading as it was (fingerprint_reference.py), model by model:
alone, several in one reader in either order, and on what the reader reads differently — the reference process
ranked from rows instead of node by node, an input that names nothing, an exchange whose process is gone, a cycle,
tags on inputs and tags a deleted process left behind, a model whose name starts another's, parameter groups.

The models: ``fg`` and ``fg2`` from maintenance_model.py (sharing the library ``lib`` and the background ``bg``),
and ``rich`` — the same, plus an input from a second library with a process of the same code, a parameter group, a parameter with unit, description and rule, a scenario, a study,
a reference quantity, a tag on an input and one a deleted process left behind — and ``rich/x``, whose name starts
with ``rich/``.
"""
from __future__ import annotations

import uuid

import fingerprint_reference as reference
import pytest
from bw2data.errors import UnknownObject
from maintenance_model import build, post

from prism_lca.engine import model_fingerprint
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.tags import TagStore
from prism_lca.orchestration.model_index import index

MODELS = ["fg", "fg2", "rich", "rich/x"]


def _second_library() -> None:
    """``lib2``: a writable library with a process of the same code as ``lib``'s and a parameter of its own."""
    bd = get_bd()
    if "lib2" in bd.databases:
        return
    bd.Database("lib2").write({("lib2", "part"): {"name": "part", "unit": "kilogram", "exchanges": [
        {"input": ("lib2", "part"), "amount": 1, "type": "production"},
        {"input": ("bg", "glass"), "amount": 0.25, "type": "technosphere"},
    ]}})
    bd.databases["lib2"]["prism_read_only"] = False
    bd.databases.flush()
    bd.parameters.new_database_parameters([{"name": "k", "amount": 2.0}], "lib2")


def _rich(client, token, db: str = "rich") -> None:
    build(client, token, db=db)
    _second_library()
    get_bd().get_activity((db, "bottle")).new_exchange(input=("lib2", "part"), amount=0.1, type="technosphere").save()
    group = post(client, token, "/api/v1/params/groups", {"database": db, "name": "Use phase"})
    gid = (group.get("group") or group).get("id")
    post(client, token, "/api/v1/params", {"database": db, "name": "years", "amount": 10.0, "group_id": gid,
                                           "unit": "a", "description": "Service life.", "rule": {"kind": "positive"}})
    post(client, token, "/api/v1/scenarios", {"database": db, "name": "long life", "overrides": {"years": 15}})
    post(client, token, "/api/v1/study", {"database": db, "goal": "Compare two bottles."})
    post(client, token, "/api/v1/model/reference-quantity",
         {"database": db, "code": "fill", "parameter": "years", "name": "one bottle-year", "unit": "unit"})
    # An input with a uid of the app's own form carries a tag of its own; a process that is gone left one behind.
    ex = next(e for e in get_bd().get_activity((db, "bottle")).technosphere() if e.input.key == ("bg", "hdpe"))
    ex["prism_uid"] = uuid.uuid4().hex
    ex.save()
    store = TagStore()
    store.add(db, TagStore.exchange_code("bottle", ex["prism_uid"]), "Life-cycle phase", "Raw materials")
    store.add(db, "gone", "Life-cycle phase", "Production")


def _world(client, token) -> None:
    build(client, token)
    build(client, token, db="fg2")
    _rich(client, token)
    _rich(client, token, db="rich/x")


def _reference(names: list[str]) -> dict[str, tuple[str, list[str]]]:
    return {name: reference.model_hash_and_reads(name) for name in names}


def test_many_models_in_one_reader_hash_as_each_did_alone(client, token, project):
    _world(client, token)
    expected = _reference(MODELS)
    assert len({h for h, _reads in expected.values()}) == len(MODELS)
    for order in (MODELS, MODELS[::-1]):
        reader = model_fingerprint.Reader()
        assert {name: reader.model_hash_and_reads(name) for name in order} == expected
    for name in MODELS:
        assert model_fingerprint.model_hash_and_reads(name) == expected[name]
        assert model_fingerprint.compute(name)["model"] == expected[name][0]
        assert model_fingerprint.content_digest(name) == reference.content_digest(name)
    reader = model_fingerprint.Reader()
    assert [reader.content_digest(n) for n in MODELS] == [reference.content_digest(n) for n in MODELS]


def test_the_cases_the_reader_reads_differently_hash_as_before(client, token, project):
    """An exchange whose process is gone still leads upstream; a cycle has no root, so every process is a
    candidate; a biosphere flow that is gone is hashed as missing; an empty model has no reference."""
    from bw2data.backends import ExchangeDataset as ED

    bd = get_bd()
    build(client, token)
    bd.Database("cycle").write({
        ("cycle", "a"): {"name": "a", "unit": "kg", "exchanges": [
            {"input": ("cycle", "a"), "amount": 1, "type": "production"},
            {"input": ("cycle", "b"), "amount": 0.5, "type": "technosphere"},
        ]},
        ("cycle", "b"): {"name": "b", "unit": "kg", "prism_ref_quantity": {"parameter": "x"}, "exchanges": [
            {"input": ("cycle", "b"), "amount": 1, "type": "production"},
            {"input": ("cycle", "a"), "amount": 0.1, "type": "technosphere"},
            {"input": ("bg", "glass"), "amount": 0.1, "type": "technosphere"},
        ]},
    })
    ED.create(output_database="fg", output_code="ghost", input_database="lib", input_code="part",
              type="technosphere", data={"amount": 1.0, "type": "technosphere"})
    ED.create(output_database="cycle", output_code="a", input_database="biosphere", input_code="nowhere",
              type="biosphere", data={"amount": 0.5, "type": "biosphere"})
    bd.Database("empty").register()
    for name in ("cycle", "empty"):
        bd.databases[name]["prism_read_only"] = False
    bd.databases.flush()
    names = ["fg", "cycle", "empty"]
    expected = _reference(names)
    reader = model_fingerprint.Reader()
    assert {name: reader.model_hash_and_reads(name) for name in names} == expected
    assert model_fingerprint.content_digest("cycle") == reference.content_digest("cycle")


@pytest.mark.parametrize("target", [("bg", "nope"), ("lib", "nope"), ("fg", "nope"), ("nodb", "x")])
def test_an_input_that_names_nothing_is_refused_as_before(client, token, project, target):
    """bw2data cannot rank such a model, and the fingerprint does not hash it — the reader neither; the next model
    in the same reader is read as if it were alone."""
    from bw2data.backends import ExchangeDataset as ED

    build(client, token)
    build(client, token, db="fg2")
    ED.create(output_database="fg", output_code="bottle", input_database=target[0], input_code=target[1],
              type="technosphere", data={"amount": 1.0, "type": "technosphere"})
    with pytest.raises(UnknownObject):
        reference.model_hash_and_reads("fg")
    reader = model_fingerprint.Reader()
    with pytest.raises(UnknownObject, match="nope|x"):
        reader.model_hash_and_reads("fg")
    assert reader.model_hash_and_reads("fg2") == reference.model_hash_and_reads("fg2")
    with pytest.raises(UnknownObject):
        model_fingerprint.content_digest("fg")


def test_roots_alike_in_everything_get_one_reference_every_time(client, token, project):
    """Brightway reads a database in random order, so the app's pick among two roots alike in everything it ranks
    by changes from call to call; the fingerprint takes the lowest code, and the same model the same hash."""
    bd = get_bd()
    bd.Database("twins").write({
        ("twins", code): {"name": "Twin", "unit": "kg", "exchanges": [
            {"input": ("twins", code), "amount": 1, "type": "production"}]}
        for code in ("b", "a", "c")
    })
    bd.databases["twins"]["prism_read_only"] = False
    bd.databases.flush()
    parts = {model_fingerprint.compute("twins")["parts"]["reference"] for _ in range(8)}
    assert parts == {model_fingerprint._digest({"process": "a", "quantity": None})}


def test_the_view_the_hash_and_the_index_name_the_same_twin(client, token, project, monkeypatch):
    """One rule (engine/reference_rank.py) for the model view, the hash and the index: among twins, and among
    several reference-quantity markers, all of them take the lowest code — the index too when the rows do not
    come sorted by code (SQLite returns them that way only because of the query plan), when an exchange's process
    is gone, and when an exchange's type column disagrees with its data."""
    from prism_lca.engine import model

    bd = get_bd()
    marker = {"prism_ref_quantity": {"parameter": "n", "of": "x"}}
    for name, extra in (("twins", {}), ("marked", marker)):
        bd.Database(name).write({
            (name, code): {"name": "Twin", "unit": "kg", **extra, "exchanges": [
                {"input": (name, code), "amount": 1, "type": "production"}]}
            for code in ("b", "a", "c")
        })
        bd.databases[name]["prism_read_only"] = False
    bd.databases.flush()
    from bw2data.backends import ExchangeDataset as ED

    # Where the index's own copy of the rule named another twin: an exchange whose process is gone ("ghost"
    # consumes "a"), and one whose type column says technosphere while its data says production.
    ED.create(output_database="twins", output_code="ghost", input_database="twins", input_code="a",
              type="technosphere", data={"amount": 1.0, "type": "technosphere"})
    ED.create(output_database="marked", output_code="c", input_database="marked", input_code="a",
              type="technosphere", data={"amount": 1.0, "type": "production"})
    rows = index._activities
    monkeypatch.setattr(index, "_activities",
                        lambda database, keys=None: dict(reversed(list(rows(database, keys).items()))))
    for name in ("twins", "marked"):
        for _ in range(8):
            assert model.reference_candidates(name)[0]["code"] == "a"
            assert index.read_rows(name)["reference_code"] == "a"
            # The frozen reading asks the app's own functions, so it now agrees on a tie as well.
            assert model_fingerprint.Reader().model_hash_and_reads(name) == reference.model_hash_and_reads(name)
    assert model.find_reference_quantity("marked")["code"] == "a"


def test_the_index_records_the_hashes_and_rows_as_read_one_by_one(client, token, project):
    """One reader per hold: the hashes the index records are each model's own, and the tag rows read from the
    reader's copy of the tag file are the ones the file gives the model alone."""
    _world(client, token)
    expected = _reference(MODELS)
    assert index.refresh(MODELS) == {"fresh": 0, "reindexed": 4, "unchecked": 0, "failed": []}
    from prism_lca.orchestration import store

    with store.reading() as conn:
        recorded = {r["model"]: r["fingerprint"] for r in conn.execute("SELECT model, fingerprint FROM idx_model")}
        tags = sorted(tuple(r) for r in conn.execute("SELECT model, process_code, dimension, value FROM idx_tag"))
    assert recorded == {name: h for name, (h, _reads) in expected.items()}
    alone = sorted((name, t["process_code"], t["dimension"], t["value"])
                   for name in MODELS for t in index.read_rows(name)["tags"])
    assert tags == alone and ("rich/x", "bottle", "Life-cycle phase", "Production") in tags


def test_a_store_that_fails_once_leaves_the_reader_as_it_was(client, token, project, monkeypatch):
    """A file that cannot be read fails that model's hash; the reader keeps nothing half-read, so the next model is
    not hashed as if the workspace had no scenarios or tags."""
    from prism_lca.engine.scenarios import ScenarioStore

    _world(client, token)
    expected = _reference(["fg", "rich"])
    for store, method in ((ScenarioStore, "_load"), (TagStore, "load_map")):
        real = getattr(store, method)
        calls = []

        def once(self, *args, real=real, calls=calls):
            calls.append(1)
            if len(calls) == 1:
                raise OSError("read failed")
            return real(self, *args)

        monkeypatch.setattr(store, method, once)
        reader = model_fingerprint.Reader()
        with pytest.raises(OSError):
            reader.model_hash_and_reads("fg")
        assert reader.model_hash_and_reads("rich") == expected["rich"]
        monkeypatch.setattr(store, method, real)


def test_a_refresh_parses_each_store_file_once_until_it_changes(client, token, project, monkeypatch):
    """The model index compares in short holds and takes stamps in batches; the tag and scenario files are parsed
    once for all of them while they stay as they are, and a write is seen at the next look."""
    from prism_lca.engine.scenarios import ScenarioStore
    from prism_lca.engine.store_files import StoreFiles

    _world(client, token)
    expected = _reference(MODELS)
    loads: list[str] = []
    for store, method in ((ScenarioStore, "_load"), (TagStore, "load_map")):
        real = getattr(store, method)
        monkeypatch.setattr(store, method, lambda self, *a, real=real, m=method: loads.append(m) or real(self, *a))
    monkeypatch.setattr(index, "_HOLD_S", 0.0)  # one model per hold
    monkeypatch.setattr(index, "_STAMP_BATCH", 1)
    index.refresh(MODELS)
    assert sorted(loads) == ["_load", "load_map"]
    loads.clear()
    assert index.refresh(MODELS)["fresh"] == 4  # by the stamps, one batch per model
    assert sorted(loads) == ["_load", "load_map"]

    files = StoreFiles()
    loads.clear()
    first = files.tags()
    assert files.tags() is first and loads == ["load_map"]
    post(client, token, "/api/v1/model/tags", {"database": "fg", "code": "fill", "dimension": "Material",
                                               "value": "Glass"})
    second = files.tags()
    assert loads == ["load_map", "load_map"] and second is not first and "fg/fill" in second[0]
    assert index.refresh(MODELS) == {"fresh": 3, "reindexed": 1, "unchecked": 0, "failed": []}
    assert model_fingerprint.model_hash_and_reads("fg") == reference.model_hash_and_reads("fg") != expected["fg"]


def test_a_hold_during_an_import_leaves_its_models_to_the_hash(client, token, project, monkeypatch):
    """A background import writes Brightway without the hold the index compares in — here a flow it adds to the
    biosphere after the hold read the first model. No stamp taken at the end of such a hold may confirm the hashes
    read before the write, so a hold that begins during an import stamps nothing, also when nothing moved in it: the
    next refresh compares its models by the hash. After the import the hashes are the ones of now, and stamped."""
    from prism_lca.engine import ecoinvent
    from prism_lca.orchestration import store

    def recorded() -> dict[str, tuple[str, str | None]]:
        with store.reading() as conn:
            return {r["model"]: (r["fingerprint"], r["stamp"])
                    for r in conn.execute("SELECT model, fingerprint, stamp FROM idx_model")}

    _world(client, token)
    before = _reference(MODELS)
    real = model_fingerprint.Reader.model_hash_and_reads
    calls: list[str] = []

    def then_the_import_writes(self, database):
        out = real(self, database)
        calls.append(database)
        if len(calls) == 1:
            get_bd().Database("biosphere").new_activity(
                code="ch4", name="CH4", type="emission", categories=("air",), unit="kg").save()
        return out

    monkeypatch.setattr(ecoinvent.status(), "state", ecoinvent.JobState.running)
    monkeypatch.setattr(model_fingerprint.Reader, "model_hash_and_reads", then_the_import_writes)
    monkeypatch.setattr(index, "_HOLD_S", 60.0)  # all four in one hold, the write after the first
    assert index.refresh(MODELS)["reindexed"] == 4
    assert {stamp for _h, stamp in recorded().values()} == {None}
    after = _reference(MODELS)
    assert all(after[m][0] != before[m][0] for m in MODELS)  # the new flow moves every model's hash
    assert index.refresh(MODELS)["reindexed"] == 4  # nothing written in this hold, still no stamp
    assert recorded() == {name: (h, None) for name, (h, _reads) in after.items()}

    monkeypatch.undo()  # the import has ended
    assert index.refresh(MODELS) == {"fresh": 4, "reindexed": 0, "unchecked": 0, "failed": []}
    assert all(stamp for _h, stamp in recorded().values())


def test_no_import_starts_while_a_hold_lasts(client, token, project, tmp_path):
    """What a hold relies on when it asks whether an import runs (``index._importing``): an import is claimed under
    the project lock the hold keeps, so none begins inside it."""
    import threading

    from prism_lca.engine import ecoinvent, reservation
    from prism_lca.errors import PrismError

    done = threading.Event()

    def start() -> None:
        try:
            ecoinvent.start_lcia_import(str(tmp_path / "missing.xlsx"), run_in_thread=False)
        except PrismError:
            pass  # the file is missing: refused, after the claim waited for the lock
        finally:
            done.set()

    with reservation.still():
        thread = threading.Thread(target=start)
        thread.start()
        assert not done.wait(0.3)
    assert done.wait(10)
    thread.join()
