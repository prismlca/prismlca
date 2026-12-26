"""A pilot sent back before its family is released (orchestration/pilot_revision.py): the same task works on the same
model again, what the person asked and which entries changed reach its worker, and the family waits until it is done.
"""
from __future__ import annotations

import json

import pytest
from test_orchestration_auto_release import _run, _start
from test_orchestration_import import API, H
from test_orchestration_pilots import _build, _ok, _take
from test_orchestration_review import _publish

from prism_lca.engine import reservation
from prism_lca.orchestration import runs, store

ENTRY = {"topic": "Bottle material", "statement": "HDPE.", "basis": "Labels.", "estimated": False}


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _decide(client, run_id, *decisions):
    return client.post(f"{API}/runs/{run_id}/release", headers=H, json={"decisions": list(decisions)})


def _revise(client, run_id, task, note="The bottle is PET.", family="Shampoo"):
    return _decide(client, run_id, {"family": family, "revise": [{"task_id": task["id"], "note": note}]})


def _row(table, id_) -> dict:
    with store.reading() as conn:
        return dict(conn.execute(f"SELECT * FROM {table} WHERE id = ?", (id_,)).fetchone())


def _binding(task) -> dict:
    return _row("binding", _row("task", task["id"])["binding_id"])


def _wave(client, **profile):
    """A run of one family whose pilot is built and waits for its release."""
    pid, _, run_id = _start(client, family="Shampoo", **{"pilot_release": "manual", **profile})
    task = _take(client, run_id)
    _build(client, task, knowledge=ENTRY)
    assert _take(client, run_id) is None
    return pid, run_id, task


def _knowledge(client, pid) -> dict:
    return _ok(client.get(f"{API}/portfolios/{pid}/knowledge", headers=H))["entries"][0]


def _attempt(client, task) -> str:
    return _ok(client.post(f"{API}/tasks/{task['id']}/attempts", headers=H, json={
        "lease": task["lease"], "turn_id": f"t-{task['id'][:8]}-{task['lease']}", "chat_id": "c"}))["id"]


def _finish(client, attempt, *answers, **more):
    return client.post(f"{API}/attempts/{attempt}/finish", headers=H, json={
        "status": "done", "summary": "revised", "self_score": 80, "self_reason": "ok", "knowledge": list(answers), **more})


def _publish_revision(client, task, attempt) -> dict:
    _ok(client.post(f"{API}/attempts/{attempt}/end", json={"outcome": "answered", "cost_usd": 0.1}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/after-turn", headers=H,
                    json={"lease": task["lease"], "attempt_id": attempt}))
    return _publish(client, task, attempt, None)


def _summary(client, run_id) -> dict:
    return _ok(client.get(f"{API}/runs/{run_id}/pilots", headers=H))["families"][0]


def test_a_note_sends_the_pilot_back_and_the_family_waits_until_it_is_revised(client, project):
    _, run_id, task = _wave(client)
    model = _binding(task)["database"]
    assert _summary(client, run_id)["pilots"][0]["revise"] == {"refused": None, "outdated": False, "open": False,
                                                                     "revisions": []}
    out = _ok(_revise(client, run_id, task))
    assert out["sent_back"] == [task["id"]] and out["state"] == "running" and out["phase"] == "pilots"
    assert _binding(task)["state"] == "stale" and "The bottle is PET." in _binding(task)["stale_reason"]
    # While it is revised the family is decided neither way, and nothing of it is copied.
    again = _decide(client, run_id, {"family": "Shampoo", "release": True})
    assert again.status_code == 409 and again.json()["error"]["code"] == "run_pilots_open"

    back = _take(client, run_id)
    assert back["id"] == task["id"] and _take(client, run_id) is None
    brief = _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))
    assert brief["outdated"] is None
    assert brief["revision"] == {"note": "The bottle is PET.", "after": 1, "spent": pytest.approx(0.4),
                                 "entries": [], "complete": True}
    attempt = _attempt(client, back)
    _ok(_finish(client, attempt))
    _publish_revision(client, back, attempt)
    assert _binding(task)["state"] == "needs_review" and _binding(task)["database"] == model
    assert _take(client, run_id) is None
    pilot = _summary(client, run_id)["pilots"][0]
    assert [r["note"] for r in pilot["revise"]["revisions"]] == ["The bottle is PET."]
    # What the revision cost is spent, but says nothing about what a follower costs.
    assert (pilot["cost_usd"], pilot["built_cost_usd"]) == (pytest.approx(0.5), pytest.approx(0.4))
    _ok(_decide(client, run_id, {"family": "Shampoo", "release": True}))
    assert _take(client, run_id)["role"] == "follower"


def test_a_revision_needs_a_note_unless_an_entry_changed_and_is_no_release_at_once(client, project):
    pid, run_id, task = _wave(client)
    empty = _revise(client, run_id, task, note="  ")
    assert empty.status_code == 400 and empty.json()["error"]["code"] == "revise_note_missing"
    both = _decide(client, run_id, {"family": "Shampoo", "release": True,
                                    "revise": [{"task_id": task["id"], "note": "x"}]})
    assert both.status_code == 400
    assert _decide(client, run_id, {"family": "Shampoo", "revise": []}).status_code == 400
    other = _decide(client, run_id, {"family": "Shampoo", "revise": [{"task_id": "t-none", "note": "x"}]})
    assert other.status_code == 400
    assert _run(client, run_id)["pause_rule"] == "pilots" and _binding(task)["state"] == "needs_review"

    entry = _knowledge(client, pid)
    _ok(client.post(f"{API}/knowledge/{entry['id']}/withdraw", headers=H, json={"version": entry["version"], "reason": "Wrong label."}))
    assert _summary(client, run_id)["pilots"][0]["revise"]["outdated"] is True
    _ok(_revise(client, run_id, task, note=""))
    back = _take(client, run_id)
    (told,) = _ok(client.get(f"{API}/tasks/{back['id']}/briefing", headers=H))["revision"]["entries"]
    assert (told["id"], told["used"], told["was"], told["withdrawn"]) == (entry["id"], 1, "HDPE.", "Wrong label.")


def test_the_worker_answers_each_changed_entry_and_only_not_applicable_takes_the_use_back(client, project):
    pid, run_id, task = _wave(client)
    entry = _knowledge(client, pid)
    _ok(client.post(f"{API}/knowledge/{entry['id']}/withdraw", headers=H, json={"version": entry["version"], "reason": "Wrong label."}))
    _ok(_revise(client, run_id, task, note=""))
    back = _take(client, run_id)
    attempt = _attempt(client, back)
    silent = _finish(client, attempt)
    assert silent.status_code in (400, 409) and entry["id"] in silent.json()["error"]["message"]
    answer = {"id": entry["id"], "version": 1, "reason": "The bottle now rests on the product data."}
    unbacked = _finish(client, attempt, {**answer, "result": "applied"})
    assert unbacked.status_code in (400, 409)
    _ok(_finish(client, attempt, {**answer, "result": "not_applicable"}))
    assert _publish_revision(client, back, attempt)["binding_state"] == "needs_review"
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM knowledge_use WHERE binding_id = ?",
                            (_binding(task)["id"],)).fetchone()[0] == 0


def test_an_unclear_answer_leaves_the_model_outdated(client, project):
    pid, run_id, task = _wave(client)
    entry = _knowledge(client, pid)
    _ok(client.post(f"{API}/knowledge/{entry['id']}/withdraw", headers=H, json={"version": entry["version"], "reason": "Wrong label."}))
    _ok(_revise(client, run_id, task, note=""))
    back = _take(client, run_id)
    attempt = _attempt(client, back)
    _ok(_finish(client, attempt, {"id": entry["id"], "version": 1, "result": "unclear", "reason": "No other source."}))
    out = _publish_revision(client, back, attempt)
    assert out["binding_state"] == "stale" and out["changed"] == [f"knowledge {entry['id']}"]


def test_attempts_count_from_the_revision(client, project):
    _, run_id, task = _wave(client)
    with store.writing() as conn:
        for n in range(2, runs.MAX_ATTEMPTS + 1):
            conn.execute("INSERT INTO attempt (id, task_id, n, turn_id, state, outcome, started_at) VALUES "
                         "(?, ?, ?, ?, 'ended', 'answered', 'x')", (f"at-{n}", task["id"], n, f"turn-{n}"))
        conn.execute("UPDATE task SET attempts = ? WHERE id = ?", (runs.MAX_ATTEMPTS, task["id"]))
        assert runs._tries(conn, task["id"]) == runs.MAX_ATTEMPTS
    _ok(_revise(client, run_id, task))
    with store.reading() as conn:
        assert runs._tries(conn, task["id"]) == 0


def test_a_run_that_releases_itself_waits_for_a_person_after_a_note_but_not_after_a_refresh(client, project):
    # A pilot a person sent back with a note: its family waits though everything passed.
    pid, _, run_id = _start(client, family="Shampoo")
    task = _take(client, run_id)
    _build(client, task, knowledge=ENTRY)
    entry = _knowledge(client, pid)
    _ok(client.post(f"{API}/knowledge/{entry['id']}/withdraw", headers=H, json={"version": entry["version"], "reason": "Wrong label."}))
    assert _take(client, run_id) is None  # outdated: held
    _ok(_revise(client, run_id, task, note="Use PET."))
    back = _take(client, run_id)
    attempt = _attempt(client, back)
    answer = {"id": entry["id"], "version": 1, "result": "not_applicable", "reason": "PET now."}
    _ok(_finish(client, attempt, answer))
    _publish_revision(client, back, attempt)
    assert _take(client, run_id) is None
    family = _summary(client, run_id)
    assert family["standing"] == "held" and "you sent it back" in family["reasons"][0]["why"]


def test_a_refresh_without_a_note_lets_an_automatic_run_go_on(client, project):
    pid, _, run_id = _start(client, family="Shampoo")
    task = _take(client, run_id)
    _build(client, task, knowledge=ENTRY)
    entry = _knowledge(client, pid)
    _ok(client.post(f"{API}/knowledge/{entry['id']}/withdraw", headers=H, json={"version": entry["version"], "reason": "Wrong label."}))
    assert _take(client, run_id) is None
    _ok(_revise(client, run_id, task, note=""))
    back = _take(client, run_id)
    attempt = _attempt(client, back)
    _ok(_finish(client, attempt, {"id": entry["id"], "version": 1, "result": "not_applicable", "reason": "Gone."}))
    _publish_revision(client, back, attempt)
    assert _take(client, run_id)["role"] == "follower"


def test_cancelling_before_the_revision_began_gives_the_model_back(client, project):
    _, run_id, task = _wave(client)
    _ok(_revise(client, run_id, task))
    _ok(client.post(f"{API}/runs/{run_id}/state", json={"to": "cancelled"}, headers=H))
    assert (_binding(task)["state"], _binding(task)["stale_reason"]) == ("needs_review", None)
    row = _row("task", task["id"])
    assert (row["state"], row["result"], json.loads(row["plan"])["revisions"]) == ("finished", "done", [])


def test_cancelling_after_it_began_leaves_the_model_outdated_with_the_note(client, project):
    _, run_id, task = _wave(client)
    _ok(_revise(client, run_id, task))
    back = _take(client, run_id)
    attempt = _attempt(client, back)
    _ok(client.post(f"{API}/attempts/{attempt}/end", json={"outcome": "aborted", "cost_usd": 0.1}, headers=H))
    with store.writing() as conn:
        conn.execute("UPDATE task SET state = 'interrupted' WHERE id = ?", (task["id"],))
    _ok(client.post(f"{API}/runs/{run_id}/state", json={"to": "cancelled"}, headers=H))
    assert _row("task", task["id"])["state"] == "cancelled"
    assert _binding(task)["state"] == "stale" and "The bottle is PET." in _binding(task)["stale_reason"]


def test_a_pilot_is_not_sent_back_when_the_run_would_build_on_an_earlier_state(client, project):
    pid, run_id, task = _wave(client)
    cur = _ok(client.get(f"{API}/portfolios/{pid}/profile", headers=H))
    body = dict(cur["body"], allowed_sources=["product data"])
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": body, "confirm": True}, headers=H))
    why = _summary(client, run_id)["pilots"][0]["revise"]["refused"]
    assert why and "profile" in why
    refused = _revise(client, run_id, task)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "revise_refused"


def test_pilots_of_a_family_sent_back_together_are_revised_one_after_another(client, project):
    _, _, run_id = _start(client, family="Shampoo", pilots_per_family=2, pilot_release="manual")
    first = _take(client, run_id)
    _build(client, first)
    second = _take(client, run_id)
    _build(client, second)
    assert _take(client, run_id) is None
    _ok(_decide(client, run_id, {"family": "Shampoo", "revise": [
        {"task_id": second["id"], "note": "b"}, {"task_id": first["id"], "note": "a"}]}))
    assert _take(client, run_id)["id"] == first["id"] and _take(client, run_id) is None


def test_a_model_edited_before_its_revision_began_is_not_given_back_as_reviewed(client, project):
    _, run_id, task = _wave(client)
    _ok(_revise(client, run_id, task))
    _ok(client.post("/api/v1/model/activities", headers=H,
                    json={"database": _binding(task)["database"], "name": "Bottle", "unit": "kilogram"}))
    _ok(client.post(f"{API}/runs/{run_id}/state", json={"to": "cancelled"}, headers=H))
    row = _binding(task)
    assert row["state"] == "stale" and row["stale_reason"].startswith("Changed outside a run: ")


def test_an_entry_applied_by_an_earlier_attempt_and_then_left_unclear_keeps_the_model_outdated(client, project):
    pid, run_id, task = _wave(client)
    entry = _knowledge(client, pid)
    _ok(client.post(f"{API}/knowledge/{entry['id']}/withdraw", headers=H, json={"version": entry["version"], "reason": "Wrong label."}))
    _ok(_revise(client, run_id, task, note=""))
    back = _take(client, run_id)
    attempt = _attempt(client, back)
    _ok(_finish(client, attempt, {"id": entry["id"], "version": 1, "result": "unclear", "reason": "Not settled."}))
    # As after an apply at the present version by an attempt whose checks failed.
    with store.writing() as conn:
        conn.execute("UPDATE knowledge SET state = 'active' WHERE id = ?", (entry["id"],))
        conn.execute("UPDATE knowledge_use SET version = (SELECT version FROM knowledge WHERE id = ?) "
                     "WHERE knowledge_id = ?", (entry["id"], entry["id"]))
    out = _publish_revision(client, back, attempt)
    assert out["binding_state"] == "stale" and entry["id"] in out["changed"][0]
