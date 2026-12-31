"""Work orders (orchestration/work_orders.py, dry_run.py, maintenance.py, backups.py): a dry run materializes the
plan per target with absolute values and writes nothing; Start freezes exactly those targets and refuses a stale
dry run; every target reports changed / unchanged / skipped / needs_decision / failed; each change comes back from
its backup, in place, with the binding as it was.

The main process's part — reading each state, writing through the core under the operation's id — is played here
by the test, the way maintenanceWork.ts does it."""
from __future__ import annotations

import json

import pytest
from maintenance_model import build, post
from test_orchestration_import import API, H, portfolio, products, run_import, xlsx

from prism_lca.engine import model_fingerprint, reservation
from prism_lca.engine.bootstrap import get_bd
from prism_lca.orchestration import backups, results, store

HEADER = ["Article no", "Name", "Brand", "Category", "Volume (ml)"]
ROWS = [
    ["A-1", "Shampoo Mild", "Kleen", "Personal care > Hair care", 250],
    ["A-2", "Shampoo Kids", "Kleen", "Personal care > Hair care", 500],
    ["A-3", "Hand soap", "Kleen", "Personal care > Skin care", 300],
    ["A-4", "Shampoo New", "Kleen", "Personal care > Hair care", 300],
]
ELEC = "market for electricity, low voltage"
PLAN = {"steps": [
    {"kind": "replace_supplier", "match": {"scope": "boundary", "name": ELEC, "location": "DE"},
     "replace_with": {"name": ELEC, "location": "FR"}},
    {"kind": "set_parameter", "name": "a", "factor": 2},
]}


_SOURCES: dict[str, str] = {}


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _ok(r):
    assert r.status_code == 200, r.text
    return r.json()


def _setup(client, token) -> tuple[str, dict[str, str]]:
    pid = portfolio(client)
    _, done = run_import(client, pid, xlsx(ROWS, HEADER))
    _SOURCES[pid] = done["source_id"]
    ids = {p["name"]: p["id"] for p in products(client, pid)}
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": [ids["Shampoo Mild"], ids["Shampoo Kids"], ids["Shampoo New"]],
                          "family": "Shampoo", "state": "confirmed"}, headers=H))
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": [ids["Hand soap"]], "family": "Hand soap", "state": "confirmed"}, headers=H))
    # Three products have a model, accepted; "Shampoo New" has none yet.
    bound = (("Shampoo Mild", "m-mild"), ("Shampoo Kids", "m-kids"), ("Hand soap", "m-soap"))
    for _name, db in bound:
        build(client, token, db=db)
    with store.writing() as conn:
        for name, db in bound:
            rev = conn.execute("SELECT current_revision_id FROM product WHERE id = ?", (ids[name],)).fetchone()[0]
            conn.execute("INSERT INTO binding (id, product_id, database, birth, state, product_revision_id, updated_at)"
                         " VALUES (?, ?, ?, ?, 'accepted', ?, '2026-01-01')",
                         (f"b-{db}", ids[name], db, f"birth-{db}", rev))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile",
                    json={"body": dict(cur["body"], background={"database": "bg"}, methods=[["test", "gwp"]])},
                    headers=H))
    return pid, ids


def _order(client, pid, selection='family = "Shampoo"', plan=None) -> dict:
    return _ok(client.post(f"{API}/portfolios/{pid}/work-orders",
                           json={"title": "Green power", "selection": selection, "plan": plan or PLAN}, headers=H))


def _targets(order) -> dict[str, dict]:
    return {t["product_name"]: t for t in order["targets"]}


def _exchange(db, code, uid):
    for ex in get_bd().get_activity((db, code)).exchanges():
        if ex.get("prism_uid") == uid:
            return ex
    raise AssertionError(uid)


def _write(db: str, op: dict) -> tuple[str, dict]:
    """The core route and body of one step, as maintenanceWork.ts sends them."""
    at = {"activity_database": db, "activity_code": op.get("process"), "uid": op.get("uid")}
    after = op["after"]
    return {
        "replace_supplier": ("/api/v1/model/exchanges/input",
                             {**at, "input_database": (after.get("input") or ["", ""])[0],
                              "input_code": (after.get("input") or ["", ""])[1]}),
        "set_amount": ("/api/v1/model/exchanges/amount", {**at, "amount": after.get("amount")}),
        "set_formula": ("/api/v1/params/exchange-formula", {**at, "formula": after.get("formula")}),
        "set_parameter": ("/api/v1/params", {"database": db, "name": op.get("name"), **after}),
        "add_tag": ("/api/v1/model/tags", {"database": db, "code": op.get("process"), **after}),
        "set_study_field": ("/api/v1/study", {"database": db, op.get("field") or "": after.get("value")}),
    }[op["kind"]]


def _carry_out(client, token, run_id, headers) -> list[dict]:
    """What maintenanceWork.ts does for each apply_plan task of the run."""
    done = []
    while True:
        task = _ok(client.post(f"{API}/runs/{run_id}/next", headers=headers))["task"]
        if task is None:
            return done
        begun = _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]},
                                headers=headers))
        if begun["done"]:
            done.append(task)
            continue
        db = begun["model"]
        for op in begun["ops"]:
            turn = {**headers, **token, "X-Prism-Turn": op["id"]}
            found = _ok(client.get(f"{API}/tasks/{task['id']}/maintenance/ops/{op['id']}/state",
                                   params={"lease": task["lease"]}, headers=headers))["state"]
            assert found in ("before", "after"), found
            if found == "before":
                path, body = _write(db, op)
                _ok(client.post(path, headers=turn, json={**body, "source": "ai"}))
            after = _ok(client.get(f"{API}/tasks/{task['id']}/maintenance/ops/{op['id']}/state",
                                   params={"lease": task["lease"]}, headers=headers))["state"]
            assert after == "after"
            _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/ops/{op['id']}/close",
                            json={"lease": task["lease"], "outcome": "applied" if found == "before" else "already"},
                            headers=headers))
        signals = {"reference": {"code": "fill", "amount": 1}, "lead": ["test", "gwp"],
                   "results": [{"method": ["test", "gwp"], "score": 0.5, "unit": "kg"}]}
        _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/settle",
                        json={"lease": task["lease"], "report": {"passed": True, "gates": []}, "signals": signals},
                        headers=headers))
        done.append(task)


def test_dry_run_materializes_absolute_values_and_writes_nothing(client, token, project):
    pid, _ids = _setup(client, token)
    order = _order(client, pid)
    before = model_fingerprint.content_digest("m-mild")
    order = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    assert model_fingerprint.content_digest("m-mild") == before
    t = _targets(order)
    assert set(t) == {"Shampoo Mild", "Shampoo Kids", "Shampoo New"}
    assert t["Shampoo New"]["verdict"] == "not_ready"
    mild = t["Shampoo Mild"]
    assert mild["verdict"] == "would_change"
    kinds = [(o["kind"], o.get("process"), o.get("uid")) for o in mild["ops"]]
    assert kinds == [("replace_supplier", "bottle", "bottle-1"), ("replace_supplier", "fill", "fill-1"),
                     ("set_parameter", None, None)]
    assert mild["ops"][0]["before"] == {"input": ["bg", "elec-de"]} and mild["ops"][0]["after"] == {
        "input": ["bg", "elec-fr"]}
    assert mild["ops"][2]["after"] == {"amount": 2.0}  # the factor became the value it gives
    assert order["dry_run_current"] is True and order["dry_run"]["counts"] == {"would_change": 2, "not_ready": 1}


def test_start_carries_out_settles_and_every_target_reports(client, token, project):
    pid, _ids = _setup(client, token)
    order = _order(client, pid)
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("Green power")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    again = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    assert again["run_id"] == started["run_id"]  # starting twice is one run
    run = _ok(client.get(f"{API}/runs/{started['run_id']}", headers=H))
    assert run["kind"] == "maintenance"
    _carry_out(client, token, started["run_id"], run_h)
    order = _ok(client.get(f"{API}/work-orders/{order['id']}", headers=H))
    t = _targets(order)
    assert t["Shampoo Mild"]["task"]["outcome"] == "changed"
    assert t["Shampoo New"]["task"]["outcome"] == "skipped"
    assert order["counts"]["outcome"] == {"changed": 2, "skipped": 1}
    assert _exchange("m-mild", "fill", "fill-1").input.key == ("bg", "elec-fr")
    with store.reading() as conn:
        binding = conn.execute("SELECT state FROM binding WHERE id = 'b-m-mild'").fetchone()
        ops = conn.execute("SELECT state, outcome FROM operation WHERE kind = 'apply_step'").fetchall()
    assert binding["state"] == "needs_review"
    assert {(o["state"], o["outcome"]) for o in ops} == {("done", "applied")}
    report = t["Shampoo Mild"]["task"]["report"]
    assert report["lead"]["after"] == 0.5
    # The audit files each step under its operation's id, so a step can be found from its journal line.
    with store.reading() as conn:
        journal = [r[0] for r in conn.execute(
            "SELECT id FROM operation WHERE task_id = ? AND kind = 'apply_step'", (t["Shampoo Mild"]["task"]["id"],))]
    assert len(journal) == 3
    for op in journal:
        entries = _ok(client.get(f"/api/v1/model/audit?turn={op}", headers=token))
        assert [e["database"] for e in entries] == ["m-mild"]

    # Restore: in place, the binding back to accepted (nothing it depended on changed), and back to the product
    # revision and publication the restored model is of — as if a worker had published it against newer data.
    reservation.release(held["token"])
    with store.writing() as conn:
        was = dict(conn.execute("SELECT product_revision_id, task_id, accepted_by FROM binding "
                                "WHERE id = 'b-m-mild'").fetchone())
        conn.execute("UPDATE binding SET product_revision_id = 'rev-later', task_id = NULL, accepted_by = NULL "
                     "WHERE id = 'b-m-mild'")
    backup = t["Shampoo Mild"]["backup"]["id"]
    plan = _ok(client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-12345678"}, headers=H))
    _ok(client.post("/api/v1/model/restore", headers={**token, "X-Prism-Turn": plan["op_id"]},
                    json={"database": plan["model"], "point": plan["point"], "expect_content": plan["expect_content"],
                          "force": plan["force"], "source": "ai"}))
    out = _ok(client.post(f"{API}/backups/{backup}/restored", json={"op_id": plan["op_id"]}, headers=H))
    assert out["binding_state"] == "accepted"
    assert _exchange("m-mild", "fill", "fill-1").input.key == ("bg", "elec-de")
    with store.reading() as conn:
        now = dict(conn.execute("SELECT product_revision_id, task_id, accepted_by FROM binding "
                                "WHERE id = 'b-m-mild'").fetchone())
    assert now == was
    r = client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-87654321"}, headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "backup_restored"


def test_a_restore_whose_answer_was_lost_is_finished_by_the_next_try(client, token, project):
    pid, _ids = _setup(client, token)
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("Green power")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    _carry_out(client, token, started["run_id"], run_h)
    reservation.release(held["token"])
    backup = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))["Shampoo Mild"]["backup"]["id"]

    def core(plan):
        return client.post("/api/v1/model/restore", headers={**token, "X-Prism-Turn": plan["op_id"]}, json={
            "database": plan["model"], "point": plan["point"], "expect_content": plan["expect_content"],
            "force": plan["force"], "source": "ai"})

    first = _ok(client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-11111111"}, headers=H))
    assert core(first).status_code == 200  # the core restored the model, but its answer never arrived
    _ok(client.post(f"{API}/backups/{backup}/restore-failed", json={"op_id": first["op_id"], "note": "timeout"},
                    headers=H))
    again = _ok(client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-22222222"}, headers=H))
    r = core(again)
    assert r.status_code == 200, r.text
    out = _ok(client.post(f"{API}/backups/{backup}/restored", json={"op_id": again["op_id"]}, headers=H))
    assert out["binding_state"] == "accepted"
    assert _exchange("m-mild", "fill", "fill-1").input.key == ("bg", "elec-de")


def _changed_mild(client, token) -> tuple[str, dict]:
    """A portfolio whose order changed Shampoo Mild: its id and the target."""
    pid, _ids = _setup(client, token)
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("Green power")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    _carry_out(client, token, started["run_id"], run_h)
    reservation.release(held["token"])
    return pid, _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))["Shampoo Mild"]


def test_a_restore_takes_back_the_task_the_results_name_as_the_models_origin(client, token, project):
    pid, target = _changed_mild(client, token)
    with store.reading() as conn:
        assert results._models(conn, pid)["b-m-mild"]["task_id"] == target["task"]["id"]
    backup = target["backup"]["id"]
    plan = _ok(client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-33333333"}, headers=H))
    _ok(client.post("/api/v1/model/restore", headers={**token, "X-Prism-Turn": plan["op_id"]},
                    json={"database": plan["model"], "point": plan["point"], "expect_content": plan["expect_content"],
                          "force": plan["force"], "source": "ai"}))
    _ok(client.post(f"{API}/backups/{backup}/restored", json={"op_id": plan["op_id"]}, headers=H))
    with store.reading() as conn:  # the model is again the one it was bound as, which no task of a run built
        assert results._models(conn, pid)["b-m-mild"]["task_id"] is None


def test_a_backup_freed_while_its_restore_is_planned_is_not_restored(client, token, project, monkeypatch):
    _pid, target = _changed_mild(client, token)
    backup = target["backup"]["id"]
    real = backups.point

    def freed_meanwhile(b: dict) -> dict:
        out = real(b)
        with store.writing() as conn:  # a free from another request, after the check and before the plan
            conn.execute("UPDATE backup SET freed_at = '2026-12-05T18:00:00+00:00' WHERE id = ?", (b["id"],))
        return out

    monkeypatch.setattr(backups, "point", freed_meanwhile)
    r = client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-44444444"}, headers=H)
    assert r.status_code == 410 and r.json()["error"]["code"] == "backup_expired", r.text
    with store.reading() as conn:  # nothing planned, so no retry later finds a restore without its backup
        assert conn.execute("SELECT COUNT(*) FROM operation WHERE kind = 'restore'").fetchone()[0] == 0


def test_start_refuses_a_dry_run_that_is_not_of_the_order_or_the_models_as_they_are(client, token, project):
    pid, _ids = _setup(client, token)
    order = _order(client, pid)
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    _ok(client.post(f"{API}/work-orders/{order['id']}", json={"selection": 'family = "Shampoo" and status = "accepted"'},
                    headers=H))
    r = client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "dry_run_outdated"
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    post(client, token, "/api/v1/model/exchanges/amount",
         {"activity_database": "m-kids", "activity_code": "fill", "uid": "fill-2", "amount": 3.0})
    r = client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=H)
    assert r.status_code == 409 and "m-kids" in r.json()["error"]["message"]


def test_an_ambiguous_supplier_waits_for_an_answer_and_a_choice_materializes_it(client, token, project):
    pid, _ids = _setup(client, token)
    plan = {"steps": [{"kind": "replace_supplier", "match": {"name": ELEC, "location": "DE"},
                       "replace_with": {"name": ELEC, "location": "*"}}]}
    order = _order(client, pid, selection='product.name = "Shampoo Mild" or product.name = "Shampoo Kids"', plan=plan)
    order = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    t = _targets(order)
    assert t["Shampoo Mild"]["verdict"] == "ambiguous"
    held = reservation.acquire("x")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    mild = t["Shampoo Mild"]["product_id"]
    _ok(client.post(f"{API}/work-orders/{order['id']}/targets/{mild}/answer",
                    json={"kind": "option", "database": "bg", "code": "elec-fr"}, headers=run_h))
    # Said before the start: the answered target follows the plan, the unanswered one waits for a decision.
    preview = _ok(client.get(f"{API}/work-orders/{order['id']}/start-preview", headers=H))
    assert preview == {"portfolio_id": pid, "agent": 0, "plan": 1, "none": 1}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    _carry_out(client, token, started["run_id"], run_h)
    t = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))
    assert t["Shampoo Mild"]["task"]["outcome"] == "changed"
    assert t["Shampoo Kids"]["task"]["outcome"] == "needs_decision"  # unanswered, the order says "decide"
    kids = t["Shampoo Kids"]["product_id"]
    _ok(client.post(f"{API}/work-orders/{order['id']}/targets/{kids}/answer", json={"kind": "agent"}, headers=run_h))
    preview = _ok(client.get(f"{API}/work-orders/{order['id']}/start-preview?follow=true", headers=H))
    assert preview == {"portfolio_id": pid, "agent": 1, "plan": 0, "none": 0}
    _ok(client.post(f"{API}/work-orders/{order['id']}/targets/{kids}/answer", json={"kind": "skip"}, headers=run_h))
    follow = _ok(client.post(f"{API}/work-orders/{order['id']}/follow-up", json={"settings": {}}, headers=run_h))
    t = _targets(follow["order"])
    assert t["Shampoo Kids"]["task"]["outcome"] == "skipped"


def test_a_choice_answers_only_the_step_that_was_ambiguous(client, token, project):
    pid, _ids = _setup(client, token)
    # German power is replaced by French, its amount doubled, then replaced again by a name two datasets carry.
    plan = {"steps": [
        {"kind": "replace_supplier", "match": {"name": ELEC, "location": "DE"},
         "replace_with": {"database": "bg", "code": "elec-fr"}},
        {"kind": "set_amount", "match": {"name": ELEC, "location": "FR"}, "factor": 2},
        {"kind": "replace_supplier", "match": {"name": ELEC, "location": "FR"},
         "replace_with": {"name": ELEC, "location": "*"}},
    ]}
    order = _order(client, pid, selection='product.name = "Shampoo Mild"', plan=plan)
    order = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    t = _targets(order)["Shampoo Mild"]
    assert t["verdict"] == "ambiguous" and {i["step"] for i in t["question"]["inputs"]} == {2}
    order = _ok(client.post(f"{API}/work-orders/{order['id']}/targets/{t['product_id']}/answer",
                            json={"kind": "option", "database": "bg", "code": "elec-de"}, headers=H))
    ops = _targets(order)["Shampoo Mild"]["ops"]
    by_step = {s: [o["kind"] for o in ops if o["step"] == s] for s in (0, 1, 2)}
    assert by_step[0] and set(by_step[0]) == {"replace_supplier"}  # the first step still goes to France
    assert by_step[1] and set(by_step[1]) <= {"set_amount", "set_formula"}  # and its amount is still doubled
    assert {tuple(o["after"]["input"]) for o in ops if o["step"] == 2} == {("bg", "elec-de")}


def test_a_target_still_under_way_is_not_restored_until_its_run_lets_it_go(client, token, project):
    """Cut off by a restart after its backup, a target waits in a paused run: restoring it then would have the
    resumed run carry its steps out again over the restored model. Restore waits until the run lets the target go;
    cancelling the rest of the run is the way there."""
    pid, _ids = _setup(client, token)
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("x")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
    backup = _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]},
                             headers=run_h))["backup_id"]
    reservation.release(held["token"])
    _ok(client.post(f"{API}/runs/sweep", headers=H))
    r = client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-12345678"}, headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "restore_task_open"
    _ok(client.post(f"{API}/runs/{started['run_id']}/state", json={"to": "cancelled"}, headers=H))
    _ok(client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-12345678"}, headers=H))


def test_a_conflicting_step_fails_the_target_and_keeps_its_backup(client, token, project):
    pid, _ids = _setup(client, token)
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("x")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
    begun = _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]},
                            headers=run_h))
    again = _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]},
                            headers=run_h))
    assert [o["id"] for o in again["ops"]] == [o["id"] for o in begun["ops"]]  # same journal, same backup
    assert again["backup_id"] == begun["backup_id"]
    with store.reading() as conn:
        assert conn.execute("SELECT state FROM binding WHERE id = 'b-m-mild'").fetchone()[0] == "incomplete"
    first = begun["ops"][0]
    _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/ops/{first['id']}/close",
                    json={"lease": task["lease"], "outcome": "conflict", "note": "neither before nor after"},
                    headers=run_h))
    out = _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/settle",
                          json={"lease": task["lease"], "report": {"passed": True, "gates": []}}, headers=run_h))
    assert out["outcome"] == "failed" and out["binding_state"] == "incomplete"
    t = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))
    assert t["Shampoo Mild"]["task"]["outcome"] == "failed" and t["Shampoo Mild"]["backup"]["id"]


def test_an_import_that_changes_bound_products_proposes_a_resync_order(client, token, project):
    pid, _ids = _setup(client, token)
    changed = [r[:] for r in ROWS]
    changed[0][4] = 300
    _, done = run_import(client, pid, xlsx(changed, HEADER), source_id=_SOURCES[pid])
    orders = _ok(client.get(f"{API}/portfolios/{pid}/work-orders", headers=H))
    assert [o["origin"] for o in orders] == ["resync"] and done["work_order_id"] == orders[0]["id"]
    order = _ok(client.post(f"{API}/work-orders/{orders[0]['id']}/dry-run", headers=H))
    t = _targets(order)
    assert list(t) == ["Shampoo Mild"] and t["Shampoo Mild"]["verdict"] == "ambiguous"
    assert order["ambiguous"] == "agent"


def _binding_states() -> dict[str, tuple[str, str | None]]:
    with store.reading() as conn:
        return {r["database"]: (r["state"], r["stale_reason"])
                for r in conn.execute("SELECT database, state, stale_reason FROM binding")}


def _deliver_changed(client, pid, *names: str) -> dict:
    """The next delivery of the list, with these products' volume changed: the import's answer."""
    changed = [r[:] for r in ROWS]
    for row in changed:
        if row[1] in names:
            row[4] += 50
    return run_import(client, pid, xlsx(changed, HEADER), source_id=_SOURCES[pid])[1]


def test_an_import_that_changes_a_products_data_leaves_its_reviewed_model_stale(client, token, project):
    """A model is accepted against the product data it was built from: a delivery that changes that data makes it
    stale at once, as it does one waiting for review — not only when someone next tries to accept it. A product the
    delivery left as it was keeps its accepted model."""
    pid, _ids = _setup(client, token)
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'needs_review' WHERE id = 'b-m-kids'")
    done = _deliver_changed(client, pid, "Shampoo Mild", "Shampoo Kids", "Shampoo New")
    assert done["outdated"] == 2 and done["work_order_id"]
    states = _binding_states()
    assert states["m-mild"] == ("stale", "The product data changed: volume.")
    assert states["m-kids"] == ("stale", "The product data changed: volume.")
    assert states["m-soap"] == ("accepted", None)
    shown = {p["name"]: p["model"] for p in products(client, pid)}
    assert shown["Shampoo Mild"]["state"] == "stale" and "volume" in shown["Shampoo Mild"]["stale_reason"]
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-kids"]}, headers=H))
    assert not out["results"][0]["accepted"] and "product data changed" in out["results"][0]["why"]
    # The order that brings them up to the new data still finds both.
    order = _ok(client.post(f"{API}/work-orders/{done['work_order_id']}/dry-run", headers=H))
    assert sorted(_targets(order)) == ["Shampoo Kids", "Shampoo Mild"]


@pytest.mark.parametrize("end", ["unchanged", "cancelled"])
def test_a_work_order_that_leaves_a_model_as_it_was_does_not_hand_back_an_acceptance_its_data_outgrew(
        client, token, project, end):
    """While a work order maintains a model its binding is incomplete, so a delivery in that time — the run paused
    for it — passes it by. When the order then leaves the model as it was — every step found done already, or the
    run cancelled before the first write — the binding goes back to its record only if its product data held."""
    pid, _ids = _setup(client, token)
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("x")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
    begun = _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]},
                            headers=run_h))
    reservation.release(held["token"])  # paused: the workspace takes a delivery again
    _deliver_changed(client, pid, "Shampoo Mild")
    assert _binding_states()["m-mild"][0] == "incomplete"  # the delivery leaves a model being maintained alone
    run_h = {**H, "X-Prism-Reservation": reservation.acquire("x")["token"]}
    if end == "unchanged":
        for op in begun["ops"]:
            _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/ops/{op['id']}/close",
                            json={"lease": task["lease"], "outcome": "already"}, headers=run_h))
        out = _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/settle",
                              json={"lease": task["lease"], "report": {"passed": True, "gates": []}}, headers=run_h))
        assert out == {"outcome": "unchanged", "binding_state": "stale"}
    else:
        _ok(client.post(f"{API}/tasks/{task['id']}/move",
                        json={"lease": task["lease"], "expect": ["provisioning"], "to": "interrupted"}, headers=run_h))
        _ok(client.post(f"{API}/runs/{started['run_id']}/state", json={"to": "cancelled"}, headers=run_h))
        t = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))
        assert t["Shampoo Mild"]["task"]["outcome"] == "skipped"
    assert _binding_states()["m-mild"] == ("stale", "Changed meanwhile: product data.")


def test_a_deleted_model_brought_back_after_its_data_changed_comes_back_stale(client, token, project):
    from prism_lca.orchestration import bindings

    pid, _ids = _setup(client, token)
    snapshots = {db: bindings.snapshot_database(db) for db in ("m-mild", "m-kids")}
    for db in snapshots:
        bindings.remove_database(db)
    _deliver_changed(client, pid, "Shampoo Mild")
    for db, snapshot in snapshots.items():
        bindings.restore_database(db, snapshot)
    states = _binding_states()
    assert states["m-mild"] == ("stale", "Changed meanwhile: product data.")
    assert states["m-kids"] == ("accepted", None)  # its data held: it comes back as it was


def test_a_delivery_and_its_resync_proposal_are_written_together(client, token, project, monkeypatch):
    """The proposal belongs to the import: a crash while it is written leaves neither, so importing the file again
    proposes it — were the delivery kept without it, the next import of the same file would change nothing and the
    proposal would never come. The draft is written once, already sending its ambiguous targets to the AI worker:
    there is no moment in which it would wait for a person."""
    from prism_lca.orchestration import work_orders

    pid, _ids = _setup(client, token)
    changed = [r[:] for r in ROWS]
    changed[0][4] = 300
    content = xlsx(changed, HEADER)

    def crash(_conn, _portfolio_id):
        raise RuntimeError("the process ended while the proposal was written")

    with monkeypatch.context() as m:
        m.setattr(work_orders, "check_portfolio", crash)
        with pytest.raises(RuntimeError):
            run_import(client, pid, content, source_id=_SOURCES[pid])
    assert _ok(client.get(f"{API}/portfolios/{pid}/work-orders", headers=H)) == []
    monkeypatch.setattr(work_orders, "update", lambda *a, **k: pytest.fail("the draft was written twice"))
    _, done = run_import(client, pid, content, source_id=_SOURCES[pid])
    (order,) = _ok(client.get(f"{API}/portfolios/{pid}/work-orders", headers=H))
    assert order["id"] == done["work_order_id"] and order["origin"] == "resync" and done["stats"]["changed"] == 1
    assert _ok(client.get(f"{API}/work-orders/{order['id']}", headers=H))["ambiguous"] == "agent"


def test_a_plan_is_refused_with_the_step_that_is_wrong(client, token, project):
    pid, _ids = _setup(client, token)
    bad = {"steps": [PLAN["steps"][1], {"kind": "set_parameter", "name": "a", "factor": 2, "amount": 3}]}
    r = client.post(f"{API}/portfolios/{pid}/work-orders", json={"title": "x", "selection": "", "plan": bad},
                    headers=H)
    assert r.status_code == 400 and r.json()["error"]["code"] == "plan_invalid"
    assert "step 2" in r.json()["error"]["message"]
    # An exception filters processes: a field of another context is refused with the plan, naming the right ones.
    wrong = {"steps": [PLAN["steps"][1]], "exceptions": ['name contains "consumer"']}
    r = client.post(f"{API}/plan/check", json={"plan": wrong}, headers=H)
    assert r.status_code == 400 and "process.name" in r.json()["error"]["message"]
    right = {"steps": [PLAN["steps"][1]], "exceptions": ['process.tags.any(dimension = "Life-cycle phase", value = "Use")']}
    assert client.post(f"{API}/plan/check", json={"plan": right}, headers=H).status_code == 200


def test_every_kind_of_step_materializes_and_a_model_without_a_match_is_unchanged(client, token, project):
    pid, _ids = _setup(client, token)
    plan = {"steps": [
        {"kind": "set_amount", "match": {"scope": "all", "name": "market for packaging glass"}, "factor": 2},
        {"kind": "set_amount", "match": {"scope": "all", "name": "part"}, "amount": 0.25},
        {"kind": "set_amount", "match": {"scope": "all", "name": ELEC}, "factor": 2},
        {"kind": "add_tag", "process": "reference", "dimension": "Life-cycle phase", "value": "Filling"},
        {"kind": "set_study_field", "field": "reference_year", "value": "2026"},
    ]}
    order = _order(client, pid, selection='product.name = "Shampoo Mild"', plan=plan)
    t = _targets(_ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H)))["Shampoo Mild"]
    assert t["verdict"] == "would_change"
    assert [(o["kind"], o["after"]) for o in t["ops"]] == [
        ("set_amount", {"amount": 0.25}),
        ("set_formula", {"formula": "(b / 100) * 2"}),
        ("set_amount", {"amount": 0.1}),
        ("add_tag", {"dimension": "Life-cycle phase", "value": "Filling"}),
        ("set_study_field", {"value": "2026"}),
    ]
    held = reservation.acquire("x")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    _carry_out(client, token, started["run_id"], run_h)
    reservation.release(held["token"])
    t = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))["Shampoo Mild"]
    assert t["task"]["outcome"] == "changed"
    assert _exchange("m-mild", "bottle", "bottle-2")["amount"] == 0.25
    assert _exchange("m-mild", "bottle", "bottle-1")["formula"] == "(b / 100) * 2"
    nothing = {"steps": [{"kind": "set_amount", "match": {"name": "market for packaging glass"}, "factor": 2}]}
    order = _order(client, pid, selection='product.name = "Shampoo Mild"', plan=nothing)
    t = _targets(_ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H)))["Shampoo Mild"]
    assert t["verdict"] == "no_match"
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=H))
    t = _targets(started["order"])["Shampoo Mild"]
    assert t["task"]["outcome"] == "unchanged"
    same = {"steps": [{"kind": "set_parameter", "name": "a", "amount": 1}]}
    order = _order(client, pid, selection='product.name = "Shampoo Mild"', plan=same)
    t = _targets(_ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H)))["Shampoo Mild"]
    assert t["verdict"] == "unchanged" and t["ops"] == []


def test_deleting_the_portfolio_takes_its_work_orders_and_backup_files(client, token, project):
    from prism_lca.orchestration import backups

    pid, _ids = _setup(client, token)
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("x")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    _carry_out(client, token, started["run_id"], run_h)
    files = list(backups.folder().glob("*"))
    assert files
    reservation.release(held["token"])
    _ok(client.post(f"{API}/portfolios/{pid}/delete", headers=H))
    assert not [f for f in backups.folder().glob("*") if f in files]
    with store.reading() as conn:
        assert conn.execute("SELECT COUNT(*) FROM work_order").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM backup").fetchone()[0] == 0


def test_a_cancelled_target_is_skipped_when_untouched_and_failed_when_changed_in_part(client, token, project):
    pid, _ids = _setup(client, token)
    order = _order(client, pid)
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("x")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    for apply_first in (True, False):
        task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
        begun = _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]},
                                headers=run_h))
        if apply_first:
            op = begun["ops"][0]
            path, body = _write(begun["model"], op)
            _ok(client.post(path, headers={**run_h, **token, "X-Prism-Turn": op["id"]}, json={**body, "source": "ai"}))
            _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/ops/{op['id']}/close",
                            json={"lease": task["lease"], "outcome": "applied"}, headers=run_h))
        _ok(client.post(f"{API}/tasks/{task['id']}/move",
                        json={"lease": task["lease"], "expect": ["provisioning"], "to": "interrupted"}, headers=run_h))
    _ok(client.post(f"{API}/runs/{started['run_id']}/state", json={"to": "cancelled"}, headers=run_h))
    t = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))
    outcomes = {name: t[name]["task"]["outcome"] for name in ("Shampoo Mild", "Shampoo Kids")}
    assert sorted(outcomes.values()) == ["failed", "skipped"]
    untouched = next(n for n, o in outcomes.items() if o == "skipped")
    with store.reading() as conn:
        states = dict(conn.execute("SELECT database, state FROM binding").fetchall())
    assert states[t[untouched]["model"]] == "accepted"
    assert states[t[next(n for n in outcomes if n != untouched)]["model"]] == "incomplete"


def test_a_change_in_words_without_a_plan_goes_to_the_ai_worker_for_every_target(client, token, project):
    pid, _ids = _setup(client, token)
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    r = client.post(f"{API}/work-orders/{order['id']}", json={"clear_plan": True}, headers=H)
    assert _ok(r)["plan"] is None
    r = client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H)
    assert r.status_code == 400 and r.json()["error"]["code"] == "plan_invalid"
    assert "Ambiguous targets" in r.json()["error"]["hint"]  # the control that hands them over
    _ok(client.post(f"{API}/work-orders/{order['id']}", json={"intent": "Use recycled PET for the bottle.",
                                                               "ambiguous": "agent"}, headers=H))
    order = _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    t = _targets(order)["Shampoo Mild"]
    assert t["verdict"] == "ambiguous" and "no plan" in t["question"]["why"]
    preview = _ok(client.get(f"{API}/work-orders/{order['id']}/start-preview", headers=H))
    assert preview == {"portfolio_id": pid, "agent": 1, "plan": 0, "none": 0}
    # A product another run that has not ended still holds is left out: nothing of it goes to the AI worker.
    with store.writing() as conn:
        rev = conn.execute("SELECT id FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                           (pid,)).fetchone()[0]
        conn.execute("INSERT INTO run (id, portfolio_id, title, state, profile_revision_id, settings, created_at, "
                     "updated_at) VALUES ('r-hold', ?, 'Earlier', 'interrupted', ?, '{}', '2026-01-01', '2026-01-01')",
                     (pid, rev))
        conn.execute("INSERT INTO task (id, run_id, product_id, product_revision_id, sort, state, updated_at) "
                     "SELECT 't-hold', 'r-hold', id, current_revision_id, 0, 'interrupted', '2026-01-01' "
                     "FROM product WHERE id = ?", (t["product_id"],))
    preview = _ok(client.get(f"{API}/work-orders/{order['id']}/start-preview", headers=H))
    assert preview == {"portfolio_id": pid, "agent": 0, "plan": 0, "none": 1}
    with store.writing() as conn:
        conn.execute("UPDATE run SET state = 'cancelled' WHERE id = 'r-hold'")
    held = reservation.acquire("x")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    # Shown no AI target, the start is refused now that the holding run has ended, and writes nothing.
    r = client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}, "ai_targets": 0}, headers=run_h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "start_preview_outdated", r.text
    assert _ok(client.get(f"{API}/work-orders/{order['id']}", headers=H))["state"] == "draft"
    # The AI target's requests are shared by every target the run takes: more of them than shown is refused too.
    r = client.post(f"{API}/work-orders/{order['id']}/start",
                    json={"settings": {}, "ai_targets": 1, "queued_targets": 0}, headers=run_h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "start_preview_outdated", r.text
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start",
                              json={"settings": {}, "ai_targets": 1, "queued_targets": 1}, headers=run_h))
    task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
    assert task["strategy"] == "agent"
    brief = _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))["work_order"]
    assert brief["intent"] == "Use recycled PET for the bottle." and brief["plan"] is None


def _agent_publishes(client, order_id, run_h) -> dict:
    """Start the order and let its AI worker publish the one target unchanged: what the binding comes to."""
    started = _ok(client.post(f"{API}/work-orders/{order_id}/start", json={"settings": {}}, headers=run_h))
    task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
    assert task["strategy"] == "agent"
    _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]}, headers=run_h))
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts", headers=run_h, json={
        "lease": task["lease"], "turn_id": f"turn-{task['id'][:8]}", "chat_id": "c1"}))
    _ok(client.post(f"{API}/attempts/{attempt['id']}/finish", headers=run_h, json={
        "status": "done", "summary": "done", "self_score": 70}))
    _ok(client.post(f"{API}/attempts/{attempt['id']}/end", json={"outcome": "answered", "cost_usd": 0}, headers=run_h))
    _ok(client.post(f"{API}/tasks/{task['id']}/after-turn", json={"lease": task["lease"], "attempt_id": attempt["id"]},
                    headers=run_h))
    _ok(client.post(f"{API}/tasks/{task['id']}/publish", headers=run_h, json={
        "lease": task["lease"], "attempt_id": attempt["id"], "report": {"passed": True}}))
    with store.reading() as conn:
        b = conn.execute("SELECT * FROM binding WHERE id = 'b-m-mild'").fetchone()
    return {"state": b["state"], "stale_reason": b["stale_reason"], "product_revision_id": b["product_revision_id"],
            "dependency": json.loads(b["dependency"])}


@pytest.mark.parametrize("origin", ["manual", "resync"])
def test_an_ai_worker_maintaining_a_model_leaves_what_it_was_not_asked_to_reconcile(client, token, project, origin):
    pid, ids = _setup(client, token)
    with store.reading() as conn:
        built = conn.execute("SELECT product_revision_id FROM binding WHERE id = 'b-m-mild'").fetchone()[0]
    changed = [r[:] for r in ROWS]
    changed[0][4] = 300  # Shampoo Mild's product data moves on after its model was built
    run_import(client, pid, xlsx(changed, HEADER), source_id=_SOURCES[pid])
    with store.reading() as conn:
        now = conn.execute("SELECT current_revision_id FROM product WHERE id = ?", (ids["Shampoo Mild"],)).fetchone()[0]
    assert now != built and _binding_states()["m-mild"][0] == "stale"
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    if origin == "resync":
        with store.writing() as conn:
            conn.execute("UPDATE work_order SET origin = 'resync' WHERE id = ?", (order["id"],))
    _ok(client.post(f"{API}/work-orders/{order['id']}", json={"clear_plan": True, "ambiguous": "agent",
                                                               "intent": "Use recycled PET for the bottle."}, headers=H))
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("x")
    out = _agent_publishes(client, order["id"], {**H, "X-Prism-Reservation": held["token"]})
    if origin == "resync":  # the order that reconciles the product data brings the model up to it
        assert out["state"] == "needs_review" and out["product_revision_id"] == now
        assert out["dependency"]["product_revision"] == now
    else:  # an unrelated order leaves the model behind its product data, and says so
        assert out["state"] == "stale" and "product data" in out["stale_reason"]
        assert out["product_revision_id"] == built and out["dependency"]["product_revision"] == built


def test_a_restore_puts_assumptions_and_knowledge_back_and_a_retired_assumption_selects_nothing(
        client, token, project):
    pid, _ids = _setup(client, token)
    kid = _ok(client.post(f"{API}/portfolios/{pid}/knowledge", headers=H, json={"entry": {
        "topic": "Cap", "statement": "Caps are PP.", "basis": "Typical.", "estimated": True}}))["entry"]["id"]
    order = _order(client, pid)
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("Green power")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    run_id = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))["run_id"]
    task_id = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))["Shampoo Mild"]["task"]["id"]
    # What the model rested on before the work order: an assumption and a knowledge entry at version 1.
    with store.writing() as conn:
        conn.execute("INSERT INTO attempt (id, task_id, n, turn_id, state, started_at) "
                     "VALUES ('at-early', ?, 99, 'turn-early', 'ended', '2026-01-01')", (task_id,))
        conn.execute("INSERT INTO assumption (id, key, task_id, attempt_id, target, statement, body, state, created_at) "
                     "VALUES ('A-cap', 'k-cap', ?, 'at-early', '{}', 'The cap weighs 3 g.', '{}', 'rendered', "
                     "'2026-01-01')", (task_id,))
        conn.execute("INSERT INTO knowledge_use (knowledge_id, version, binding_id, attempt_id, how, task_id, at) "
                     "VALUES (?, 1, 'b-m-mild', 'at-early', 'cap', ?, '2026-01-01')", (kid, task_id))
    _carry_out(client, token, run_id, run_h)

    def selects(text: str) -> bool:
        r = _ok(client.get(f"{API}/portfolios/{pid}/selection", params={"text": text}, headers=H))
        return any(m["name"] == "Shampoo Mild" for m in r["matches"])

    # What a later worker did: dropped the cap assumption, recorded another, and used the corrected entry.
    reservation.release(held["token"])
    _ok(client.post(f"{API}/knowledge/{kid}/replace", headers=H, json={
        "version": 1, "entry": {"statement": "Caps are PE."}, "reason": "The supplier says PE."}))
    with store.writing() as conn:
        conn.execute("UPDATE assumption SET body = '{\"dropped\": \"no cap\"}' WHERE id = 'A-cap'")
        conn.execute("INSERT INTO assumption (id, key, task_id, attempt_id, target, statement, body, state, created_at) "
                     "VALUES ('A-pump', 'k-pump', ?, 'at-early', '{}', 'The pump weighs 5 g.', '{}', 'rendered', "
                     "'2026-01-02')", (task_id,))
        conn.execute("UPDATE knowledge_use SET version = 2 WHERE binding_id = 'b-m-mild'")
    assert not selects('assumptions.any(statement contains "cap")')  # a dropped assumption no longer stands
    assert selects('assumptions.any(statement contains "pump")')

    backup = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))["Shampoo Mild"]["backup"]["id"]
    plan = _ok(client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-12345678"}, headers=H))
    _ok(client.post("/api/v1/model/restore", headers={**token, "X-Prism-Turn": plan["op_id"]},
                    json={"database": plan["model"], "point": plan["point"], "expect_content": plan["expect_content"],
                          "force": plan["force"], "source": "ai"}))
    out = _ok(client.post(f"{API}/backups/{backup}/restored", json={"op_id": plan["op_id"]}, headers=H))
    # The restored model used version 1, and the entry is at version 2 now: stale, never accepted again.
    assert out["binding_state"] == "stale"
    with store.reading() as conn:
        reason = conn.execute("SELECT stale_reason FROM binding WHERE id = 'b-m-mild'").fetchone()[0]
        uses = conn.execute("SELECT knowledge_id, version FROM knowledge_use WHERE binding_id = 'b-m-mild'").fetchall()
    assert kid in reason
    assert [tuple(u) for u in uses] == [(kid, 1)]
    assert selects('assumptions.any(statement contains "cap")')
    assert not selects('assumptions.any(statement contains "pump")')
