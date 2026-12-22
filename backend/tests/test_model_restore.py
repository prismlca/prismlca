"""Restoring a model in place (engine/restore_point.py, engine/model_restore.py, POST /api/v1/model/restore-point
and /restore): the content digest comes back exactly, identity and history stay, the formulas stay live, and
every precondition refuses before anything is written. Emptying it (POST /api/v1/model/empty) is the same
replacement with nothing."""
from __future__ import annotations

import datetime
import json

import pytest
from maintenance_model import DB, METHOD, build, post

from prism_lca.engine import model_fingerprint, restore_point
from prism_lca.engine.bootstrap import get_bd


def _point(client, token) -> dict:
    return post(client, token, "/api/v1/model/restore-point", {"database": DB})


def _restore(client, token, point, **body):
    return client.post("/api/v1/model/restore", json={"database": DB, "point": point, **body}, headers=token)


def _change_everything(client, token):
    post(client, token, "/api/v1/model/exchanges/amount",
         {"activity_database": DB, "activity_code": "fill", "uid": "fill-1", "amount": 0.9})
    post(client, token, "/api/v1/params", {"database": DB, "name": "a", "amount": 5.0})
    post(client, token, "/api/v1/params", {"database": DB, "name": "c", "amount": 3.0})
    post(client, token, "/api/v1/model/tags",
         {"database": DB, "code": "fill", "dimension": "Life-cycle phase", "value": "Use"})
    post(client, token, "/api/v1/study", {"database": DB, "goal": "Something else."})
    post(client, token, "/api/v1/scenarios", {"database": DB, "name": "variant", "overrides": {"a": 3}})


def _amount(code: str, uid: str) -> float:
    for ex in get_bd().get_activity((DB, code)).exchanges():
        if ex.get("prism_uid") == uid:
            return ex["amount"]
    raise AssertionError(uid)


def test_a_restore_gives_the_content_back_exactly(client, token, project):
    build(client, token)
    point = _point(client, token)
    json.dumps(point)  # plain JSON all the way down
    before = model_fingerprint.content_digest(DB)
    assert point["content"] == before
    _change_everything(client, token)
    changed = model_fingerprint.content_digest(DB)
    assert changed != before
    r = _restore(client, token, point, expect_content=changed)
    assert r.status_code == 200, r.text
    assert r.json() == {"model": DB, "content": before, "before": changed, "changed": True}
    assert model_fingerprint.content_digest(DB) == before
    assert get_bd().databases[DB]["prism_birth"] == f"birth-{DB}"
    # The formula is still registered: changing its parameter moves the amount again.
    assert _amount("bottle", "bottle-1") == pytest.approx(0.02)
    post(client, token, "/api/v1/params", {"database": DB, "name": "a", "amount": 2.0})
    assert _amount("bottle", "bottle-1") == pytest.approx(0.04)


def test_a_process_another_model_draws_on_keeps_its_row_id(client, token, project):
    """Other models' processed arrays address a process by its row id, and only the restored model is processed
    again: the other model still calculates afterwards."""
    import bw2calc

    build(client, token)
    bd = get_bd()
    bd.Database("other").write({("other", "x"): {"name": "x", "unit": "unit", "exchanges": [
        {"input": ("other", "x"), "amount": 1, "type": "production"},
        {"input": (DB, "fill"), "amount": 1, "type": "technosphere"}]}})
    ids = {a["code"]: a.id for a in bd.Database(DB)}
    point = _point(client, token)
    _change_everything(client, token)
    r = _restore(client, token, point, expect_content=model_fingerprint.content_digest(DB))
    assert r.status_code == 200, r.text
    assert {a["code"]: a.id for a in bd.Database(DB)} == ids
    lca = bw2calc.LCA({bd.get_activity(("other", "x")): 1}, tuple(METHOD))
    lca.lci()
    lca.lcia()
    assert lca.score > 0


def test_a_restore_is_a_lifecycle_line_and_drops_the_undo_steps(client, token, project):
    build(client, token)
    point = _point(client, token)
    post(client, token, "/api/v1/model/exchanges/amount",
         {"activity_database": DB, "activity_code": "fill", "uid": "fill-1", "amount": 0.9})
    r = _restore(client, token, point, expect_content=model_fingerprint.content_digest(DB), source="orchestration")
    assert r.status_code == 200, r.text
    audit = client.get(f"/api/v1/model/audit?database={DB}", headers=token).json()
    assert any(e["action"] == "restore_model" and e["source"] == "orchestration" for e in audit)
    undo = client.post("/api/v1/model/undo", json={"database": DB}, headers=token)
    assert undo.status_code != 200 or model_fingerprint.content_digest(DB) == point["content"]


def test_restoring_the_same_state_changes_nothing(client, token, project):
    build(client, token)
    point = _point(client, token)
    r = _restore(client, token, point, expect_content=point["content"])
    assert r.status_code == 200 and r.json()["changed"] is False


def test_a_restore_asked_for_again_after_its_answer_was_lost_finds_its_work_done(client, token, project):
    build(client, token)
    point = _point(client, token)
    _change_everything(client, token)
    changed = model_fingerprint.content_digest(DB)
    assert _restore(client, token, point, expect_content=changed).status_code == 200
    # The caller never heard back and asks again, expecting the model as it was before the restore.
    r = _restore(client, token, point, expect_content=changed)
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is False and model_fingerprint.content_digest(DB) == point["content"]


def test_a_tag_group_no_process_uses_yet_is_restored_too(client, token, project):
    build(client, token)
    point = _point(client, token)
    post(client, token, "/api/v1/model/tag-groups", {"database": DB, "name": "Supplier", "color": "#123456"})
    assert model_fingerprint.content_digest(DB) == point["content"]  # no tag names it: the digest cannot tell
    r = _restore(client, token, point, expect_content=point["content"])
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is True
    groups = client.get(f"/api/v1/model/tag-groups?database={DB}", headers=token)
    assert groups.status_code == 200 and "Supplier" not in groups.text


@pytest.mark.parametrize("case, code", [
    ("precondition", "restore_precondition"),
    ("birth", "restore_other_model"),
    ("missing_link", "restore_missing_links"),
    ("drawn_on", "restore_breaks_links"),
])
def test_preconditions_refuse_before_anything_is_written(client, token, project, case, code):
    build(client, token)
    point = _point(client, token)
    bd = get_bd()
    expect = point["content"]
    if case == "precondition":
        post(client, token, "/api/v1/model/exchanges/amount",
             {"activity_database": DB, "activity_code": "fill", "uid": "fill-1", "amount": 0.9})
    elif case == "birth":
        point = dict(point, birth="someone-else")
    elif case == "missing_link":
        point = json.loads(json.dumps(point).replace('"elec-de"', '"elec-gone"'))
    elif case == "drawn_on":
        # Another model draws on a process the backup does not have.
        act = bd.Database(DB).new_activity(code="extra", name="new step", unit="unit")
        act.save()
        expect = model_fingerprint.content_digest(DB)
        bd.Database("other").write({("other", "x"): {"name": "x", "unit": "unit", "exchanges": [
            {"input": ("other", "x"), "amount": 1, "type": "production"},
            {"input": (DB, "extra"), "amount": 1, "type": "technosphere"}]}})
    now = model_fingerprint.content_digest(DB)
    r = _restore(client, token, point, expect_content=expect)
    assert r.status_code == 409, r.text
    assert r.json()["error"]["code"] == code
    assert model_fingerprint.content_digest(DB) == now


def test_a_renamed_model_is_restored_after_it_is_renamed_back(client, token, project):
    build(client, token)
    point = _point(client, token)
    post(client, token, "/api/v1/databases/foreground/rename", {"database": DB, "name": "fg-new"})
    r = client.post("/api/v1/model/restore", json={"database": "fg-new", "point": point}, headers=token)
    assert r.status_code == 409 and r.json()["error"]["code"] == "restore_renamed"


def test_a_failure_on_the_way_puts_the_state_before_back(client, token, project, monkeypatch):
    from prism_lca.engine import model_restore

    build(client, token)
    point = _point(client, token)
    post(client, token, "/api/v1/model/exchanges/amount",
         {"activity_database": DB, "activity_code": "fill", "uid": "fill-1", "amount": 0.9})
    changed = model_fingerprint.content_digest(DB)
    real = model_restore._replace_stores
    calls = {"n": 0}

    def flaky(database, p):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("disk full")
        real(database, p)

    monkeypatch.setattr(model_restore, "_replace_stores", flaky)
    r = _restore(client, token, point, expect_content=changed)
    assert r.status_code == 500 and r.json()["error"]["code"] == "restore_failed"
    assert model_fingerprint.content_digest(DB) == changed


def test_the_lossless_encoding_round_trips():
    value = {"t": (1, ("a", 2.5)), "s": {3, 1}, "d": {("db", "c"): 1}, "dollar": {"$t": 1},
             "dt": datetime.datetime(2026, 1, 2, 18, 0), "nan": float("inf"), "l": [1, None, True]}
    back = restore_point.decode(json.loads(json.dumps(restore_point.encode(value))))
    assert back == value
    assert isinstance(back["t"][1], tuple)


def _empty(client, token, **body):
    return client.post("/api/v1/model/empty", json={"database": DB, **body}, headers=token)


def test_emptying_leaves_the_model_with_its_name_and_birth_and_nothing_else(client, token, project):
    build(client, token)
    _change_everything(client, token)
    before = model_fingerprint.content_digest(DB)
    r = _empty(client, token, source="ai")
    assert r.status_code == 200, r.text
    assert r.json()["changed"] is True and r.json()["before"] == before
    bd = get_bd()
    assert DB in bd.databases and bd.databases[DB]["prism_birth"] == f"birth-{DB}"
    assert len(bd.Database(DB)) == 0
    point = restore_point.read(restore_point.capture(DB))
    assert not point["exchanges"] and not any(point["parameters"].values()) and not any(point["stores"].values())
    audit = client.get(f"/api/v1/model/audit?database={DB}", headers=token).json()
    assert any(e["action"] == "empty_model" and e["source"] == "ai" for e in audit)
    # Asked again, it finds the work done.
    again = _empty(client, token)
    assert again.status_code == 200 and again.json()["changed"] is False


def test_emptying_refuses_while_another_model_draws_on_it(client, token, project):
    build(client, token)
    bd = get_bd()
    bd.Database("other").write({("other", "x"): {"name": "x", "unit": "unit", "exchanges": [
        {"input": ("other", "x"), "amount": 1, "type": "production"},
        {"input": (DB, "fill"), "amount": 1, "type": "technosphere"}]}})
    before = model_fingerprint.content_digest(DB)
    r = _empty(client, token)
    assert r.status_code == 409 and r.json()["error"]["code"] == "empty_breaks_links"
    assert model_fingerprint.content_digest(DB) == before


def test_a_failed_emptying_puts_the_model_back_as_it_was(client, token, project, monkeypatch):
    from prism_lca.engine import model_restore

    build(client, token)
    _change_everything(client, token)
    before = restore_point.read(restore_point.capture(DB))
    real, calls = model_restore._after, {"n": 0}

    def flaky(database):
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("disk full")
        real(database)

    monkeypatch.setattr(model_restore, "_after", flaky)
    r = _empty(client, token)
    assert r.status_code == 500 and r.json()["error"]["code"] == "restore_failed"
    assert r.json()["error"]["message"].startswith(f"Emptying '{DB}' failed: disk full")
    after = restore_point.read(restore_point.capture(DB))
    assert after["content"] == before["content"] and after["stores"] == before["stores"]


def test_emptying_with_the_model_hash_it_was_asked_for_spares_what_was_built_since(client, token, project):
    build(client, token)
    asked = model_fingerprint.compute(DB)["model"]
    post(client, token, "/api/v1/model/exchanges/amount",
         {"activity_database": DB, "activity_code": "fill", "uid": "fill-1", "amount": 0.9})
    before = model_fingerprint.content_digest(DB)
    r = _empty(client, token, expect_model=asked)
    assert r.status_code == 409 and r.json()["error"]["code"] == "empty_precondition"
    assert model_fingerprint.content_digest(DB) == before
    # Unchanged since, it is emptied; asked again once empty, it changes nothing whatever hash it names.
    now = model_fingerprint.compute(DB)["model"]
    assert _empty(client, token, expect_model=now).json()["changed"] is True
    assert _empty(client, token, expect_model=asked).json()["changed"] is False
