"""The material a worker's attempt is briefed with, read in one go: the run, the product revision the task
was queued with, the profile and the fixed rules the run started under (skills with their frozen text),
the product's place in the tree, the previous attempt, the knowledge base's entries for its family, and
the task's role and start (pilot or follower; new or a copy of a precedent).

A worker that takes up a model a person may have corrected by hand is told so: a run over an outdated model gets
why it is outdated (``outdated``); one that maintains a model for a work order gets what a person changed in it
outside any run since a run built it, as far as the records and the model's hash tell (``work_order.edited``). The
work order clears the stale reason before its first write (maintenance.py ``begin``), so that is read from the
binding as it stood before the order — the copy in the order's backup once there is one —, and from the backups of
earlier work orders on the model since it was built: a correction made before one of them is in what it published.

Data only. The words the worker reads are written in the main process, next to the rest of the batch
policy; this module decides nothing about them. Searching the knowledge base is here as well: it is the
same read, narrowed by the worker's query.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca import _log
from prism_lca.engine import model_fingerprint, reservation
from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    backups,
    family_report,
    knowledge,
    model_past,
    order_knowledge,
    photos,
    pilot_revision,
    product_doubts,
    returning,
    review,
    store,
)
from prism_lca.orchestration.knowledge_reach import with_reach
from prism_lca.orchestration.precedents import copied_concerns, package_records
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
        entries = knowledge.search(conn, task["portfolio_id"], family, None, limit=None)
        out: dict[str, Any] = {
            "run": {"id": task["run_id"], "title": task["title"], "settings": json.loads(task["settings"]),
                    "portfolio_id": task["portfolio_id"]},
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
            "knowledge": with_reach(conn, task["portfolio_id"], entries[:knowledge.MAX_HITS], task["product_id"]),
            # What found no room, by its topic: the worker searches for what it needs of it.
            "knowledge_more": [{"id": e["id"], "topic": e["topic"]} for e in entries[knowledge.MAX_HITS:]],
            # Pilot or follower, and how its model started (precedents.start_of decides it before the
            # first briefing; a retry is briefed with the same precedent).
            "role": task["role"] or "pilot",
            "start": (json.loads(task["plan"]) if task["plan"] else {}).get("start"),
            # A run that takes up an outdated model builds on what a person reviewed, and maybe corrected by hand:
            # its worker is told why the model is outdated, so it brings it up to date instead of rebuilding it.
            # A work order says it its own way (work_order_of).
            # Neither does a pilot sent back by a person: its revision says what is asked (pilot_revision.py).
            "outdated": None if task["strategy"] or pilot_revision.last(task["plan"])
            else _outdated(conn, task["binding_id"]),
            "revision": pilot_revision.briefed(conn, task),
            # The concerns about the model this one is a copy of, each to be answered in the finish; only while the
            # model is being built (below).
            "copied_concerns": [],
            # When its worker may say the product belongs to another family: what it compares the product with
            # (family_report.py); None when it may not.
            "family_check": family_report.check_of(conn, task),
        }
        # A work order's reviewer is told the settings the model was built under, not those of the order's run.
        out["built_under"] = model_past.built_under(conn, task["binding_id"]) if task["strategy"] == "agent" else None
        if not (task["strategy"] or out["outdated"] or out["revision"]):
            out["copied_concerns"] = copied_concerns(conn, out["start"], task["binding_id"])
        # What was said about delivered values that look wrong: the data themselves stay as delivered.
        out["product"]["doubts"] = product_doubts.of_task(conn, task["portfolio_id"], task["product_id"],
                                                          out["product"]["fields"])
        out["product"]["photo"] = bool((photos.of_product(conn, task["product_id"]) or {}).get("saved"))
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
            "SELECT r.portfolio_id, t.product_id, COALESCE(t.family_key, p.family_key) AS family_key FROM task t "
            "JOIN run r ON r.id = t.run_id JOIN product p ON p.id = t.product_id WHERE t.id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise PrismError("No such task.", code="orchestration_not_found", status_code=404)
        found = knowledge.search(conn, row["portfolio_id"], family or row["family_key"], query)
        return with_reach(conn, row["portfolio_id"], found, row["product_id"])


def work_order_of(task_id: str) -> dict | None:
    """What an AI worker maintaining a model is told about its work order: the change in words and as a plan, why
    its model is ambiguous or what the plan found there, for an update of product data what changed in the data
    since the model was built, and for a knowledge re-check the entries to check it against. None for a task that
    builds a model."""
    with store.reading() as conn:
        if conn is None:
            return None
        row = conn.execute(
            "SELECT t.strategy, t.product_id, t.binding_id, wo.id AS order_id, wo.title, wo.intent, wo.plan, wo.origin, wt.question, "
            "wt.detail, wt.ops, wt.entries FROM task t JOIN run r ON r.id = t.run_id JOIN work_order wo ON wo.id = r.work_order_id "
            "LEFT JOIN work_target wt ON wt.work_order_id = wo.id AND wt.product_id = t.product_id "
            "WHERE t.id = ?", (task_id,)).fetchone()
        if row is None or row["strategy"] != "agent":
            return None
        was, before = _before_order(conn, task_id, row["binding_id"])
        earlier = _earlier_orders(conn, task_id, row["binding_id"])
        covers = order_knowledge.covered(conn, row["order_id"], row["product_id"])
        diff: list[dict] = []
        if row["origin"] == "resync" and row["binding_id"]:
            built = conn.execute("SELECT pr.normalized FROM binding b JOIN product_revision pr "
                                 "ON pr.id = b.product_revision_id WHERE b.id = ?", (row["binding_id"],)).fetchone()
            now = conn.execute("SELECT pr.normalized FROM product p JOIN product_revision pr "
                               "ON pr.id = p.current_revision_id WHERE p.id = ?", (row["product_id"],)).fetchone()
            if built and now:
                from prism_lca.orchestration.normalize import diff as fields_diff

                diff = _without_supplier(conn, row["product_id"], fields_diff(json.loads(built["normalized"]),
                                                                              json.loads(now["normalized"])))
        changed = [] if row["origin"] == "knowledge" or not row["binding_id"] else pilot_revision.as_they_stand(
            conn, pilot_revision.changed_entries(conn, row["binding_id"]))
    handed_in = was is not None and was["state"] in HANDED_IN
    return {"title": row["title"], "intent": row["intent"], "origin": row["origin"], "plan": _json(row["plan"]),
            "question": _json(row["question"]), "found": _json(row["detail"]), "ops": _json(row["ops"]) or [],
            "product_changes": diff, "handed_in": handed_in, "covers": covers,
            # A knowledge re-check: the entries its start froze for this model, each to be answered in the finish.
            "knowledge": (_json(row["entries"]) or []) if row["origin"] == "knowledge" else None,
            # For any other order: the entries the model uses that changed since, which a worker told only that its model
            # is outdated would have to guess.
            "changed_entries": changed,
            "edited": _edited_since_built([*earlier, (was, before)]) if handed_in else None}


def _without_supplier(conn: sqlite3.Connection, product_id: str, changes: list[dict]) -> list[dict]:
    """The changes without an extra field whose column now feeds the product's supplier value: a value kept apart from
    the product's data (references.py) is not shown to a worker as what it was before either."""
    from prism_lca.orchestration.normalize import SUPPLIER

    row = conn.execute("SELECT s.mapping FROM product p JOIN source s ON s.id = p.source_id WHERE p.id = ?",
                       (product_id,)).fetchone()
    columns = ((json.loads(row["mapping"]) if row and row["mapping"] else None) or {}).get("columns") or {}
    hidden = {f"extra.{label}" for label, spec in columns.items() if (spec or {}).get("field") in SUPPLIER}
    return [c for c in changes if c["field"] not in hidden]


#: A model a run handed in for review: waiting for it, accepted, or outdated since.
HANDED_IN = ("needs_review", "accepted", "stale")


def _before_order(conn: sqlite3.Connection, task_id: str, binding_id: str | None) -> tuple[dict | None, dict]:
    """The model's binding as it stood before the task's work order began, and beside it the model's hash then and its
    results as published (``idx_result``): the copies in the backup the order took before its first write; before
    that, the binding and the results as they stand (the order has changed nothing yet) and no hash — the model is
    read as it is."""
    backup = backups.row(conn, task_id, "before_task")
    if backup is not None:
        return json.loads(backup["binding"]), {"model": backup["fingerprint"], "results": _json(backup["results"]) or []}
    row = conn.execute("SELECT * FROM binding WHERE id = ? AND state != 'deleted'", (binding_id,)).fetchone()
    results = [dict(r) for r in conn.execute("SELECT fingerprint, model_hash, scenario FROM idx_result WHERE model = ?",
                                             (row["database"],))] if row else []
    return (dict(row) if row else None), {"model": None, "results": results, "live": True}


def _earlier_orders(conn: sqlite3.Connection, task_id: str, binding_id: str | None) -> list[tuple[dict, dict]]:
    """The binding before each earlier work order on the model, as :func:`_before_order` gives it, oldest first: from
    their backups, whose rows stay when their files are freed (storage.py). A correction made before an earlier order
    is in the model that order published, and so may still be in it now.

    Only those the model as it is now descends from (:func:`_lineage`: back to where a build run last published it,
    through any restores), and only those of a model that was handed in (one an order left unfinished holds that
    order's own changes, no person's)."""
    if not binding_id:
        return []
    rows = [dict(r) for r in conn.execute(
        "SELECT kind, task_id, created_at, restored_at, binding, fingerprint, results FROM backup "
        "WHERE binding_id = ? ORDER BY created_at", (binding_id,))]
    # A build run queued and cancelled built nothing: where one published the model, it was built anew.
    builds = [r[0] for r in conn.execute(
        "SELECT e.at FROM event e JOIN task t ON t.id = e.task_id JOIN run r ON r.id = t.run_id "
        "WHERE t.binding_id = ? AND r.kind IS NULL AND e.kind = 'published'", (binding_id,))]
    befores = [(json.loads(r["binding"]), {"model": r["fingerprint"], "results": _json(r["results"]) or []})
               for r in _lineage(rows, builds, NOW) if r["kind"] == "before_task" and r["task_id"] != task_id]
    return [(was, before) for was, before in befores if was.get("state") in HANDED_IN]


#: Later than any stored time (ISO 8601 strings compare in time order).
NOW = "9999"


def _lineage(rows: list[dict], builds: list[str], until: str) -> list[dict]:
    """Of the model's backups (``rows``, oldest first), those the model as it stood at ``until`` descends from, since a
    build last published it (``builds``, the times). After the last restore before then, the model is what its backup
    held — what that one descends from, and itself — and what came after the restore; a backup in between held a state
    the restore replaced, its own ``before_restore`` backup among them, and a build in between was undone by it. A
    build after the restore published the model anew: nothing before it counts. A backup is restored at most once
    (maintenance.py ``plan_restore``)."""
    restores = [r for r in rows if r["restored_at"] and r["restored_at"] < until]
    last = max(restores, key=lambda r: r["restored_at"]) if restores else None
    since = last["restored_at"] if last else ""
    built = max((b for b in builds if since < b < until), default=None)
    if built is not None:
        return [r for r in rows if built < r["created_at"] < until]
    if last is None:
        return [r for r in rows if r["created_at"] < until]
    return [*_lineage(rows, builds, last["created_at"]), last,
            *(r for r in rows if since < r["created_at"] < until)]


def _edited_since_built(befores: list[tuple[dict, dict]]) -> dict | None:
    """:func:`_edited` of the binding before this work order and before each earlier one since the model was built,
    together; None when none of them has anything to say."""
    found = [e for e in (_edited(was, before) for was, before in befores) if e]
    recorded = list(dict.fromkeys(line for e in found for line in e["recorded"]))
    more = any(e["more"] for e in found)
    return {"recorded": recorded, "more": more} if recorded or more else None


def _edited(was: dict, before: dict) -> dict | None:
    """What a person changed in the model outside any run since a run built it, as the binding ``was`` tells it:
    ``recorded``, the audit lines on record — of the edits it went back to review with (``after_build``,
    returning.py) and of the first edit that made it outdated (its stale reason) —, and ``more``, whether it changed
    in ways no line names: the model's hash says it differs from what was last handed in for review, or it went back
    to review with a change of the model the hash told. ``after_build``'s change without a line from before that hash
    (``returning.CHANGED_UNNAMED``) is not taken for an edit: it may have been an indicator or a method. None when
    there is nothing to say. An edit the stale reason quotes is not named when the model is as it was handed in
    (taken back since); one taken back while another stands cannot be told apart from one that stands, so the worker
    is told that the model as it is now counts (workOrderBriefing.ts)."""
    changed = _changed_since_published(was, before)
    changes = (_json(was.get("after_build")) or {}).get("changes") or []
    recorded = returning.edits(changes)
    line = returning.edit_line(was.get("stale_reason")) if was.get("state") == "stale" else None
    if line and changed is not False and line not in recorded:
        recorded.append(line)
    more = changed is True or returning.CHANGED_MODEL in changes
    return {"recorded": recorded, "more": more} if recorded or more else None


def _changed_since_published(was: dict, before: dict) -> bool | None:
    """Whether the model, or something it draws on, differs from what was last handed in for review: its model hash
    against the one it was published with. That one is read from the results stored with the publication (every
    publication writes them under its fingerprint, review.py ``store_results``), not recomputed from the indicators:
    a work order publishes with the indicators of its run while the model stays built against its earlier profile
    (bindings.py ``kept_dependency``), and an edited custom method is no edit of the model. None when that cannot be
    told."""
    published = review.published_model_hash(before["results"], was.get("fingerprint"))
    if published is None or was.get("fp_schema") != model_fingerprint.SCHEMA:
        return None
    if before["model"] is not None:
        return before["model"] != published
    if not before.get("live"):  # an earlier order's backup without the hash: the model now says nothing of then
        return None
    try:
        with reservation.still():
            return model_fingerprint.compute(was["database"])["model"] != published
    except Exception as exc:  # noqa: BLE001 - a model that cannot be read: nothing is claimed
        _log.swallowed(exc, "briefing._changed_since_published")
        return None


def _json(text: str | None) -> Any:
    return json.loads(text) if text else None
