"""Opening an archived model as a new one (engine/model_from_archive.py, POST /api/v1/databases/foreground/from-archive):
the amounts of then before anything is calculated, an identity of its own throughout, the same result, and whole or
not there."""
from __future__ import annotations

import base64

import bw2calc
import pytest
from maintenance_model import DB, METHOD, build, post

from prism_lca.engine import (
    hygiene,
    model_archive,
    model_fingerprint,
    model_folders,
    model_from_archive,
    model_restore,
    reservation,
    restore_point,
)
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.brightway_repository import BrightwayRepository
from prism_lca.engine.research_log import ResearchLogStore

URL = "/api/v1/databases/foreground/from-archive"
COPY = "fg (v1_2026)"


def _packed(db: str = DB) -> bytes:
    return model_archive.pack(model_archive.Archivist().capture(db))


def _ask(client, token, packed: bytes, name: str = COPY, birth: str = "copy-1"):
    return client.post(URL, headers=token,
                       json={"archive": base64.b64encode(packed).decode(), "name": name, "birth": birth})


def _open(client, token, packed: bytes, name: str = COPY, birth: str = "copy-1") -> dict:
    r = _ask(client, token, packed, name, birth)
    assert r.status_code == 200, r.text
    return r.json()


def _score(db: str) -> float:
    act = next(a for a in get_bd().Database(db) if a["name"] == "filling")
    lca = bw2calc.LCA({act: 1}, tuple(METHOD))
    lca.lci()
    lca.lcia()
    return lca.score


def _amounts(db: str) -> list[tuple]:
    """Every exchange by the names at its ends, with its stored amount and formula."""
    return sorted((a["name"], e["type"], e.input["name"], e["amount"], e.get("formula") or "")
                  for a in get_bd().Database(db) for e in a.exchanges())


def _exchange(db: str, process: str, supplier: str):
    act = next(a for a in get_bd().Database(db) if a["name"] == process)
    return next(e for e in act.exchanges() if e.input["name"] == supplier and e["type"] == "technosphere")


@pytest.fixture
def rich(client, token, project):
    """The maintenance model with everything a model can hold besides: a parameter folder, a scenario, a study with a
    comparison link, a tag on an input, a research log."""
    build(client, token)
    post(client, token, "/api/v1/databases/foreground", {"name": "other"})
    group = post(client, token, "/api/v1/params/groups", {"database": DB, "name": "Sizes"})
    gid = group.get("id") or group["group"]["id"]
    from prism_lca.engine import params
    from prism_lca.engine.study import StudyMetaStore
    from prism_lca.engine.tags import TagStore

    params.set_group(DB, "a", gid)
    post(client, token, "/api/v1/scenarios", {"database": DB, "name": "variant", "overrides": {"a": 3}})
    post(client, token, "/api/v1/study", {"database": DB, "goal": "As it was."})
    StudyMetaStore().link(DB, "other")
    uid = "0123456789abcdef0123456789abcdef"
    ex = _exchange(DB, "bottle", "part")
    ex["prism_uid"] = uid
    ex.save()
    TagStore().set_tag(DB, TagStore.exchange_code("bottle", uid), "Life-cycle phase", "Raw material")
    ResearchLogStore().restore_database(DB, [{"question": "How heavy?", "findings": [{"text": "3 g"}]}])
    return DB


def test_the_copy_has_the_amounts_of_then_before_anything_is_calculated(client, token, rich):
    ex = _exchange(DB, "bottle", "market for electricity, low voltage")
    ex["amount"] = 0.123  # not what its formula gives: an evaluation on the way would show
    ex.save()
    packed, then, before = _packed(), _amounts(DB), model_fingerprint.compute(DB)
    post(client, token, "/api/v1/params", {"database": DB, "name": "c", "amount": 9.0})
    changed = model_fingerprint.compute(DB)
    assert changed != before
    made = _open(client, token, packed)
    assert made == {"database": COPY, "source": DB, "created": True}
    assert _amounts(COPY) == then
    assert model_fingerprint.compute(DB) == changed
    names = {p["name"] for p in restore_point.capture(COPY)["parameters"]["database"]}
    assert names == {"a", "b"}


def test_the_copy_calculates_the_same_when_nothing_around_it_changed(client, token, rich):
    was = _score(DB)
    _open(client, token, _packed())
    assert was > 0 and _score(COPY) == pytest.approx(was, rel=1e-12)


def test_nothing_in_the_copy_is_called_as_in_the_original(client, token, rich):
    _open(client, token, _packed())
    old, new = (restore_point.read(restore_point.capture(db)) for db in (DB, COPY))

    def identities(p):
        params = p["parameters"]
        return [{a["code"] for a in p["activities"]}, {e["data"]["prism_uid"] for e in p["exchanges"]},
                {g["name"] for g in params["groups"]}, {r["group"] for r in params["registered"]},
                {g["id"] for g in p["stores"]["parameter_groups"]}, {s["id"] for s in p["stores"]["scenarios"]},
                set(p["stores"]["tags"])]

    for mine, theirs in zip(identities(new), identities(old), strict=True):
        assert mine and len(mine) == len(theirs) and not mine & theirs
    assert DB not in {e[k] for e in new["exchanges"] for k in ("input_database", "output_database")}
    assert all(e["data"]["input"] == (e["input_database"], e["input_code"]) for e in new["exchanges"])
    assert all(e["data"]["output"] == (COPY, e["output_code"]) for e in new["exchanges"])
    assert new["birth"] == "copy-1" != old["birth"]
    # What it was copied from is on record, and the parts that were filed or tagged still are.
    assert {a["data"]["prism_copied_from"] for a in new["activities"]} == {"fill", "bottle"}
    folder = new["stores"]["parameter_groups"][0]
    filed = {p["name"]: p["data"].get("group_id") for p in new["parameters"]["database"]}
    assert (folder["name"], filed) == ("Sizes", {"a": folder["id"], "b": None})
    values = sorted(t["value"] for tags in new["stores"]["tags"].values() for t in tags)
    assert values == ["Production", "Raw material"]
    assert new["stores"]["tag_groups"] == old["stores"]["tag_groups"]
    assert new["stores"]["study"]["goal"] == "As it was." and "compared_with" not in new["stores"]["study"]
    assert old["stores"]["study"]["compared_with"] == ["other"]
    assert ResearchLogStore().list(COPY) == ResearchLogStore().list(DB) != []


def test_parameters_and_scenarios_work_in_the_copy_and_only_there(client, token, rich):
    packed = _packed()
    _open(client, token, packed)
    original = _amounts(DB), model_fingerprint.compute(DB), _score(DB)
    post(client, token, "/api/v1/params", {"database": COPY, "name": "a", "amount": 2.0})
    assert _exchange(COPY, "bottle", "market for electricity, low voltage")["amount"] == pytest.approx(0.04)
    assert (_amounts(DB), model_fingerprint.compute(DB), _score(DB)) == original
    copied = post(client, token, "/api/v1/params", {"database": DB, "name": "a", "amount": 5.0})
    assert copied and _exchange(COPY, "bottle", "market for electricity, low voltage")["amount"] == pytest.approx(0.04)
    from prism_lca.engine.scenarios import ScenarioStore, applied

    scenario = ScenarioStore().list_all(COPY)[0]
    electricity = "market for electricity, low voltage"
    with applied(ScenarioStore(), COPY, scenario["id"]):
        assert _exchange(COPY, "bottle", electricity)["amount"] == pytest.approx(0.06)
        assert _exchange(DB, "bottle", electricity)["amount"] == pytest.approx(0.1)
    assert _exchange(COPY, "bottle", electricity)["amount"] == pytest.approx(0.04)


def test_it_opens_when_the_original_is_gone_and_beside_it_while_it_is_there(client, token, rich):
    packed = _packed()
    folder = model_folders.create("Shampoo")["id"]
    model_folders.assign(DB, folder)
    _open(client, token, packed)
    assert model_folders.snapshot_database(COPY) == folder
    post(client, token, "/api/v1/databases/foreground/delete", {"database": DB})
    _open(client, token, packed, name=DB, birth="copy-2")  # its old name is free, and it is another model
    assert model_folders.snapshot_database(DB) is None
    assert _amounts(DB) == _amounts(COPY)


def test_a_dataset_that_is_gone_refuses_and_is_named(client, token, rich):
    packed = _packed()
    get_bd().get_activity(("bg", "elec-de")).delete()
    r = _ask(client, token, packed)
    assert r.status_code == 409 and r.json()["error"]["code"] == "archive_missing_links"
    assert "“market for electricity, low voltage” (DE) in “bg”" in r.json()["error"]["message"]
    assert COPY not in get_bd().databases


def test_a_taken_or_impossible_name_and_a_run_refuse(client, token, rich):
    packed = _packed()
    assert _ask(client, token, packed, name=DB).json()["error"]["code"] == "database_exists"
    assert _ask(client, token, packed, name="a/b").json()["error"]["code"] == "invalid_name"
    assert _ask(client, token, b"no archive").json()["error"]["code"] == "archive_corrupt"
    held = reservation.acquire("Autumn")
    assert _ask(client, token, packed).status_code == 423
    reservation.release(held["token"])
    assert COPY not in get_bd().databases


def test_asked_again_after_a_lost_answer_there_is_one_copy(client, token, rich):
    packed = _packed()
    _open(client, token, packed)
    again = _open(client, token, packed, name="another name")
    assert again == {"database": COPY, "source": DB, "created": False}
    assert "another name" not in get_bd().databases
    audit = client.get(f"/api/v1/model/audit?database={COPY}", headers=token).json()
    assert [e["action"] for e in audit if e["action"] == "open_archived_model"] == ["open_archived_model"]


def _traces(name: str) -> list:
    """Whatever a model of that name left anywhere."""
    from bw2data.backends import ActivityDataset as AD
    from bw2data.backends import ExchangeDataset as ED
    from bw2data.parameters import ActivityParameter, DatabaseParameter, Group

    from prism_lca.engine._store import per_model_stores

    return [name in get_bd().databases, AD.select().where(AD.database == name).count(),
            ED.select().where(ED.output_database == name).count(),
            DatabaseParameter.select().where(DatabaseParameter.database == name).count(),
            ActivityParameter.select().where(ActivityParameter.database == name).count(),
            Group.select().where(Group.name.contains(name)).count(),
            *(s.snapshot(name) for s in per_model_stores()
              if s.name in (*restore_point.CONTENT_STORES, "research_log", "model_folders"))]


@pytest.mark.parametrize("step", ["_replace_parameters", "_replace_stores", "_after"])
def test_a_failure_on_the_way_leaves_nothing(client, token, rich, monkeypatch, step):
    packed = _packed()
    before = model_fingerprint.compute(DB)

    def dies(*_args):
        raise PermissionError("the disk went away")

    with monkeypatch.context() as m:
        m.setattr(model_restore, step, dies)
        with pytest.raises(PermissionError):
            _ask(client, token, packed)
    assert [t for t in _traces(COPY) if t] == []
    assert model_fingerprint.compute(DB) == before
    _open(client, token, packed)
    assert _amounts(COPY) == _amounts(DB)


@pytest.mark.parametrize("step", ["_replace_parameters", "_after"])
def test_after_a_crash_the_next_start_removes_the_half_and_leaves_a_runs_own_copy(client, token, rich, monkeypatch,
                                                                                step):
    packed = _packed()

    def dies(*_args):
        raise PermissionError("power cut")

    with monkeypatch.context() as m:
        m.setattr(model_restore, step, dies)
        m.setattr(model_from_archive, "_take_back", lambda name: None)  # the process is gone: nobody cleans up
        with pytest.raises(PermissionError):
            _ask(client, token, packed)
    assert COPY in get_bd().databases
    BrightwayRepository().create_foreground_database("a run's copy")
    get_bd().databases["a run's copy"]["prism_copy_pending"] = True
    hygiene.run()
    assert [t for t in _traces(COPY) if t] == []
    assert "a run's copy" in get_bd().databases
    _open(client, token, packed)
    assert _amounts(COPY) == _amounts(DB)


def test_an_unfinished_copy_is_replaced_when_asked_again(client, token, rich, monkeypatch):
    packed = _packed()

    def dies(*_args):
        raise PermissionError("power cut")

    with monkeypatch.context() as m:
        m.setattr(model_restore, "_replace_stores", dies)
        m.setattr(model_from_archive, "_take_back", lambda name: None)
        with pytest.raises(PermissionError):
            _ask(client, token, packed)
    assert _open(client, token, packed)["created"] is True
    assert not BrightwayRepository().database_pending(COPY) and _amounts(COPY) == _amounts(DB)


def test_a_name_another_models_parameter_group_has_refuses_and_leaves_it_alone(client, token, rich):
    packed = _packed()
    group = restore_point.capture(DB)["parameters"]["activity"][0]["group"]
    before = restore_point.capture(DB)["parameters"]
    assert _ask(client, token, packed, name=group).json()["error"]["code"] == "name_in_use"
    assert _ask(client, token, packed, name="project").json()["error"]["code"] == "invalid_name"
    assert restore_point.capture(DB)["parameters"] == before
    assert group not in get_bd().databases and "project" not in get_bd().databases


def test_a_stored_location_in_brackets_is_never_evaluated(client, token, rich, monkeypatch):
    archive = model_archive.unpack(_packed())
    for act in archive["point"]["activities"]:
        act["location"] = act["data"]["location"] = "print('x')"
    monkeypatch.setattr(model_archive, "unpack", lambda packed: archive)
    seen = []
    after = model_restore._after
    monkeypatch.setattr(model_restore, "_after", lambda db: (
        seen.extend(a["location"] for a in get_bd().Database(db)), after(db)))
    _open(client, token, b"any")
    assert set(seen) == {"print['x']"}


def test_a_crash_right_after_the_registration_can_be_swept(client, token, rich, monkeypatch):
    packed = _packed()

    def dies(*_args):
        raise PermissionError("power cut")

    with monkeypatch.context() as m:
        m.setattr(model_restore, "write_content", dies)
        m.setattr(model_from_archive, "_take_back", lambda name: None)
        with pytest.raises(PermissionError):
            _ask(client, token, packed)
    assert model_from_archive.unfinished() == [COPY]
    hygiene.run()
    assert COPY not in get_bd().databases


@pytest.mark.parametrize("way", ["archive", "duplicate"])
def test_the_reference_quantity_divides_the_copys_own_process(client, token, rich, way):
    """Its record names that process, and undoing a later change goes back to it."""
    def quantity(db: str, parameter: str, code: str) -> None:
        post(client, token, "/api/v1/model/reference-quantity",
             {"database": db, "code": code, "parameter": parameter, "name": f"per {parameter}", "unit": "kilogram"})

    quantity(DB, "a", "fill")
    if way == "archive":
        _open(client, token, _packed())
    else:
        post(client, token, "/api/v1/databases/foreground/duplicate", {"source": DB, "name": COPY})
    code = next(a.key[1] for a in get_bd().Database(COPY) if a["name"] == "filling")
    from prism_lca.engine import model

    assert model.find_reference_quantity(COPY)["of"] == code
    assert model.find_reference_quantity(DB)["of"] == "fill"
    quantity(COPY, "b", code)
    post(client, token, "/api/v1/model/undo", {})
    assert model.find_reference_quantity(COPY)["parameter"] == "a"
