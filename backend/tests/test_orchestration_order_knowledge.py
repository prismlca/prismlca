"""A work order and the shared knowledge (orchestration/order_knowledge.py): its worker is told which products the order
covers, a correction that reaches models beyond them is asked for its grounds once, and the order says what its workers
changed in the knowledge base."""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H
from test_orchestration_work_orders import _ok, _order, _setup

from prism_lca.engine import reservation
from prism_lca.orchestration import knowledge, order_knowledge, store

PERSON = {"kind": "person", "role": "person", "label": "you"}


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _started(client, token, selection: str) -> dict:
    """K-0001 used by the models of both shampoos, and an order on ``selection`` whose first AI worker is at work."""
    pid, _ = _setup(client, token)
    with store.writing() as conn:
        entry = knowledge.write(conn, pid, {"topic": "Bottle material", "statement": "HDPE.", "basis": "Usual.",
                                            "estimated": True}, PERSON, default_family="Shampoo")
        for db in ("m-mild", "m-kids"):
            knowledge.apply(conn, entry["id"], 1, f"b-{db}", "t0", "a0", "bottle")
    order = _order(client, pid, selection=selection)
    _ok(client.post(f"{API}/work-orders/{order['id']}", headers=H, json={
        "clear_plan": True, "ambiguous": "agent", "intent": "These shampoos come in PET bottles."}))
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = {**H, "X-Prism-Reservation": reservation.acquire("x")["token"]}
    run = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=held))["run_id"]
    task = _ok(client.post(f"{API}/runs/{run}/next", headers=held))["task"]
    _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]}, headers=held))
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts", headers=held, json={
        "lease": task["lease"], "turn_id": "turn-1", "chat_id": "c1"}))["id"]
    return {"pid": pid, "order": order["id"], "task": task["id"], "attempt": attempt, "held": held}


def _replace(client, at, version=1, **more) -> dict:
    body = {"version": version, "entry": {"statement": "PET."}, "reason": "The order says PET.",
            "shown": [{"id": "K-0001", "version": version}], **more}
    return _ok(client.post(f"{API}/attempts/{at['attempt']}/knowledge/K-0001/replace", json=body, headers=at["held"]))


def _states() -> dict[str, str]:
    with store.reading() as conn:
        return dict(conn.execute("SELECT database, state FROM binding").fetchall())


def _changes(client, at) -> list[dict]:
    return _ok(client.get(f"{API}/work-orders/{at['order']}", headers=H))["knowledge_changes"]


def test_a_correction_beyond_the_order_is_asked_for_its_grounds_and_goes_through_with_them(client, token, project):
    at = _started(client, token, 'product.name = "Shampoo Mild"')
    asked = _replace(client, at)
    assert asked["code"] == "knowledge_beyond_order"
    assert "1 product your work order does not cover: “Shampoo Kids”" in asked["refused"]
    # Nothing moved: the model outside the order stands as it was accepted, and the order names no change.
    assert _states()["m-kids"] == "accepted" and _changes(client, at) == []
    assert _replace(client, at, beyond_order="  ")["code"] == "knowledge_beyond_order"

    out = _replace(client, at, beyond_order="The producer's sheet names PET for the whole range.")
    assert out["entry"]["version"] == 2 and _states()["m-kids"] == "stale"
    reason = "The order says PET. Beyond the work order: The producer's sheet names PET for the whole range."
    assert _changes(client, at) == [{"id": "K-0001", "version": 2, "corrected": True, "topic": "Bottle material",
                                     "reason": reason, "outside": 1, "current": True}]
    # Its own correction it may correct again, as in any run.
    assert _replace(client, at, version=2)["entry"]["version"] == 3
    assert [(c["version"], c["current"]) for c in _changes(client, at)] == [(2, False), (3, True)]


def test_a_long_reason_never_costs_the_grounds():
    said = order_knowledge.with_grounds("r" * knowledge.MAX_TEXT, "The producer's sheet.")
    assert len(said) == knowledge.MAX_TEXT and said.endswith("r Beyond the work order: The producer's sheet.")
    # A correction without a reason stays without one, and is refused for it.
    assert order_knowledge.with_grounds(" ", "The producer's sheet.") == " "


def test_a_correction_that_reaches_only_the_orders_own_models_is_not_asked(client, token, project):
    at = _started(client, token, 'product.name = "Shampoo Mild" or product.name = "Shampoo Kids"')
    covers = _ok(client.get(f"{API}/tasks/{at['task']}/briefing", headers=H))["work_order"]["covers"]
    assert covers["count"] == 2 and len(covers["others"]) == 1 and covers["others"][0] in ("Shampoo Mild", "Shampoo Kids")
    assert _replace(client, at)["entry"]["version"] == 2
    assert _changes(client, at)[0]["outside"] == 0


def test_what_an_orders_worker_writes_waits_among_the_entries_nobody_has_seen(client, token, project):
    at = _started(client, token, 'product.name = "Shampoo Mild"')
    body = {"entry": {"topic": "Cap colourant", "statement": "Titanium dioxide.", "basis": "Usual.", "estimated": True},
            "shown": [{"id": "K-0001", "version": 1}]}
    written = _ok(client.post(f"{API}/attempts/{at['attempt']}/knowledge", json=body, headers=at["held"]))["entry"]
    listed = _ok(client.get(f"{API}/portfolios/{at['pid']}/knowledge", params={"group": "unseen"}, headers=H))
    assert [e["id"] for e in listed["entries"]] == [written["id"]] and listed["unseen"] == 1
    assert [(c["id"], c["corrected"], c["outside"]) for c in _changes(client, at)] == [(written["id"], False, 0)]
