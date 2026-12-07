"""A model's content fingerprint (engine/model_fingerprint.py, POST /api/v1/model/fingerprint).

An unattended run checks with it that the model a review saw is exactly the model it publishes. So the
rules under test: the same state always gives the same hash; every kind of edit changes the model hash and
exactly the part it belongs to; reads — a calculation, a scenario's window — change nothing; the methods are
hashed only when asked for. And its cheap stand-in (engine/fingerprint_witness.py): every edit that moves the
hash moves the model's stamp too, and what leaves the hash alone mostly leaves the stamp alone.

The model: ``fg`` with a bottle drawing electricity (amount driven by parameter ``b = 2*a``) and a part from
the writable library ``lib``; the part draws steel from the read-only background ``bg``. ``lib`` holds a
second process the model never reaches.
"""
from __future__ import annotations

import pytest

from prism_lca.engine import fingerprint_witness, model_fingerprint, param_window
from prism_lca.engine.bootstrap import get_bd

DB = "fg"
METHOD = ["test", "gwp"]
PARTS = {"processes", "parameters", "scenarios", "reference", "study", "tags", "upstream"}


@pytest.fixture(autouse=True)
def _no_leftover_marker():
    yield
    param_window.reset_for_tests()


def _with_uids(name: str) -> None:
    bd = get_bd()
    for act in bd.Database(name):
        for i, ex in enumerate(act.exchanges()):
            ex["prism_uid"] = f"{act['code']}-{i}"
            ex.save()


def _model(client, token) -> None:
    bd = get_bd()
    bd.Database("biosphere").write(
        {("biosphere", "co2"): {"name": "CO2", "type": "emission", "categories": ("air",), "unit": "kg"}}
    )
    bd.Database("bg").write(
        {
            ("bg", "steel"): {
                "name": "steel", "unit": "kg", "reference product": "steel",
                "exchanges": [
                    {"input": ("bg", "steel"), "amount": 1, "type": "production"},
                    {"input": ("biosphere", "co2"), "amount": 2.0, "type": "biosphere"},
                ],
            }
        }
    )
    bd.databases["bg"]["prism_background"] = {
        "provider": "ecoinvent", "label": "ecoinvent 3.12 cut-off", "version": "3.12",
        "system_model": "cut-off", "imported_at": "2026-11-07T18:00:00+00:00", "source_path": "/somewhere",
    }
    bd.databases["bg"]["prism_import_complete"] = True
    bd.Database("lib").write(
        {
            ("lib", "part"): {
                "name": "part", "unit": "kg", "reference product": "part",
                "exchanges": [
                    {"input": ("lib", "part"), "amount": 1, "type": "production"},
                    {"input": ("bg", "steel"), "amount": 0.5, "type": "technosphere"},
                ],
            },
            ("lib", "other"): {
                "name": "other", "unit": "kg", "reference product": "other",
                "exchanges": [{"input": ("lib", "other"), "amount": 1, "type": "production"}],
            },
        }
    )
    bd.Database(DB).write(
        {
            (DB, "elec"): {
                "name": "electricity", "unit": "kWh", "reference product": "electricity",
                "exchanges": [
                    {"input": (DB, "elec"), "amount": 1, "type": "production"},
                    {"input": ("biosphere", "co2"), "amount": 0.5, "type": "biosphere"},
                ],
            },
            (DB, "bottle"): {
                "name": "bottle", "unit": "unit", "reference product": "bottle",
                "exchanges": [
                    {"input": (DB, "bottle"), "amount": 1, "type": "production"},
                    {"input": (DB, "elec"), "amount": 0.0, "type": "technosphere"},
                    {"input": ("lib", "part"), "amount": 0.2, "type": "technosphere"},
                    {"input": ("biosphere", "co2"), "amount": 0.1, "type": "biosphere"},
                ],
            },
        }
    )
    for name in ("lib", DB):
        _with_uids(name)
        bd.databases[name]["prism_read_only"] = False
    bd.databases.flush()
    bd.Method(tuple(METHOD)).write([(("biosphere", "co2"), 1.0)])
    _post(client, token, "/api/v1/params", {"database": DB, "name": "a", "amount": 1.0})
    _post(client, token, "/api/v1/params", {"database": DB, "name": "b", "formula": "2*a"})
    _post(
        client, token, "/api/v1/params/exchange-formula",
        {"activity_database": DB, "activity_code": "bottle", "uid": "bottle-1", "formula": "b"},
    )


def _post(client, token, url: str, body: dict) -> dict:
    r = client.post(url, json=body, headers=token)
    assert r.status_code == 200, r.text
    return r.json()


def _fp(client, token, **body) -> dict:
    return _post(client, token, "/api/v1/model/fingerprint", {"database": DB, **body})


def _changed(before: dict, after: dict) -> set[str]:
    return {k for k in PARTS if before["parts"][k] != after["parts"][k]}


def _stamp(reads: list[str] | None = None) -> tuple[str, list[str]]:
    """The model's stamp, with the databases its hash read — as the model index keeps them beside the hash, and
    compares later with the reads it kept."""
    if reads is None:
        reads = model_fingerprint.model_hash_and_reads(DB)[1]
    return fingerprint_witness.stamps([DB], {DB: reads})[DB], reads


def test_the_same_model_read_twice_has_the_same_fingerprint(client, token, project):
    _model(client, token)
    first, second = _fp(client, token), _fp(client, token)
    assert first == second
    assert first["schema"] == 1
    assert first["methods"] is None
    assert set(first["parts"]) == PARTS
    assert set(fingerprint_witness.WITNESSES) == PARTS, (
        "every part of the fingerprint needs a witness in engine/fingerprint_witness.py, or the model index takes a "
        "model as unchanged while its hash moved")
    assert model_fingerprint.model_hash_and_reads(DB) == (first["model"], ["bg", "biosphere", "biosphere3", "lib"])
    assert _stamp()[0] == _stamp()[0]
    for value in [first["model"], first["fingerprint"], *first["parts"].values()]:
        assert len(value) == 64 and int(value, 16) >= 0


def _amount(client, token):
    _post(client, token, "/api/v1/model/exchanges/amount",
          {"activity_database": DB, "activity_code": "elec", "uid": "elec-1", "amount": 0.6})


def _formula(client, token):
    _post(client, token, "/api/v1/params/exchange-formula",
          {"activity_database": DB, "activity_code": "bottle", "uid": "bottle-1", "formula": "b * 2"})


def _comment(client, token):
    _post(client, token, "/api/v1/model/exchanges/comment",
          {"activity_database": DB, "activity_code": "bottle", "uid": "bottle-2",
           "comment": "From the supplier's EPD."})


def _new_parameter(client, token):
    _post(client, token, "/api/v1/params", {"database": DB, "name": "c", "amount": 3.0})


def _driving_parameter(client, token):
    _post(client, token, "/api/v1/params", {"database": DB, "name": "a", "amount": 2.0})


def _tag(client, token):
    _post(client, token, "/api/v1/model/tags",
          {"database": DB, "code": "bottle", "dimension": "Life-cycle phase", "value": "Production"})


def _study(client, token):
    _post(client, token, "/api/v1/study", {"database": DB, "goal": "Compare two bottles."})


def _reference(client, token):
    _post(client, token, "/api/v1/model/reference-quantity",
          {"database": DB, "code": "bottle", "parameter": "a", "name": "one bottle-a", "unit": "unit"})


def _scenario(client, token):
    _post(client, token, "/api/v1/scenarios", {"database": DB, "name": "variant", "overrides": {"a": 3}})


def _library_process(client, token):
    _post(client, token, "/api/v1/model/exchanges/amount",
          {"activity_database": "lib", "activity_code": "part", "uid": "part-1", "amount": 0.7})


def _biosphere_imported(client, token):
    """The workspace had none; once there, every hash holds it — a model without a flow from it too."""
    get_bd().Database("biosphere3").register()


def _background_release(client, token):
    bd = get_bd()
    bd.databases["bg"]["prism_background"] = {**bd.databases["bg"]["prism_background"], "version": "3.13"}
    bd.databases.flush()


@pytest.mark.parametrize(
    ("edit", "parts"),
    [
        (_amount, {"processes"}),
        (_formula, {"processes"}),
        (_comment, {"processes"}),
        (_new_parameter, {"parameters"}),
        # The parameter drives an exchange through `b`, so the exchange's amount moves with it.
        (_driving_parameter, {"parameters", "processes"}),
        (_tag, {"tags"}),
        (_study, {"study"}),
        # The reference quantity is a process of its own, dividing the bottle.
        (_reference, {"processes", "reference"}),
        (_scenario, {"scenarios"}),
        (_library_process, {"upstream"}),
        (_background_release, {"upstream"}),
        (_biosphere_imported, {"upstream"}),
    ],
)
def test_an_edit_changes_the_model_and_exactly_its_part(client, token, project, edit, parts):
    _model(client, token)
    before = _fp(client, token)
    stamp, reads = _stamp()
    edit(client, token)
    after = _fp(client, token)
    assert after["model"] != before["model"]
    assert after["fingerprint"] != before["fingerprint"]
    assert _changed(before, after) == parts
    assert _stamp(reads)[0] != stamp, "the hash moved, so must the stamp (engine/fingerprint_witness.py)"


def test_what_is_not_the_model_leaves_it_alone(client, token, project):
    """A library process the model never reaches, and a background's import time and folder."""
    _model(client, token)
    before = _fp(client, token)
    _post(client, token, "/api/v1/model/exchanges/amount",
          {"activity_database": "lib", "activity_code": "other", "uid": "other-0", "amount": 2.0})
    bd = get_bd()
    bd.databases["bg"]["prism_background"] = {
        **bd.databases["bg"]["prism_background"],
        "imported_at": "2026-11-28T18:00:00+00:00",
        "source_path": "/elsewhere",
    }
    bd.databases.flush()
    assert _fp(client, token) == before


def test_an_undone_edit_gives_the_fingerprint_back(client, token, project):
    """A removed exchange comes back as a new row with a new id; the id is not content."""
    _model(client, token)
    before = _fp(client, token)
    _post(client, token, "/api/v1/model/exchanges/remove",
          {"activity_database": DB, "activity_code": "bottle", "uid": "bottle-2"})
    assert _fp(client, token)["model"] != before["model"]
    _post(client, token, "/api/v1/model/undo", {"database": DB})
    assert _fp(client, token) == before


def test_a_calculation_does_not_change_it(client, token, project):
    _model(client, token)
    before = _fp(client, token)
    stamp, reads = _stamp()
    _post(client, token, "/api/v1/calc/lcia", {"database": DB, "code": "bottle", "method": METHOD})
    assert _fp(client, token) == before
    # Processing the model for the calculation is no edit: the index keeps taking it as it is without reading it.
    assert _stamp(reads)[0] == stamp


def test_a_scenario_calculation_does_not_change_it(client, token, project):
    """The window writes the scenario's values into the model and restores them: afterwards it is the same
    model."""
    _model(client, token)
    sid = _post(
        client, token, "/api/v1/scenarios", {"database": DB, "name": "variant", "overrides": {"b": 6}}
    )
    before = _fp(client, token)
    result = _post(
        client, token, "/api/v1/scenarios/compute",
        {"database": DB, "code": "bottle", "method": METHOD, "scenario_id": sid["scenario"]["id"]},
    )
    assert result["replaces_formula"] == {"b": "2*a"}
    assert _fp(client, token) == before


def test_methods_are_hashed_only_when_asked_for(client, token, project):
    _model(client, token)
    bare = _fp(client, token)
    with_method = _fp(client, token, methods=[METHOD])
    assert with_method["model"] == bare["model"]
    assert with_method["methods"] is not None
    assert with_method["fingerprint"] != bare["fingerprint"]
    # The order and repeats of the list do not matter: the methods are hashed as a set.
    assert _fp(client, token, methods=[METHOD, METHOD])["methods"] == with_method["methods"]

    get_bd().Method(tuple(METHOD)).write([(("biosphere", "co2"), 2.0)])
    changed = _fp(client, token, methods=[METHOD])
    assert changed["model"] == bare["model"]
    assert changed["methods"] != with_method["methods"]
    assert changed["fingerprint"] != with_method["fingerprint"]

    r = client.post(
        "/api/v1/model/fingerprint", json={"database": DB, "methods": [["no", "such"]]}, headers=token
    )
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "method_not_found"


def test_a_methods_digest_is_read_once_until_a_method_or_database_changes(client, token, project, monkeypatch):
    """Reading the factors of a profile's methods costs half a second; accepting a thousand models must not pay
    it a thousand times. Every write of a method or of a database reads them again."""
    from prism_lca.engine import model_fingerprint

    _model(client, token)
    reads = []
    real = model_fingerprint._methods
    monkeypatch.setattr(model_fingerprint, "_methods", lambda bd, methods: reads.append(1) or real(bd, methods))
    model_fingerprint._METHODS_MEMO.clear()
    first = model_fingerprint.methods_digest([METHOD])
    assert model_fingerprint.methods_digest([METHOD]) == first
    assert len(reads) == 1
    get_bd().Method(tuple(METHOD)).write([(("biosphere", "co2"), 3.0)])
    assert model_fingerprint.methods_digest([METHOD]) != first
    assert len(reads) == 2
    get_bd().Database("biosphere").write({("biosphere", "co2"): {"name": "Carbon dioxide", "unit": "kilogram",
                                                                 "type": "emission"}})
    model_fingerprint.methods_digest([METHOD])
    assert len(reads) == 3


def test_only_an_existing_model_has_a_fingerprint(client, token, project):
    _model(client, token)
    r = client.post("/api/v1/model/fingerprint", json={"database": "nowhere"}, headers=token)
    assert r.status_code == 404, r.text
    assert r.json()["error"]["code"] == "database_not_found"
    # A name the app would match loosely elsewhere is named back, not hashed in place of the exact one.
    r = client.post("/api/v1/model/fingerprint", json={"database": "FG"}, headers=token)
    assert r.status_code == 404, r.text
    assert "'fg'" in r.json()["error"]["hint"]
    r = client.post("/api/v1/model/fingerprint", json={"database": "bg"}, headers=token)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == "not_a_model"


def test_a_stamp_is_only_for_a_model_and_per_model(client, token, project):
    """A background or a missing name has no stamp (the hash says why); another model's edit leaves a stamp alone."""
    _model(client, token)
    _post(client, token, "/api/v1/databases/foreground", {"name": "other"})
    stamp, reads = _stamp()
    out = fingerprint_witness.stamps([DB, "other", "bg", "nowhere"], {DB: reads})
    assert out[DB] == stamp and out["other"] and out["bg"] is None and out["nowhere"] is None
    _post(client, token, "/api/v1/study", {"database": "other", "goal": "Something else."})
    _post(client, token, "/api/v1/scenarios", {"database": "other", "name": "variant", "overrides": {}})
    assert _stamp(reads)[0] == stamp
