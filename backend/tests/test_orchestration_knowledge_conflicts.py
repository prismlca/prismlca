"""Contradictions in the knowledge base (orchestration/knowledge_conflicts.py): a re-check's worker names what an
entry contradicts, the pair is marked once however many models name it, a model is not asked about the entry again
while the contradiction is open, and a change of either side or a person's note ends it.
"""
from __future__ import annotations

import json

import pytest
from test_orchestration_import import API, H
from test_orchestration_knowledge import _ok
from test_orchestration_knowledge_recheck import (
    _binding,
    _entry,
    _open,
    _publish,
    _published,
    _worker,
)
from test_orchestration_work_orders import _setup as _order_setup

from prism_lca.engine import reservation
from prism_lca.orchestration import knowledge_conflicts, store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _conflicts(client, pid) -> list[dict]:
    return _ok(client.get(f"{API}/portfolios/{pid}/knowledge-conflicts", headers=H))["conflicts"]


def _start(client, pid) -> tuple[str, dict]:
    """A re-check of every model with entries open, started: its run and the headers its workers call with."""
    order = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    run_h = {**H, "X-Prism-Reservation": reservation.acquire("Recheck")["token"]}
    return _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))["run_id"], run_h


def _handed(client, worker) -> dict[str, dict]:
    work = _ok(client.get(f"{API}/tasks/{worker['task']['id']}/briefing", headers=H))["work_order"]
    return {e["id"]: e for e in work["knowledge"]}


def _recheck(client, pid, answers: list[list[dict]]) -> list[str]:
    """One re-check whose workers give these answers in turn; the bindings of their models."""
    run, run_h = _start(client, pid)
    out = []
    for given in answers:
        w = _worker(client, run, run_h)
        _publish(client, w, {}, given, headers=run_h)
        out.append(_binding(w["task"]["id"]))
    reservation.release(run_h["X-Prism-Reservation"])
    return out


def _unclear(kid: str, *against: str, version: int = 1, reason: str = "They say two things.") -> dict:
    return {"id": kid, "version": version, "result": "unclear", "reason": reason, "conflicts_with": list(against)}


def _holds(kid: str, version: int = 1) -> dict:
    return {"id": kid, "version": version, "result": "satisfied", "reason": "The model follows it."}


def _replace(client, kid: str, version: int, statement: str) -> None:
    _ok(client.post(f"{API}/knowledge/{kid}/replace", headers=H, json={
        "version": version, "entry": {"statement": statement}, "reason": "It was wrong."}))


@pytest.fixture
def two(client, token, project):
    """Two published shampoos and two entries open for both."""
    pid, ids = _order_setup(client, token)
    _published(ids, ("Shampoo Mild", "Shampoo Kids"))
    return pid, ids, _entry(client, pid, "Truck to the shop"), _entry(client, pid, "Factory gate")


def test_models_that_name_the_same_pair_from_either_side_make_one_contradiction(client, two):
    pid, _, truck, gate = two
    first, second = _recheck(client, pid, [[_unclear(truck, gate.lower(), reason="Books delivery."), _holds(gate)],
                                           [_holds(truck), _unclear(gate, f"{truck} (v1)", reason="Leaves it out.")]])
    (found,) = _conflicts(client, pid)
    assert {found["entry"]["name"], found["other"]["name"]} == {truck, gate} and found["model_count"] == 2
    assert {(m["entry"], m["reason"]) for m in found["models"]} == {(truck, "Books delivery."), (gate, "Leaves it out.")}
    # Each stays back only from the model that reported it, and neither is paid for again.
    assert _open(first) == [] and _open(second) == []
    order = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    order = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    assert order["targets_total"] == 0


def test_a_correction_of_the_other_entry_hands_the_reported_one_over_again(client, two):
    pid, _, truck, gate = two
    first, _ = _recheck(client, pid, [[_unclear(truck, gate), _holds(gate)], [_holds(truck), _holds(gate)]])
    assert _open(first) == []
    _replace(client, gate, 1, "Delivery is booked as well.")
    assert _conflicts(client, pid) == []
    assert _open(first) == [(truck, 1), (gate, 2)]  # the reported entry's own version never moved


def test_a_withdrawal_ends_it_and_one_that_is_left_still_holds_the_entry_back(client, two):
    pid, _, truck, gate = two
    first, _ = _recheck(client, pid, [[_unclear(truck, gate, "profile: system boundary"), _holds(gate)],
                                      [_holds(truck), _holds(gate)]])
    assert len(_conflicts(client, pid)) == 2
    _ok(client.post(f"{API}/knowledge/{gate}/withdraw", json={"version": 1, "reason": "Never held."}, headers=H))
    (left,) = _conflicts(client, pid)
    assert left["other"]["name"] == "profile: boundary" and left["other"]["label"] == "profile: system boundary"
    assert _open(first) == []


def test_a_contradiction_with_the_profile_ends_when_that_setting_changes_and_with_no_other(client, two):
    pid, _, truck, gate = two
    first, _ = _recheck(client, pid, [[_unclear(truck, "profile: boundary"), _holds(gate)],
                                      [_holds(truck), _holds(gate)]])
    body = _ok(client.get(f"{API}/portfolios/{pid}/profile", headers=H))["body"]

    def save(**change) -> None:
        body.update(change)
        _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": body, "confirm": True}, headers=H))

    save(budget_usd=77.0, purpose="Another purpose")
    assert len(_conflicts(client, pid)) == 1 and _open(first) == []
    save(boundary="cradle-to-grave" if body["boundary"] != "cradle-to-grave" else "cradle-to-gate")
    assert _conflicts(client, pid) == [] and _open(first) == [(truck, 1)]


def test_a_contradiction_with_a_fixed_rule_ends_when_the_rule_changes(client, two):
    pid, _, truck, gate = two

    def rules(*lines) -> None:
        _ok(client.post(f"{API}/portfolios/{pid}/rules", headers=H, json={
            "skills": [], "rules": list(lines), "confirm": True}))

    rules({"id": "R1", "text": "No delivery."}, {"id": "R2", "text": "GLO last."})
    first, _ = _recheck(client, pid, [[_unclear(truck, "R1"), _holds(gate)], [_holds(truck), _holds(gate)]])
    (found,) = _conflicts(client, pid)
    assert found["other"] == {"name": "rule R1", "label": "rule R1", "value": "No delivery."}
    rules({"id": "R1", "text": "No delivery."}, {"id": "R2", "text": "GLO never."})
    assert len(_conflicts(client, pid)) == 1
    rules({"id": "R2", "text": "GLO never."})
    assert _conflicts(client, pid) == [] and _open(first) == [(truck, 1)]


def test_both_hold_hands_it_over_again_with_the_persons_note_until_one_side_changes(client, two):
    pid, _, truck, gate = two
    first, _ = _recheck(client, pid, [[_unclear(truck, gate), _holds(gate)], [_holds(truck), _holds(gate)]])
    settle = f"{API}/portfolios/{pid}/knowledge-conflicts/settle"
    assert client.post(settle, json={"entry": gate, "other": truck, "note": " "}, headers=H).status_code == 400
    done = _ok(client.post(settle, json={"entry": gate, "other": truck, "note": "The gate wins."}, headers=H))
    assert done == {"models": 1} and _conflicts(client, pid) == [] and _open(first) == [(truck, 1)]
    assert client.post(settle, json={"entry": truck, "other": gate, "note": "Again."}, headers=H).status_code == 409

    run, run_h = _start(client, pid)
    w = _worker(client, run, run_h)
    assert _handed(client, w)[truck]["notes"] == [{"other": gate, "note": "The gate wins."}]
    # Named again in spite of the note: open again, and the note stands beside it.
    _publish(client, w, {}, [_unclear(truck, gate)], headers=run_h)
    reservation.release(run_h["X-Prism-Reservation"])
    (found,) = _conflicts(client, pid)
    assert found["note"] == "The gate wins." and _open(first) == []

    _ok(client.post(settle, json={"entry": truck, "other": gate, "note": "The gate wins, always."}, headers=H))
    _replace(client, gate, 1, "Another gate.")
    run, run_h = _start(client, pid)
    assert "notes" not in _handed(client, _worker(client, run, run_h))[truck]


def test_a_new_note_on_a_pair_replaces_the_one_other_models_were_given(client, two):
    pid, _, truck, gate = two
    settle = f"{API}/portfolios/{pid}/knowledge-conflicts/settle"
    _recheck(client, pid, [[_unclear(truck, gate), _holds(gate)], [_unclear(truck, gate), _holds(gate)]])
    _ok(client.post(settle, json={"entry": truck, "other": gate, "note": "The gate wins."}, headers=H))
    run, run_h = _start(client, pid)
    _publish(client, _worker(client, run, run_h), {}, [_unclear(truck, gate)], headers=run_h)
    reservation.release(run_h["X-Prism-Reservation"])
    _ok(client.post(settle, json={"entry": truck, "other": gate, "note": "The truck wins."}, headers=H))
    with store.reading() as conn:
        assert knowledge_conflicts.notes(conn, pid)[truck] == [{"other": gate, "note": "The truck wins."}]


def test_unclear_without_a_contradiction_marks_nothing_and_stays_open(client, two):
    pid, _, truck, gate = two
    first, _ = _recheck(client, pid, [[_unclear(truck, truck), _holds(gate)],
                                      [{**_holds(truck), "conflicts_with": [gate]}, _holds(gate)]])
    assert _conflicts(client, pid) == [] and _open(first) == [(truck, 1)]


def test_a_finish_that_names_what_does_not_exist_is_refused_with_what_can_be_named(client, two):
    pid, _, truck, gate = two
    gone = _entry(client, pid, "Label ink")
    _ok(client.post(f"{API}/knowledge/{gone}/withdraw", json={"version": 1, "reason": "No."}, headers=H))
    run, run_h = _start(client, pid)
    w = _worker(client, run, run_h)
    r = client.post(f"{API}/attempts/{w['attempt']}/finish", headers=run_h, json={
        "status": "done", "summary": "checked", "knowledge": [
            _unclear(truck, "K-9999", gone, "the product data", "profile: budget_usd", "R7", gate), _holds(gate)]})
    said = r.json()["error"]["message"]
    assert r.status_code == 409 and r.json()["error"]["code"] == "finish_knowledge_unanswered"
    for wrong in ("K-9999", gone, "the product data", "budget_usd", "R7"):
        assert f"'{wrong}'" in said or f"{wrong}'" in said
    assert f"'{gate}'" not in said and '"profile: system boundary"' in said
    _publish(client, w, {}, [_unclear(truck, gate, "profile: transport_defaults.distribution_km"), _holds(gate)],
             headers=run_h)
    assert {c["other"]["name"] for c in _conflicts(client, pid)} == {gate, "profile: transport_defaults"}


@pytest.mark.parametrize(("boundary", "name"), [("cradle-to-gate", "profile: boundary"),
                                                ("cradle-to-grave", "profile: transport_defaults")])
def test_distribution_means_the_boundary_where_that_leaves_it_out(boundary, name):
    settings = knowledge_conflicts._settings(json.dumps({"boundary": boundary}), None)
    for said in ("profile: Distribution", "distribution", "profile: transport_defaults.distribution_km"):
        assert knowledge_conflicts._canonical(said, settings) == name
    assert knowledge_conflicts._canonical("the distribution leg", settings) is None


def test_a_counterpart_corrected_while_the_run_was_under_way_is_not_marked(client, two):
    pid, _, truck, gate = two
    run, run_h = _start(client, pid)
    w = _worker(client, run, run_h)
    reservation.release(run_h["X-Prism-Reservation"])
    _replace(client, gate, 1, "Delivery is booked as well.")
    run_h = {**H, "X-Prism-Reservation": reservation.acquire("Recheck")["token"]}
    _publish(client, w, {}, [_unclear(truck, gate), _holds(gate)], headers=run_h)
    assert _conflicts(client, pid) == [] and (truck, 1) in _open(_binding(w["task"]["id"]))


def test_new_product_data_opens_the_entry_again_and_the_next_answer_replaces_the_report(client, two):
    pid, ids, truck, gate = two
    first, _ = _recheck(client, pid, [[_unclear(truck, gate), _holds(gate)], [_holds(truck), _holds(gate)]])
    with store.writing() as conn:  # another family and back stands for any change of what the model is of
        conn.execute("UPDATE knowledge_conflict SET family_key = 'Conditioner' WHERE binding_id = ?", (first,))
    assert _open(first) == [(truck, 1)] and len(_conflicts(client, pid)) == 1
    _recheck(client, pid, [[_holds(truck)]])
    assert _open(first) == [] and _conflicts(client, pid) == []


def test_a_deleted_portfolio_takes_its_contradictions_along(client, two):
    pid, _, truck, gate = two
    _recheck(client, pid, [[_unclear(truck, gate), _holds(gate)], [_holds(truck), _holds(gate)]])
    _ok(client.post(f"{API}/portfolios/{pid}/delete", headers=H))
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM knowledge_conflict").fetchone()[0] == 0
