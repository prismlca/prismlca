"""What a worker records about its model besides the model itself: assumptions and decision needs.

**Assumptions** are written in two steps that cannot share a transaction — the row here, then the marked
block in the model's comment or description (through the command bus, by the main process). So each has
a stable identity: the same call of the same attempt (target and statement) is the same row, and its
marker ``[A-…]`` is what the gate looks for in the model. A row stays ``pending`` until the block is
written; the gate reads the model, not the flag, and also finds markers no row explains.

**Inherited assumptions** came with a model copied from a precedent (precedents.py ``inherit``): each is
the follower's to check, and its block still carries the original's marker until it is adapted — recorded
again with ``adapts`` (the same or this product's value; the new block replaces the old line) or dropped as
not applying (the old line goes). The gate fails while an inherited marker stands unchanged in the model.

**An own assumption is replaced or dropped the same way**: ``adapts`` names its marker, and the new row
settles it (``adapted_as``) once its block is in the model; a drop settles it with the reason. A settled
assumption no longer stands: the gate does not ask for its block, and a copy of the model does not inherit
it. One already replaced is not replaced again — the refusal names the one that replaced it; dropping it
only takes its leftover line out.

**Decision needs** are choices the worker could not defend alone. They do not end its attempt; an attempt
that leaves one open finishes with ``waiting``.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    assumption_range,
    decisions,
    knowledge,
    product_doubts,
    range_sources,
    store,
    worker_knowledge,
)
from prism_lca.orchestration.runs import event

TARGET_KINDS = ("exchange", "process", "parameter")
MAX_TEXT = 2000


def _bad(message: str) -> PrismError:
    return PrismError(message, code="worker_note_invalid")


def _text(value: Any, name: str, required: bool = True) -> str:
    if value is None and not required:
        return ""
    if not isinstance(value, str) or (required and not value.strip()):
        raise _bad(f"{name} is required, as text.")
    return value.strip()[:MAX_TEXT]


def _running_attempt(conn, attempt_id: str):  # noqa: ANN001, ANN202 - sqlite row
    row = conn.execute(
        "SELECT a.id, a.task_id, a.state, t.run_id FROM attempt a JOIN task t ON t.id = a.task_id WHERE a.id = ?",
        (attempt_id,),
    ).fetchone()
    if row is None:
        raise PrismError("No such attempt.", code="orchestration_not_found", status_code=404)
    if row["state"] != "running":
        raise PrismError("This attempt has already ended.", code="attempt_ended", status_code=409)
    return row


def fresh_id(conn: sqlite3.Connection, table: str, prefix: str) -> str:
    """A short id the model reads and writes back (``A-1f3c9e``), unused in ``table``: short enough to quote
    in a comment, so a collision is drawn again rather than made impossible."""
    while True:
        candidate = prefix + uuid.uuid4().hex[:6]
        if conn.execute(f"SELECT 1 FROM {table} WHERE id = ?", (candidate,)).fetchone() is None:
            return candidate


def clean_target(target: Any) -> dict:
    """A target as the model names it: ``{kind, database, code}`` for a process, plus ``exchange`` (its
    uid) for an exchange; ``{kind: parameter, database, name}`` for a parameter."""
    if not isinstance(target, dict) or target.get("kind") not in TARGET_KINDS:
        raise _bad(f"target.kind is one of {', '.join(TARGET_KINDS)}.")
    out = {"kind": target["kind"], "database": _text(target.get("database"), "target.database")}
    if target["kind"] == "parameter":
        out["name"] = _text(target.get("name"), "target.name")
    else:
        out["code"] = _text(target.get("code"), "target.code")
        if target["kind"] == "exchange":
            out["exchange"] = _text(target.get("exchange"), "target.exchange")
    return out


def _named(conn: sqlite3.Connection, task_id: str, marker: str) -> sqlite3.Row:
    """The assumption ``marker`` names on the task's model — one it came with (its block carries the
    original's marker) or one of its own — or a refusal the worker can act on."""
    row = conn.execute(
        "SELECT a.* FROM assumption a JOIN task t ON t.id = a.task_id JOIN task me ON me.id = ? "
        "WHERE COALESCE(a.marker, a.id) = ? AND (a.task_id = me.id OR "
        "(me.binding_id IS NOT NULL AND t.binding_id = me.binding_id)) ORDER BY a.created_at DESC LIMIT 1",
        (task_id, marker),
    ).fetchone()
    if row is None:
        raise _bad(f"No assumption [{marker}] belongs to this model: adapts names a marker as the model shows it.")
    return row


def _replaced_by(row: sqlite3.Row) -> str | None:
    return json.loads(row["body"]).get("adapted_as")


def _replaceable(row: sqlite3.Row, by: str | None) -> None:
    """Refuses to replace an assumption that no longer stands, naming what to do instead. ``by``: the row a
    repeated call writes again, which may already have replaced it."""
    marker, body = row["marker"] or row["id"], json.loads(row["body"])
    if body.get("dropped"):
        raise _bad(f"[{marker}] was dropped as not holding: record the assumption anew, without adapts.")
    if body.get("adapted_as") and body["adapted_as"] != by:
        raise _bad(f"[{marker}] was already replaced by [{body['adapted_as']}]: adapts: \"{body['adapted_as']}\" "
                   "replaces that one.")


def _holder(conn: sqlite3.Connection, row: sqlite3.Row) -> sqlite3.Row:
    """What stands in place of a replaced assumption: its successor, followed along the chain (a successor
    may have been replaced in turn, or dropped)."""
    seen = {row["id"]}
    while (successor := json.loads(row["body"]).get("adapted_as")) and successor not in seen:
        seen.add(successor)
        found = conn.execute("SELECT * FROM assumption WHERE id = ?", (successor,)).fetchone()
        if found is None:
            break
        row = found
    return row


def _named_out(row: sqlite3.Row) -> dict:
    return {"marker": row["marker"] or row["id"], "target": json.loads(row["target"]), "statement": row["statement"]}


def add_assumption(attempt_id: str, target: Any, statement: Any, body: dict) -> dict:
    """The assumption's row (pending), or the existing one when the same attempt made the same call. With
    ``body.adapts`` it replaces another — inherited or its own: the answer names that one's target, whose
    old line goes. Adapting the very row this call writes is correcting it in place. The same call after its row
    was replaced is refused, naming the one standing now — adapting that one records it again in its place;
    after a drop, or a chain that ends in one, it simply stands again."""
    clean = clean_target(target)
    text = _text(statement, "statement")
    if why := assumption_range.problem(body):
        raise _bad(why)
    key = hashlib.sha256(json.dumps([attempt_id, clean, text], sort_keys=True).encode()).hexdigest()
    with store.writing() as conn:
        attempt = _running_attempt(conn, attempt_id)
        if why := range_sources.cited_by_attempt(conn, attempt_id, [text, json.dumps(body, ensure_ascii=False)]):
            raise PrismError(why, code="cites_literature_range")
        row = conn.execute("SELECT id, state, body FROM assumption WHERE key = ?", (key,)).fetchone()
        if row is not None and json.loads(row["body"]).get("adapted_as"):
            holder = _holder(conn, row)
            now = holder["marker"] or holder["id"]
            if not json.loads(holder["body"]).get("dropped") and body.get("adapts") != now:
                raise _bad(f"[{row['id']}] was already replaced by [{now}]: adapts: \"{now}\" replaces that one.")
        adapts = None
        # The same call made again with a corrected basis keeps the range it had.
        replaces: dict | None = json.loads(row["body"]) if row is not None else None
        if body.get("adapts"):
            named = _named(conn, attempt["task_id"], body["adapts"])
            replaces = json.loads(named["body"])
            if row is not None and named["id"] == row["id"]:
                body = {k: v for k, v in body.items() if k != "adapts"}
            else:
                _replaceable(named, row["id"] if row is not None else None)
                adapts = _named_out(named)
        body = assumption_range.settled(conn, body, replaces)
        extra: dict[str, Any] = {"adapts": adapts} if adapts else {}
        if body.get("low") is not None:
            extra["range"] = {k: body.get(k) for k in assumption_range.FIELDS}
        stored = json.dumps(body, ensure_ascii=False)
        if row is not None and row["body"] == stored:
            # The same call again: what it used stays at the version it used then.
            return {"id": row["id"], "state": row["state"], "created": False, **extra}
        if body.get("knowledge_id"):
            try:
                worker_knowledge.note_use(conn, attempt_id, str(body["knowledge_id"]))
            except knowledge.Refusal as r:
                raise PrismError(r.message, code=r.code, status_code=400) from None
        if row is not None:
            # The same assumption with a corrected value or basis: the record follows what goes into the model.
            conn.execute("UPDATE assumption SET body = ?, state = 'pending' WHERE id = ?", (stored, row["id"]))
            return {"id": row["id"], "state": "pending", "created": False, **extra}
        aid = fresh_id(conn, "assumption", "A-")
        conn.execute(
            "INSERT INTO assumption (id, key, task_id, attempt_id, target, statement, body, state, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
            (aid, key, attempt["task_id"], attempt_id, json.dumps(clean), text,
             json.dumps(body, ensure_ascii=False), now_iso()),
        )
        event(conn, attempt["run_id"], attempt["task_id"], "assumption", {"id": aid})
    return {"id": aid, "state": "pending", "created": True, **extra}


def mark_rendered(assumption_id: str) -> dict:
    """The block is in the model; the assumption it adapts is settled with it."""
    with store.writing() as conn:
        row = conn.execute("SELECT task_id, body FROM assumption WHERE id = ?", (assumption_id,)).fetchone()
        moved = conn.execute("UPDATE assumption SET state = 'rendered' WHERE id = ? AND state = 'pending'",
                             (assumption_id,)).rowcount
        marker = (json.loads(row["body"]) if row else {}).get("adapts")
        if marker:
            _settle(conn, _named(conn, row["task_id"], marker)["id"], {"adapted_as": assumption_id})
    return {"rendered": bool(moved)}


def _settle(conn: sqlite3.Connection, inherited_id: str, note: dict) -> None:
    body = json.loads(conn.execute("SELECT body FROM assumption WHERE id = ?", (inherited_id,)).fetchone()["body"])
    conn.execute("UPDATE assumption SET state = 'rendered', body = ? WHERE id = ?",
                 (json.dumps({**body, **note}, ensure_ascii=False), inherited_id))


def drop_assumption(attempt_id: str, marker: Any, reason: Any) -> dict:
    """An assumption of the model — one it came with, or one of its own — does not hold for this product:
    recorded as dropped, with why; the caller removes its line from the model (the answer names the target).
    One already settled stays as it was — dropped with its first reason, or replaced (the answer names by
    which) — and its line goes all the same: that is how a leftover line leaves the model."""
    why = _text(reason, "statement (why it does not hold for this product)")
    with store.writing() as conn:
        attempt = _running_attempt(conn, attempt_id)
        row = _named(conn, attempt["task_id"], _text(marker, "adapts"))
        by = _replaced_by(row)
        if not by and not json.loads(row["body"]).get("dropped"):
            _settle(conn, row["id"], {"dropped": why})
            event(conn, attempt["run_id"], attempt["task_id"], "assumption_dropped",
                  {"marker": row["marker"] or row["id"]})
    return {"dropped": _named_out(row), **({"replaced_by": by} if by else {})}


def assumptions_of_task(task_id: str) -> list[dict]:
    """The assumptions behind the task's model: its own, and those of earlier tasks on the same model (a
    run that continues a model an earlier one left incomplete finds that run's assumptions in it)."""
    with store.reading() as conn:
        if conn is None:
            return []
        rows = conn.execute(
            "SELECT a.* FROM assumption a JOIN task t ON t.id = a.task_id JOIN task me ON me.id = ? "
            "WHERE a.task_id = me.id OR (me.binding_id IS NOT NULL AND t.binding_id = me.binding_id) "
            "ORDER BY a.created_at",
            (task_id,),
        ).fetchall()
    return [
        {"id": r["id"], "attempt_id": r["attempt_id"], "target": json.loads(r["target"]),
         "statement": r["statement"], "body": json.loads(r["body"]), "state": r["state"],
         # Inherited: the marker its block carries is the original's, and it is to be adapted or dropped.
         "inherited_from": r["inherited_from"], "marker": r["marker"] or r["id"]}
        for r in rows
    ]


def add_decision_need(attempt_id: str, question: Any, body: dict, same_as: str | None = None,
                      distinct_from: list[str] | None = None) -> dict:
    """A decision need of the attempt, joined to the group of an open need of the family that asks the same
    (decisions.py): ``same_as`` names it; a similar open need the worker has not ruled out with
    ``distinct_from`` refuses the call with that need."""
    text = _text(question, "question")
    with store.writing() as conn:
        attempt = _running_attempt(conn, attempt_id)
        same = conn.execute(
            "SELECT id, group_id FROM decision_need WHERE attempt_id = ? AND question = ?", (attempt_id, text)
        ).fetchone()
        if same is not None:
            return {"id": same["id"], "created": False, "group_id": same["group_id"] or same["id"]}
        group = decisions.group_for(conn, attempt_id, text, same_as, list(distinct_from or []))
        did = fresh_id(conn, "decision_need", "D-")
        conn.execute(
            "INSERT INTO decision_need (id, task_id, attempt_id, question, body, state, created_at, group_id) "
            "VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
            (did, attempt["task_id"], attempt_id, text, json.dumps(body, ensure_ascii=False), now_iso(), group),
        )
        event(conn, attempt["run_id"], attempt["task_id"], "decision_need", {"id": did, "group": group})
    return {"id": did, "created": True, "group_id": group or did}


def add_doubt(attempt_id: str, field: str, likely: str, reason: str) -> dict:
    """A delivered value the worker takes for wrong (product_doubts.py)."""
    with store.writing() as conn:
        attempt = _running_attempt(conn, attempt_id)
        out = product_doubts.report(conn, attempt, fresh_id(conn, "product_doubt", "V-"), field, likely.strip(),
                                    reason.strip())
        event(conn, attempt["run_id"], attempt["task_id"], "product_doubt", {"id": out["id"], "field": out["field"]})
    return out
