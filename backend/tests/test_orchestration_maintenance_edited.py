"""An AI worker that maintains a model for a work order learns what a person changed in it outside any run since a run
built it (orchestration/briefing.py ``work_order_of``): the audit line the stale reason quotes, the edits the model went
back to review with, and — from the model's hash against the one it was published with — that it changed in ways no
reason names. The work order clears the stale reason before its first write, so a retry learns it from the order's
backup, not from the binding."""
from __future__ import annotations

import json

import pytest
from test_orchestration_back_to_review import GWP, WATER, _back, _indicators, _water
from test_orchestration_import import API, H, run_import, xlsx
from test_orchestration_outdated import _amount, _binding_states, _ok
from test_orchestration_outdated import _published as _bound
from test_orchestration_work_orders import (
    _SOURCES,
    HEADER,
    ROWS,
    _carry_out,
    _order,
    _setup,
    _targets,
)

from prism_lca.engine import model_fingerprint, reservation
from prism_lca.engine._store import now_iso
from prism_lca.orchestration import accepting, returning, review, store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _results(db: str, methods: list) -> None:
    """What a publication stores beside the binding: the results under its fingerprint and the model's hash."""
    fp = model_fingerprint.compute(db, methods)
    with store.writing() as conn:
        review.store_results(conn, db, {"reference": {"code": "fill", "amount": 1},
                                        "results": [{"method": m, "score": 0.5, "unit": "kg"} for m in methods]},
                             fp["fingerprint"], fp["model"])
        conn.execute("UPDATE binding SET fingerprint = ? WHERE database = ?", (fp["fingerprint"], db))


def _published(pid: str) -> None:
    """The three models as a run publishes them (test_orchestration_outdated), with their results stored."""
    _bound(pid)
    for db in ("m-mild", "m-kids", "m-soap"):
        _results(db, accepting.target(f"b-{db}")["methods"])


def _agent_order(client, pid: str, origin: str = "user") -> dict:
    """A work order in words for Shampoo Mild that goes to the AI worker, dry run made."""
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    if origin != "user":
        with store.writing() as conn:
            conn.execute("UPDATE work_order SET origin = ? WHERE id = ?", (origin, order["id"]))
    _ok(client.post(f"{API}/work-orders/{order['id']}", json={"clear_plan": True, "ambiguous": "agent",
                                                               "intent": "Use recycled PET for the bottle."}, headers=H))
    return _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))


def _carried_out(client, token, pid: str) -> dict:
    """A work order with a plan for Shampoo Mild (test_orchestration_work_orders), carried out to its end: its model
    published again, waiting for review."""
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("Green power")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    _carry_out(client, token, started["run_id"], run_h)
    reservation.release(held["token"])
    assert _binding_states()["m-mild"] == ("needs_review", None)
    return order


def _task(client, order: dict) -> tuple[dict, dict]:
    """The order started: its one AI task and the headers of the run that holds the workspace."""
    run_h = {**H, "X-Prism-Reservation": reservation.acquire("Green power")["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
    assert task["strategy"] == "agent"
    return task, run_h


def _told(client, task: dict) -> dict:
    brief = _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))
    assert brief["outdated"] is None  # a work order says it its own way
    return brief["work_order"]


def test_a_hand_correction_reaches_the_worker_before_and_after_the_order_clears_the_reason(client, token, project):
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    state, reason = _binding_states()["m-mild"]
    assert state == "stale" and "0.07" in reason
    task, run_h = _task(client, _agent_order(client, pid))
    first = _told(client, task)
    assert first["handed_in"] is True
    [line] = first["edited"]["recorded"]
    assert "0.07" in line and not line.startswith("Changed outside a run") and not line.endswith("."), line
    # The stale reason names only the first edit: there may be more.
    assert first["edited"]["more"] is True
    _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]}, headers=run_h))
    assert _binding_states()["m-mild"] == ("incomplete", None)
    # The worker's first attempt changes the model; its next attempt is told the same, from the order's backup.
    _amount(client, token, "m-mild", 0.09, headers={**run_h, "X-Prism-Turn": "turn-worker"})
    assert _told(client, task) == first


def test_a_correction_behind_another_first_reason_is_told_by_the_fingerprint(client, token, project):
    """The product data changed first, so the stale reason speaks of it; the hand correction after it changed the
    model without a word on record. The worker learns that it was changed, not what."""
    pid, ids = _setup(client, token)
    _published(pid)
    changed = [r[:] for r in ROWS]
    changed[0][4] = 300
    run_import(client, pid, xlsx(changed, HEADER), source_id=_SOURCES[pid])
    assert _binding_states()["m-mild"] == ("stale", "The product data changed: volume.")
    _amount(client, token, "m-mild", 0.07)
    assert _binding_states()["m-mild"][1] == "The product data changed: volume."
    task, _run_h = _task(client, _agent_order(client, pid, origin="resync"))
    told = _told(client, task)
    assert told["product_changes"] and told["edited"] == {"recorded": [], "more": True}


def test_a_model_as_it_was_handed_in_is_said_to_carry_no_correction(client, token, project):
    pid, _ids = _setup(client, token)
    _published(pid)
    told = _told(client, _task(client, _agent_order(client, pid))[0])
    assert told["handed_in"] is True and told["edited"] is None


def test_an_edit_taken_back_is_not_named(client, token, project):
    """The undo leaves the model outdated with the edit in its reason (an undo does not make it current again), but
    it is what was handed in: there is no correction to keep."""
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    _ok(client.post("/api/v1/model/undo", json={"database": "m-mild"}, headers=token))
    assert "0.07" in _binding_states()["m-mild"][1]
    assert _told(client, _task(client, _agent_order(client, pid))[0])["edited"] is None


def test_the_edits_a_model_went_back_to_review_with_are_told_after_it_was_accepted(client, token, project):
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    _back(client, pid, ["b-m-mild"])
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    assert _binding_states()["m-mild"] == ("accepted", None)
    told = _told(client, _task(client, _agent_order(client, pid))[0])
    [line] = told["edited"]["recorded"]
    assert "0.07" in line and told["edited"]["more"] is False  # accepted as it stands since


def test_a_model_no_run_handed_in_is_not_said_to_have_been(client, token, project):
    """A model an earlier run left incomplete: whatever differs in it, nobody can tell who changed it."""
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'incomplete', stale_reason = NULL WHERE database = 'm-mild'")
    told = _told(client, _task(client, _agent_order(client, pid))[0])
    assert told["handed_in"] is False and told["edited"] is None



def test_a_model_a_work_order_published_with_its_run_s_indicators_is_not_said_to_be_changed(client, token, project):
    """A work order publishes a model with the indicators of its run, while the model stays built against the profile
    it was built on (bindings.py ``kept_dependency``): taken with that profile's indicators its fingerprint differs
    from the published one, though nobody touched the model. Its hash does not."""
    pid, _ids = _setup(client, token)
    _water()
    _published(pid)
    _indicators(client, pid, [GWP, WATER])
    _results("m-mild", [GWP, WATER])  # what the earlier order's publication left
    with store.writing() as conn:
        conn.execute("UPDATE binding SET stale_reason = 'Changed while it was built: profile (indicators).' "
                     "WHERE database = 'm-mild'")
    assert accepting.target("b-m-mild")["methods"] == [GWP]
    assert _told(client, _task(client, _agent_order(client, pid))[0])["edited"] is None


def test_an_edit_taken_back_and_another_made_names_the_first_as_on_record(client, token, project):
    """The stale reason keeps quoting the first edit after its undo, and the second moves the model's hash: the line
    goes to the worker as what is on record, with ``more`` — the briefing tells it that the model as it is now counts
    (workOrderBriefing.ts ``editedBlock``)."""
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    _ok(client.post("/api/v1/model/undo", json={"database": "m-mild"}, headers=token))
    _ok(client.post("/api/v1/study", json={"database": "m-mild", "goal": "A label claim."}, headers=token))
    edited = _told(client, _task(client, _agent_order(client, pid))[0])["edited"]
    assert "0.07" in edited["recorded"][0] and edited["more"] is True


def test_a_model_a_work_order_published_with_newer_indicators_goes_back_without_an_unnamed_change(
        client, token, project):
    """Back to review compares the model's hash with the one its publication stored, not a fingerprint taken with
    the indicators of the profile it is built against: the note says the indicators changed, not that the model did,
    and a work order after its acceptance hears of no hand correction."""
    from test_orchestration_back_to_review import _binding

    pid, _ids = _setup(client, token)
    _water()
    _published(pid)
    _indicators(client, pid, [GWP, WATER])
    _results("m-mild", [GWP, WATER])  # what the earlier order's publication left
    _back(client, pid, ["b-m-mild"])
    assert _binding("m-mild")["after_build"]["changes"] == ["indicators added: test › water"]
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    assert _told(client, _task(client, _agent_order(client, pid))[0])["edited"] is None


def test_a_restore_puts_back_the_correction_and_what_a_later_order_learns_of_it(client, token, project):
    """Corrected by hand, then changed by a work order, then restored: the model holds the correction again, and its
    binding goes back to the record it had — outdated by that edit, with the results it was published with — so the
    next work order's worker is told of it."""
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    reason = _binding_states()["m-mild"][1]
    order = _carried_out(client, token, pid)
    _restore(client, token, _backup_of(client, order))
    assert _binding_states()["m-mild"] == ("stale", reason)
    edited = _told(client, _task(client, _agent_order(client, pid))[0])["edited"]
    assert "0.07" in edited["recorded"][0] and edited["more"] is True


def test_a_correction_made_before_an_earlier_order_still_reaches_a_later_one(client, token, project):
    """Corrected by hand, then maintained by a work order with a plan, published and accepted: the correction is in
    the accepted model, and the next work order's worker still hears of it, from the earlier order's backup."""
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    _carried_out(client, token, pid)
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    edited = _told(client, _task(client, _agent_order(client, pid))[0])["edited"]
    assert len(edited["recorded"]) == 1 and "0.07" in edited["recorded"][0], edited


def test_a_change_the_hash_told_on_the_way_back_to_review_reaches_a_later_order(client, token, project):
    """Outdated by its indicators first, then edited by hand (the stale reason keeps naming the indicators), then
    given back to review without a run: the note says the model changed, and a work order after its acceptance
    hears that it was changed outside a run, though not where."""
    from test_orchestration_back_to_review import _binding

    pid, _ids = _setup(client, token)
    _water()
    _published(pid)
    _indicators(client, pid, [GWP, WATER])
    _amount(client, token, "m-mild", 0.08)
    _back(client, pid, ["b-m-mild"])
    assert returning.CHANGED_MODEL in _binding("m-mild")["after_build"]["changes"]
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    assert _told(client, _task(client, _agent_order(client, pid))[0])["edited"] == {"recorded": [], "more": True}


def test_a_method_is_compared_with_the_hash_its_result_was_stored_with(client, token, project):
    """Back to review tells an edited or deleted method from a changed model: each method's hash against the one
    stored beside its result, only for the publication the binding names."""
    _setup(client, token)
    digest = model_fingerprint.methods_digest([tuple(GWP)])

    def rows(method, method_hash, fingerprint="fp"):
        return [{"scenario": "", "fingerprint": fingerprint, "method": review.method_key(method),
                 "method_hash": method_hash}]

    assert returning._methods_moved(rows(GWP, digest), "fp") is False
    assert returning._methods_moved(rows(GWP, "other"), "fp") is True
    assert returning._methods_moved(rows(["test", "deleted since"], "other"), "fp") is True
    assert returning._methods_moved(rows(GWP, "other", fingerprint="earlier"), "fp") is False


def _restore(client, token, backup: str) -> None:
    """A backup put back the way the main process does it."""
    plan = _ok(client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-12345678"}, headers=H))
    _ok(client.post("/api/v1/model/restore", headers={**token, "X-Prism-Turn": plan["op_id"]},
                    json={"database": plan["model"], "point": plan["point"], "expect_content": plan["expect_content"],
                          "force": plan["force"], "source": "ai"}))
    _ok(client.post(f"{API}/backups/{backup}/restored", json={"op_id": plan["op_id"]}, headers=H))


def _queued_build(client, pid: str, ids: dict) -> dict:
    """A build run for Shampoo Mild, queued and cancelled: its task already names the model, and built nothing."""
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": [ids["Shampoo Mild"]],
                                                                "title": "Rebuild"}, headers=H))["run"]
    _ok(client.post(f"{API}/runs/{run['id']}/state", json={"to": "cancelled"}, headers=H))
    with store.reading() as conn:
        task = conn.execute("SELECT id, run_id FROM task WHERE run_id = ? AND binding_id = 'b-m-mild'",
                            (run["id"],)).fetchone()
    assert task is not None
    return dict(task)


def _built_by(task: dict) -> None:
    """The build task as if it had published the model anew."""
    with store.writing() as conn:
        conn.execute("INSERT INTO event (run_id, task_id, at, kind) VALUES (?, ?, ?, 'published')",
                     (task["run_id"], task["id"], now_iso()))


def _backup_of(client, order: dict) -> str:
    return _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))["Shampoo Mild"]["backup"]["id"]


def test_a_build_queued_and_cancelled_keeps_what_earlier_orders_learned_and_one_that_published_drops_it(
        client, token, project):
    """The history ends where a run last built the model, which is where it published one: a build run queued and
    cancelled built nothing."""
    pid, ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    _carried_out(client, token, pid)
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'stale', stale_reason = 'The product data changed: volume.' "
                     "WHERE id = 'b-m-mild'")
    rebuild = _queued_build(client, pid, ids)
    task, _run_h = _task(client, _agent_order(client, pid))
    edited = _told(client, task)["edited"]
    assert len(edited["recorded"]) == 1 and "0.07" in edited["recorded"][0], edited
    _built_by(rebuild)  # had it published, it would have built the model anew
    assert _told(client, task)["edited"] is None


def test_an_earlier_order_on_an_unfinished_model_says_nothing_of_a_person(client, token, project):
    """An order that left its model unfinished left its own changes in it: the next order's backup holds a model
    that differs from its last publication, and no person changed it."""
    pid, _ids = _setup(client, token)
    _published(pid)
    backup = _backup_of(client, _carried_out(client, token, pid))
    with store.writing() as conn:
        row = conn.execute("SELECT binding FROM backup WHERE id = ?", (backup,)).fetchone()
        was = {**json.loads(row["binding"]), "state": "incomplete"}
        conn.execute("UPDATE backup SET binding = ?, fingerprint = 'a model an order left half done' WHERE id = ?",
                     (json.dumps(was), backup))
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    assert _told(client, _task(client, _agent_order(client, pid))[0])["edited"] is None


def test_an_order_whose_model_a_restore_replaced_says_nothing_of_it(client, token, project):
    """Maintained, corrected by hand, maintained again, then put back to before the first order: the correction is
    gone with the model the second order started from, so the next order hears nothing of it."""
    pid, _ids = _setup(client, token)
    _published(pid)
    first = _carried_out(client, token, pid)
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    _amount(client, token, "m-mild", 0.09)
    assert _binding_states()["m-mild"][0] == "stale"
    _carried_out(client, token, pid)
    _restore(client, token, _backup_of(client, first))
    assert _told(client, _task(client, _agent_order(client, pid))[0])["edited"] is None


def test_a_restore_of_a_later_backup_brings_back_what_an_earlier_restore_dropped(client, token, project):
    """Maintained, corrected by hand, maintained twice more, put back to before the first order, then to before the
    third: the model holds the correction again, and the next order hears of it from the second order's backup."""
    pid, _ids = _setup(client, token)
    _published(pid)
    first = _carried_out(client, token, pid)
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    _amount(client, token, "m-mild", 0.09)
    _carried_out(client, token, pid)
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    third = _carried_out(client, token, pid)
    _restore(client, token, _backup_of(client, first))
    _restore(client, token, _backup_of(client, third))
    edited = _told(client, _task(client, _agent_order(client, pid))[0])["edited"]
    assert len(edited["recorded"]) == 1 and "0.09" in edited["recorded"][0], edited


def test_a_restore_from_before_a_build_brings_back_what_the_build_cut_off(client, token, project):
    """Corrected by hand, maintained twice, built anew by a run, then put back to before the second order: the model
    holds the correction again, so the history the build cut off counts again."""
    pid, ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    _carried_out(client, token, pid)
    _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    second = _carried_out(client, token, pid)
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'stale', stale_reason = 'The product data changed: volume.' "
                     "WHERE id = 'b-m-mild'")
    _built_by(_queued_build(client, pid, ids))
    _restore(client, token, _backup_of(client, second))
    edited = _told(client, _task(client, _agent_order(client, pid))[0])["edited"]
    assert len(edited["recorded"]) == 1 and "0.07" in edited["recorded"][0], edited
