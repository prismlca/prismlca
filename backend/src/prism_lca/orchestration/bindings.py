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
published, with the reason in ``stale_reason``. A published model goes ``stale`` later too, the moment a
delivery changes its product's data (:func:`outdate`) or a knowledge entry it used is corrected (knowledge.py).
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import knowledge, review, store
from prism_lca.orchestration.model_index import index as model_index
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


def kept_dependency(conn: sqlite3.Connection, task: sqlite3.Row, binding: sqlite3.Row, fingerprint: dict,
                    product_revision: str | None = None) -> tuple[dict, list[str]]:
    """A maintained model's dependency vector, and what has moved on since. A maintenance run changes what its
    order asks and nothing else, so the model is still built against the product data, profile and rules it was
    built against — not the ones of the maintenance run; whatever has moved on since stays visible as such.
    ``product_revision`` is the product data an order that reconciles it (a re-sync) brought the model up to."""
    run = conn.execute("SELECT * FROM run WHERE id = ?", (task["run_id"],)).fetchone()
    built = json.loads(binding["dependency"]) if binding["dependency"] else {}
    profile_rev = built.get("profile_revision", run["profile_revision_id"])
    rule_rev = built.get("rule_revision", run["rule_revision_id"])
    product_rev = product_revision or binding["product_revision_id"]
    latest = {table: (conn.execute(f"SELECT id FROM {table} WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                                   (run["portfolio_id"],)).fetchone() or {"id": None})["id"]
              for table in ("profile_revision", "rule_revision")}
    product = conn.execute("SELECT current_revision_id FROM product WHERE id = ?", (task["product_id"],)).fetchone()
    uses = knowledge.uses_of_binding(conn, binding["id"])
    changed = [what for what, now, was in (
        ("product data", product["current_revision_id"] if product else None, product_rev),
        ("profile", latest["profile_revision"], profile_rev),
        ("fixed rules", latest["rule_revision"], rule_rev)) if now != was]
    changed += [f"knowledge {u['id']}" for u in uses if not u["current"]]
    dependency = {"fp_schema": fingerprint.get("schema"), "fingerprint": fingerprint.get("fingerprint"),
                  "product_revision": product_rev, "profile_revision": profile_rev, "rule_revision": rule_rev,
                  "knowledge": [{"id": u["id"], "version": u["version"]} for u in uses]}
    return dependency, changed


def _built_against(conn: sqlite3.Connection, task: sqlite3.Row, fingerprint: dict) -> tuple[dict, list[str]]:
    """What a published model is built against, and what has moved on since: the task's revisions for a model
    the task built; for one an AI worker maintained for a work order, what the model was built against before
    (:func:`kept_dependency`) — its profile is not checked there, and it changes only what the order asks."""
    run = conn.execute("SELECT kind, work_order_id FROM run WHERE id = ?", (task["run_id"],)).fetchone()
    if run is not None and run["kind"] == "maintenance":
        binding = conn.execute("SELECT * FROM binding WHERE id = ?", (task["binding_id"],)).fetchone()
        order = conn.execute("SELECT origin FROM work_order WHERE id = ?", (run["work_order_id"],)).fetchone()
        resync = order is not None and order["origin"] == "resync"
        return kept_dependency(conn, task, binding, fingerprint, task["product_revision_id"] if resync else None)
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
    return dependency, changed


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
        dependency, changed = _built_against(conn, task, fingerprint)
        # The worker reviewed under the methods as they were at its finish; a change since (a run paused before
        # its gates, a custom method edited meanwhile) leaves that review behind.
        stamped = (json.loads(attempt["finish"]) if attempt["finish"] else {}).get("methods_hash")
        if stamped and fingerprint.get("methods") and stamped != fingerprint.get("methods"):
            changed.append("impact methods")
        state = "stale" if changed else "needs_review"
        # The index of a model the worker changed is no evidence until a refresh compares it again
        # (model_index/index.py): a filter calls the model unknown meanwhile instead of answering from before.
        conn.execute("UPDATE idx_model SET stale = 1 WHERE model = (SELECT database FROM binding WHERE id = ?) "
                     "AND fingerprint != ?", (task["binding_id"], fingerprint.get("model")))
        kept = review.clean_signals(conn, signals, task["binding_id"])
        # A model rebuilt for changed product data is now built from that revision, not the first one.
        conn.execute(
            "UPDATE binding SET state = ?, stale_reason = ?, attempt_id = ?, fingerprint = ?, fp_schema = ?, "
            "dependency = ?, gate_report = ?, signals = ?, product_revision_id = ?, updated_at = ? WHERE id = ? "
            "AND state IN ('incomplete','stale')",
            (state, f"Changed while it was built: {', '.join(changed)}." if changed else None, attempt_id,
             fingerprint.get("fingerprint"), fingerprint.get("schema"), _dump(dependency), _dump(gate_report),
             _dump(kept), dependency["product_revision"], now_iso(), task["binding_id"]),
        )
        database = conn.execute("SELECT database FROM binding WHERE id = ?", (task["binding_id"],)).fetchone()
        review.store_results(conn, database["database"], kept, fingerprint.get("fingerprint"), fingerprint.get("model"))
        conn.execute("UPDATE attempt SET gate_report = ? WHERE id = ?", (_dump(gate_report), attempt_id))
        note = f"Changed while it was built: {', '.join(changed)}." if changed else None
        conn.execute(
            "UPDATE task SET state = 'finished', result = 'done', note = ?, updated_at = ? WHERE id = ?",
            (note, now_iso(), task_id),
        )
        event(conn, task["run_id"], task_id, "published", {"binding": state, "changed": changed})
    return {"binding_state": state, "changed": changed}


# -- a reviewed model left behind ------------------------------------------------------------------------
#: The states of a model a person reviews or has accepted: what goes ``stale`` when what it was built from moves on.
REVIEWED = ("needs_review", "accepted")
#: Changed fields a stale reason names before it says how many more there are.
NAMED_FIELDS = 5


def outdate(conn: sqlite3.Connection, changed: dict[str, list[str]]) -> int:
    """A delivery changed these products' data (product id → the fields that changed): their models waiting for
    review or accepted are ``stale`` from now on, with the fields — they were built from data that no longer
    holds. A model still being built or maintained is checked when it is published or its work order ends. How
    many models went stale."""
    now, count = now_iso(), 0
    for product_id, fields in changed.items():
        named = ", ".join(fields[:NAMED_FIELDS]) + (f" and {len(fields) - NAMED_FIELDS} more"
                                                    if len(fields) > NAMED_FIELDS else "")
        count += conn.execute(
            f"UPDATE binding SET state = 'stale', stale_reason = ?, updated_at = ? WHERE product_id = ? "
            f"AND state IN ({','.join('?' * len(REVIEWED))})",
            (f"The product data changed: {named}.", now, product_id, *REVIEWED)).rowcount
    return count


def moved_on(conn: sqlite3.Connection, binding_id: str) -> list[str]:
    """What has moved on since the model was built of the things that make a reviewed model stale the moment they
    change — its product data (:func:`outdate`) and the knowledge it used (knowledge.py) — for a binding going back
    to its record: those changes pass by a model being maintained or deleted, and are caught here instead."""
    b = conn.execute("SELECT b.product_revision_id, p.current_revision_id FROM binding b JOIN product p "
                     "ON p.id = b.product_id WHERE b.id = ?", (binding_id,)).fetchone()
    out = ["product data"] if b is not None and b["current_revision_id"] != b["product_revision_id"] else []
    return out + [f"knowledge {u['id']}" for u in knowledge.uses_of_binding(conn, binding_id) if not u["current"]]


def back_to(conn: sqlite3.Connection, binding_id: str, state: str | None,
            reason: str | None) -> tuple[str, str | None]:
    """The state and reason a binding returns to with its record — ``stale`` instead of reviewed or accepted when
    something it was built from moved on meanwhile (:func:`moved_on`)."""
    if state in REVIEWED and (changed := moved_on(conn, binding_id)):
        return "stale", f"Changed meanwhile: {', '.join(changed)}."
    return state or "incomplete", reason


# -- following the model (engine/_store.py per_model_stores) ---------------------------------------------
def rename_database(old: str, new: str) -> None:
    if not store.exists():
        return
    with store.writing() as conn:
        conn.execute("UPDATE binding SET database = ?, updated_at = ? WHERE database = ? AND state != 'deleted'",
                     (new, now_iso(), old))
        conn.execute("UPDATE idx_result SET model = ? WHERE model = ?", (new, old))
        model_index.rename(conn, old, new)


def remove_database(name: str) -> None:
    if not store.exists():
        return
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'deleted', updated_at = ? WHERE database = ? AND state != 'deleted'",
                     (now_iso(), name))
        model_index.forget(conn, name)


def snapshot_database(name: str) -> list[dict]:
    with store.reading() as conn:
        if conn is None:
            return []
        rows = conn.execute("SELECT id, state FROM binding WHERE database = ? AND state != 'deleted'", (name,))
        return [dict(r) for r in rows]


def restore_database(name: str, snapshot: Any) -> None:
    """A deletion taken back: the tombstones become the bindings they were, under ``name`` — unless the
    product got another model meanwhile, which then keeps it. A reviewed or accepted one whose product data or
    knowledge moved on while it was deleted comes back ``stale``."""
    if not snapshot or not store.exists():
        return
    with store.writing() as conn:
        for item in snapshot:
            row = conn.execute("SELECT product_id, stale_reason FROM binding WHERE id = ?",
                               (item.get("id"),)).fetchone()
            if row is None:
                continue
            taken = conn.execute("SELECT 1 FROM binding WHERE product_id = ? AND state != 'deleted' AND id != ?",
                                 (row["product_id"], item["id"])).fetchone()
            if not taken:
                state, reason = back_to(conn, item["id"], item.get("state"), row["stale_reason"])
                conn.execute("UPDATE binding SET database = ?, state = ?, stale_reason = ?, updated_at = ? "
                             "WHERE id = ?", (name, state, reason, now_iso(), item["id"]))
