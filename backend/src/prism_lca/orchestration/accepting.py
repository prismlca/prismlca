"""A person accepts a published model: one, a choice of them, or every green one at once.

Acceptance is conditional, like publication (concept §4.3): it holds only while everything the model was
published against still holds — its own fingerprint (recomputed by the caller with nothing able to change the
workspace in between, engine/reservation.py ``still``), the product, profile and rule revisions, and the
versions of the knowledge entries it used (of the profile and rules, only what models are built against:
basis.py). Anything else makes the model ``stale`` with the reason, and it is not accepted. What is accepted is written to ``accepted_result`` and never changed afterwards: the
results as published, with the dependency vector they were accepted against.

Only a model waiting for review is accepted. A stale one, one the gates gave up on and one still being built
are refused with what they are, never taken along quietly — also not by "accept all green".
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import basis, knowledge, profile, store
from prism_lca.orchestration.runs import event

MAX_AT_ONCE = 1000
STATE_WORDS = {"accepted": "is accepted already", "stale": "is outdated", "incomplete": "is still being built",
               "deleted": "was deleted"}


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def target(binding_id: str) -> dict:
    """The model to fingerprint and the methods to fingerprint it with: those of the profile revision it was
    published against (its dependency vector) — the revision of the run that built it, or of the one that gave it
    back to review without building it (returning.py) — else those of the run that bound it."""
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        row = conn.execute(
            "SELECT b.database, b.state, COALESCE(dp.body, pr.body) AS body FROM binding b "
            "LEFT JOIN profile_revision dp ON dp.id = json_extract(b.dependency, '$.profile_revision') "
            "LEFT JOIN task t ON t.id = b.task_id LEFT JOIN run r ON r.id = t.run_id "
            "LEFT JOIN profile_revision pr ON pr.id = r.profile_revision_id WHERE b.id = ?", (binding_id,)).fetchone()
    if row is None:
        raise PrismError("No such model in this workspace's portfolios.", code="orchestration_not_found",
                         status_code=404)
    methods = profile.indicators(_load(row["body"]) or {}) or None
    return {"database": row["database"], "state": row["state"], "methods": methods}


def accept_one(binding_id: str, fingerprint: dict | None, by: str) -> dict:
    """Accept the model if it still is what was published; otherwise say why not (and mark it stale when it
    has moved on)."""
    with store.writing() as conn:
        b = conn.execute("SELECT b.*, p.portfolio_id, p.current_revision_id FROM binding b JOIN product p "
                         "ON p.id = b.product_id WHERE b.id = ?", (binding_id,)).fetchone()
        if b is None:
            return {"binding_id": binding_id, "accepted": False, "why": "No such model."}
        if b["state"] != "needs_review":
            why = STATE_WORDS.get(b["state"], f"is {b['state']}")
            if b["state"] == "stale" and b["stale_reason"]:
                why += f": {b['stale_reason']}"
            return {"binding_id": binding_id, "accepted": False, "why": f"“{b['database']}” {why}"}
        changed = _changed(conn, b, fingerprint)
        if changed:
            reason = f"Changed since it was published: {', '.join(changed)}."
            conn.execute("UPDATE binding SET state = 'stale', stale_reason = ?, updated_at = ? WHERE id = ? "
                         "AND state = 'needs_review'", (reason, now_iso(), binding_id))
            return {"binding_id": binding_id, "accepted": False, "stale": True,
                    "why": f"“{b['database']}” is outdated: {reason}"}
        now = now_iso()
        dependency = b["dependency"] or "{}"
        for r in conn.execute("SELECT * FROM idx_result WHERE model = ? AND fingerprint = ? AND scenario = ''",
                              (b["database"], b["fingerprint"])).fetchall():
            conn.execute(
                "INSERT INTO accepted_result (id, product_id, binding_id, model, scenario, demand, method, score, unit, "
                "dependency, accepted_at, accepted_by) VALUES (?, ?, ?, ?, '', ?, ?, ?, ?, ?, ?, ?)",
                (str(uuid.uuid4()), b["product_id"], binding_id, b["database"], r["demand"], r["method"], r["score"],
                 r["unit"], dependency, now, by))
        moved = conn.execute("UPDATE binding SET state = 'accepted', accepted_at = ?, accepted_by = ?, updated_at = ? "
                             "WHERE id = ? AND state = 'needs_review'", (now, by, now, binding_id)).rowcount
        task = conn.execute("SELECT run_id FROM task WHERE id = ?", (b["task_id"],)).fetchone()
        if moved and task:
            event(conn, task["run_id"], b["task_id"], "accepted", {"binding": binding_id, "by": by})
    return {"binding_id": binding_id, "accepted": bool(moved), "model": b["database"]}


def _changed(conn: sqlite3.Connection, b: sqlite3.Row, fingerprint: dict | None) -> list[str]:
    dep = _load(b["dependency"]) or {}
    changed = []
    if fingerprint is None:
        changed.append("the model could not be read")
    elif fingerprint.get("fingerprint") != b["fingerprint"] or fingerprint.get("schema") != b["fp_schema"]:
        changed.append("the model")
    if b["current_revision_id"] != b["product_revision_id"]:
        changed.append("product data")
    changed += basis.moved_on(conn, b["portfolio_id"], dep.get("profile_revision"), dep.get("rule_revision"))
    changed += [f"knowledge {u['id']}" for u in knowledge.uses_of_binding(conn, b["id"]) if not u["current"]]
    return changed


def accept_checked(binding_id: str, by: str) -> dict:
    """Accept one model with its fingerprint computed now, with nothing able to change the workspace in between
    (engine/reservation.py ``still``): what "accept" does for each model a person chose."""
    from prism_lca import _log
    from prism_lca.engine import model_fingerprint, reservation

    t = target(binding_id)
    if t["state"] != "needs_review":
        return accept_one(binding_id, None, by)  # refuses with what it is
    with reservation.still():
        try:
            fingerprint = model_fingerprint.compute(t["database"], t["methods"])
        except Exception as exc:  # noqa: BLE001 - a model that cannot be read is not accepted, said so
            _log.swallowed(exc, "accepting.accept_checked fingerprint")
            fingerprint = None
        return accept_one(binding_id, fingerprint, by)
