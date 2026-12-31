"""What a work order says beside what the shared knowledge says: an order speaks about the products a person selected,
a knowledge entry about every product it concerns.

- :func:`covered`: the products an order is for, which its workers are told (briefing.py). Without them a worker reads
  "these foods" as the whole family.
- :func:`asked`: a correction from an order's worker that reaches models the order does not cover is asked once what
  shows the entry wrong for those. With an answer it goes through, for an order may well uncover an entry that is wrong
  for every product; the answer stands in the correction's reason, where a person reads it (:func:`with_grounds`).
- :func:`changes`: the entries an order's workers wrote or corrected, for the order's page.

A new entry is not asked: it makes no model outdated.
"""
from __future__ import annotations

import json
import sqlite3

from prism_lca.orchestration import knowledge

#: Products an order's worker, and the question to it, are shown by name; the count says how many there are.
NAMES_SHOWN = 10
#: How much of the grounds a correction keeps; one or two sentences are asked for.
GROUNDS_CHARS = 1000


def _order_of(conn: sqlite3.Connection, run_id: str) -> str | None:
    row = conn.execute("SELECT work_order_id FROM run WHERE id = ?", (run_id,)).fetchone()
    return row["work_order_id"] if row else None


def covered(conn: sqlite3.Connection, order_id: str, own: str) -> dict:
    """``{"count", "others"}``: how many products the order covers, and the names of the first others than ``own``."""
    rows = conn.execute(
        "SELECT wt.product_id, COALESCE(json_extract(pr.normalized, '$.name'), p.external_key) AS name "
        "FROM work_target wt JOIN product p ON p.id = wt.product_id "
        "LEFT JOIN product_revision pr ON pr.id = p.current_revision_id WHERE wt.work_order_id = ? ORDER BY wt.sort",
        (order_id,)).fetchall()
    return {"count": len(rows), "others": [r["name"] for r in rows if r["product_id"] != own][:NAMES_SHOWN]}


def outside(conn: sqlite3.Connection, run_id: str, models: list[dict]) -> list[dict]:
    """Of ``models`` (as :func:`knowledge.affected` gives them), those of products the run's order does not cover;
    none for a run without an order."""
    order_id = _order_of(conn, run_id)
    if order_id is None:
        return []
    targets = {r[0] for r in conn.execute("SELECT product_id FROM work_target WHERE work_order_id = ?", (order_id,))}
    return [m for m in models if m["product_id"] not in targets]


def asked(conn: sqlite3.Connection, ctx: dict, kid: str, beyond: str) -> knowledge.Refusal | None:
    """The question to a worker that corrects ``kid`` without saying what shows it wrong beyond its order; None where
    there is nothing to ask: no order, no model outside it, an answer given, or an entry the worker's own task wrote."""
    if beyond.strip():
        return None
    row = conn.execute("SELECT * FROM knowledge WHERE id = ? AND portfolio_id = ? AND state = 'active'",
                       (kid, ctx["portfolio_id"])).fetchone()
    if row is None or (json.loads(row["body"]).get("author") or {}).get("task_id") == ctx["task_id"]:
        return None
    others = outside(conn, ctx["run_id"], knowledge.affected(conn, kid, None))
    if not others:
        return None
    names = "; ".join(f"“{m['product_name'] or m['database']}”" for m in others[:NAMES_SHOWN])
    more = f" and {len(others) - NAMES_SHOWN} more" if len(others) > NAMES_SHOWN else ""
    count = "1 product" if len(others) == 1 else f"{len(others)} products"
    return knowledge.Refusal(
        f"Not corrected yet: {kid} is also used by the models of {count} your work order does not cover: {names}{more}. "
        "Your correction would hold for them too. What shows that the entry is wrong for them? If the order itself says "
        "so, or the data or a source show it, send this call again with beyond_order: what shows it, in one or two "
        "sentences; a person reads it. If you know it only for the products of the order, leave the entry as it is and "
        "record what holds here with assume.", code="knowledge_beyond_order")


def with_grounds(reason: str, beyond: str) -> str:
    """The correction's reason with what shows the entry wrong beyond the order. Where the two are longer than a stored
    reason may be, the reason gives way: the grounds are what a person has to weigh."""
    if not reason.strip() or not beyond.strip():
        return reason
    grounds = f" Beyond the work order: {beyond.strip()[:GROUNDS_CHARS]}"
    return reason.strip()[:knowledge.MAX_TEXT - len(grounds)] + grounds


def changes(conn: sqlite3.Connection, order_id: str) -> list[dict]:
    """The entries the order's workers wrote or corrected, in the order they did: the version written, the entry's topic
    as it reads now, the reason of a correction, and how many models outside the order used the entry then."""
    out = []
    for e in conn.execute("SELECT e.kind, e.detail FROM event e JOIN run r ON r.id = e.run_id WHERE r.work_order_id = ? "
                          "AND e.kind IN ('knowledge', 'knowledge_replaced') ORDER BY e.id", (order_id,)).fetchall():
        said = json.loads(e["detail"] or "{}")
        row = conn.execute(
            "SELECT k.version, k.state, json_extract(k.body, '$.topic') AS topic, v.reason FROM knowledge k "
            "LEFT JOIN knowledge_version v ON v.knowledge_id = k.id AND v.version = ? WHERE k.id = ?",
            (said.get("version"), said.get("id"))).fetchone()
        if row is None:
            continue
        out.append({"id": said["id"], "version": said["version"], "corrected": e["kind"] == "knowledge_replaced",
                    "topic": row["topic"], "reason": row["reason"], "outside": said.get("outside", 0),
                    "current": row["state"] == "active" and row["version"] == said["version"]})
    return out
