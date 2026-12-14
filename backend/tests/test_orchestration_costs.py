"""What a run costs and why it pauses (orchestration/ledger.py, run_health.py, runs.py): every provider request
is booked while its attempt works, once; the attempt's end adds only what the ledger lacks; an attempt the
provider cut off does not count against the worker; and the run's records say when a rule wants it paused.
"""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H, portfolio, products, run_import, xlsx
from test_orchestration_runs import _after, _attempt, _finish, _ok, _run, _setup, _state, _take

from prism_lca.engine import reservation
from prism_lca.orchestration import store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _book(client, attempt_id, request_id, cost, leg="main"):
    return _ok(client.post(f"{API}/attempts/{attempt_id}/ledger",
                           json={"request_id": request_id, "leg": leg, "model": "m", "cost_usd": cost, "prompt": 10},
                           headers=H))


def _run_of(client, run_id) -> dict:
    return _ok(client.get(f"{API}/runs/{run_id}", headers=H))


def test_a_request_is_booked_live_and_once(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    attempt = _attempt(client, task)
    assert _book(client, attempt["id"], "req-1", 0.30) == {"booked": True, "spent_usd": pytest.approx(0.30)}
    # The same report again (a retried booking) is one row and one cost.
    assert _book(client, attempt["id"], "req-1", 0.30)["booked"] is False
    _book(client, attempt["id"], "req-2", 0.20, leg="research")
    live = _run_of(client, run["id"])
    assert live["spent_usd"] == pytest.approx(0.50) and live["tasks"][0]["cost_usd"] == pytest.approx(0.50)
    # The attempt's own total says 0.65: only the 0.15 the ledger does not hold is added at its end.
    _ok(client.post(f"{API}/attempts/{attempt['id']}/end", json={"outcome": "answered", "cost_usd": 0.65}, headers=H))
    assert _run_of(client, run["id"])["spent_usd"] == pytest.approx(0.65)
    # A row arriving after the end is kept, not counted again.
    assert _book(client, attempt["id"], "req-late", 0.40)["spent_usd"] == pytest.approx(0.65)
    legs = {leg["leg"]: leg for leg in _ok(client.get(f"{API}/runs/{run['id']}/health", headers=H))["legs"]}
    assert legs["research"]["cost_usd"] == pytest.approx(0.20) and legs["main"]["requests"] == 2


def test_an_attempt_a_restart_cut_off_ends_with_what_its_requests_booked(client, project):
    """After a crash the attempt reads interrupted, with the cost its requests booked — not 0 beside a task and a
    run that hold it — and nothing is counted twice."""
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    attempt = _attempt(client, task)
    _book(client, attempt["id"], "req-1", 0.04)
    _book(client, attempt["id"], "req-2", 0.02)
    _ok(client.post(f"{API}/runs/sweep", headers=H))
    (cut,) = _ok(client.get(f"{API}/tasks/{task['id']}", headers=H))["attempts_list"]
    assert cut["state"] == "interrupted" and cut["cost_usd"] == pytest.approx(0.06)
    after = _run_of(client, run["id"])
    assert after["spent_usd"] == pytest.approx(0.06) and after["tasks"][0]["cost_usd"] == pytest.approx(0.06)


def test_the_run_names_its_limits_and_the_dearest_request_of_the_portfolio(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    assert _run_of(client, run["id"])["limits"] == {"workers": 4, "budget_usd": 50.0, "cap_usd": 4.0,
                                                 "follower_cap_usd": 1.5}
    attempt = _attempt(client, _take(client, run["id"]))
    _book(client, attempt["id"], "r1", 0.12)
    _book(client, attempt["id"], "r2", 0.31)
    later = _run_of(client, run["id"])
    assert later["dearest_request_usd"] == pytest.approx(0.31) and later["ledger_requests"] == 2
    # Read before the next run exists, with the portfolio's runs: what a worker of it would hold back.
    listed = _ok(client.get(f"{API}/portfolios/{pid}/runs", headers=H))
    assert listed["dearest_request_usd"] == pytest.approx(0.31) and listed["runs"][0]["pause_rule"] is None


def test_an_attempt_the_provider_cut_off_does_not_count_against_the_worker(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    task = _take(client, run["id"])
    for n in (1, 2, 3, 4):
        attempt = _attempt(client, task, n)
        _ok(client.post(f"{API}/attempts/{attempt['id']}/end", json={"outcome": "provider", "cost_usd": 0}, headers=H))
        moved = _ok(client.post(f"{API}/tasks/{task['id']}/after-turn",
                                json={"lease": task["lease"], "attempt_id": attempt["id"]}, headers=H))
        assert moved["state"] == "queued"  # four outages, still the worker's first try
        task = _take(client, run["id"])


def test_a_product_stopped_on_its_own_keeps_the_run_waiting_not_done(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:2])
    first, second = _take(client, run["id"]), _take(client, run["id"])
    _ok(client.post(f"{API}/tasks/{first['id']}/move",
                    json={"lease": first["lease"], "expect": ["provisioning"], "to": "interrupted"}, headers=H))
    _ok(client.post(f"{API}/tasks/{second['id']}/move",
                    json={"lease": second["lease"], "expect": ["provisioning"], "to": "finished", "result": "deferred"},
                    headers=H))
    assert _take(client, run["id"]) is None
    after = _run_of(client, run["id"])
    assert after["state"] == "interrupted" and after["pause_rule"] == "user" and "waits for Resume" in after["note"]


def test_a_pause_says_why_a_restart_says_restart_and_resume_clears_it(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:1])
    paused = _ok(client.post(f"{API}/runs/{run['id']}/state",
                             json={"to": "interrupted", "note": "The budget is spent.", "rule": "budget"}, headers=H))
    assert paused["state"] == "interrupted" and _run_of(client, run["id"])["pause_rule"] == "budget"
    bad = client.post(f"{API}/runs/{run['id']}/state", json={"to": "interrupted", "rule": "whim"}, headers=H)
    assert bad.status_code == 400
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "running"}, headers=H))
    assert _run_of(client, run["id"])["pause_rule"] is None
    _ok(client.post(f"{API}/runs/sweep", headers=H))
    assert _run_of(client, run["id"])["pause_rule"] == "restart"


def _gate_fail(client, run_id, message="health: 2 errors"):
    task = _take(client, run_id)
    attempt = _attempt(client, task, task["attempts"] + 1)
    _finish(client, attempt["id"], "done")
    _after(client, task, attempt["id"])
    report = {"passed": False, "first": message, "gates": [{"gate": "health", "ok": False, "detail": message}]}
    _ok(client.post(f"{API}/tasks/{task['id']}/gate-failed",
                    json={"lease": task["lease"], "attempt_id": attempt["id"], "report": report}, headers=H))
    return task


def test_five_equal_gate_failures_in_a_row_pause_and_a_resume_starts_the_count_again(client, project):
    pid, ids = _setup(client)
    run = _run(client, pid, ids[:3])
    for _ in range(4):
        _gate_fail(client, run["id"])
    health = _ok(client.get(f"{API}/runs/{run['id']}/health", headers=H))
    assert health["pause"] is None and health["gate_failures"][0]["times"] == 4
    _gate_fail(client, run["id"])
    pause = _ok(client.get(f"{API}/runs/{run['id']}/health", headers=H))["pause"]
    assert pause["rule"] == "same_gate" and "health: 2 errors" in pause["note"]
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "interrupted", "rule": "same_gate"}, headers=H))
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "running"}, headers=H))
    assert _ok(client.get(f"{API}/runs/{run['id']}/health", headers=H))["pause"] is None


def test_more_than_three_red_of_a_familys_first_ten_pause_until_a_person_resumes(client, project):
    pid = portfolio(client)
    rows = [[f"S-{n}", f"Shampoo {n}", "Kleen", "Personal care > Hair care", 250, 2.99] for n in range(5)]
    run_import(client, pid, xlsx(rows))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": dict(cur["body"], background={"database": ""})},
                    headers=H))
    run = _run(client, pid, [p["id"] for p in products(client, pid)])
    with store.writing() as conn:
        conn.execute("UPDATE product SET family_key = 'Shampoo'")
        tasks = [r["id"] for r in conn.execute("SELECT id FROM task WHERE run_id = ? ORDER BY sort", (run["id"],))]
        conn.execute(f"UPDATE task SET state = 'needs_attention' WHERE id IN ({','.join('?' * 3)})", tuple(tasks[:3]))
        conn.execute("UPDATE task SET state = 'finished' WHERE id = ?", (tasks[3],))
    assert _ok(client.get(f"{API}/runs/{run['id']}/health", headers=H))["pause"] is None  # three are not more than three
    with store.writing() as conn:
        conn.execute("UPDATE task SET state = 'failed' WHERE id = ?", (tasks[4],))
    pause = _ok(client.get(f"{API}/runs/{run['id']}/health", headers=H))["pause"]
    assert pause["rule"] == "family_red" and "Shampoo" in pause["note"] and pause["note"].startswith("4 of the first 5")
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "interrupted", "rule": "family_red"}, headers=H))
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "running"}, headers=H))
    assert _ok(client.get(f"{API}/runs/{run['id']}/health", headers=H))["pause"] is None  # seen, not again
    assert _state(client, tasks[0]) == "needs_attention"


def test_a_family_counts_what_the_run_builds_for_it_though_products_moved_to_another_since(client, project):
    """The family is the one the run was planned with: a reclassification during the run neither splits a family's
    red products nor counts them for another."""
    pid = portfolio(client)
    rows = [[f"S-{n}", f"Shampoo {n}", "Kleen", "Personal care > Hair care", 250, 2.99] for n in range(5)]
    run_import(client, pid, xlsx(rows))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": dict(cur["body"], background={"database": ""})},
                    headers=H))
    ids = [p["id"] for p in products(client, pid)]
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": ids, "family": "Shampoo", "state": "confirmed"}, headers=H))
    run = _run(client, pid, ids)
    with store.writing() as conn:
        tasks = conn.execute("SELECT id, product_id FROM task WHERE run_id = ? ORDER BY sort", (run["id"],)).fetchall()
        conn.execute(f"UPDATE task SET state = 'needs_attention' WHERE id IN ({','.join('?' * 4)})",
                     tuple(t["id"] for t in tasks[:4]))
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": [t["product_id"] for t in tasks[:2]], "family": "Conditioner",
                          "state": "confirmed"}, headers=H))
    pause = _ok(client.get(f"{API}/runs/{run['id']}/health", headers=H))["pause"]
    assert pause and pause["key"] == "family_red:Shampoo" and pause["note"].startswith("4 of the first 4")
