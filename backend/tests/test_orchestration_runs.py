"""Runs that build models (orchestration/runs.py, bindings.py, worker_notes.py): every move of a task is
conditional on its state and the worker's lease, a task ends only through its own attempt's finish, and
publishing needs the workspace's holder.

The task's moves, as tested here:

    queued ─take─► provisioning ─attempt─► running ─finish done─► gating ─publish─► finished (done)
                                              ├─ finish deferred ─► finished (deferred)
                                              ├─ finish waiting ──► waiting_for_decision, or queued when
                                              │                     every need is already answered
                                              ├─ no finish ───────► queued; needs_attention after the last
                                              └─ restart / stop ──► interrupted ─resume─► queued
                     gating ─gate failed─► queued; needs_attention after the last
                     any ─take over─► taken_over (lease raised: the worker's late writes lose)
"""
from __future__ import annotations

import json

import pytest
from test_orchestration_import import API, ROWS, H, portfolio, products, run_import, xlsx

from prism_lca.engine import reservation
from prism_lca.orchestration import store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _setup(client) -> tuple[str, list[str]]:
    pid = portfolio(client)
    run_import(client, pid, xlsx(ROWS))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    body = dict(cur["body"], background={"database": ""})
    assert client.post(f"{API}/portfolios/{pid}/profile", json={"body": body}, headers=H).status_code == 200
    return pid, [p["id"] for p in products(client, pid)]


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _run(client, pid, ids, headers=H) -> dict:
    return _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids, "title": "Autumn"},
                           headers=headers))["run"]


def _take(client, run_id, headers=H) -> dict:
    return _ok(client.post(f"{API}/runs/{run_id}/next", headers=headers))["task"]


def _attempt(client, task, n=1, headers=H) -> dict:
    return _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                           json={"lease": task["lease"], "turn_id": f"turn-{task['id'][:8]}-{n}", "chat_id": "c1"},
                           headers=headers))


def _finish(client, attempt_id, status, headers=H):
    return client.post(f"{API}/attempts/{attempt_id}/finish",
                       json={"status": status, "summary": "built", "self_score": 70, "self_reason": "ok"},
                       headers=headers)


def _after(client, task, attempt_id, headers=H) -> dict:
    _ok(client.post(f"{API}/attempts/{attempt_id}/end", json={"outcome": "answered", "cost_usd": 0.5},
                    headers=headers))
    return _ok(client.post(f"{API}/tasks/{task['id']}/after-turn",
                           json={"lease": task["lease"], "attempt_id": attempt_id}, headers=headers))


def _state(client, task_id) -> str:
    return _ok(client.get(f"{API}/tasks/{task_id}", headers=H))["state"]


def test_a_task_runs_from_queue_to_published_and_the_run_is_done(client, project):
    pid, ids = _setup(client)
    held = reservation.acquire("Autumn")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    run = _run(client, pid, ids[:1], run_h)
    assert [t["state"] for t in run["tasks"]] == ["queued"]
    task = _take(client, run["id"], run_h)
    assert task["state"] == "provisioning" and task["lease"] == 1

    op = _ok(client.post(f"{API}/tasks/{task['id']}/operations",
                         json={"kind": "provision", "target": {"model": "Shampoo A"}}, headers=run_h))
    again = _ok(client.post(f"{API}/tasks/{task['id']}/operations",
                            json={"kind": "provision", "target": {"model": "other"}}, headers=run_h))
    assert again["id"] == op["id"] and again["resumed"] is True  # the same step keeps its id
    r = client.post("/api/v1/databases/foreground", json={"name": "Shampoo A", "birth": op["id"]},
                    headers={**run_h, "X-Prism-Turn": op["id"]})
    assert r.status_code == 200, r.text
    _ok(client.post(f"{API}/tasks/{task['id']}/bind",
                    json={"lease": 1, "database": "Shampoo A", "birth": op["id"]}, headers=run_h))
    _ok(client.post(f"{API}/operations/{op['id']}/close", json={"state": "done"}, headers=run_h))

    attempt = _attempt(client, task, headers=run_h)
    assert _ok(_finish(client, attempt["id"], "done", run_h))["recorded"] is True
    assert _ok(_finish(client, attempt["id"], "deferred", run_h)) == {"recorded": False, "status": "done", "repeat": True}
    assert _after(client, task, attempt["id"], run_h)["state"] == "gating"

    published = _ok(client.post(f"{API}/tasks/{task['id']}/publish",
                                json={"lease": 1, "attempt_id": attempt["id"], "report": {"passed": True}},
                                headers=run_h))
    assert published["binding_state"] == "needs_review" and published["fingerprint"]
    binding = _ok(client.get(f"{API}/tasks/{task['id']}/binding", headers=H))["binding"]
    assert binding["state"] == "needs_review" and binding["attempt_id"] == attempt["id"]
    assert binding["dependency"]["fingerprint"] == published["fingerprint"]
    assert _take(client, run["id"], run_h) is None
    run = _ok(client.get(f"{API}/runs/{run['id']}", headers=H))
    assert run["state"] == "done" and run["spent_usd"] == 0.5 and run["tasks"][0]["result"] == "done"


def test_publishing_needs_the_holder_and_a_done_finish(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    attempt = _attempt(client, task)
    _finish(client, attempt["id"], "done")
    _after(client, task, attempt["id"])
    body = {"lease": 1, "attempt_id": attempt["id"], "report": {}}
    # No model bound yet: refused with the reason.
    assert client.post(f"{API}/tasks/{task['id']}/publish", json=body, headers=H).status_code == 409
    client.post("/api/v1/databases/foreground", json={"name": "M", "birth": "op-x"}, headers=H)
    _ok(client.post(f"{API}/tasks/{task['id']}/bind", json={"lease": 1, "database": "M", "birth": "op-x"}, headers=H))
    r = client.post(f"{API}/tasks/{task['id']}/publish", json=body, headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "reservation_lost"


@pytest.mark.parametrize(("at_publish", "state"), [("m-before", "needs_review"), ("m-after", "stale")])
def test_a_model_is_published_stale_when_its_methods_changed_after_the_finish(client, project, monkeypatch,
                                                                            at_publish, state):
    """The worker's review relied on the methods as they were at its finish; a change before publishing (a run
    paused before its gates, a custom method edited meanwhile) leaves that review behind."""
    from prism_lca.engine import model_fingerprint

    pid, ids = _setup(client)
    held = reservation.acquire("Autumn")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    run = _run(client, pid, ids[:1], run_h)
    task = _take(client, run["id"], run_h)
    client.post("/api/v1/databases/foreground", json={"name": "M", "birth": "op-m"}, headers=run_h)
    _ok(client.post(f"{API}/tasks/{task['id']}/bind", json={"lease": 1, "database": "M", "birth": "op-m"},
                    headers=run_h))
    attempt = _attempt(client, task, headers=run_h)
    monkeypatch.setattr(model_fingerprint, "methods_digest", lambda methods: "m-before")
    _ok(_finish(client, attempt["id"], "done", run_h))
    _after(client, task, attempt["id"], run_h)
    real = model_fingerprint.compute
    monkeypatch.setattr(model_fingerprint, "compute", lambda db, methods=None: {**real(db, methods), "methods": at_publish})
    published = _ok(client.post(f"{API}/tasks/{task['id']}/publish",
                                json={"lease": 1, "attempt_id": attempt["id"], "report": {"passed": True}},
                                headers=run_h))
    assert published["binding_state"] == state
    note = _ok(client.get(f"{API}/tasks/{task['id']}", headers=H))["note"]
    assert note == ("Changed while it was built: impact methods." if state == "stale" else None)


def test_answered_alone_never_reaches_review(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    for n in (1, 2, 3):
        attempt = _attempt(client, task, n)
        moved = _after(client, task, attempt["id"])  # the turn answered, but never called finish
        assert moved["state"] == ("queued" if n < 3 else "needs_attention")
        if n < 3:
            task = _take(client, run["id"])
    assert _state(client, task["id"]) == "needs_attention"


def test_an_attempt_a_person_stopped_does_not_count_against_the_limit(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    stopped = _attempt(client, task, 1)
    _ok(client.post(f"{API}/attempts/{stopped['id']}/end", json={"outcome": "cancelled", "cost_usd": 0.2},
                    headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/move",
                    json={"lease": task["lease"], "expect": ["running"], "to": "interrupted"}, headers=H))
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "interrupted", "note": "Stopped by you."}, headers=H))
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "running"}, headers=H))
    task = _take(client, run["id"])
    # Three attempts of the worker's own still follow the stopped one.
    for n in (2, 3, 4):
        attempt = _attempt(client, task, n)
        moved = _after(client, task, attempt["id"])
        assert moved["state"] == ("queued" if n < 4 else "needs_attention")
        if n < 4:
            task = _take(client, run["id"])


def test_a_later_run_continues_the_model_an_earlier_one_left_incomplete(client, project):
    pid, ids = _setup(client)
    first = _run(client, pid, ids[:1])
    task = _take(client, first["id"])
    client.post("/api/v1/databases/foreground", json={"name": "Bottle", "birth": "op-b"}, headers=H)
    _ok(client.post(f"{API}/tasks/{task['id']}/bind", json={"lease": 1, "database": "Bottle", "birth": "op-b"},
                    headers=H))
    attempt = _attempt(client, task, 1)
    mass = _ok(client.post(f"{API}/attempts/{attempt['id']}/assumptions",
                           json={"target": {"kind": "parameter", "database": "Bottle", "name": "mass"},
                                 "statement": "40 g", "basis": "typical bottle"}, headers=H))
    # While the first run has not ended, its product is not taken into a second one.
    r = client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids[:1]}, headers=H)
    assert r.status_code == 409 and "another run that has not ended holds it" in r.json()["error"]["message"]
    for n in (1, 2, 3):
        _after(client, task, attempt["id"])
        if n < 3:
            task = _take(client, first["id"])
            attempt = _attempt(client, task, n + 1)
    assert _state(client, task["id"]) == "needs_attention"

    second = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids[:1]}, headers=H))
    assert second["skipped"] == []
    later = second["run"]["tasks"][0]
    # The same model, not a second one beside it, and the briefing tells what the earlier run left.
    assert _ok(client.get(f"{API}/tasks/{later['id']}/binding", headers=H))["binding"]["database"] == "Bottle"
    prev = _ok(client.get(f"{API}/tasks/{later['id']}/briefing", headers=H))["previous_attempt"]
    assert prev["inherited"] is True and prev["id"] == attempt["id"] and prev["n"] == 3
    # The assumptions the earlier run wrote into the model stay explained.
    assert [a["id"] for a in _ok(client.get(f"{API}/tasks/{later['id']}/assumptions", headers=H))["assumptions"]] == [
        mass["id"]]
    took = _take(client, second["run"]["id"])
    assert _ok(client.post(f"{API}/tasks/{took['id']}/bind",
                           json={"lease": took["lease"], "database": "Bottle", "birth": "op-b"}, headers=H))["created"] is False
    own = _attempt(client, took, 4)
    assert _ok(client.get(f"{API}/tasks/{later['id']}/briefing", headers=H))["previous_attempt"]["id"] == own["id"]


def test_finish_belongs_to_its_attempt_and_done_waits_for_open_decisions(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    first = _attempt(client, task)
    need = _ok(client.post(f"{API}/attempts/{first['id']}/decisions",
                           json={"question": "Which cap material?", "options": ["PP", "PE"]}, headers=H))
    r = _finish(client, first["id"], "done")
    assert r.status_code == 409
    assert r.json()["error"]["message"] == f'Decision {need["id"]} is open: finish with status "waiting".'
    _ok(_finish(client, first["id"], "waiting"))
    assert _after(client, task, first["id"])["state"] == "waiting_for_decision"


def test_a_question_a_stopped_attempt_left_open_still_holds_done_back(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    first = _attempt(client, task, 1)
    need = _ok(client.post(f"{API}/attempts/{first['id']}/decisions", json={"question": "Which cap?"}, headers=H))
    # Stopped before it finished: the question stays open.
    _ok(client.post(f"{API}/attempts/{first['id']}/end", json={"outcome": "cancelled", "cost_usd": 0.1}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/move",
                    json={"lease": task["lease"], "expect": ["running"], "to": "interrupted"}, headers=H))
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "interrupted", "note": "Stopped by you."}, headers=H))
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "running"}, headers=H))
    task = _take(client, run["id"])
    second = _attempt(client, task, 2)
    r = _finish(client, second["id"], "done")
    assert r.status_code == 409 and need["id"] in r.json()["error"]["message"]


def test_deleting_a_portfolio_or_the_data_checks_the_reservation_where_a_run_cannot_slip_in(client, project):
    from prism_lca.errors import PrismError
    from prism_lca.orchestration import router

    pid, _ = _setup(client)
    reservation.acquire("Autumn")
    # Past the request's own check (as a request admitted just before the run took the workspace would be).
    for call in (lambda: router.delete_portfolio(pid), router.remove_data):
        with pytest.raises(PrismError) as refused:
            call()
        assert refused.value.status_code == 423
    assert client.get(f"{API}/portfolios", headers=H).json()["portfolios"]


def test_a_product_waiting_for_a_decision_is_free_once_its_run_has_ended(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    attempt = _attempt(client, task)
    _ok(client.post(f"{API}/attempts/{attempt['id']}/decisions", json={"question": "Which cap?"}, headers=H))
    _ok(_finish(client, attempt["id"], "waiting"))
    _after(client, task, attempt["id"])
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "interrupted", "note": "Stopped by you."}, headers=H))
    # Paused, the run still holds it; cancelled, the waiting task is cancelled with it and the product is free.
    assert client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids[:1]}, headers=H).status_code == 409
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "cancelled"}, headers=H))
    assert _state(client, task["id"]) == "cancelled"
    again = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids[:1]}, headers=H))
    assert again["skipped"] == []
    # The question it left open goes with the product: the new task may not finish the model while it is open.
    with store.reading() as conn:
        owner = conn.execute("SELECT task_id FROM decision_need WHERE question = 'Which cap?'").fetchone()[0]
    assert owner == again["run"]["tasks"][0]["id"] != task["id"]


def test_cancelling_again_cancels_what_the_products_in_hand_left_waiting(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    # Cancelled while its product was being provisioned: the task in hand is left to end ...
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "cancelled"}, headers=H))
    assert _state(client, task["id"]) == "provisioning"
    # ... and it ends waiting, as a worker that may not start any more leaves it.
    assert _ok(client.post(f"{API}/tasks/{task['id']}/move", json={"lease": task["lease"], "expect": ["provisioning"],
                                                                     "to": "interrupted"}, headers=H))["moved"]
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "cancelled"}, headers=H))
    assert _state(client, task["id"]) == "cancelled"


def test_waiting_with_no_question_counts_against_the_limit(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    for n in (1, 2, 3):
        attempt = _attempt(client, task, n)
        _ok(_finish(client, attempt["id"], "waiting"))  # waiting, but no need was raised
        moved = _after(client, task, attempt["id"])
        assert moved["state"] == ("queued" if n < 3 else "needs_attention")
        if n < 3:
            task = _take(client, run["id"])


def test_a_corrected_assumption_keeps_its_id_and_takes_the_new_value(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    attempt = _attempt(client, task)
    target = {"kind": "parameter", "database": "M", "name": "mass"}
    first = _ok(client.post(f"{API}/attempts/{attempt['id']}/assumptions",
                            json={"target": target, "statement": "bottle mass", "value": 30, "basis": "typical"},
                            headers=H))
    _ok(client.post(f"{API}/assumptions/{first['id']}/rendered", headers=H))
    again = _ok(client.post(f"{API}/attempts/{attempt['id']}/assumptions",
                            json={"target": target, "statement": "bottle mass", "value": 40, "basis": "label photo"},
                            headers=H))
    assert again == {"id": first["id"], "state": "pending", "created": False}
    stored = _ok(client.get(f"{API}/tasks/{task['id']}/assumptions", headers=H))["assumptions"]
    assert len(stored) == 1 and stored[0]["body"]["value"] == 40 and stored[0]["body"]["basis"] == "label photo"


def test_a_short_id_already_taken_is_drawn_again(client, project, monkeypatch):
    import uuid
    from types import SimpleNamespace

    from prism_lca.orchestration import worker_notes

    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    attempt = _attempt(client, task)
    taken, free = uuid.UUID(hex="aaaaaa" + "0" * 26), uuid.UUID(hex="bbbbbb" + "0" * 26)
    draws = iter([taken, taken, free])
    monkeypatch.setattr(worker_notes, "uuid", SimpleNamespace(uuid4=lambda: next(draws)))
    body = {"target": {"kind": "parameter", "database": "M", "name": "a"}, "statement": "a", "basis": "b"}
    a = _ok(client.post(f"{API}/attempts/{attempt['id']}/assumptions", json=body, headers=H))
    b = _ok(client.post(f"{API}/attempts/{attempt['id']}/assumptions", json={**body, "statement": "b"}, headers=H))
    assert (a["id"], b["id"]) == ("A-aaaaaa", "A-bbbbbb") and b["created"] is True


def test_a_family_with_no_indicator_ticked_stands_for_all_of_them(client, project):
    pid, ids = _setup(client)
    for name in ("water", "climate"):
        _ok(client.post("/api/v1/lcia/method", json={"family": "Mine", "name": name, "unit": "kg"}, headers=H))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": dict(cur["body"], method_family="Mine", methods=[])},
                    headers=H))
    run = _run(client, pid, ids[:1])
    methods = _ok(client.get(f"{API}/tasks/{run['tasks'][0]['id']}/briefing", headers=H))["profile"]["body"]["methods"]
    assert [m[0] for m in methods] == ["Mine", "Mine"] and len({tuple(m) for m in methods}) == 2


def test_waiting_with_every_need_answered_goes_straight_back_to_the_queue(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    attempt = _attempt(client, task)
    _ok(_finish(client, attempt["id"], "waiting"))  # waiting, but no need was raised
    assert _after(client, task, attempt["id"])["state"] == "queued"


def test_deferred_is_a_result_of_its_own(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    attempt = _attempt(client, task)
    _ok(_finish(client, attempt["id"], "deferred"))
    assert _after(client, task, attempt["id"])["state"] == "finished"
    assert _ok(client.get(f"{API}/tasks/{task['id']}", headers=H))["result"] == "deferred"


def test_a_gate_report_sends_the_task_back_and_take_over_fences_the_worker(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:2])
    task = _take(client, run["id"])
    attempt = _attempt(client, task)
    _finish(client, attempt["id"], "done")
    _after(client, task, attempt["id"])
    moved = _ok(client.post(f"{API}/tasks/{task['id']}/gate-failed",
                            json={"lease": 1, "attempt_id": attempt["id"], "report": {"first": "health: 2 errors"}},
                            headers=H))
    assert moved == {"state": "queued", "moved": True}
    task = _take(client, run["id"])
    assert task["lease"] == 2 and task["note"] == "health: 2 errors"
    _ok(client.post(f"{API}/tasks/{task['id']}/take-over", headers=H))
    # The worker's late write under its old lease lands nowhere.
    late = _ok(client.post(f"{API}/tasks/{task['id']}/move",
                           json={"lease": 2, "expect": ["provisioning"], "to": "running"}, headers=H))
    assert late == {"moved": False}
    assert _state(client, task["id"]) == "taken_over"


def test_a_restart_interrupts_and_only_resume_queues_again(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:2])
    task = _take(client, run["id"])
    _attempt(client, task)
    assert _ok(client.post(f"{API}/runs/sweep", headers=H)) == {"tasks": 2, "runs": 1, "researches": 0}
    run = _ok(client.get(f"{API}/runs/{run['id']}", headers=H))
    assert run["state"] == "interrupted" and {t["state"] for t in run["tasks"]} == {"interrupted"}
    assert _take(client, run["id"]) is None  # nothing starts without resume
    run = _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "running"}, headers=H))
    assert _take(client, run["id"])["lease"] == 2


def test_a_run_says_what_of_its_basis_moved_on_since_it_started(client, project):
    """Resume asks first when the profile or the rules a run builds against changed since it started: every model it
    publishes from then on is outdated. A setting that only steers runs (the budget) is no such change."""
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:2])
    assert _ok(client.get(f"{API}/runs/{run['id']}?tasks=false", headers=H))["moved_on"] == []
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": dict(cur["body"], budget_usd=80)}, headers=H))
    assert _ok(client.get(f"{API}/runs/{run['id']}?tasks=false", headers=H))["moved_on"] == []
    _ok(client.post(f"{API}/portfolios/{pid}/profile",
                    json={"body": dict(cur["body"], boundary="cradle-to-gate"), "confirm": True}, headers=H))
    _ok(client.post(f"{API}/portfolios/{pid}/rules", json={"skills": [], "rules": ["No aerosols"], "confirm": True},
                    headers=H))
    got = _ok(client.get(f"{API}/runs/{run['id']}?tasks=false", headers=H))
    assert got["moved_on"] == ["profile (system boundary)", "fixed rules (R1 added)"]
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "cancelled"}, headers=H))
    assert _ok(client.get(f"{API}/runs/{run['id']}?tasks=false", headers=H))["moved_on"] == []


def test_a_profile_without_products_at_a_time_runs_with_the_profiles_default(client, project):
    """A revision written before the setting existed reads as the profile page's starting value, not as one."""
    from prism_lca.orchestration.profile_format import DEFAULT_CONCURRENCY

    pid, ids = _setup(client)
    run = _run(client, pid, ids[:2])
    with store.writing() as conn:
        rev = conn.execute("SELECT profile_revision_id FROM run WHERE id = ?", (run["id"],)).fetchone()[0]
        body = json.loads(conn.execute("SELECT body FROM profile_revision WHERE id = ?", (rev,)).fetchone()[0])
        body.pop("concurrency")
        conn.execute("UPDATE profile_revision SET body = ? WHERE id = ?", (json.dumps(body), rev))
    got = _ok(client.get(f"{API}/runs/{run['id']}?tasks=false", headers=H))
    assert got["limits"]["workers"] == DEFAULT_CONCURRENCY == 4


def test_while_a_run_holds_the_workspace_others_do_not_change_the_orchestration_data(client, project):
    pid, ids = _setup(client)
    held = reservation.acquire("Autumn")
    r = client.post(f"{API}/portfolios/{pid}", json={"name": "renamed"}, headers=H)
    assert r.status_code == 423 and "Autumn" in r.json()["error"]["message"]
    assert client.post(f"{API}/data/remove", headers=H).status_code == 423
    assert client.get(f"{API}/portfolios", headers=H).status_code == 200
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    assert client.post(f"{API}/portfolios/{pid}", json={"name": "renamed"}, headers=run_h).status_code == 200


def test_a_binding_follows_its_model_and_a_deleted_one_leaves_a_tombstone(client, project):
    pid, ids = _setup(client)
    # Untitled, a run is named after its portfolio: the name a refused edit elsewhere reads.
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids[:1]}, headers=H))["run"]
    assert run["title"] == "Drugstore"
    task = _take(client, run["id"])
    client.post("/api/v1/databases/foreground", json={"name": "Bottle", "birth": "op-b"}, headers=H)
    _ok(client.post(f"{API}/tasks/{task['id']}/bind", json={"lease": 1, "database": "Bottle", "birth": "op-b"},
                    headers=H))
    _ok(client.post("/api/v1/databases/foreground/rename", json={"database": "Bottle", "name": "Bottle 2"}, headers=H))
    binding = _ok(client.get(f"{API}/tasks/{task['id']}/binding", headers=H))["binding"]
    assert binding["database"] == "Bottle 2" and binding["state"] == "incomplete"
    # The product list says which model is the product's, under its name now.
    listed = {p["id"]: p["model"] for p in products(client, pid)}
    assert listed[ids[0]] == {"database": "Bottle 2", "state": "incomplete", "stale_reason": None}
    assert listed[ids[1]] is None
    _ok(client.post("/api/v1/databases/foreground/delete", json={"database": "Bottle 2"}, headers=H))
    assert _ok(client.get(f"{API}/tasks/{task['id']}/binding", headers=H))["binding"]["state"] == "deleted"
    assert {p["id"]: p["model"] for p in products(client, pid)}[ids[0]] is None
    # A new model under the freed name is not the product's.
    client.post("/api/v1/databases/foreground", json={"name": "Bottle 2"}, headers=H)
    assert _ok(client.get(f"{API}/tasks/{task['id']}/binding", headers=H))["binding"]["state"] == "deleted"


def test_an_assumption_is_one_row_per_call_and_deleting_the_portfolio_takes_the_runs(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    attempt = _attempt(client, task)
    body = {"target": {"kind": "parameter", "database": "M", "name": "mass"}, "statement": "250 g net",
            "basis": "label"}
    first = _ok(client.post(f"{API}/attempts/{attempt['id']}/assumptions", json=body, headers=H))
    again = _ok(client.post(f"{API}/attempts/{attempt['id']}/assumptions", json=body, headers=H))
    assert first["created"] and not again["created"] and first["id"] == again["id"]
    assert first["id"].startswith("A-")
    bad = client.post(f"{API}/attempts/{attempt['id']}/assumptions",
                      json={**body, "target": {"kind": "parameter", "database": "M"}}, headers=H)
    assert bad.status_code == 400 and "target.name" in bad.text
    _ok(client.post(f"{API}/assumptions/{first['id']}/rendered", headers=H))
    assert _ok(client.get(f"{API}/tasks/{task['id']}/assumptions", headers=H))["assumptions"][0]["state"] == "rendered"
    assert _ok(client.post(f"{API}/portfolios/{pid}/delete", headers=H)) == {"deleted": True}
    assert client.get(f"{API}/runs/{run['id']}", headers=H).status_code == 404


def test_the_briefing_material_carries_the_frozen_skill_text_as_content(client, project):
    pid, ids = _setup(client)
    skill = _ok(client.post("/api/v1/ai/skills", json={"name": "Packaging", "content": "Always weigh the cap."},
                            headers=H))
    _ok(client.post(f"{API}/portfolios/{pid}/rules", json={"skills": [skill["id"]], "rules": ["Use DE grid"]},
                    headers=H))
    run = _run(client, pid, ids[:1])
    material = _ok(client.get(f"{API}/tasks/{run['tasks'][0]['id']}/briefing", headers=H))
    assert material["rules"]["skills"] == [{"id": skill["id"], "name": "Packaging", "content": "Always weigh the cap."}]
    assert material["rules"]["rules"][0]["text"] == "Use DE grid"
    assert material["product"]["fields"]["name"] and material["previous_attempt"] is None
