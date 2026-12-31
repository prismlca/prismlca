"""What a batch model brings along from before its worker's chat (orchestration/model_past.py): the datasets its earlier
builders opened, also through a copy and after their transcripts are gone, and the settings it was built under. And a
work order's worker hears which knowledge entries its model is outdated for, and may answer that one does not concern it."""
from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager

import pytest
from test_orchestration_import import API, H
from test_orchestration_maintenance_edited import _agent_order, _task, _told
from test_orchestration_outdated import _ok
from test_orchestration_work_orders import _setup

from prism_lca.engine import chat_transcripts, reservation
from prism_lca.orchestration import model_past, schema, store

STEEL = {"database": "ei", "code": "steel"}
GLASS = {"database": "ei", "code": "glass"}


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


@pytest.fixture
def base(monkeypatch):
    """A workspace's tables alone, without the rows a run would need around an attempt."""
    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    schema.migrate(conn)

    @contextmanager
    def reading():
        yield conn

    monkeypatch.setattr(store, "reading", reading)
    transcripts: dict = {}
    monkeypatch.setattr(chat_transcripts, "load", transcripts.get)
    return conn, transcripts


def _binding(conn, bid, cloned_from=None, copied_at="2026-01-05"):
    conn.execute("INSERT INTO binding (id, product_id, database, birth, state, product_revision_id, updated_at, cloned_from) "
                 "VALUES (?, ?, ?, ?, 'needs_review', 'r', 'x', ?)",
                 (bid, f"p-{bid}", f"m-{bid}", f"birth-{bid}", json.dumps({"binding_id": cloned_from, "copied_at": copied_at}) if cloned_from else None))


def _attempt(conn, task, binding, n=1, *, state="ended", opened=None, day=1):
    conn.execute("INSERT OR IGNORE INTO task (id, run_id, product_id, product_revision_id, sort, state, binding_id, chat_id, "
                 "updated_at) VALUES (?, ?, ?, 'r', 0, 'finished', ?, ?, 'x')",
                 (task, f"run-{task}", f"p-{binding}", binding, f"chat-{task}"))
    conn.execute("INSERT INTO attempt (id, task_id, n, turn_id, state, started_at, ended_at, opened) "
                 "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                 (f"{task}-{n}", task, n, f"turn-{task}-{n}", state, f"2026-01-0{day}",
                  None if state == "running" else f"2026-01-0{day}T12", json.dumps(opened) if opened else None))


def _kept(*datasets, whole=True) -> dict:
    return {"datasets": list(datasets), "whole": whole}


def test_a_copy_and_a_later_order_know_what_the_original_builder_opened(base):
    conn, _ = base
    _binding(conn, "pilot")
    _binding(conn, "copy", "pilot")
    _attempt(conn, "build", "pilot", opened=_kept(STEEL))
    _attempt(conn, "follow", "copy", opened=_kept(GLASS))
    _attempt(conn, "order", "copy", state="running")  # its own chat knows what it opens
    out = model_past.opened("order")
    assert out["whole"] is True and sorted(d["code"] for d in out["datasets"]) == ["glass", "steel"]
    # The pilot knows nothing of its copy, and a model that is no copy (any more) nothing of the pilot.
    assert model_past.opened("build")["datasets"] == [STEEL]
    conn.execute("UPDATE binding SET cloned_from = NULL WHERE id = 'copy'")
    assert model_past.opened("order")["datasets"] == [GLASS]


def test_a_hole_in_the_record_is_said(base):
    conn, transcripts = base
    _binding(conn, "b")
    _attempt(conn, "t", "b")
    assert model_past.opened("t") == {"datasets": [], "whole": False}
    # Built before the lists were kept, its transcript still there: that one is read, when it is this attempt's.
    transcripts["chat-t"] = {"turn_id": "turn-t-1", "inspected": [STEEL, {"code": "own"}]}
    assert model_past.opened("t") == _kept(STEEL)
    transcripts["chat-t"]["turn_id"] = "another"
    assert model_past.opened("t") == _kept(STEEL, whole=False)


def test_a_later_attempt_does_not_fill_the_hole_of_an_earlier_one(base):
    conn, _ = base
    _binding(conn, "b")
    _attempt(conn, "t", "b", 1)  # its list was never kept; the next one's may hold only its own reads
    _attempt(conn, "t", "b", 2, opened=_kept(STEEL), day=2)
    assert model_past.opened("t") == _kept(STEEL, whole=False)


def test_a_copy_does_not_inherit_what_was_read_after_it_was_copied(base):
    conn, _ = base
    _binding(conn, "pilot")
    _binding(conn, "copy", "pilot")
    _attempt(conn, "build", "pilot", opened=_kept(STEEL))
    _attempt(conn, "upkeep", "pilot", opened=_kept(GLASS), day=6)
    _attempt(conn, "follow", "copy", state="running", day=5)
    assert model_past.opened("follow") == _kept(STEEL)
    # Under way at the copy: which reads came before is not known, so the record is not whole.
    conn.execute("UPDATE attempt SET started_at = '2026-01-04' WHERE task_id = 'upkeep'")
    assert model_past.opened("follow") == _kept(STEEL, whole=False)


def test_a_copy_without_its_moment_claims_nothing(base):
    conn, _ = base
    _binding(conn, "pilot")
    _binding(conn, "copy", "pilot", copied_at=None)
    _attempt(conn, "build", "pilot", opened=_kept(STEEL))
    _attempt(conn, "follow", "copy", state="running", day=5)
    assert model_past.opened("follow")["whole"] is False


def _order_with_a_changed_entry(client, token):
    """Shampoo Mild used an entry that was corrected since, and an order in words goes to its worker."""
    pid, _ids = _setup(client, token)
    kid = _ok(client.post(f"{API}/portfolios/{pid}/knowledge", headers=H, json={"entry": {
        "topic": "Cap", "statement": "Caps are PP.", "basis": "Typical.", "estimated": True}}))["entry"]["id"]
    _ok(client.post(f"{API}/knowledge/{kid}/replace", headers=H, json={
        "version": 1, "entry": {"statement": "Caps of single portions are PE."}, "reason": "Supplier."}))
    with store.writing() as conn:
        rev, rules = conn.execute("SELECT profile_revision.id, (SELECT id FROM rule_revision LIMIT 1) FROM "
                                  "profile_revision ORDER BY rev DESC LIMIT 1").fetchone()
        conn.execute("INSERT INTO knowledge_use (knowledge_id, version, binding_id, attempt_id, how, at) "
                     "VALUES (?, 1, 'b-m-mild', 'early', 'cap', '2026-01-01')", (kid,))
        conn.execute("UPDATE binding SET dependency = ? WHERE id = 'b-m-mild'",
                     (json.dumps({"profile_revision": rev, "rule_revision": rules}),))
    task, run_h = _task(client, _agent_order(client, pid))
    return kid, rev, task, run_h


def test_an_order_names_the_changed_entry_and_not_applicable_settles_it(client, token, project):
    kid, _rev, task, run_h = _order_with_a_changed_entry(client, token)
    [entry] = _told(client, task)["changed_entries"]
    assert (entry["id"], entry["used"], entry["version"], entry["was"]) == (kid, 1, 2, "Caps are PP.")
    assert _publish(client, task, run_h, kid, 2, "not_applicable")["binding_state"] != "stale"
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM knowledge_use WHERE knowledge_id = ?", (kid,)).fetchone()[0] == 0


@pytest.mark.parametrize("version, result", [(1, "not_applicable"), (2, "unclear"), (None, None)])
def test_no_other_answer_and_no_answer_settles_it(client, token, project, version, result):
    kid, _rev, task, run_h = _order_with_a_changed_entry(client, token)
    out = _publish(client, task, run_h, kid, version, result)
    assert out["binding_state"] == "stale" and out["changed"] == [f"knowledge {kid}"]


def _publish(client, task, run_h, kid, version, result) -> dict:
    """The order's worker hands its model in, with this answer for the entry, or none."""
    turn, lease = f"turn-{task['id'][:8]}", task["lease"]
    _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": lease}, headers=run_h))
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts", headers=run_h, json={
        "lease": lease, "turn_id": turn, "chat_id": "c1"}))["id"]
    chat_transcripts.save("c1", turn, [], [], [STEEL, {"code": "own"}])
    said = [{"id": kid, "version": version, "result": result, "reason": "A can."}] if result else []
    _ok(client.post(f"{API}/attempts/{attempt}/finish", headers=run_h, json={
        "status": "done", "summary": "done", "self_score": 70, "knowledge": said}))
    _ok(client.post(f"{API}/attempts/{attempt}/end", json={"outcome": "answered", "cost_usd": 0}, headers=run_h))
    # Kept with the attempt: the transcript may go.
    chat_transcripts.delete("c1")
    assert _ok(client.get(f"{API}/tasks/{task['id']}/opened", headers=H)) == _kept(STEEL)
    _ok(client.post(f"{API}/tasks/{task['id']}/after-turn", json={"lease": lease, "attempt_id": attempt}, headers=run_h))
    return _ok(client.post(f"{API}/tasks/{task['id']}/publish", headers=run_h, json={
        "lease": lease, "attempt_id": attempt, "report": {"passed": True}}))


def test_an_order_carries_the_settings_the_model_was_built_under(client, token, project):
    _kid, rev, task, _ = _order_with_a_changed_entry(client, token)
    with store.writing() as conn:  # the portfolio's profile moves on; the model's record names the earlier one
        conn.execute("UPDATE profile_revision SET body = json_set(body, '$.purpose', 'The goal then.') WHERE id = ?", (rev,))
    built = _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))["built_under"]
    assert built["profile"]["purpose"] == "The goal then." and built["profile"]["methods"] == [["test", "gwp"]]
    with store.writing() as conn:
        conn.execute("UPDATE binding SET dependency = NULL WHERE id = 'b-m-mild'")
    assert _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))["built_under"] is None
