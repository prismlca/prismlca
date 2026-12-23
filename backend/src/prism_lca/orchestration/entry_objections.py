"""What the review of a pilot's model said against the knowledge entries that pilot wrote, and what became of it.

The reviewer of a pilot also holds the entries its builder wrote against the run's settings, apart from its review
of the model (main/orchestration/reviewKnowledge.ts). The builder corrects an entry the reviewer objects to, or gives
its reason for leaving it.

What stands is written into the run's events when the review answers, and again with the builder's reasons when it
finishes: an attempt that ends in between loses nothing, and the next one reads it back with its entries. Each record
is the whole list of its task, so an objection a later review withdrew is gone with the next one. An objection names
the version the reviewer read, so whether the entry has changed since is a comparison, never a claim of the builder.

It only informs: an objection holds nothing back, neither the pilot nor the release of its family.
"""
from __future__ import annotations

import json
import sqlite3

from prism_lca.errors import PrismError
from prism_lca.orchestration import runs, store

_KIND = "entry_objections"


def record(attempt_id: str, objections: list[dict]) -> dict:
    """The objections that stand for the attempt's task, in place of those recorded before."""
    with store.writing() as conn:
        r = conn.execute("SELECT t.id, t.run_id FROM attempt a JOIN task t ON t.id = a.task_id WHERE a.id = ?",
                         (attempt_id,)).fetchone()
        if r is None:
            raise PrismError("No such attempt.", code="orchestration_not_found", status_code=404)
        runs.event(conn, r["run_id"], r["id"], _KIND, objections)
    return {"recorded": len(objections)}


def attach_for_task(conn: sqlite3.Connection, task_id: str, entries: list[dict]) -> list[dict]:
    r = conn.execute("SELECT r.portfolio_id FROM task t JOIN run r ON r.id = t.run_id WHERE t.id = ?", (task_id,)).fetchone()
    return attach(conn, r["portfolio_id"], entries) if r else entries


def attach(conn: sqlite3.Connection, portfolio_id: str, entries: list[dict]) -> list[dict]:
    """Each entry with its last ``objection``, where a review raised one: ``{version, setting, words, reason,
    product, open}``. ``open``: the entry still reads as the reviewer read it."""
    if not entries:
        return entries
    last: dict[str, tuple[str, dict]] = {}
    for r in conn.execute(
        "SELECT e.task_id, e.detail, json_extract(pr.normalized, '$.name') AS product FROM event e "
        "JOIN run r ON r.id = e.run_id JOIN task t ON t.id = e.task_id "
        "LEFT JOIN product_revision pr ON pr.id = t.product_revision_id "
        "WHERE r.portfolio_id = ? AND e.kind = ? ORDER BY e.id", (portfolio_id, _KIND)
    ):
        last = {k: v for k, v in last.items() if v[0] != r["task_id"]}
        for o in json.loads(r["detail"]):
            shown = {k: o.get(k) for k in ("version", "setting", "words", "reason")}
            last[o["id"]] = (r["task_id"], {**shown, "product": r["product"]})
    for e in entries:
        if e["id"] in last:
            o = last[e["id"]][1]
            e["objection"] = {**o, "open": e["state"] == "active" and e["version"] == o["version"]}
    return entries
