"""A product that stopped before any worker began on it goes back to its run's queue on a click
(orchestration/task_retry.py); after an attempt, or once its run has ended, it does not."""
from __future__ import annotations

import pytest
from test_orchestration_auto_release import _run, _start
from test_orchestration_import import API, H
from test_orchestration_pilots import _build, _ok, _take

from prism_lca.engine import reservation
from prism_lca.orchestration import runs, store, task_retry

LOCKED = "The model “Shampoo” could not be copied as this product's start: database is locked"


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _stopped(client, task) -> None:
    """What the worker does when the model cannot be made: no attempt, and a person has to look."""
    assert _ok(client.post(f"{API}/tasks/{task['id']}/move", headers=H, json={
        "lease": task["lease"], "expect": ["provisioning"], "to": "needs_attention", "note": LOCKED}))["moved"]


def _retry(client, task):
    return client.post(f"{API}/tasks/{task['id']}/retry", headers=H)


def _refused(client, task) -> str:
    out = _retry(client, task)
    assert out.status_code == 409 and out.json()["error"]["code"] == "retry_refused"
    return out.json()["error"]["message"]


def test_it_is_taken_again_by_the_run_that_works(client, project):
    _, _, run_id = _start(client, family="Shampoo", pilot_release="manual")
    task = _take(client, run_id)
    _stopped(client, task)
    out = _ok(_retry(client, task))
    assert (out["state"], out["note"], out["attempts"]) == ("queued", None, 0)
    again = _take(client, run_id)
    assert again["id"] == task["id"] and again["lease"] > task["lease"]
    # Only once: it is in a worker's hands now.
    assert "wait for a person's look" in _refused(client, task)
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM event WHERE task_id = ? AND kind = 'tried_again'",
                            (task["id"],)).fetchone()[0] == 1


def test_a_paused_run_takes_it_with_its_resume(client, project):
    _, _, run_id = _start(client, family="Shampoo", pilot_release="manual")
    task = _take(client, run_id)
    _stopped(client, task)
    runs.set_run_state(run_id, "interrupted", "Paused by you.", "user")
    assert _ok(_retry(client, task))["state"] == "interrupted" and _run(client, run_id)["state"] == "interrupted"
    runs.set_run_state(run_id, "running")
    assert _take(client, run_id)["id"] == task["id"]


def test_a_run_waiting_for_its_pilots_release_offers_resume_again(client, project):
    _, _, run_id = _start(client, family="Shampoo", pilot_release="manual")
    task = _take(client, run_id)
    _stopped(client, task)
    assert _take(client, run_id) is None
    assert _run(client, run_id)["waiting_for_release"] is True
    _ok(_retry(client, task))
    run = _run(client, run_id)
    assert (run["waiting_for_release"], run["pause_rule"], run["note"]) == (False, "user", task_retry.WAITS)
    runs.set_run_state(run_id, "running")
    assert _take(client, run_id)["id"] == task["id"]


def _plan(client, task, birth: str) -> dict:
    return _ok(client.post(f"{API}/tasks/{task['id']}/operations", headers=H, json={
        "kind": "provision", "target": {"name": "Shampoo", "birth": birth}}))


def test_the_step_that_makes_its_model_is_taken_up_under_its_old_birth_id(client, project):
    """So the next try finds what a copy cut off has left, instead of making another beside it."""
    _, _, run_id = _start(client, family="Shampoo", pilot_release="manual")
    task = _take(client, run_id)
    step = _plan(client, task, "orc-first")
    _ok(client.post(f"{API}/operations/{step['id']}/close", headers=H, json={"state": "conflict", "note": LOCKED}))
    _stopped(client, task)
    _ok(_retry(client, task))
    again = _plan(client, _take(client, run_id), "orc-second")
    assert (again["id"], again["target"]["birth"], again["resumed"]) == (step["id"], "orc-first", True)


def test_a_model_deleted_before_its_first_attempt_is_built_anew(client, project):
    _, _, run_id = _start(client, family="Shampoo", pilot_release="manual")
    task = _take(client, run_id)
    _plan(client, task, "orc-first")
    _ok(client.post("/api/v1/databases/foreground", json={"name": "Shampoo", "birth": "orc-first"}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/bind", headers=H, json={
        "lease": task["lease"], "database": "Shampoo", "birth": "orc-first"}))
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'deleted' WHERE task_id = ?", (task["id"],))
    _stopped(client, task)
    _ok(_retry(client, task))
    task = _take(client, run_id)
    assert _ok(client.get(f"{API}/tasks/{task['id']}/binding", headers=H))["binding"] is None
    again = _plan(client, task, "orc-second")
    assert (again["target"]["birth"], again["resumed"]) == ("orc-second", False)


def test_not_after_an_attempt_nor_in_a_run_that_has_ended(client, project):
    _, _, run_id = _start(client, family="Shampoo", pilot_release="manual")
    task = _take(client, run_id)
    _build(client, task)
    with store.writing() as conn:
        conn.execute("UPDATE task SET state = 'needs_attention' WHERE id = ?", (task["id"],))
    assert "already tried it" in _refused(client, task)
    with store.writing() as conn:
        conn.execute("UPDATE task SET attempts = 0 WHERE id = ?", (task["id"],))
        conn.execute("UPDATE run SET state = 'done' WHERE id = ?", (run_id,))
    assert "build it in a new run" in _refused(client, task)
    with store.writing() as conn:
        conn.execute("UPDATE run SET state = 'running', kind = 'maintenance' WHERE id = ?", (run_id,))
    assert "work order" in _refused(client, task)
    assert client.post(f"{API}/tasks/t-none/retry", headers=H).status_code == 404
