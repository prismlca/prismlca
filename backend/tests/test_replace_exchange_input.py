"""Replacing an input's supplier in one step (ReplaceExchangeInputCommand, POST /api/v1/model/exchanges/input):
the exchange keeps its uid, amount, formula and tags; a supplier in another unit is refused; one undo takes it
back."""
from __future__ import annotations

from maintenance_model import DB, build, post

from prism_lca.engine.bootstrap import get_bd


def _exchange(code: str, uid: str):
    for ex in get_bd().get_activity((DB, code)).exchanges():
        if ex.get("prism_uid") == uid:
            return ex
    raise AssertionError(uid)


def test_the_supplier_changes_and_everything_else_stays(client, token, project):
    build(client, token)
    before = dict(_exchange("bottle", "bottle-1"))
    out = post(client, token, "/api/v1/model/exchanges/input",
               {"activity_database": DB, "activity_code": "bottle", "uid": "bottle-1",
                "input_database": "bg", "input_code": "elec-fr"})
    assert out
    ex = _exchange("bottle", "bottle-1")
    assert ex.input.key == ("bg", "elec-fr")
    assert (ex["amount"], ex.get("formula"), ex.get("prism_uid")) == (before["amount"], "b / 100", "bottle-1")
    # The formula still drives it.
    post(client, token, "/api/v1/params", {"database": DB, "name": "a", "amount": 3.0})
    assert _exchange("bottle", "bottle-1")["amount"] == 0.06
    post(client, token, "/api/v1/model/undo", {"database": DB})
    post(client, token, "/api/v1/model/undo", {"database": DB})
    assert _exchange("bottle", "bottle-1").input.key == ("bg", "elec-de")


def test_another_unit_is_refused(client, token, project):
    build(client, token)
    r = client.post("/api/v1/model/exchanges/input",
                    json={"activity_database": DB, "activity_code": "bottle", "uid": "bottle-1",
                          "input_database": "bg", "input_code": "hdpe"}, headers=token)
    assert r.status_code == 409 and r.json()["error"]["code"] == "unit_mismatch"
    assert _exchange("bottle", "bottle-1").input.key == ("bg", "elec-de")
