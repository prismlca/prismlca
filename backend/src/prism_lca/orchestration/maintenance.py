"""Carrying out a work order on one model, and taking it back: the journal of its operations, the backup before the
first of them, the end of each target, and the restore.

**What every target comes to** (``outcome``): ``changed`` (its content differs from the backup), ``unchanged``,
``skipped``, ``needs_decision`` or ``failed``. :func:`outcome_for` is the one table that answers it for every
state a task can end in; the board, the work order and its answer all ask it.

**Before the first write** (:func:`begin`): the backup (backups.py), then — in one transaction — the binding goes to
``incomplete`` (a model being changed is not a reviewed model) and every operation of the target is written down
with a deterministic id (``op`` + 20 hex of the task, its number and what it does). A retry finds the same rows; one
whose payload differs is refused, never quietly carried out instead. The main process then runs each operation
under its id as the turn: it reads the state, compares it with ``before`` and ``after``, writes only from
``before``, and closes the operation as ``applied``, ``already`` (the target value was there), ``conflict`` (neither)
or ``failed``.

**The end** (:func:`settle`), inside the run's commit boundary: the content digest says whether the model changed
at all; a changed one whose gates passed is published for review as a build would be, an unchanged one gets its
binding back as it was (``stale`` instead, if its product data, knowledge, profile or rules moved on meanwhile:
bindings.py ``back_to``), and a failed one keeps its binding ``incomplete`` (it needs attention) and its backup.

**The restore** (:func:`plan_restore`, :func:`restored`) puts a model back from its backup in place (core
engine/model_restore.py, called by the main process). Before it, a second backup holds the state it replaces. After
it, the binding returns to its record from before the work order — ``accepted`` included — only if everything it
depended on is as it was: the model and method hash, the product revision, what of the profile and rules models
are built against (basis.py), the knowledge versions. Otherwise it is ``stale``, with the reason. A model that was
outdated before the work order is outdated again, with its own reason unless something else changed since, and with
the results it was published with.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from typing import Any

from prism_lca.engine import model_fingerprint, reservation
from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import backups, basis, bindings, knowledge_seen, review, store
from prism_lca.orchestration.model_index import index
from prism_lca.orchestration.runs import FINAL, event

OUTCOMES = ("changed", "unchanged", "skipped", "needs_decision", "failed")
OP_OUTCOMES = ("applied", "already", "conflict", "failed")


def outcome_for(state: str | None, result: str | None, outcome: str | None, strategy: str | None) -> str | None:
    """What a maintenance task came to; None while it is under way (and for a task that builds a model)."""
    if outcome:
        return outcome
    if not strategy:
        return None
    if state == "finished":
        return "skipped" if result == "deferred" else None
    if state == "waiting_for_decision":
        return "needs_decision"
    if state in ("taken_over", "cancelled"):
        return "skipped"
    if state in ("failed", "needs_attention"):
        return "failed"
    return None


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def op_id(task_id: str, seq: int, payload: dict) -> str:
    return "op" + hashlib.sha256(f"{task_id}|{seq}|{_dump(payload)}".encode()).hexdigest()[:20]


def _task(conn: sqlite3.Connection, task_id: str, lease: int) -> sqlite3.Row:
    task = conn.execute("SELECT * FROM task WHERE id = ?", (task_id,)).fetchone()
    if task is None or task["lease"] != lease or task["state"] in ("finished", "cancelled", "taken_over"):
        raise PrismError("This task is no longer this worker's.", code="task_lost", status_code=409)
    if task["strategy"] not in ("apply_plan", "agent"):
        raise PrismError("This task does not maintain a model.", code="invalid_value", status_code=409)
    return task


def _target(conn: sqlite3.Connection, task: sqlite3.Row) -> sqlite3.Row:
    t = conn.execute("SELECT * FROM work_target WHERE run_id = ? AND product_id = ?",
                     (task["run_id"], task["product_id"])).fetchone()
    if t is None:
        raise PrismError("The task's target is gone.", code="invalid_value", status_code=409)
    return t


def _binding(conn: sqlite3.Connection, task: sqlite3.Row) -> sqlite3.Row:
    b = conn.execute("SELECT * FROM binding WHERE id = ? AND state != 'deleted'", (task["binding_id"],)).fetchone()
    if b is None:
        raise PrismError("The product's model is gone.", code="backup_no_model", status_code=409)
    return b


def _journal(conn: sqlite3.Connection, task: sqlite3.Row, ops: list[dict]) -> list[dict]:
    out = []
    now = now_iso()
    for o in ops:
        payload = {k: v for k, v in o.items() if k not in ("label", "to")}
        oid = op_id(task["id"], o["seq"], payload)
        row = conn.execute("SELECT * FROM operation WHERE id = ?", (oid,)).fetchone()
        if row is None:
            if conn.execute("SELECT 1 FROM operation WHERE task_id = ? AND step = ? AND kind = 'apply_step'",
                            (task["id"], str(o["seq"]))).fetchone():
                raise PrismError("The task's operations were written down differently before; they are not "
                                 "carried out in another form.", code="journal_mismatch", status_code=409)
            conn.execute(
                "INSERT INTO operation (id, task_id, kind, target, state, step, before, after, payload, created_at, "
                "updated_at) VALUES (?, ?, 'apply_step', ?, 'planned', ?, ?, ?, ?, ?, ?)",
                (oid, task["id"], _dump(payload), str(o["seq"]), _dump(o.get("before")), _dump(o.get("after")),
                 _dump(payload), now, now))
            row = conn.execute("SELECT * FROM operation WHERE id = ?", (oid,)).fetchone()
        out.append({**o, "id": oid, "state": row["state"], "outcome": row["outcome"]})
    return out


def begin(task_id: str, lease: int) -> dict:
    """Back the model up and write its operations down; the binding is ``incomplete`` from here on. A target with
    nothing to do ends at once as ``unchanged``."""
    with store.reading() as conn:
        task = _task(conn, task_id, lease)
        target = _target(conn, task)
        binding = _binding(conn, task)
    ops = _load(target["ops"]) or []
    if task["strategy"] == "apply_plan" and not ops:
        with store.writing() as conn:
            task = _task(conn, task_id, lease)
            conn.execute("UPDATE task SET state = 'finished', result = 'done', outcome = 'unchanged', note = ?, "
                         "updated_at = ? WHERE id = ?", ("The model already was as the plan says.", now_iso(), task_id))
            event(conn, task["run_id"], task_id, "maintained", {"outcome": "unchanged"})
        return {"done": True, "outcome": "unchanged"}
    backup = backups.take(task_id)
    with store.writing() as conn:
        task = _task(conn, task_id, lease)
        binding = _binding(conn, task)
        if binding["state"] != "incomplete":
            conn.execute("UPDATE binding SET state = 'incomplete', stale_reason = NULL, updated_at = ? WHERE id = ?",
                         (now_iso(), binding["id"]))
        journal = _journal(conn, task, ops) if task["strategy"] == "apply_plan" else []
        event(conn, task["run_id"], task_id, "backed_up", {"backup": backup["id"]})
    return {"done": False, "model": binding["database"], "birth": binding["birth"], "backup_id": backup["id"],
            "ops": journal}


def close_op(task_id: str, lease: int, op: str, outcome: str, note: str | None = None) -> dict:
    if outcome not in OP_OUTCOMES:
        raise PrismError(f"outcome is one of {', '.join(OP_OUTCOMES)}.", code="invalid_value", status_code=400)
    with store.writing() as conn:
        _task(conn, task_id, lease)
        row = conn.execute("SELECT * FROM operation WHERE id = ? AND task_id = ?", (op, task_id)).fetchone()
        if row is None:
            raise PrismError("That operation is not the task's.", code="invalid_value", status_code=404)
        state = "done" if outcome in ("applied", "already") else "conflict"
        conn.execute("UPDATE operation SET state = ?, outcome = ?, note = ?, updated_at = ? WHERE id = ?",
                     (state, outcome, (note or "")[:1000] or None, now_iso(), op))
    return {"id": op, "state": state, "outcome": outcome}


def op_state(task_id: str, lease: int, op: str) -> dict:
    """What a journaled operation finds in the model now (step_state.py)."""
    from prism_lca.orchestration import step_state

    with store.reading() as conn:
        task = _task(conn, task_id, lease)
        binding = _binding(conn, task)
        row = conn.execute("SELECT payload, before, after FROM operation WHERE id = ? AND task_id = ? AND "
                           "kind = 'apply_step'", (op, task_id)).fetchone()
    if row is None:
        raise PrismError("That operation is not the task's.", code="invalid_value", status_code=404)
    payload = _load(row["payload"])
    return {"id": op, **step_state.state(binding["database"], {**payload, "before": _load(row["before"]),
                                                                "after": _load(row["after"])})}


# -- the end of a target --------------------------------------------------------------------------------
def _lead(results: list[dict] | dict, lead_key: str | None) -> float | None:
    if not lead_key:
        return None
    if isinstance(results, dict):
        r = results.get(lead_key)
        return r.get("score") if r else None
    for r in results:
        if r.get("method") == lead_key and not r.get("scenario"):
            return r.get("score")
    return None


def settle(task_id: str, lease: int, report: dict, signals: dict | None, methods: list | None) -> dict:
    """A deterministic target's end, inside the run's commit boundary (the caller holds it)."""
    with store.reading() as conn:
        task = _task(conn, task_id, lease)
        binding = _binding(conn, task)
        backup = backups.row(conn, task_id, "before_task")
    if backup is None:
        raise PrismError("The task has no backup; it has not begun.", code="invalid_value", status_code=409)
    fingerprint = model_fingerprint.compute(binding["database"], methods)
    content = model_fingerprint.content_digest(binding["database"])
    with store.writing() as conn:
        task = _task(conn, task_id, lease)
        binding = _binding(conn, task)
        ops = [dict(r) for r in conn.execute(
            "SELECT step, kind, outcome, note FROM operation WHERE task_id = ? AND kind = 'apply_step' "
            "ORDER BY CAST(step AS INTEGER)", (task_id,))]
        lead_key = review.method_key((signals or {}).get("lead")) if (signals or {}).get("lead") else None
        before_lead = _lead(_load(backup["results"]) or [], lead_key)
        bad = [o for o in ops if o["outcome"] not in ("applied", "already")]
        now = now_iso()
        if bad or not report.get("passed"):
            outcome = "failed"
            why = (f"Step {int(bad[0]['step']) + 1} ended as {bad[0]['outcome'] or 'not carried out'}: "
                   f"{bad[0]['note'] or ''}" if bad else
                   "A check failed: " + "; ".join(f"{g.get('gate')}: {g.get('detail', '')}"
                                                  for g in report.get("gates", []) if not g.get("ok"))[:600])
            conn.execute("UPDATE task SET state = 'needs_attention', outcome = 'failed', note = ?, report = ?, "
                         "updated_at = ? WHERE id = ?", (why[:2000], _dump({"ops": ops, "gates": report}), now, task_id))
            state = binding["state"]
        elif content == backup["content"]:
            outcome = "unchanged"
            was = _load(backup["binding"]) or {}
            state, reason = bindings.back_to(conn, binding["id"], was.get("state"), was.get("stale_reason"))
            conn.execute("UPDATE binding SET state = ?, stale_reason = ?, updated_at = ? WHERE id = ?",
                         (state, reason, now, binding["id"]))
            conn.execute("UPDATE task SET state = 'finished', result = 'done', outcome = 'unchanged', report = ?, "
                         "updated_at = ? WHERE id = ?", (_dump({"ops": ops}), now, task_id))
        else:
            outcome = "changed"
            dependency, changed = bindings.kept_dependency(conn, task, binding, fingerprint)
            state = "stale" if changed else "needs_review"
            kept = review.clean_signals(conn, signals, binding["id"])
            conn.execute(
                "UPDATE binding SET state = ?, stale_reason = ?, fingerprint = ?, fp_schema = ?, dependency = ?, "
                "gate_report = ?, signals = ?, updated_at = ? WHERE id = ?",
                (state, f"Changed meanwhile: {', '.join(changed)}." if changed else None, fingerprint.get("fingerprint"),
                 fingerprint.get("schema"), _dump(dependency), _dump(report), _dump(kept), now, binding["id"]))
            review.store_results(conn, binding["database"], kept, fingerprint.get("fingerprint"), fingerprint.get("model"))
            after_lead = _lead(review.results_of(conn, binding["database"], fingerprint.get("fingerprint")), lead_key)
            conn.execute(
                "UPDATE task SET state = 'finished', result = 'done', outcome = 'changed', report = ?, updated_at = ? "
                "WHERE id = ?", (_dump({"ops": ops, "lead": {"method": _load(lead_key) if lead_key else None,
                                                             "before": before_lead, "after": after_lead}}), now, task_id))
        index.mark_stale(conn, binding["database"])
        event(conn, task["run_id"], task_id, "maintained", {"outcome": outcome, "binding": state})
    return {"outcome": outcome, "binding_state": state}


def after_agent_publish(task_id: str, content: str) -> str | None:
    """An AI worker's target ended published: changed or unchanged by the content digest against the backup. An
    accepted model the worker left as it was, for the same product data and with the same fingerprint (upstream
    models, parameters and methods included), stays accepted: what the person accepted is still what it holds and
    what it results in, and the publish (bindings.py) put it up for review only because it publishes every model
    that way. Returns the binding's state when it went back to accepted, else None."""
    with store.writing() as conn:
        backup = backups.row(conn, task_id, "before_task")
        if backup is None:
            return None
        outcome = "unchanged" if content == backup["content"] else "changed"
        conn.execute("UPDATE task SET outcome = ? WHERE id = ?", (outcome, task_id))
        was = _load(backup["binding"]) or {}
        if outcome == "unchanged" and was.get("state") == "accepted" and was.get("accepted_at"):
            kept = conn.execute(
                "UPDATE binding SET state = 'accepted', stale_reason = NULL, updated_at = ? WHERE id = ? "
                "AND state = 'needs_review' AND accepted_at IS ? AND product_revision_id IS ? AND fingerprint IS ? "
                "AND fp_schema IS ?",
                (now_iso(), backup["binding_id"], was["accepted_at"], was.get("product_revision_id"),
                 was.get("fingerprint"), was.get("fp_schema")))
            if kept.rowcount:
                return "accepted"
        return None


#: Task states a maintenance target can end in without settle or publish.
_ENDED = ("finished", "needs_attention", "cancelled", "taken_over")


def ended(task_id: str) -> None:
    """A target that ended without settle or publish — deferred by its AI worker, given to a person after its
    last attempt, cancelled, taken over: what it came to, read from its model against its backup. A model left
    as it was gets its binding back as recorded (not for a take-over: the model is the person's now), ``stale`` if
    its product data, knowledge, profile or rules moved on meanwhile; one that was changed partly is ``failed``, and
    its backup puts it back."""
    with store.reading() as conn:
        task = conn.execute("SELECT * FROM task WHERE id = ?", (task_id,)).fetchone()
        if (task is None or task["strategy"] not in ("apply_plan", "agent") or task["outcome"]
                or task["state"] not in _ENDED):
            return
        backup = backups.row(conn, task_id, "before_task")
        binding = conn.execute("SELECT * FROM binding WHERE id = ? AND state != 'deleted'",
                               (task["binding_id"],)).fetchone()
    if backup is None or binding is None:
        return
    same = model_fingerprint.content_digest(binding["database"]) == backup["content"]
    state = task["state"]
    gave_up = state in ("cancelled", "taken_over") or (state == "finished" and task["result"] == "deferred")
    outcome = "skipped" if state == "taken_over" or (same and gave_up) else "failed"
    note = None if same else "The model was changed in part; its backup puts it back as it was."
    with store.writing() as conn:
        if same and state != "taken_over":
            was = _load(backup["binding"]) or {}
            back, reason = bindings.back_to(conn, binding["id"], was.get("state"), was.get("stale_reason"))
            conn.execute("UPDATE binding SET state = ?, stale_reason = ?, updated_at = ? WHERE id = ? AND "
                         "state = 'incomplete'", (back, reason, now_iso(), binding["id"]))
        conn.execute("UPDATE task SET outcome = ?, note = COALESCE(?, note), updated_at = ? WHERE id = ? AND "
                     "outcome IS NULL", (outcome, note, now_iso(), task_id))
        event(conn, task["run_id"], task_id, "maintained", {"outcome": outcome})


def ended_run(run_id: str) -> None:
    """``ended`` for every maintenance target of a run that was cancelled."""
    with store.reading() as conn:
        ids = [r[0] for r in conn.execute(
            "SELECT id FROM task WHERE run_id = ? AND strategy IN ('apply_plan','agent') AND outcome IS NULL",
            (run_id,))]
    for task_id in ids:
        ended(task_id)


# -- restoring ------------------------------------------------------------------------------------------
def plan_restore(backup_id: str, request_id: str) -> dict:
    """Write the restore down and back up what it will replace; the main process then calls the core."""
    backup = backups.get(backup_id)
    if backup["kind"] != "before_task":
        raise PrismError("Only a backup a work order took is restored from.", code="invalid_value", status_code=409)
    if backup["restored_at"]:
        raise PrismError("This backup was restored already.", code="backup_restored", status_code=409)
    if backup["freed_at"]:  # said before a second backup is taken for a restore that cannot happen
        raise backups.expired()
    with store.reading() as conn:
        binding = conn.execute("SELECT * FROM binding WHERE id = ? AND state != 'deleted'",
                               (backup["binding_id"],)).fetchone()
        planned = conn.execute("SELECT * FROM operation WHERE task_id = ? AND kind = 'restore' AND state = 'planned'",
                               (backup["task_id"],)).fetchone()
        task = conn.execute("SELECT state FROM task WHERE id = ?", (backup["task_id"],)).fetchone()
    # A target still under way — paused, or cut off by a restart — would carry its steps out again over the restored
    # model once its run resumes, and then read "changed" beside a backup marked restored.
    if task is not None and task["state"] not in FINAL:
        raise PrismError("This target's work order is still under way.", code="restore_task_open", status_code=409,
                         hint="Cancel the rest of its run, or let it finish, then restore.")
    if binding is None or binding["birth"] != backup["birth"]:
        raise PrismError("The model this backup was taken of no longer exists.", code="restore_no_model",
                         status_code=409, hint="A deleted model comes back with the undo of its deletion.")
    pre = backups.take(backup["task_id"], "before_restore")
    point = backups.point(backup)
    with store.writing() as conn:
        # The backup taken just now makes this one no longer its model's newest, so a free between the check
        # above and this write may have let it go. The planned restore below keeps it from then on; until then
        # a restore of a freed backup must not start, or a retry after a crash would find nothing to restore.
        if planned is None and conn.execute("SELECT freed_at FROM backup WHERE id = ?", (backup_id,)).fetchone()[0]:
            raise backups.expired()
        if planned is None:
            oid = "op" + hashlib.sha256(f"restore|{backup_id}|{request_id}".encode()).hexdigest()[:20]
            now = now_iso()
            conn.execute(
                "INSERT OR IGNORE INTO operation (id, task_id, kind, target, state, before, after, payload, created_at, "
                "updated_at) VALUES (?, ?, 'restore', ?, 'planned', ?, ?, ?, ?, ?)",
                (oid, backup["task_id"], _dump({"backup": backup_id}), _dump({"content": pre["content"]}),
                 _dump({"content": backup["content"]}), _dump({"backup": backup_id, "request": request_id}), now, now))
        else:
            oid = planned["id"]
    # A retry of an interrupted restore puts the backup in whatever state the model was left.
    return {"op_id": oid, "model": binding["database"], "point": point, "expect_content": pre["content"],
            "force": planned is not None}


def restore_failed(backup_id: str, op: str, note: str) -> dict:
    with store.writing() as conn:
        conn.execute("UPDATE operation SET state = 'conflict', outcome = 'failed', note = ?, updated_at = ? "
                     "WHERE id = ? AND kind = 'restore' AND state = 'planned'", (note[:1000], now_iso(), op))
    return {"op_id": op, "state": "conflict"}


def restored(backup_id: str, op: str, methods: list | None) -> dict:
    """The core put the model back: the binding returns to its record if everything it depended on holds."""
    backup = backups.get(backup_id)
    with store.reading() as conn:
        binding = conn.execute("SELECT * FROM binding WHERE id = ?", (backup["binding_id"],)).fetchone()
    with reservation.still():
        content = model_fingerprint.content_digest(binding["database"])
        fingerprint = model_fingerprint.compute(binding["database"], methods)
    if content != backup["content"]:
        raise PrismError("The model does not hold the backup's content; the restore is not recorded.",
                         code="restore_precondition", status_code=409)
    was = _load(backup["binding"]) or {}
    with store.writing() as conn:
        task = conn.execute("SELECT * FROM task WHERE id = ?", (backup["task_id"],)).fetchone()
        reasons = []
        dep = _load(was.get("dependency")) or {}
        outdated = was.get("state") == "stale"
        # A model outdated before the order differs from its publication already, often by an edit outside a run the
        # restored model carries again: that is what its own reason says, not news.
        if was.get("fingerprint") and fingerprint.get("fingerprint") != was.get("fingerprint") and not outdated:
            reasons.append("the model or its methods are not what they were when it was published")
        product = conn.execute("SELECT current_revision_id FROM product WHERE id = ?", (binding["product_id"],)).fetchone()
        if product and product["current_revision_id"] != was.get("product_revision_id"):
            reasons.append("the product data changed")
        run = conn.execute("SELECT portfolio_id FROM run WHERE id = ?", (task["run_id"],)).fetchone()
        if dep:
            moved = basis.moved_on(conn, run["portfolio_id"], dep.get("profile_revision"), dep.get("rule_revision"))
            reasons += [f"the {what} changed" for what in moved]
        # The knowledge the restored model used, at the version it used, against the entries as they stand.
        used = _load(backup["knowledge"]) or []
        for u in used:
            k = conn.execute("SELECT version, state FROM knowledge WHERE id = ?", (u["knowledge_id"],)).fetchone()
            if k is None or k["state"] != "active" or k["version"] != u["version"]:
                reasons.append(f"the knowledge entry {u['knowledge_id']} it used changed")
                break
        now = now_iso()
        keep = was.get("state") in ("incomplete", None) or not reasons
        # The model is the one the backup holds again: so is what it was built from and published as.
        fields = {k: was.get(k) for k in ("state", "stale_reason", "product_revision_id", "task_id", "attempt_id",
                                          "fingerprint", "fp_schema", "dependency", "gate_report", "signals",
                                          "accepted_at", "accepted_by", "after_build")}
        if not keep:
            fields.update(state="stale", stale_reason="Restored from a backup, but " + "; ".join(reasons) + ".")
        sets = ", ".join(f"{k} = ?" for k in fields)
        conn.execute(f"UPDATE binding SET {sets}, updated_at = ? WHERE id = ?", (*fields.values(), now, binding["id"]))
        conn.execute("DELETE FROM idx_result WHERE model = ?", (binding["database"],))
        if keep or outdated:  # an outdated model's results still say what it was published as (briefing.py)
            for r in _load(backup["results"]) or []:
                cols = [c for c in r if c != "model"]
                conn.execute(f"INSERT OR REPLACE INTO idx_result (model, {', '.join(cols)}) VALUES "
                             f"(?, {', '.join('?' * len(cols))})", (binding["database"], *(r[c] for c in cols)))
        # The assumptions stand as they did: one a later worker dropped or replaced holds again, and one
        # recorded since was about the state that is gone.
        saved = {a["id"]: a for a in _load(backup["assumptions"]) or []}
        for a in conn.execute("SELECT a.id, a.state, a.body FROM assumption a JOIN task t ON t.id = a.task_id "
                              "WHERE t.binding_id = ?", (binding["id"],)).fetchall():
            if a["id"] in saved:
                if (a["state"], a["body"]) != (saved[a["id"]]["state"], saved[a["id"]]["body"]):
                    conn.execute("UPDATE assumption SET state = ?, body = ? WHERE id = ?",
                                 (saved[a["id"]]["state"], saved[a["id"]]["body"], a["id"]))
                continue
            body = _load(a["body"]) or {}
            if "dropped" not in body:
                conn.execute("UPDATE assumption SET body = ? WHERE id = ?",
                             (_dump({**body, "dropped": "model restored from its backup"}), a["id"]))
        conn.execute("DELETE FROM knowledge_use WHERE binding_id = ?", (binding["id"],))
        for u in used:
            cols = list(u)
            conn.execute(f"INSERT INTO knowledge_use ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                         tuple(u[c] for c in cols))
        # What the model had seen of the knowledge base comes back with it. A backup from before that record holds
        # none, and what was recorded since describes a state that is gone: every entry is open again.
        conn.execute("DELETE FROM knowledge_seen WHERE binding_id = ?", (binding["id"],))
        if backup["seen"] is not None:
            for s in _load(backup["seen"]) or []:
                cols = list(s)
                conn.execute(f"INSERT INTO knowledge_seen ({', '.join(cols)}) VALUES ({', '.join('?' * len(cols))})",
                             tuple(s[c] for c in cols))
        conn.execute("UPDATE operation SET state = 'done', outcome = 'applied', updated_at = ? WHERE id = ?", (now, op))
        conn.execute("UPDATE backup SET restored_at = ?, restore_op = ? WHERE id = ?", (now, op, backup_id))
        index.mark_stale(conn, binding["database"])
        event(conn, task["run_id"], task["id"], "restored", {"backup": backup_id, "binding": fields["state"]})
    return {"binding_state": fields["state"], "reason": fields.get("stale_reason") if not keep else None,
            "review_outdated": not keep and was.get("state") in ("needs_review", "accepted")}
