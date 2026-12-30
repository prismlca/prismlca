"""Which of a portfolio's models were built as the pilot of their family: the one answer the Products, Results and
Review queue tabs mark their rows by, and Products filters by.

It is about the model as it is today, not about the latest run: the role of the last task that built it. A binding's
``task_id`` does not say that: a work order's AI worker binds the model it maintains to its own task, which has no role,
and a run binds the model it takes up before it has done anything to it. So the task is the one with the latest attempt
that worked on the model (it sent a request, or handed in), among the tasks of runs that build models. An attempt a
restore undid, one between the backup and its restoring, does not count, as in results.py ``_models``.

No mark for a run from before roles existed (``role`` is NULL: nobody chose a pilot), nor for a product without a
family: it is built like a pilot, but nothing follows it.
"""
from __future__ import annotations

import json
import sqlite3

_MARKS = """
SELECT b.product_id, t.family_key, t.plan, r.title FROM binding b
JOIN product p ON p.id = b.product_id
JOIN task t ON t.id = (
    SELECT a.task_id FROM task x JOIN run y ON y.id = x.run_id JOIN attempt a ON a.task_id = x.id
    WHERE x.binding_id = b.id AND y.kind IS NULL
    AND (a.finish_status IS NOT NULL OR EXISTS (SELECT 1 FROM ledger l WHERE l.task_id = x.id AND l.attempt_id = a.id))
    AND NOT EXISTS (SELECT 1 FROM backup k WHERE k.binding_id = b.id AND k.restored_at IS NOT NULL
                    AND a.started_at BETWEEN k.created_at AND k.restored_at)
    ORDER BY a.started_at DESC, a.rowid DESC LIMIT 1)
JOIN run r ON r.id = t.run_id
WHERE p.portfolio_id = ? AND b.state != 'deleted' AND t.role = 'pilot' AND t.family_key IS NOT NULL
"""


def of_portfolio(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, dict]:
    """The products whose model was built as a pilot, by id: the family it was the pilot of (the product may have
    another by now), the title of the run, and why it was chosen."""
    return {r["product_id"]: {"family": r["family_key"], "run": r["title"],
                              "why": (json.loads(r["plan"]) if r["plan"] else {}).get("why") or None}
            for r in conn.execute(_MARKS, (portfolio_id,))}
