"""What a worker records about its model besides the model itself: assumptions and decision needs.

**Assumptions** are written in two steps that cannot share a transaction — the row here, then the marked
block in the model's comment or description (through the command bus, by the main process). So each has
a stable identity: the same call of the same attempt (target and statement) is the same row, and its
marker ``[A-…]`` is what the gate looks for in the model. A row stays ``pending`` until the block is
written; the gate reads the model, not the flag, and also finds markers no row explains.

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
from prism_lca.orchestration import store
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


def _fresh_id(conn: sqlite3.Connection, table: str, prefix: str) -> str:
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


def add_assumption(attempt_id: str, target: Any, statement: Any, body: dict) -> dict:
    """The assumption's row (pending), or the existing one when the same attempt made the same call."""
    clean = clean_target(target)
    text = _text(statement, "statement")
    key = hashlib.sha256(json.dumps([attempt_id, clean, text], sort_keys=True).encode()).hexdigest()
    with store.writing() as conn:
        attempt = _running_attempt(conn, attempt_id)
        row = conn.execute("SELECT id, state, body FROM assumption WHERE key = ?", (key,)).fetchone()
        if row is not None:
            stored = json.dumps(body, ensure_ascii=False)
            if row["body"] == stored:
                return {"id": row["id"], "state": row["state"], "created": False}
            # The same assumption with a corrected value or basis: the record follows what goes into the model.
            conn.execute("UPDATE assumption SET body = ?, state = 'pending' WHERE id = ?", (stored, row["id"]))
            return {"id": row["id"], "state": "pending", "created": False}
        aid = _fresh_id(conn, "assumption", "A-")
        conn.execute(
            "INSERT INTO assumption (id, key, task_id, attempt_id, target, statement, body, state, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
            (aid, key, attempt["task_id"], attempt_id, json.dumps(clean), text,
             json.dumps(body, ensure_ascii=False), now_iso()),
        )
        event(conn, attempt["run_id"], attempt["task_id"], "assumption", {"id": aid})
    return {"id": aid, "state": "pending", "created": True}


def mark_rendered(assumption_id: str) -> dict:
    with store.writing() as conn:
        moved = conn.execute("UPDATE assumption SET state = 'rendered' WHERE id = ? AND state = 'pending'",
                             (assumption_id,)).rowcount
    return {"rendered": bool(moved)}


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
         "statement": r["statement"], "body": json.loads(r["body"]), "state": r["state"]}
        for r in rows
    ]


def add_decision_need(attempt_id: str, question: Any, body: dict) -> dict:
    text = _text(question, "question")
    with store.writing() as conn:
        attempt = _running_attempt(conn, attempt_id)
        same = conn.execute(
            "SELECT id FROM decision_need WHERE attempt_id = ? AND question = ?", (attempt_id, text)
        ).fetchone()
        if same is not None:
            return {"id": same["id"], "created": False}
        did = _fresh_id(conn, "decision_need", "D-")
        conn.execute(
            "INSERT INTO decision_need (id, task_id, attempt_id, question, body, state, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'open', ?)",
            (did, attempt["task_id"], attempt_id, text, json.dumps(body, ensure_ascii=False), now_iso()),
        )
        event(conn, attempt["run_id"], attempt["task_id"], "decision_need", {"id": did})
    return {"id": did, "created": True}
