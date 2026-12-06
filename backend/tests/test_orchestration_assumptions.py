"""A worker's own assumptions are replaced and dropped like the ones a copied model came with
(orchestration/worker_notes.py): a new wording names the old marker and settles it, so the gate does not ask
for both, and a settled assumption is neither replaced twice nor handed on to a copy.
"""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H
from test_orchestration_knowledge import _in_hand, _setup

from prism_lca.engine import reservation
from prism_lca.orchestration import precedents


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _assume(client, attempt: str, database: str, statement: str, **extra):
    return client.post(f"{API}/attempts/{attempt}/assumptions", headers=H, json={
        "target": {"kind": "parameter", "database": database, "name": "w_sles"}, "statement": statement,
        "basis": "Typical shampoo recipes.", **extra})


def _rows(client, task_id: str) -> dict:
    return {r["id"]: r for r in _ok(client.get(f"{API}/tasks/{task_id}/assumptions", headers=H))["assumptions"]}


def test_an_own_assumption_is_replaced_by_its_new_wording_and_not_twice(client, project):
    pid, ids = _setup(client)
    (w,) = _in_hand(client, pid, ids[:1])
    first = _ok(_assume(client, w["attempt"], w["database"], "SLES is 10 % of the recipe.", value=0.1))
    _ok(client.post(f"{API}/assumptions/{first['id']}/rendered", headers=H))

    # A new wording names the old marker: the answer says where the old line stands, so it goes.
    second = _ok(_assume(client, w["attempt"], w["database"], "Recipe shares: SLES 12 %.", value=0.12,
                         adapts=first["id"]))
    assert second["adapts"] == {"marker": first["id"], "statement": "SLES is 10 % of the recipe.",
                                "target": {"kind": "parameter", "database": w["database"], "name": "w_sles"}}
    _ok(client.post(f"{API}/assumptions/{second['id']}/rendered", headers=H))
    rows = _rows(client, w["task"]["id"])
    assert rows[first["id"]]["body"]["adapted_as"] == second["id"]
    assert "adapted_as" not in rows[second["id"]]["body"]

    # The same call again (a retry) is the same row, and still names what it replaced.
    again = _ok(_assume(client, w["attempt"], w["database"], "Recipe shares: SLES 12 %.", value=0.12,
                        adapts=first["id"]))
    assert again["id"] == second["id"] and again["adapts"]["marker"] == first["id"]

    # A replaced one is not replaced again: the refusal names the one standing in its place.
    twice = _assume(client, w["attempt"], w["database"], "SLES 11 %.", adapts=first["id"])
    assert twice.status_code == 400
    assert f"replaced by [{second['id']}]" in twice.json()["error"]["message"]

    # Naming the very row a call writes corrects it in place: it does not replace itself.
    same = _ok(_assume(client, w["attempt"], w["database"], "Recipe shares: SLES 12 %.", value=0.125,
                       adapts=second["id"]))
    assert same["id"] == second["id"] and "adapts" not in same
    _ok(client.post(f"{API}/assumptions/{second['id']}/rendered", headers=H))
    rows = _rows(client, w["task"]["id"])
    assert "adapted_as" not in rows[second["id"]]["body"] and rows[second["id"]]["body"]["value"] == 0.125


def test_an_own_assumption_is_dropped_with_its_reason_and_a_copy_does_not_inherit_settled_ones(client, project):
    pid, ids = _setup(client)
    (w,) = _in_hand(client, pid, ids[:1])
    kept = _ok(_assume(client, w["attempt"], w["database"], "Water is the rest."))
    gone = _ok(_assume(client, w["attempt"], w["database"], "Fragrance 1 %."))
    old = _ok(_assume(client, w["attempt"], w["database"], "SLES 10 %."))
    new = _ok(_assume(client, w["attempt"], w["database"], "SLES 12 %.", adapts=old["id"]))
    for a in (kept, gone, old, new):
        _ok(client.post(f"{API}/assumptions/{a['id']}/rendered", headers=H))

    drop = {"marker": gone["id"], "reason": "The label lists no fragrance."}
    out = _ok(client.post(f"{API}/attempts/{w['attempt']}/assumptions/drop", json=drop, headers=H))
    assert out["dropped"]["marker"] == gone["id"] and out["dropped"]["target"]["name"] == "w_sles"
    # Dropped again (its line still in the model, say): answered the same, the first reason stays.
    _ok(client.post(f"{API}/attempts/{w['attempt']}/assumptions/drop",
                    json={**drop, "reason": "Another reason."}, headers=H))
    assert _rows(client, w["task"]["id"])[gone["id"]]["body"]["dropped"] == "The label lists no fragrance."
    # A dropped one is not adapted: the refusal says to record it anew.
    revived = _assume(client, w["attempt"], w["database"], "Fragrance 0.5 %.", adapts=gone["id"])
    assert revived.status_code == 400 and "without adapts" in revived.json()["error"]["message"]
    # Dropping a replaced one takes only its leftover line out: the records stay, the answer names the new one.
    leftover = _ok(client.post(f"{API}/attempts/{w['attempt']}/assumptions/drop",
                               json={"marker": old["id"], "reason": "Its line was still there."}, headers=H))
    assert leftover["replaced_by"] == new["id"] and leftover["dropped"]["marker"] == old["id"]
    rows = _rows(client, w["task"]["id"])
    assert rows[old["id"]]["body"] == {"basis": "Typical shampoo recipes.", "adapted_as": new["id"]}
    assert "dropped" not in rows[new["id"]]["body"]

    # What a copy of this model would inherit: the assumptions that stand, not the settled ones.
    binding = _ok(client.get(f"{API}/tasks/{w['task']['id']}/binding", headers=H))["binding"]
    handed_on = precedents.package_records(binding["id"])["assumptions"]
    assert sorted(a["marker"] for a in handed_on) == sorted([kept["id"], new["id"]])


def test_the_same_call_again_does_not_bring_back_a_replaced_assumption(client, project):
    pid, ids = _setup(client)
    (w,) = _in_hand(client, pid, ids[:1])

    def rendered(r):
        _ok(client.post(f"{API}/assumptions/{r['id']}/rendered", headers=H))
        return r

    a = rendered(_ok(_assume(client, w["attempt"], w["database"], "SLES 10 %.")))
    b = rendered(_ok(_assume(client, w["attempt"], w["database"], "SLES 12 %.", adapts=a["id"])))
    c = rendered(_ok(_assume(client, w["attempt"], w["database"], "SLES 11 %.", adapts=b["id"])))
    # B's call again — as it was, or plain — would make B and C stand side by side: refused, naming C.
    for again in ({"adapts": a["id"]}, {}):
        replay = _assume(client, w["attempt"], w["database"], "SLES 12 %.", **again)
        assert replay.status_code == 400, replay.text
        assert f'replaced by [{c["id"]}]: adapts: "{c["id"]}"' in replay.json()["error"]["message"]
    assert _rows(client, w["task"]["id"])[b["id"]]["body"]["adapted_as"] == c["id"]
    # Recorded again in C's place, B stands once more and C is the replaced one.
    back = rendered(_ok(_assume(client, w["attempt"], w["database"], "SLES 12 %.", adapts=c["id"])))
    assert back["id"] == b["id"] and back["adapts"]["marker"] == c["id"]
    rows = _rows(client, w["task"]["id"])
    assert "adapted_as" not in rows[b["id"]]["body"] and rows[c["id"]]["body"]["adapted_as"] == b["id"]
    assert rows[a["id"]]["body"]["adapted_as"] == b["id"]

    # A chain that ends in a drop: the same call simply records it again.
    _ok(client.post(f"{API}/attempts/{w['attempt']}/assumptions/drop",
                    json={"marker": b["id"], "reason": "The label gives the share."}, headers=H))
    revived = rendered(_ok(_assume(client, w["attempt"], w["database"], "SLES 11 %.")))
    assert revived["id"] == c["id"]
    assert "adapted_as" not in _rows(client, w["task"]["id"])[c["id"]]["body"]

