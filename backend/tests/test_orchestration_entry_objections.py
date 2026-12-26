"""What a pilot's reviewer said against the entries the pilot wrote (orchestration/entry_objections.py): on record
from the review on, shown with the entry and at the release, closed once the entry has changed, and holding nothing."""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H
from test_orchestration_knowledge import read_all
from test_orchestration_pilots import _ok, _setup

from prism_lca.engine import reservation

ENTRY = {"topic": "Model structure", "statement": "Add 300 km by lorry.", "basis": "Own guess.", "estimated": True}


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _pilot(client) -> tuple[str, dict, dict, str]:
    pid, names = _setup(client)
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs",
                          json={"product_ids": [i for n, i in names.items() if n.startswith("Shampoo")]}, headers=H))["run"]
    task = _ok(client.post(f"{API}/runs/{run['id']}/next", headers=H))["task"]
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                              json={"lease": task["lease"], "turn_id": "t-1", "chat_id": "c"}, headers=H))["id"]
    return pid, run, task, attempt


def _object(client, attempt, *objections):
    return _ok(client.post(f"{API}/attempts/{attempt}/entry-objections", json={"objections": list(objections)}, headers=H))


def _objection(kid, reason=""):
    return {"id": kid, "version": 1, "setting": "Distribution", "words": "Add 300 km by lorry.", "reason": reason}


def test_an_objection_stands_with_its_entry_until_the_entry_changes(client, project):
    pid, run, task, attempt = _pilot(client)
    kid = _ok(client.post(f"{API}/attempts/{attempt}/knowledge", json={"entry": ENTRY, "shown": read_all()},
                          headers=H))["entry"]["id"]
    own = f"{API}/tasks/{task['id']}/written-knowledge"
    assert [(e["id"], e["version"]) for e in _ok(client.get(own, headers=H))["entries"]] == [(kid, 1)]
    assert "objection" not in _ok(client.get(f"{API}/knowledge/{kid}", headers=H))

    # On record before any finish: a later attempt reads it back with its own entries.
    _object(client, attempt, _objection(kid))
    assert _ok(client.get(own, headers=H))["entries"][0]["objection"]["reason"] == ""
    _object(client, attempt, _objection(kid, "It is the inbound leg."))
    want = {"version": 1, "setting": "Distribution", "words": "Add 300 km by lorry.",
            "reason": "It is the inbound leg.", "product": task["product_name"], "open": True}
    assert _ok(client.get(f"{API}/knowledge/{kid}", headers=H))["objection"] == want
    listed = _ok(client.get(f"{API}/portfolios/{pid}/knowledge", headers=H))["entries"]
    assert [e.get("objection") for e in listed] == [want]
    families = _ok(client.get(f"{API}/runs/{run['id']}/pilots", headers=H))["families"]
    assert [k["objection"] for f in families for k in f["knowledge"]] == [want]

    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "cancelled"}, headers=H))
    reservation._reset_for_tests()
    _ok(client.post(f"{API}/knowledge/{kid}/replace",
                    json={"version": 1, "entry": {"statement": "No distribution."}, "reason": "Gate."}, headers=H))
    assert _ok(client.get(f"{API}/knowledge/{kid}", headers=H))["objection"]["open"] is False
    # A person's version is no longer the pilot's.
    assert _ok(client.get(own, headers=H))["entries"] == []


def test_a_later_review_takes_an_objection_back_and_an_unknown_attempt_records_nothing(client, project):
    _, _, _, attempt = _pilot(client)
    kid = _ok(client.post(f"{API}/attempts/{attempt}/knowledge", json={"entry": ENTRY, "shown": read_all()},
                          headers=H))["entry"]["id"]
    _object(client, attempt, _objection(kid))
    _object(client, attempt)
    assert "objection" not in _ok(client.get(f"{API}/knowledge/{kid}", headers=H))
    assert client.post(f"{API}/attempts/nope/entry-objections", json={"objections": []}, headers=H).status_code == 404
