"""What a model has seen of the knowledge base, and the work order that checks models against what they have not
(orchestration/knowledge_seen.py, knowledge_recheck.py): a publish records what its worker was shown, an entry stays
open for every model that has not seen it at its version, and the re-check hands each worker the entries open for
its model at the start, asks an answer to each, keeps the knowledge base as it was, and leaves an unchanged model's
acceptance alone.
"""
from __future__ import annotations

import json
import sqlite3

import pytest
from test_orchestration_import import API, H
from test_orchestration_knowledge import _in_hand, _ok, _setup
from test_orchestration_work_orders import _setup as _order_setup
from test_orchestration_work_orders import _targets

from prism_lca.engine import model_fingerprint, reservation
from prism_lca.orchestration import briefing, knowledge_recheck, knowledge_seen, schema, store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _entry(client, pid, topic: str, family: str | None = "Shampoo") -> str:
    entry = {"topic": topic, "statement": f"{topic} holds.", "basis": "Typical.", "estimated": True,
             "scope": {"family": family if family is not None else "all"}}
    return _ok(client.post(f"{API}/portfolios/{pid}/knowledge", json={"entry": entry}, headers=H))["entry"]["id"]


def _publish(client, held, shown: dict[str, int], answers: list[dict] | None = None, headers=None) -> dict:
    task, attempt = held["task"], held["attempt"]
    finish = {"status": "done", "summary": "built", "self_score": 70}
    if answers is not None:
        finish["knowledge"] = answers
    _ok(client.post(f"{API}/attempts/{attempt}/finish", json=finish, headers=headers or H))
    _ok(client.post(f"{API}/attempts/{attempt}/end", json={"outcome": "answered", "cost_usd": 0.1},
                    headers=headers or H))
    _ok(client.post(f"{API}/tasks/{task['id']}/after-turn", json={"lease": task["lease"], "attempt_id": attempt},
                    headers=headers or H))
    body = {"lease": task["lease"], "attempt_id": attempt, "report": {"passed": True},
            "shown": [{"id": k, "version": v} for k, v in shown.items()]}
    if headers is not None:
        return _ok(client.post(f"{API}/tasks/{task['id']}/publish", json=body, headers=headers))
    hold = reservation.acquire("Autumn")
    try:
        return _ok(client.post(f"{API}/tasks/{task['id']}/publish", json=body,
                               headers={**H, "X-Prism-Reservation": hold["token"]}))
    finally:
        reservation.release(hold["token"])


def _open(binding_id: str) -> list[tuple[str, int]]:
    from prism_lca.orchestration import knowledge_seen

    with store.reading() as conn:
        return [(e["id"], e["version"]) for e in knowledge_seen.open_entries(conn, binding_id)]


def _binding(task_id: str) -> str:
    with store.reading() as conn:
        return conn.execute("SELECT binding_id FROM task WHERE id = ?", (task_id,)).fetchone()[0]


def _selects(client, pid, text: str) -> set[str]:
    r = _ok(client.get(f"{API}/portfolios/{pid}/selection", params={"text": text}, headers=H))
    return {m["name"] for m in r["matches"]}


def test_a_publish_records_what_its_worker_was_shown_and_the_rest_stays_open(client, project):
    pid, ids = _setup(client)
    cap = _entry(client, pid, "Cap material")
    pump = _entry(client, pid, "Pump weight")
    general = _entry(client, pid, "Transport distance", family=None)
    held = _in_hand(client, pid, ids[:2])
    # An entry applied in an attempt proves nothing until a publish records it.
    _ok(client.post(f"{API}/attempts/{held[0]['attempt']}/knowledge/{pump}/apply", json={"version": 1}, headers=H))
    _publish(client, held[0], {cap: 1, "K-9999": 1, general: 7})  # an id or version that is none is left out
    first = _binding(held[0]["task"]["id"])
    assert _open(first) == [(general, 1)]
    with store.reading() as conn:
        how = dict(conn.execute("SELECT knowledge_id, how FROM knowledge_seen WHERE binding_id = ?", (first,)).fetchall())
    assert how == {cap: "shown", pump: "applied"}

    _publish(client, held[1], {})
    second = _binding(held[1]["task"]["id"])
    assert _open(second) == [(cap, 1), (pump, 1), (general, 1)]  # the family's entries first, then the general ones

    # A correction is a new version: open again for the model that saw the old one.
    _ok(client.post(f"{API}/knowledge/{cap}/replace", headers=H,
                    json={"version": 1, "entry": {"statement": "Caps are PE."}, "reason": "Supplier."}))
    assert _open(first) == [(cap, 2), (general, 1)]
    names = {p: n for n, p in ids_by_name(client, pid).items()}
    assert names[ids[0]] in _selects(client, pid, "unchecked_knowledge")

    # New product data opens what the model saw under the old data.
    with store.writing() as conn:
        conn.execute("UPDATE binding SET product_revision_id = 'other' WHERE id = ?", (first,))
    assert _open(first) == [(cap, 2), (pump, 1), (general, 1)]


def test_a_work_order_closes_only_what_its_worker_applied_or_the_model_had_seen(client, project):
    """Its worker may have been told to change nothing else: an entry it was merely shown is still to be checked."""
    pid, ids = _setup(client)
    cap, pump = _entry(client, pid, "Cap material"), _entry(client, pid, "Pump weight")
    held = _in_hand(client, pid, ids[:1])[0]
    _publish(client, held, {cap: 1})
    binding, task = _binding(held["task"]["id"]), held["task"]["id"]
    late = _entry(client, pid, "Lorry leg")
    with store.writing() as conn:
        conn.execute("INSERT INTO work_order (id, portfolio_id, title, origin, state, created_at, updated_at) "
                     "VALUES ('wo-1', ?, 'Recycled PET', 'user', 'started', '2026-01-01', '2026-01-01')", (pid,))
        conn.execute("UPDATE run SET work_order_id = 'wo-1' WHERE id = (SELECT run_id FROM task WHERE id = ?)", (task,))
        # The order came with new product data: what the model had seen is seen again under them.
        conn.execute("UPDATE knowledge_seen SET product_revision_id = 'older' WHERE binding_id = ?", (binding,))
        conn.execute("INSERT INTO knowledge_use (knowledge_id, version, binding_id, attempt_id, inherited) "
                     "VALUES (?, 1, ?, ?, 0)", (pump, binding, held["attempt"]))
        knowledge_seen.record(conn, binding, task, held["attempt"], {cap: 1, pump: 1, late: 1})
    assert _open(binding) == [(late, 1)]

    # What a build before this rule recorded for such an order is opened again, and nothing else.
    with store.writing() as conn:
        conn.execute("INSERT INTO knowledge_seen (binding_id, knowledge_id, version, how, task_id, product_revision_id, "
                     "family_key, at) SELECT b.id, ?, 1, 'shown', ?, b.product_revision_id, p.family_key, '2026-01-01' "
                     "FROM binding b JOIN product p ON p.id = b.product_id WHERE b.id = ?", (late, task, binding))
    assert _open(binding) == []
    with store.writing() as conn:
        # The cap was seen before the order, so it stays. The late entry an earlier order had only shown: no evidence.
        # A later backup holds the same wrong row as the record.
        rows = [dict(r) for r in conn.execute("SELECT * FROM knowledge_seen WHERE binding_id = ?", (binding,))]
        for number, (kind, seen) in enumerate((("before_task", [{**r, "task_id": "t-build"} if r["knowledge_id"] == cap else r
                                                                for r in rows if r["knowledge_id"] != pump]),
                                               ("before_restore", rows))):
            conn.execute("INSERT INTO backup (id, kind, task_id, binding_id, model, birth, content, sha256, binding, "
                         "results, assumptions, knowledge, created_at, seen) VALUES (?, ?, ?, ?, 'm', 'b', 'c', 's', '{}', "
                         "'[]', '[]', '[]', '2026-01-01', ?)", (f"bk-{number}", kind, task, binding, json.dumps(seen)))
    with store.held():
        raw = sqlite3.connect(store.data_dir() / store.DB_NAME)
        raw.executescript(next(m for m in schema.MIGRATIONS if "DELETE FROM knowledge_seen" in m))
        kept = [{s["knowledge_id"] for s in json.loads(r[0])} for r in raw.execute("SELECT seen FROM backup ORDER BY id")]
        raw.close()
    assert _open(binding) == [(late, 1)]
    assert kept == [{cap}, {cap, pump}]


def ids_by_name(client, pid) -> dict[str, str]:
    from test_orchestration_import import products

    return {p["name"]: p["id"] for p in products(client, pid)}


def test_a_model_from_before_the_record_has_seen_what_was_written_before_its_build(client, project):
    pid, ids = _setup(client)
    early = _entry(client, pid, "Cap material")
    held = _in_hand(client, pid, ids[:1])
    _publish(client, held[0], {})
    binding = _binding(held[0]["task"]["id"])
    late = _entry(client, pid, "Pump weight")
    with store.writing() as conn:
        # A later attempt applied the late entry and then failed: no publish stands behind it.
        conn.execute("INSERT INTO knowledge_use (knowledge_id, version, binding_id, attempt_id, inherited) "
                     "VALUES (?, 1, ?, 'a-failed-later', 0)", (late, binding))
        started = conn.execute("SELECT started_at FROM attempt WHERE id = ?", (held[0]["attempt"],)).fetchone()[0]
        conn.execute("UPDATE knowledge_version SET created_at = '2000-01-01' WHERE knowledge_id = ?", (early,))
        conn.execute("UPDATE knowledge_version SET created_at = '2999-01-01' WHERE knowledge_id = ?", (late,))
        assert started > "2000-01-01"
    # The file as a build before this record left it (no table, no columns of its own), then the migration that
    # adds them and the later one that writes the table anew, run on the file. No other: they cannot run twice.
    with store.held():
        raw = sqlite3.connect(store.data_dir() / store.DB_NAME)
        raw.executescript("DROP TABLE knowledge_seen; ALTER TABLE work_target DROP COLUMN entries; "
                          "ALTER TABLE backup DROP COLUMN seen;")
        for m in schema.MIGRATIONS:
            if "CREATE TABLE knowledge_seen" in m:
                raw.executescript(m)
        raw.close()
    assert _open(binding) == [(late, 1)]


def _published(order_ids: dict[str, str], names: tuple[str, ...]) -> None:
    """The order tests' models as a run published them: an attempt each, and accepted."""
    with store.writing() as conn:
        for name in names:
            task = "t-built-" + name.replace(" ", "-").lower()
            conn.execute("INSERT INTO run (id, portfolio_id, title, state, profile_revision_id, settings, created_at, "
                         "updated_at) SELECT 'r-built', p.portfolio_id, 'Built', 'done', (SELECT id FROM "
                         "profile_revision WHERE portfolio_id = p.portfolio_id ORDER BY rev DESC LIMIT 1), '{}', "
                         "'2026-01-01', '2026-01-01' FROM product p WHERE p.id = ? AND NOT EXISTS (SELECT 1 FROM run "
                         "WHERE id = 'r-built')", (order_ids[name],))
            conn.execute("INSERT INTO task (id, run_id, product_id, product_revision_id, sort, state, updated_at) "
                         "SELECT ?, 'r-built', id, current_revision_id, 0, 'finished', '2026-01-01' FROM product "
                         "WHERE id = ?", (task, order_ids[name]))
            conn.execute("INSERT INTO attempt (id, task_id, n, turn_id, state, started_at) VALUES (?, ?, 1, ?, "
                         "'ended', '2026-01-01')", (f"a-{task}", task, f"turn-{task}"))
            conn.execute("UPDATE binding SET attempt_id = ?, accepted_at = '2026-01-02', accepted_by = 'you' "
                         "WHERE product_id = ?", (f"a-{task}", order_ids[name]))
    # Published with the fingerprint the publish computes: the model, its upstream and the run's methods.
    for name in names:
        with store.reading() as conn:
            database = conn.execute("SELECT database FROM binding WHERE product_id = ?",
                                    (order_ids[name],)).fetchone()[0]
        task = "t-built-" + name.replace(" ", "-").lower()
        fp = model_fingerprint.compute(database, briefing.methods_of_task(task) or None)
        with store.writing() as conn:
            conn.execute("UPDATE binding SET fingerprint = ?, fp_schema = ? WHERE product_id = ?",
                         (fp["fingerprint"], fp["schema"], order_ids[name]))


def _worker(client, run_id, run_h) -> dict:
    task = _ok(client.post(f"{API}/runs/{run_id}/next", headers=run_h))["task"]
    assert task["strategy"] == "agent"
    _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]}, headers=run_h))
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts", headers=run_h, json={
        "lease": task["lease"], "turn_id": f"turn-{task['id'][:8]}", "chat_id": "c1"}))
    return {"task": task, "attempt": attempt["id"]}


def test_a_recheck_hands_each_model_its_open_entries_asks_an_answer_to_each_and_writes_nothing(
        client, token, project):
    pid, ids = _order_setup(client, token)
    _published(ids, ("Shampoo Mild", "Shampoo Kids", "Hand soap"))
    cap = _entry(client, pid, "Cap material")
    assert _selects(client, pid, "unchecked_knowledge") == {"Shampoo Mild", "Shampoo Kids"}
    order = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    assert order["origin"] == "knowledge" and order["selection"] == "unchecked_knowledge"
    # Asked again, the draft that waits answers; it takes no plan.
    assert _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))["id"] == order["id"]
    r = client.post(f"{API}/work-orders/{order['id']}", json={"plan": {"steps": []}}, headers=H)
    assert r.status_code in (400, 409)
    order = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    mild = _targets(order)["Shampoo Mild"]
    assert mild["verdict"] == "ambiguous" and [e["id"] for e in mild["entries"]] == [cap]

    pump = _entry(client, pid, "Pump weight")  # after the dry run, before the start: the start takes it in
    held = reservation.acquire("Recheck")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    reservation.release(held["token"])
    late = _entry(client, pid, "Label size")  # after the start: open for the next re-check, not this one
    held = reservation.acquire("Recheck")
    run_h = {**H, "X-Prism-Reservation": held["token"]}

    w = _worker(client, started["run_id"], run_h)
    brief = _ok(client.get(f"{API}/tasks/{w['task']['id']}/briefing", headers=H))["work_order"]
    assert brief["origin"] == "knowledge" and [e["id"] for e in brief["knowledge"]] == [cap, pump]
    # The knowledge base is read only for this run's workers.
    refused = _ok(client.post(f"{API}/attempts/{w['attempt']}/knowledge", headers=run_h, json={
        "entry": {"topic": "Cap colour", "statement": "White.", "basis": "Seen.", "estimated": True},
        "distinct_from": [], "shown": []}))
    assert refused["code"] == "knowledge_read_only" and "unclear" in refused["refused"]
    assert _ok(client.post(f"{API}/attempts/{w['attempt']}/claims", json={"topic": "Cap colour"},
                           headers=run_h))["code"] == "knowledge_read_only"
    # done waits for an answer to each entry, and "applied" for an apply in this attempt.
    r = client.post(f"{API}/attempts/{w['attempt']}/finish", headers=run_h, json={
        "status": "done", "summary": "checked", "knowledge": [{"id": cap, "version": 1, "result": "applied"}]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "finish_knowledge_unanswered"
    assert pump in r.json()["error"]["message"] and 'action "apply"' in r.json()["error"]["message"]
    _ok(client.post(f"{API}/attempts/{w['attempt']}/knowledge/{cap}/apply", json={"version": 1}, headers=run_h))
    # One answer per entry: "unclear" after "satisfied" must not let the record keep the first.
    r = client.post(f"{API}/attempts/{w['attempt']}/finish", headers=run_h, json={
        "status": "done", "summary": "checked", "knowledge": [
            {"id": cap, "version": 1, "result": "satisfied"}, {"id": cap, "version": 1, "result": "unclear"},
            {"id": pump, "version": 1, "result": "not_applicable"}]})
    assert r.status_code == 409 and "more than once" in r.json()["error"]["message"]
    answers = [{"id": cap, "version": 1, "result": "applied", "reason": "PP cap set."},
               {"id": pump.lower(), "version": 1, "result": "not_applicable", "reason": "No pump on this bottle."}]
    out = _publish(client, w, {}, answers, headers=run_h)
    mild_b = _binding(w["task"]["id"])
    with store.reading() as conn:
        seen = {r["knowledge_id"]: (r["how"], r["reason"]) for r in conn.execute(
            "SELECT knowledge_id, how, reason FROM knowledge_seen WHERE binding_id = ?", (mild_b,))}
        state = conn.execute("SELECT state FROM binding WHERE id = ?", (mild_b,)).fetchone()[0]
    assert seen == {cap: ("applied", "PP cap set."), pump: ("not_applicable", "No pump on this bottle.")}
    assert _open(mild_b) == [(late, 1)]
    # The model was left as it was: what the person accepted still stands.
    assert out["binding_state"] == "accepted" and state == "accepted"

    # "unclear" records nothing: the entry stays open, with its reason in the finish. What else the worker was
    # shown closes nothing either: it changed the model only for the entries it was handed.
    w = _worker(client, started["run_id"], run_h)
    with store.writing() as conn:  # an upstream model moved since the acceptance: the results may have too
        conn.execute("UPDATE backup SET binding = json_set(binding, '$.fingerprint', 'upstream-moved') "
                     "WHERE task_id = ? AND kind = 'before_task'", (w["task"]["id"],))
    out = _publish(client, w, {late: 1},
                   [{"id": cap, "version": 1, "result": "unclear", "reason": "Contradicts the label."},
                    {"id": pump, "version": 1, "result": "satisfied", "reason": "Pump is modelled."}], headers=run_h)
    assert _open(_binding(w["task"]["id"])) == [(cap, 1), (late, 1)]
    assert out["binding_state"] == "needs_review"  # unchanged in itself, but not what the person accepted
    order = _ok(client.get(f"{API}/work-orders/{order['id']}", headers=H))
    assert set(_targets(order)) == {"Shampoo Mild", "Shampoo Kids"}  # nothing was open for the hand soap
    # Each target shows what it was handed and what its worker answered.
    kids = _targets(order)["Shampoo Kids"]
    assert [e["id"] for e in kids["entries"]] == [cap, pump]
    assert [(a["id"], a["result"]) for a in kids["answers"]] == [(cap, "unclear"), (pump, "satisfied")]


def test_a_target_whose_entries_were_seen_since_the_dry_run_ends_at_once_unchanged(client, token, project):
    pid, ids = _order_setup(client, token)
    _published(ids, ("Shampoo Mild",))
    cap = _entry(client, pid, "Cap material")
    order = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    # A run published the model in between, its worker shown the entry.
    with store.writing() as conn:
        conn.execute("INSERT INTO knowledge_seen (binding_id, knowledge_id, version, how, product_revision_id, "
                     "family_key, at) SELECT id, ?, 1, 'shown', product_revision_id, 'Shampoo', '2026-01-03' "
                     "FROM binding WHERE id = 'b-m-mild'", (cap,))
    held = reservation.acquire("Recheck")
    preview = _ok(client.get(f"{API}/work-orders/{order['id']}/start-preview", headers=H))
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start",
                              json={"settings": {}, "ai_targets": preview["agent"], "queued_targets": preview["agent"]},
                              headers={**H, "X-Prism-Reservation": held["token"]}))
    target = _targets(started["order"])["Shampoo Mild"]
    assert target["task"]["outcome"] == "unchanged" and "No knowledge entry" in target["task"]["note"]
    assert target["entries"] == []


@pytest.mark.parametrize("legacy", [False, True])
def test_a_restored_model_has_seen_again_what_it_had_seen_before_the_order(client, token, project, legacy):
    """A backup puts back what the model had seen when it was taken; one from before that record holds nothing, and
    every entry is open again."""
    pid, ids = _order_setup(client, token)
    _published(ids, ("Shampoo Mild",))
    early = _entry(client, pid, "Bottle mass")
    with store.writing() as conn:  # seen before the order, as the migration records it: no task
        conn.execute("INSERT INTO knowledge_seen (binding_id, knowledge_id, version, how, product_revision_id, "
                     "family_key, at) SELECT b.id, ?, 1, 'shown', b.product_revision_id, p.family_key, '2026-01-01' "
                     "FROM binding b JOIN product p ON p.id = b.product_id WHERE p.id = ?", (early, ids["Shampoo Mild"]))
    cap = _entry(client, pid, "Cap material")
    order = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    _ok(client.post(f"{API}/work-orders/{order['id']}", json={"selection": 'product.name = "Shampoo Mild"'},
                    headers=H))
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("Recheck")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    w = _worker(client, started["run_id"], run_h)
    _publish(client, w, {}, [{"id": cap, "version": 1, "result": "satisfied", "reason": "PP cap."}], headers=run_h)
    binding = _binding(w["task"]["id"])
    assert _open(binding) == []
    reservation.release(held["token"])
    backup = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))["Shampoo Mild"]["backup"]["id"]
    if legacy:
        with store.writing() as conn:
            conn.execute("UPDATE backup SET seen = NULL WHERE id = ?", (backup,))
    plan = _ok(client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-87654321"}, headers=H))
    _ok(client.post("/api/v1/model/restore", headers={**token, "X-Prism-Turn": plan["op_id"]},
                    json={"database": plan["model"], "point": plan["point"], "expect_content": plan["expect_content"],
                          "force": plan["force"], "source": "ai"}))
    _ok(client.post(f"{API}/backups/{backup}/restored", json={"op_id": plan["op_id"]}, headers=H))
    assert _open(binding) == ([(early, 1)] if legacy else []) + [(cap, 1)]


def test_a_worker_is_handed_a_bounded_number_of_entries_and_the_rest_waits(client, token, project, monkeypatch):
    monkeypatch.setattr(knowledge_recheck, "PER_TARGET", 1)
    pid, ids = _order_setup(client, token)
    _published(ids, ("Shampoo Mild",))
    cap, pump = _entry(client, pid, "Cap material"), _entry(client, pid, "Pump weight")
    order = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    mild = _targets(_ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H)))["Shampoo Mild"]
    assert [e["id"] for e in mild["entries"]] == [cap]
    assert "1 more entry waits for the next check" in json.dumps(mild)
    held = reservation.acquire("Recheck")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    w = _worker(client, started["run_id"], run_h)
    _publish(client, w, {}, [{"id": cap, "version": 1, "result": "unclear", "reason": "Contradicts the label."}],
             headers=run_h)
    assert _open(_binding(w["task"]["id"])) == [(cap, 1), (pump, 1)]
    reservation.release(held["token"])
    # The next check hands the entry that never had its turn first; the unclear one waits behind it.
    again = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    assert again["id"] != order["id"]
    mild = _targets(_ok(client.post(f"{API}/work-orders/{again['id']}/dry-run", headers=H)))["Shampoo Mild"]
    assert [e["id"] for e in mild["entries"]] == [pump]


def test_a_start_after_entries_opened_for_a_model_the_dry_run_found_nothing_for_asks_for_a_new_one(
        client, token, project):
    pid, ids = _order_setup(client, token)
    _published(ids, ("Hand soap",))
    order = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    _ok(client.post(f"{API}/work-orders/{order['id']}", json={"selection": 'product.name = "Hand soap"'}, headers=H))
    soap = _targets(_ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H)))["Hand soap"]
    assert soap["verdict"] == "no_match"
    _entry(client, pid, "Label size", family=None)  # for every family: open for the hand soap now
    held = reservation.acquire("Recheck")
    r = client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}},
                    headers={**H, "X-Prism-Reservation": held["token"]})
    reservation.release(held["token"])
    assert r.status_code == 409 and r.json()["error"]["code"] == "dry_run_outdated"


def test_a_model_the_dry_run_could_not_read_is_skipped_and_keeps_its_entries_open(client, token, project):
    pid, ids = _order_setup(client, token)
    _published(ids, ("Shampoo Mild", "Shampoo Kids"))
    cap = _entry(client, pid, "Cap material")
    order = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    with store.writing() as conn:  # the dry run could not read the kids' model
        conn.execute("UPDATE work_target SET verdict = 'not_ready', entries = NULL WHERE work_order_id = ? "
                     "AND product_id = ?", (order["id"], ids["Shampoo Kids"]))
    held = reservation.acquire("Recheck")
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}},
                              headers={**H, "X-Prism-Reservation": held["token"]}))
    reservation.release(held["token"])
    kids = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))["Shampoo Kids"]
    assert started["run_id"] and not kids["entries"]
    with store.reading() as conn:
        kids_b = conn.execute("SELECT id FROM binding WHERE product_id = ?", (ids["Shampoo Kids"],)).fetchone()[0]
    assert _open(kids_b) == [(cap, 1)]


def test_no_recheck_where_the_profile_keeps_workers_off_the_knowledge_base(client, token, project):
    pid, ids = _order_setup(client, token)
    _published(ids, ("Shampoo Mild",))
    _entry(client, pid, "Cap material")
    order = _ok(client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H))
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile",
                    json={"body": dict(cur["body"], allowed_sources=["product data", "background database"]),
                          "confirm": True},
                    headers=H))
    held = reservation.acquire("Recheck")
    r = client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}},
                    headers={**H, "X-Prism-Reservation": held["token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "recheck_no_knowledge"
    reservation.release(held["token"])
    r = client.post(f"{API}/portfolios/{pid}/work-orders/knowledge", headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "recheck_no_knowledge"


def test_a_build_run_that_ends_with_entries_open_proposes_a_recheck_draft(client, project):
    pid, ids = _setup(client)
    held = _in_hand(client, pid, ids[:2])
    _publish(client, held[0], {})
    _entry(client, pid, "Cap material")  # learned while the second product was built: news to the first
    _publish(client, held[1], {})
    assert _ok(client.post(f"{API}/runs/{held[0]['run']}/next", headers=H))["task"] is None
    orders = _ok(client.get(f"{API}/portfolios/{pid}/work-orders", headers=H))
    drafts = [o for o in orders if o["origin"] == "knowledge" and o["state"] == "draft"]
    assert len(drafts) == 1 and drafts[0]["title"] == "Newer knowledge"
