"""The material a worker's attempt is briefed with, read in one go: the run, the product revision the task
was queued with, the profile and the fixed rules the run started under (skills with their frozen text),
the product's place in the tree, the previous attempt, the knowledge base's entries for its family, and
the task's role and start (pilot or follower; new or a copy of a precedent).

Data only. The words the worker reads are written in the main process, next to the rest of the batch
policy; this module decides nothing about them. Searching the knowledge base is here as well: it is the
same read, narrowed by the worker's query.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration import knowledge, store
from prism_lca.orchestration.precedents import package_records
from prism_lca.orchestration.profile import indicators
from prism_lca.orchestration.runs import previous_attempt


def _family_path(conn: sqlite3.Connection, node_id: str | None) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    while node_id and node_id not in seen:
        seen.add(node_id)
        row = conn.execute("SELECT name, parent_id FROM tree_node WHERE id = ?", (node_id,)).fetchone()
        if row is None:
            break
        names.append(row["name"])
        node_id = row["parent_id"]
    return names[::-1]


def for_task(task_id: str) -> dict:
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found", status_code=404)
        task = conn.execute(
            "SELECT t.*, r.title, r.portfolio_id, r.profile_revision_id, r.rule_revision_id, r.settings "
            "FROM task t JOIN run r ON r.id = t.run_id WHERE t.id = ?", (task_id,)
        ).fetchone()
        if task is None:
            raise PrismError("No such task.", code="orchestration_not_found", status_code=404)
        product = conn.execute("SELECT external_key, node_id, family_key FROM product WHERE id = ?",
                               (task["product_id"],)).fetchone()
        revision = conn.execute("SELECT id, normalized, provenance FROM product_revision WHERE id = ?",
                                (task["product_revision_id"],)).fetchone()
        profile = conn.execute("SELECT rev, body FROM profile_revision WHERE id = ?",
                               (task["profile_revision_id"],)).fetchone()
        rules = conn.execute("SELECT rev, skills, rules FROM rule_revision WHERE id = ?",
                             (task["rule_revision_id"],)).fetchone() if task["rule_revision_id"] else None
        # The family the run was planned with (pilots, release, precedents); a product moved to another
        # family since is built there by a later run.
        family = task["family_key"] or (product["family_key"] if product else None)
        out: dict[str, Any] = {
            "run": {"id": task["run_id"], "title": task["title"], "settings": json.loads(task["settings"])},
            "task": {"id": task_id, "attempts": task["attempts"], "chat_id": task["chat_id"]},
            "product": {
                "id": task["product_id"], "key": product["external_key"] if product else None,
                "revision": revision["id"] if revision else None,
                "fields": json.loads(revision["normalized"]) if revision else {},
                "provenance": json.loads(revision["provenance"]) if revision else {},
            },
            "profile": {"rev": profile["rev"], "body": json.loads(profile["body"])},
            "rules": {
                "rev": rules["rev"] if rules else 0,
                "rules": json.loads(rules["rules"]) if rules else [],
                # The frozen text, as the agent's skill list expects it (`content`).
                "skills": [
                    {"id": s["id"], "name": s["name"], "content": s.get("body") or ""}
                    for s in (json.loads(rules["skills"]) if rules else [])
                ],
            },
            "family": {"key": family, "path": _family_path(conn, product["node_id"] if product else None)},
            "knowledge": knowledge.search(conn, task["portfolio_id"], family, None),
            # Pilot or follower, and how its model started (precedents.start_of decides it before the
            # first briefing; a retry is briefed with the same precedent).
            "role": task["role"] or "pilot",
            "start": (json.loads(task["plan"]) if task["plan"] else {}).get("start"),
            # A run that takes up an outdated model builds on what a person reviewed, and maybe corrected by hand:
            # its worker is told why the model is outdated, so it brings it up to date instead of rebuilding it.
            "outdated": _outdated(conn, task["binding_id"]),
        }
    out["previous_attempt"] = previous_attempt(task_id)
    out["work_order"] = work_order_of(task_id)
    # The precedent's records (its model's structure and results come from the core, in the main process).
    precedent = (out["start"] or {}).get("precedent")
    if precedent:
        out["start"]["precedent"] = {**precedent, **package_records(precedent["binding_id"])}
    # The run, its gates and the published fingerprint work on the indicators themselves, not on "all of
    # the family".
    out["profile"]["body"]["methods"] = indicators(out["profile"]["body"])
    return out


def _outdated(conn: sqlite3.Connection, binding_id: str | None) -> str | None:
    """Why the task's model is outdated, when it is; None for a model being built or maintained."""
    if not binding_id:
        return None
    row = conn.execute("SELECT state, stale_reason FROM binding WHERE id = ?", (binding_id,)).fetchone()
    if row is None or row["state"] != "stale":
        return None
    return row["stale_reason"] or "Something it was built from has changed."


def methods_of_task(task_id: str) -> list[list[str]]:
    """The indicators the task's run works on — what :func:`for_task` puts under ``profile.body.methods`` —
    without the rest of the briefing: a worker's ``finish`` stamps its methods from them."""
    with store.reading() as conn:
        row = conn.execute(
            "SELECT pr.body FROM task t JOIN run r ON r.id = t.run_id "
            "JOIN profile_revision pr ON pr.id = r.profile_revision_id WHERE t.id = ?", (task_id,)
        ).fetchone() if conn is not None else None
    if row is None:
        raise PrismError("No such task.", code="orchestration_not_found", status_code=404)
    return indicators(json.loads(row["body"]))


def search_knowledge(task_id: str, query: str | None, family: str | None = None) -> list[dict]:
    with store.reading() as conn:
        if conn is None:
            return []
        row = conn.execute(
            "SELECT r.portfolio_id, COALESCE(t.family_key, p.family_key) AS family_key FROM task t "
            "JOIN run r ON r.id = t.run_id JOIN product p ON p.id = t.product_id WHERE t.id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise PrismError("No such task.", code="orchestration_not_found", status_code=404)
        return knowledge.search(conn, row["portfolio_id"], family or row["family_key"], query)


def work_order_of(task_id: str) -> dict | None:
    """What an AI worker maintaining a model is told about its work order: the change in words and as a plan, why
    its model is ambiguous or what the plan found there, and — for an update of product data — what changed in
    the data since the model was built. None for a task that builds a model."""
    with store.reading() as conn:
        if conn is None:
            return None
        row = conn.execute(
            "SELECT t.strategy, t.product_id, t.binding_id, wo.title, wo.intent, wo.plan, wo.origin, wt.question, "
            "wt.detail, wt.ops FROM task t JOIN run r ON r.id = t.run_id JOIN work_order wo ON wo.id = r.work_order_id "
            "LEFT JOIN work_target wt ON wt.work_order_id = wo.id AND wt.product_id = t.product_id "
            "WHERE t.id = ?", (task_id,)).fetchone()
        if row is None or row["strategy"] != "agent":
            return None
        diff: list[dict] = []
        if row["origin"] == "resync" and row["binding_id"]:
            built = conn.execute("SELECT pr.normalized FROM binding b JOIN product_revision pr "
                                 "ON pr.id = b.product_revision_id WHERE b.id = ?", (row["binding_id"],)).fetchone()
            now = conn.execute("SELECT pr.normalized FROM product p JOIN product_revision pr "
                               "ON pr.id = p.current_revision_id WHERE p.id = ?", (row["product_id"],)).fetchone()
            if built and now:
                from prism_lca.orchestration.normalize import diff as fields_diff

                diff = fields_diff(json.loads(built["normalized"]), json.loads(now["normalized"]))
    return {"title": row["title"], "intent": row["intent"], "origin": row["origin"], "plan": _json(row["plan"]),
            "question": _json(row["question"]), "found": _json(row["detail"]), "ops": _json(row["ops"]) or [],
            "product_changes": diff}


def _json(text: str | None) -> Any:
    return json.loads(text) if text else None
