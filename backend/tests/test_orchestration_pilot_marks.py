"""Which models are marked as their family's pilot (orchestration/pilot_marks.py), on the Products, Results and Review
queue tabs alike: the role of the task that built the model as it is today, whatever ran over it since."""
from __future__ import annotations

import pytest
from test_orchestration_import import API, H, products
from test_orchestration_pilots import _build, _ok, _setup, _take
from test_orchestration_work_orders import _order

from prism_lca.engine import reservation
from prism_lca.engine._store import now_iso
from prism_lca.orchestration import store

SHAMPOOS = ["Shampoo Mild", "Shampoo Kids", "Shampoo Repair", "Shampoo Family"]


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _run(client, pid, ids, title="First run") -> str:
    return _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids, "title": title},
                           headers=H))["run"]["id"]


def _shampoos(client) -> tuple[str, dict[str, str], str, str]:
    """A run over the shampoos with its one pilot built and released, and one follower built: portfolio, ids by
    name, the pilot, the follower."""
    pid, by_name = _setup(client, pilots_per_family=1)
    run_id = _run(client, pid, [by_name[n] for n in SHAMPOOS])
    task = _take(client, run_id)
    pilot = task["product_name"]
    _build(client, task)
    assert _take(client, run_id) is None  # the wave waits for the release
    _ok(client.post(f"{API}/runs/{run_id}/release", json={}, headers=H))
    task = _take(client, run_id)
    _build(client, task)
    _ok(client.post(f"{API}/runs/{run_id}/state", json={"to": "cancelled"}, headers=H))
    return pid, by_name, pilot, task["product_name"]


def _marked(client, pid) -> dict[str, dict]:
    """The marked products by name; the three tabs and the filter must agree."""
    listed = {p["name"]: p["pilot"] for p in products(client, pid) if p["pilot"]}
    assert {p["name"] for p in products(client, pid, pilots=True)} == set(listed)
    rows = _ok(client.get(f"{API}/portfolios/{pid}/results", headers=H))["rows"]
    assert {r["name"]: r["pilot"] for r in rows if r["pilot"]} == listed
    groups = _ok(client.get(f"{API}/portfolios/{pid}/review", headers=H))["groups"]
    for item in (i for g in groups.values() for i in g):
        assert item["pilot"] == listed.get(item["name"])
    return listed


def _stale(product_id: str) -> None:
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'stale', stale_reason = 'x' WHERE product_id = ?", (product_id,))


def _take_up(client, task, headers=H) -> None:
    """A later task takes the product's model up again: bound to it, not yet worked on."""
    with store.reading() as conn:
        b = conn.execute("SELECT database, birth FROM binding WHERE product_id = ? AND state != 'deleted'",
                         (task["product_id"],)).fetchone()
    _ok(client.post(f"{API}/tasks/{task['id']}/bind",
                    json={"lease": task["lease"], "database": b["database"], "birth": b["birth"]}, headers=headers))


def _attempt(client, task, headers=H) -> str:
    return _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                    json={"lease": task["lease"], "turn_id": f"t-{task['id'][:12]}", "chat_id": "c"}, headers=headers))["id"]


def _request(client, attempt: str) -> None:
    """The attempt's first request to its model: from now on it works on what it was given."""
    _ok(client.post(f"{API}/attempts/{attempt}/ledger",
                    json={"request_id": f"q-{attempt}", "leg": "main", "model": "m", "cost_usd": 0}, headers=H))


def test_the_pilot_is_marked_with_its_family_run_and_reason_its_follower_and_the_unbuilt_are_not(client, project):
    pid, by_name, pilot, follower = _shampoos(client)
    marked = _marked(client, pid)
    assert set(marked) == {pilot} and follower != pilot
    assert marked[pilot]["family"] == "Shampoo" and marked[pilot]["run"] == "First run"
    assert marked[pilot]["why"].endswith(".")
    # "Select all matching" checks the same products, and the filter joins the others.
    ids = _ok(client.get(f"{API}/portfolios/{pid}/products", params={"pilots": True, "ids_only": True}, headers=H))
    assert ids == {"total": 1, "ids": [by_name[pilot]]}
    assert products(client, pid, pilots=True, q="hand soap") == []
    # Moved to another family since, it is still the pilot of the one it was built for.
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": [by_name[pilot]], "family": "Hand soap", "state": "confirmed"}, headers=H))
    assert _marked(client, pid)[pilot]["family"] == "Shampoo"


def test_a_run_without_roles_and_a_product_without_a_family_mark_nothing(client, project):
    pid, by_name, pilot, _ = _shampoos(client)
    with store.writing() as conn:
        conn.execute("UPDATE task SET family_key = NULL WHERE product_id = ?", (by_name[pilot],))
    assert _marked(client, pid) == {}
    with store.writing() as conn:
        conn.execute("UPDATE task SET role = NULL, plan = NULL, family_key = 'Shampoo'")
    assert _marked(client, pid) == {}


def test_a_later_run_moves_the_mark_once_it_works_on_the_model(client, project):
    pid, by_name, pilot, follower = _shampoos(client)
    _stale(by_name[pilot])
    _stale(by_name[follower])
    second = _run(client, pid, [by_name[pilot], by_name[follower]], "Second run")
    with store.writing() as conn:  # this run has the other product as the family's pilot
        conn.execute("UPDATE task SET role = CASE product_id WHEN ? THEN 'pilot' ELSE 'follower' END, "
                     "family_key = 'Shampoo' WHERE run_id = ?", (by_name[follower], second))
    tasks = [_take(client, second), _take(client, second)]
    for task in tasks:
        _take_up(client, task)
    attempts = [_attempt(client, task) for task in tasks]
    # Taken up, but stopped before the first request: the model is the first run's still.
    assert set(_marked(client, pid)) == {pilot}
    for attempt in attempts:
        _request(client, attempt)
    marked = _marked(client, pid)
    assert set(marked) == {follower} and marked[follower]["run"] == "Second run"


def test_a_build_undone_by_a_restore_moves_no_mark_also_once_the_model_is_taken_up_again(client, project):
    pid, by_name, pilot, _ = _shampoos(client)
    _stale(by_name[pilot])
    second = _run(client, pid, [by_name[pilot]], "Second run")
    task = _take(client, second)
    assert task["role"] == "follower"  # its family is released
    with store.writing() as conn:
        first, binding = conn.execute("SELECT task_id, id FROM binding WHERE product_id = ?",
                                      (by_name[pilot],)).fetchone()
    before = now_iso()
    _take_up(client, task)
    _request(client, _attempt(client, task))
    assert _marked(client, pid) == {}
    with store.writing() as conn:  # restored from a backup taken before the second run (maintenance.py)
        conn.execute("INSERT INTO backup (id, kind, task_id, binding_id, model, birth, content, sha256, binding, results, "
                     "assumptions, knowledge, created_at, restored_at) VALUES ('k', 'before_task', ?, ?, 'm', 'b', 'c', "
                     "'s', '{}', '[]', '[]', '[]', ?, ?)", (first, binding, before, now_iso()))
        conn.execute("UPDATE binding SET task_id = ? WHERE id = ?", (first, binding))
    assert set(_marked(client, pid)) == {pilot}
    _take_up(client, task)  # bound once more, nothing done to it since the restore
    assert set(_marked(client, pid)) == {pilot}


def test_a_maintained_model_keeps_the_mark_and_a_deleted_one_loses_it(client, project):
    pid, by_name, pilot, follower = _shampoos(client)
    before = _marked(client, pid)
    for name in (pilot, follower):
        order = _order(client, pid, selection=f'product.name = "{name}"')
        _ok(client.post(f"{API}/work-orders/{order['id']}", json={
            "clear_plan": True, "ambiguous": "agent", "intent": "Use recycled PET for the bottle."}, headers=H))
        _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
        held = reservation.acquire("Work order")
        run_h = {**H, "X-Prism-Reservation": held["token"]}
        started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
        task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
        assert task["strategy"] == "agent"
        _take_up(client, task, run_h)
        attempt = _attempt(client, task, run_h)
        _ok(client.post(f"{API}/attempts/{attempt}/ledger", headers=run_h,
                        json={"request_id": f"q-{attempt}", "leg": "main", "model": "m", "cost_usd": 0}))
        with store.reading() as conn:
            assert conn.execute("SELECT task_id FROM binding WHERE product_id = ?",
                                (by_name[name],)).fetchone()[0] == task["id"]
        assert _marked(client, pid) == before
        _ok(client.post(f"{API}/runs/{started['run_id']}/state", json={"to": "cancelled"}, headers=run_h))
        reservation.release(held["token"])
    _ok(client.post("/api/v1/databases/foreground/delete", json={"database": f"{pilot} model"}, headers=H))
    assert _marked(client, pid) == {}
