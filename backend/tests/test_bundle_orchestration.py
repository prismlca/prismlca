"""The orchestration mode's section of a model bundle (engine/bundle_extra.py, orchestration/bundle_section.py).

A bound model's export carries the assumptions that stand in it and the knowledge entries it used, at the version
it used; a model the mode never touched exports byte for byte as before. On import the core reads none of it: the
section is kept with the model and goes out again with its next export — the same for a reader without the
registry — and nothing is written into the orchestration store.
"""
from __future__ import annotations

import base64
import io
import json
import zipfile

import pytest
from test_bundle import _b64, _export, _members, _read, fill_source
from test_orchestration_import import API, ROWS, H
from test_orchestration_knowledge import _in_hand, _setup, _write, read_all

from prism_lca.engine import bundle, bundle_extra, reservation
from prism_lca.orchestration import bundle_section, store

FILE = f"{bundle_section.NAME}.json"
NAMES = {row[0]: row[1] for row in ROWS}


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _assume(client, held: dict, statement: str, **extra) -> dict:
    target = {"kind": "parameter", "database": held["database"], "name": "w_sles"}
    return _ok(client.post(f"{API}/attempts/{held['attempt']}/assumptions", headers=H,
                           json={"target": target, "statement": statement, "basis": "Typical recipes.", **extra}))


def _rendered(client, assumption: dict) -> None:
    _ok(client.post(f"{API}/assumptions/{assumption['id']}/rendered", headers=H))


def _bound_model(client) -> dict:
    """Two bound models; the second has three standing assumptions — one resting on an entry the first wrote and
    corrected afterwards — and a dropped one and one replaced by a new wording."""
    pid, ids = _setup(client)
    a, b = _in_hand(client, pid, ids[:2])
    _write(client, a["attempt"], topic="Bottle material", statement="HDPE.")
    on_entry = _assume(client, b, "The bottle is HDPE.", knowledge_id="K-0001")
    kept = _assume(client, b, "SLES is the rest.", value=0.1, unit="kg/kg")
    gone = _assume(client, b, "Fragrance 1 %.")
    old = _assume(client, b, "Water 80 %.")
    new = _assume(client, b, "Water 82 %.", adapts=old["id"])
    for x in (on_entry, kept, gone, old, new):
        _rendered(client, x)
    _ok(client.post(f"{API}/attempts/{b['attempt']}/assumptions/drop", headers=H,
                    json={"marker": gone["id"], "reason": "No fragrance on the label."}))
    _ok(client.post(f"{API}/attempts/{a['attempt']}/knowledge/K-0001/replace", headers=H,
                    json={"version": 1, "entry": {"statement": "PET."}, "reason": "Label.", "shown": read_all()}))
    return {**b, "standing": [on_entry["id"], kept["id"], new["id"]], "portfolio": pid, "spare": ids[2]}


def _without_registry(monkeypatch) -> None:
    """A PrismLCA without the registry: every section of a feature is an unknown one."""
    monkeypatch.setattr(bundle, "extra_sections", lambda: [])
    monkeypatch.setattr(bundle, "extra_files", lambda: set())


def _counts() -> dict:
    with store.reading() as conn:
        if conn is None:
            return {}
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0]
                for t in ("binding", "assumption", "knowledge", "knowledge_use", "product", "task")}


def test_a_bound_model_carries_its_standing_assumptions_and_the_entries_it_used(client, project):
    held = _bound_model(client)
    data = _export(client, H, held["database"])
    assert FILE in _members(data)
    assert _export(client, H, held["database"]) == data  # still deterministic
    entry = next(e for e in _read(data, "manifest.json")["sections"] if e["file"] == FILE)
    assert entry["schema"] == bundle_section.SCHEMA and entry["required"] is False and entry["sha256"]

    section = _read(data, FILE)
    assert set(section) == {"product", "assumptions", "knowledge"}
    assert NAMES[section["product"]["key"]] == section["product"]["name"]
    assumptions = section["assumptions"]
    # Only what stands: the dropped one and the one replaced by a new wording stay behind.
    assert [a["id"] for a in assumptions] == held["standing"]
    kept = assumptions[1]
    assert kept == {
        "id": kept["id"], "marker": kept["id"], "statement": "SLES is the rest.",
        "target": {"kind": "parameter", "database": held["database"], "name": "w_sles"},
        "value": 0.1, "unit": "kg/kg", "basis": "Typical recipes.", "state": "rendered",
        "recorded": {"task": held["task"]["id"], "run": held["run"], "attempt": held["attempt"],
                     "at": kept["recorded"]["at"]},
    }
    assert assumptions[0]["knowledge_id"] == "K-0001"
    # The entry at the version the model used, with its text then — not the correction written since.
    (used,) = section["knowledge"]
    assert used["id"] == "K-0001" and used["version"] == 1
    assert used["topic"] == "Bottle material" and used["statement"] == "HDPE." and used["estimated"] is True
    assert used["inherited"] is False and used["applied_at"]
    # Nobody's name, and nothing of the portfolio beyond the one product.
    raw = json.dumps(section)
    assert "author" not in raw and "Drugstore" not in raw


def test_a_model_the_mode_never_touched_exports_byte_for_byte_as_before(client, project, monkeypatch):
    db = fill_source(client, H)
    plain = _export(client, H, db)
    assert FILE not in _members(plain)
    assert not store.exists()  # looking for a binding created nothing
    # A workspace with orchestration data, and the model in it unbound.
    _bound_model(client)
    assert _export(client, H, db) == plain
    _without_registry(monkeypatch)
    assert _export(client, H, db) == plain


def test_a_store_the_section_cannot_read_leaves_it_out_and_the_export_goes_on(client, project, monkeypatch):
    """The section is the experimental mode's addition: a damaged or newer store of its own must not stop the
    export of a model, bound or not."""
    held = _bound_model(client)
    db = held["database"]

    def broken(_database):
        raise RuntimeError("file is not a database")

    monkeypatch.setattr(bundle_section, "write", broken)
    assert FILE not in _members(_export(client, H, db))


def test_the_section_travels_with_the_research_log_and_graph_only_leaves_it_out(client, project):
    """"Graph only" promises processes and flows: the record of the model's assumptions stays behind, and so
    does a copy kept from an import."""
    held = _bound_model(client)
    data = _export(client, H, held["database"])
    assert FILE in _members(_export(client, H, held["database"], "full"))
    assert FILE not in _members(_export(client, H, held["database"], "graph"))
    _ok(client.post("/api/v1/bundle/import", json={"content": _b64(data), "name": "Copy"}, headers=H))
    assert FILE in _members(_export(client, H, "Copy"))
    assert FILE not in _members(_export(client, H, "Copy", "graph"))
    picked = client.post("/api/v1/bundle/export", headers=H,
                         json={"database": held["database"], "include": ["graph", "parameters"]})
    assert picked.status_code == 200, picked.text
    assert FILE not in _members(base64.b64decode(picked.json()["base64"]))


def test_a_bound_model_with_nothing_standing_writes_no_section(client, project):
    pid, ids = _setup(client)
    (held,) = _in_hand(client, pid, ids[:1])
    assert bundle_section.write(held["database"]) is None
    assert FILE not in _members(_export(client, H, held["database"]))


def test_an_import_keeps_the_section_writes_nothing_and_exports_it_again(client, project):
    held = _bound_model(client)
    data = _export(client, H, held["database"])
    before = _counts()

    look = _ok(client.post("/api/v1/bundle/inspect", json={"content": _b64(data)}, headers=H))
    assert look["kept_sections"] == [FILE] and look["unreadable_sections"] == []
    assert bundle_section.NAME not in look["sections"]
    result = _ok(client.post("/api/v1/bundle/import", json={"content": _b64(data), "name": "Imported"}, headers=H))
    assert result["kept_unreadable"] and bundle_section.NAME not in result["applied"]
    assert _counts() == before

    again = _export(client, H, "Imported")
    assert _read(again, FILE) == _read(data, FILE)
    assert next(e for e in _read(again, "manifest.json")["sections"] if e["file"] == FILE)["schema"] == 1


def test_a_workspace_without_orchestration_data_stays_without_it_after_the_import(client, project):
    held = _bound_model(client)
    data = _export(client, H, held["database"])
    store.remove_data()
    _ok(client.post("/api/v1/bundle/import", json={"content": _b64(data), "name": "Elsewhere"}, headers=H))
    assert not store.exists()
    assert _read(_export(client, H, "Elsewhere"), FILE) == _read(data, FILE)


def test_a_reader_without_the_registry_keeps_the_section_and_round_trips_it(client, project, monkeypatch):
    held = _bound_model(client)
    data = _export(client, H, held["database"])
    _without_registry(monkeypatch)
    look = _ok(client.post("/api/v1/bundle/inspect", json={"content": _b64(data)}, headers=H))
    assert look["unreadable_sections"] == [FILE] and look["kept_sections"] == []
    _ok(client.post("/api/v1/bundle/import", json={"content": _b64(data), "name": "Older"}, headers=H))
    again = _export(client, H, "Older")
    with zipfile.ZipFile(io.BytesIO(again)) as zf, zipfile.ZipFile(io.BytesIO(data)) as src:
        assert zf.read(FILE) == src.read(FILE)


def test_once_the_copy_is_bound_here_its_own_record_replaces_the_kept_one(client, project):
    held = _bound_model(client)
    data = _export(client, H, held["database"])
    _ok(client.post("/api/v1/bundle/import", json={"content": _b64(data), "name": "Rebound"}, headers=H))
    run = _ok(client.post(f"{API}/portfolios/{held['portfolio']}/runs", json={"product_ids": [held["spare"]]},
                          headers=H))["run"]
    task = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    _ok(client.post(f"{API}/tasks/{task['id']}/bind", headers=H,
                    json={"lease": task["lease"], "database": "Rebound", "birth": "op-rebound"}))
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts", headers=H,
                              json={"lease": task["lease"], "turn_id": "t-r", "chat_id": "c-r"}))["id"]
    own = _assume(client, {"attempt": attempt, "database": "Rebound"}, "Its own assumption.")

    section = _read(_export(client, H, "Rebound"), FILE)
    assert [a["id"] for a in section["assumptions"]] == [own["id"]]
    assert section["product"]["key"] != _read(data, FILE)["product"]["key"]


def test_no_feature_section_shadows_a_core_section():
    names = [s.name for s in bundle_extra.extra_sections()]
    assert len(names) == len(set(names))
    assert not set(names) & set(bundle.SECTION_BY_NAME), "a feature's section would be read as the core's own"
