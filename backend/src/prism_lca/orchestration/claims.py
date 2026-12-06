"""Claims: one worker researches a question the whole family will need, the others do the rest of their model
first and look for its answer in the knowledge base before they finish.

A claim is keyed like a knowledge entry's topic (topic + scope, ``knowledge.topic_sig``), so the entry that
answers it resolves it. It is held for a while (:data:`HOLD_MINUTES`) and given up when the holder's attempt
ends without an answer; nothing is decided by a claim running out — it only lets another worker take the
question.
"""
from __future__ import annotations

import json
import sqlite3
from datetime import UTC, datetime, timedelta

from prism_lca.engine._store import now_iso
from prism_lca.orchestration import knowledge

HOLD_MINUTES = 15


def _until() -> str:
    return (datetime.now(UTC) + timedelta(minutes=HOLD_MINUTES)).isoformat()


def claim(conn: sqlite3.Connection, ctx: dict, topic: str, scope_raw: object) -> dict:
    """Claim the question for ``ctx``'s attempt: ``settled`` (an entry answers it), ``yours`` (until when),
    or ``held`` by another product of the batch."""
    scope = knowledge.clean_scope(scope_raw, ctx["family"])
    key = f"{knowledge.norm(topic)}@{knowledge.scope_sig(scope)}"
    entry = conn.execute(
        "SELECT * FROM knowledge WHERE portfolio_id = ? AND state = 'active' AND topic_sig = ?",
        (ctx["portfolio_id"], key),
    ).fetchone()
    if entry is not None:
        return {"state": "settled", "entry": knowledge.entry_of(entry)}
    row = conn.execute("SELECT c.*, a.state AS attempt_state FROM claim c LEFT JOIN attempt a ON a.id = c.attempt_id "
                       "WHERE c.portfolio_id = ? AND c.key = ?", (ctx["portfolio_id"], key)).fetchone()
    now = now_iso()
    if (row is not None and row["task_id"] != ctx["task_id"] and row["until"] > now
            and row["attempt_state"] == "running"):
        holder = conn.execute(
            "SELECT json_extract(pr.normalized, '$.name') AS name FROM task t "
            "JOIN product_revision pr ON pr.id = t.product_revision_id WHERE t.id = ?", (row["task_id"],)
        ).fetchone()
        return {"state": "held", "by": (holder["name"] if holder else None) or "another product",
                "since": row["created_at"], "until": row["until"]}
    until = _until()
    conn.execute(
        "INSERT INTO claim (portfolio_id, key, topic, scope, run_id, task_id, attempt_id, until, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?) ON CONFLICT (portfolio_id, key) DO UPDATE SET topic = excluded.topic, "
        "scope = excluded.scope, run_id = excluded.run_id, task_id = excluded.task_id, "
        "attempt_id = excluded.attempt_id, until = excluded.until, resolved_knowledge_id = NULL, "
        "created_at = CASE WHEN claim.task_id = excluded.task_id THEN claim.created_at ELSE excluded.created_at END",
        (ctx["portfolio_id"], key, topic[:200], json.dumps(scope, ensure_ascii=False), ctx["run_id"],
         ctx["task_id"], ctx["attempt_id"], until, now),
    )
    return {"state": "yours", "until": until}


def resolve(conn: sqlite3.Connection, portfolio_id: str, topic_sig: str, knowledge_id: str) -> None:
    """An entry answers the claim on its topic, whoever holds it."""
    conn.execute("UPDATE claim SET resolved_knowledge_id = ? WHERE portfolio_id = ? AND key = ?",
                 (knowledge_id, portfolio_id, topic_sig))


def release_attempt(conn: sqlite3.Connection, attempt_id: str) -> None:
    """The attempt is over: what it claimed and did not answer is free for the next worker."""
    conn.execute("UPDATE claim SET until = ? WHERE attempt_id = ? AND resolved_knowledge_id IS NULL",
                 (now_iso(), attempt_id))
