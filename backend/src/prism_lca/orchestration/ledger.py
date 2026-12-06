"""What a run costs, as it is spent: one row per provider request of a worker's attempt, booked while the
attempt still works.

A total that only arrives when an attempt ends cannot hold a budget across several workers — four attempts
can spend for minutes before the first one ends, and a restart in between would lose what they spent. So
the worker books each request as the provider reports it (``book``): the row goes into the ledger, and its
cost into the task's and the run's totals at once. The request's id makes a report booked twice one row.
When the attempt ends, it adds only what its own total says beyond what the ledger already holds
(runs.end_attempt), so nothing is counted twice and nothing is lost when a booking did not arrive.

The ledger also says what one request costs at most (``dearest_request``), which is what a run holds back
per worker for the requests still in flight when a product's cap trips.
"""
from __future__ import annotations

import sqlite3
import uuid

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import store

LEGS = ("main", "research", "review", "summary")


def book(attempt_id: str, row: dict) -> dict:
    """Book one request of the attempt. Returns whether it was new and the run's spend now."""
    leg = row.get("leg") if row.get("leg") in LEGS else "main"
    cost = max(0.0, float(row.get("cost_usd") or 0))
    request_id = str(row.get("request_id") or "")[:80] or f"local-{uuid.uuid4()}"
    with store.writing() as conn:
        a = conn.execute(
            "SELECT a.task_id, a.state, t.run_id FROM attempt a JOIN task t ON t.id = a.task_id WHERE a.id = ?",
            (attempt_id,),
        ).fetchone()
        if a is None:
            raise PrismError("No attempt with this id in this workspace.", code="orchestration_not_found",
                             status_code=404)
        inserted = conn.execute(
            "INSERT OR IGNORE INTO ledger (request_id, run_id, task_id, attempt_id, leg, model, cost_usd, prompt, "
            "cached, completion, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (request_id, a["run_id"], a["task_id"], attempt_id, leg, str(row.get("model") or "")[:200], cost,
             _count(row.get("prompt")), _count(row.get("cached")), _count(row.get("completion")), now_iso()),
        ).rowcount
        # An attempt that has ended has settled its total already (runs.end_attempt): a late row is kept for
        # the record and not counted again.
        if inserted and cost and a["state"] == "running":
            conn.execute("UPDATE task SET cost_usd = cost_usd + ? WHERE id = ?", (cost, a["task_id"]))
            conn.execute("UPDATE run SET spent_usd = spent_usd + ? WHERE id = ?", (cost, a["run_id"]))
        spent = conn.execute("SELECT spent_usd FROM run WHERE id = ?", (a["run_id"],)).fetchone()[0]
    return {"booked": bool(inserted), "spent_usd": spent}


def _count(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def booked_for(conn: sqlite3.Connection, attempt_id: str) -> float:
    """What the ledger holds for one attempt."""
    return conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM ledger WHERE attempt_id = ?", (attempt_id,)).fetchone()[0]


def dearest_request(conn: sqlite3.Connection, portfolio_id: str) -> tuple[float, int]:
    """The dearest single request any run of the portfolio has booked, and how many requests that is from."""
    row = conn.execute(
        "SELECT COALESCE(MAX(l.cost_usd), 0), COUNT(*) FROM ledger l JOIN run r ON r.id = l.run_id "
        "WHERE r.portfolio_id = ?",
        (portfolio_id,),
    ).fetchone()
    return float(row[0]), int(row[1])


def of_portfolio(portfolio_id: str) -> dict:
    """What a new run of the portfolio holds back per worker, read before it starts: the dearest request
    its runs have booked so far, and from how many."""
    with store.reading() as conn:
        if conn is None:
            return {"dearest_request_usd": 0.0, "ledger_requests": 0}
        dearest, requests = dearest_request(conn, portfolio_id)
    return {"dearest_request_usd": dearest, "ledger_requests": requests}


def by_leg(conn: sqlite3.Connection, run_id: str) -> list[dict]:
    """The run's spend per leg: requests, cost, and the dearest single one."""
    return [
        {"leg": r["leg"], "requests": r["n"], "cost_usd": r["cost"], "dearest_usd": r["dearest"]}
        for r in conn.execute(
            "SELECT leg, COUNT(*) AS n, SUM(cost_usd) AS cost, MAX(cost_usd) AS dearest FROM ledger "
            "WHERE run_id = ? GROUP BY leg ORDER BY cost DESC",
            (run_id,),
        )
    ]
