"""The binding of a product to the model built for it, and the journal of the step that creates that model.

**The journal** (``operation``): a deterministic step is written down — with the whole state it is meant
to leave — before it runs, and runs under its own id as the turn. After an interruption the caller
checks each part of that state on its own and either finishes the step or reports a conflict; it never
repeats a step it cannot prove undone. The provisioning of a model is such a step: the model is created
with the operation's id as its birth id, so the caller can tell its own model from a namesake.

**The binding** follows its model: a rename moves it, a deletion leaves a tombstone (``deleted``), and the
deletion taken back restores it — through the per-model store cascade every rename and deletion runs
(engine/_store.py ``per_model_stores``). It records what was published: the fingerprint, the dependency
vector and the gates' evidence, and the attempt that produced them. Publication is conditional: it
happens only while the product, profile and rule revisions, and the versions of the knowledge entries it
applied, are still the ones the run built against — otherwise the model is ``stale`` the moment it is
published, with the reason in ``stale_reason``.
"""
from __future__ import annotations

import json
import uuid
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import knowledge, review, store
from prism_lca.orchestration.runs import event


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


# -- the journal ---------------------------------------------------------------------------------------
def plan_operation(task_id: str, kind: str, target: dict) -> dict:
    """The task's open operation of this kind, or a new one with this target: the same step interrupted and
    taken up again keeps its id (and so its birth id and turn)."""
    with store.writing() as conn:
        row = conn.execute(
            "SELECT * FROM operation WHERE task_id = ? AND kind = ? AND state = 'planned' ORDER BY created_at LIMIT 1",
            (task_id, kind),
        ).fetchone()
        if row is not None:
            return {"id": row["id"], "target": json.loads(row["target"]), "state": row["state"], "resumed": True}
        op_id = "op-" + uuid.uuid4().hex[:20]
        now = now_iso()
        conn.execute(
            "INSERT INTO operation (id, task_id, kind, target, state, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, 'planned', ?, ?)",
            (op_id, task_id, kind, _dump(target), now, now),
        )
    return {"id": op_id, "target": target, "state": "planned", "resumed": False}


def close_operation(op_id: str, state: str, note: str | None = None) -> dict:
    if state not in ("done", "conflict"):
        raise PrismError("An operation ends done or in conflict.", code="operation_invalid")
    with store.writing() as conn:
        moved = conn.execute(
            "UPDATE operation SET state = ?, note = ?, updated_at = ? WHERE id = ? AND state = 'planned'",
            (state, note, now_iso(), op_id),
        ).rowcount
    return {"closed": bool(moved)}


# -- the binding ---------------------------------------------------------------------------------------
def bind(task_id: str, lease: int, database: str, birth: str) -> dict:
    """The task's product is bound to this model (incomplete until published). Idempotent: binding the same
    birth again changes nothing; a live binding of the product to another model is a conflict."""
    with store.writing() as conn:
        task = conn.execute("SELECT run_id, product_id, product_revision_id, lease FROM task WHERE id = ?",
                            (task_id,)).fetchone()
        if task is None or task["lease"] != lease:
            raise PrismError("This task is no longer this worker's.", code="task_lost", status_code=409)
        own = conn.execute("SELECT * FROM binding WHERE birth = ?", (birth,)).fetchone()
        if own is not None:
            if own["state"] == "deleted":
                raise PrismError("The model this task built was deleted.", code="binding_deleted", status_code=409)
            conn.execute("UPDATE binding SET database = ?, task_id = ?, updated_at = ? WHERE id = ?",
                         (database, task_id, now_iso(), own["id"]))
            conn.execute("UPDATE task SET binding_id = ? WHERE id = ?", (own["id"], task_id))
            return {"id": own["id"], "created": False}
        other = conn.execute("SELECT database FROM binding WHERE product_id = ? AND state != 'deleted'",
                             (task["product_id"],)).fetchone()
        if other is not None:
            raise PrismError(
                f"This product is already bound to the model “{other['database']}”.",
                code="binding_conflict",
                status_code=409,
            )
        binding_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO binding (id, product_id, database, birth, state, product_revision_id, task_id, updated_at) "
            "VALUES (?, ?, ?, ?, 'incomplete', ?, ?, ?)",
            (binding_id, task["product_id"], database, birth, task["product_revision_id"], task_id, now_iso()),
        )
        conn.execute("UPDATE task SET binding_id = ? WHERE id = ?", (binding_id, task_id))
        event(conn, task["run_id"], task_id, "bound", {"database": database})
    return {"id": binding_id, "created": True}


def binding_of_task(task_id: str) -> dict | None:
    with store.reading() as conn:
        if conn is None:
            return None
        row = conn.execute(
            "SELECT b.* FROM binding b JOIN task t ON t.binding_id = b.id WHERE t.id = ?", (task_id,)
        ).fetchone()
    if row is None:
        return None
    out = dict(row)
    for key in ("dependency", "gate_report"):
        out[key] = json.loads(out[key]) if out[key] else None
    return out


def publish(task_id: str, lease: int, attempt_id: str, fingerprint: dict, gate_report: dict,
            signals: dict | None = None) -> dict:
    """Publish the task's model for review, if everything it was built against still holds.

    The caller holds the workspace (engine/reservation.py ``boundary``): the fingerprint it passes was
    computed inside that boundary, and nothing can change the model before this write. Here the other half
    of the dependency vector is checked — product, profile and rule revisions — in the same transaction as
    the write. A change there publishes the model as ``stale``; the task is finished either way.

    ``signals`` are what the gates measured on the model as published (review.py ``clean_signals``): its
    results go to ``idx_result`` under the fingerprint, the rest is what its review priority is scored from.
    """
    with store.writing() as conn:
        task = conn.execute(
            "SELECT t.*, r.profile_revision_id, r.rule_revision_id, r.portfolio_id FROM task t "
            "JOIN run r ON r.id = t.run_id WHERE t.id = ?", (task_id,)
        ).fetchone()
        if task is None or task["lease"] != lease or task["state"] != "gating":
            raise PrismError("This task is no longer this worker's.", code="task_lost", status_code=409)
        attempt = conn.execute("SELECT task_id, finish_status, finish FROM attempt WHERE id = ?", (attempt_id,)).fetchone()
        if attempt is None or attempt["task_id"] != task_id or attempt["finish_status"] != "done":
            raise PrismError("Only an attempt that finished with done is published.", code="publish_invalid",
                             status_code=409)
        if not task["binding_id"]:
            raise PrismError("The task has no model to publish.", code="publish_invalid", status_code=409)
        product = conn.execute("SELECT current_revision_id FROM product WHERE id = ?", (task["product_id"],)).fetchone()
        latest = {
            table: (conn.execute(f"SELECT id FROM {table} WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                                 (task["portfolio_id"],)).fetchone() or {"id": None})["id"]
            for table in ("profile_revision", "rule_revision")
        }
        changed = [
            what for what, now, built in (
                ("product data", product["current_revision_id"] if product else None, task["product_revision_id"]),
                ("profile", latest["profile_revision"], task["profile_revision_id"]),
                ("fixed rules", latest["rule_revision"], task["rule_revision_id"]),
            ) if now != built
        ]
        # The worker reviewed under the methods as they were at its finish; a change since (a run paused before
        # its gates, a custom method edited meanwhile) leaves that review behind.
        stamped = (json.loads(attempt["finish"]) if attempt["finish"] else {}).get("methods_hash")
        if stamped and fingerprint.get("methods") and stamped != fingerprint.get("methods"):
            changed.append("impact methods")
        # The knowledge entries the model used, at the versions it used: one corrected or withdrawn since it
        # applied it (while it was being built) leaves the model behind like a changed product does.
        uses = knowledge.uses_of_binding(conn, task["binding_id"])
        changed += [f"knowledge {u['id']}" for u in uses if not u["current"]]
        dependency = {
            "fp_schema": fingerprint.get("schema"), "fingerprint": fingerprint.get("fingerprint"),
            "product_revision": task["product_revision_id"], "profile_revision": task["profile_revision_id"],
            "rule_revision": task["rule_revision_id"],
            "knowledge": [{"id": u["id"], "version": u["version"]} for u in uses],
        }
        state = "stale" if changed else "needs_review"
        kept = review.clean_signals(conn, signals, task["binding_id"])
        # A model rebuilt for changed product data is now built from the task's revision, not the first one.
        conn.execute(
            "UPDATE binding SET state = ?, stale_reason = ?, attempt_id = ?, fingerprint = ?, fp_schema = ?, "
            "dependency = ?, gate_report = ?, signals = ?, product_revision_id = ?, updated_at = ? WHERE id = ? "
            "AND state IN ('incomplete','stale')",
            (state, f"Changed while it was built: {', '.join(changed)}." if changed else None, attempt_id,
             fingerprint.get("fingerprint"), fingerprint.get("schema"), _dump(dependency), _dump(gate_report),
             _dump(kept), task["product_revision_id"], now_iso(), task["binding_id"]),
        )
        database = conn.execute("SELECT database FROM binding WHERE id = ?", (task["binding_id"],)).fetchone()
        review.store_results(conn, database["database"], kept, fingerprint.get("fingerprint"))
        conn.execute("UPDATE attempt SET gate_report = ? WHERE id = ?", (_dump(gate_report), attempt_id))
        note = f"Changed while it was built: {', '.join(changed)}." if changed else None
        conn.execute(
            "UPDATE task SET state = 'finished', result = 'done', note = ?, updated_at = ? WHERE id = ?",
            (note, now_iso(), task_id),
        )
        event(conn, task["run_id"], task_id, "published", {"binding": state, "changed": changed})
    return {"binding_state": state, "changed": changed}


# -- following the model (engine/_store.py per_model_stores) ---------------------------------------------
def rename_database(old: str, new: str) -> None:
    if not store.exists():
        return
    with store.writing() as conn:
        conn.execute("UPDATE binding SET database = ?, updated_at = ? WHERE database = ? AND state != 'deleted'",
                     (new, now_iso(), old))
        conn.execute("UPDATE idx_result SET model = ? WHERE model = ?", (new, old))


def remove_database(name: str) -> None:
    if not store.exists():
        return
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'deleted', updated_at = ? WHERE database = ? AND state != 'deleted'",
                     (now_iso(), name))


def snapshot_database(name: str) -> list[dict]:
    with store.reading() as conn:
        if conn is None:
            return []
        rows = conn.execute("SELECT id, state FROM binding WHERE database = ? AND state != 'deleted'", (name,))
        return [dict(r) for r in rows]


def restore_database(name: str, snapshot: Any) -> None:
    """A deletion taken back: the tombstones become the bindings they were, under ``name`` — unless the
    product got another model meanwhile, which then keeps it."""
    if not snapshot or not store.exists():
        return
    with store.writing() as conn:
        for item in snapshot:
            row = conn.execute("SELECT product_id FROM binding WHERE id = ?", (item.get("id"),)).fetchone()
            if row is None:
                continue
            taken = conn.execute("SELECT 1 FROM binding WHERE product_id = ? AND state != 'deleted' AND id != ?",
                                 (row["product_id"], item["id"])).fetchone()
            if not taken:
                conn.execute("UPDATE binding SET database = ?, state = ?, updated_at = ? WHERE id = ?",
                             (name, item.get("state") or "incomplete", now_iso(), item["id"]))
