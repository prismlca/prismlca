"""How far a correction of a knowledge entry reaches, as a worker sees it beside every entry it is shown:
``used_by``: "3 of 400 products", and where the entry comes from another family than the worker's, ``written_in``.

The first number counts the other products whose model uses the entry, at whatever version: what a correction
would send back for review. The worker's own model is not among them, for its own correction does not. The second
counts the products the entry may concern (knowledge_families.py), not the models built so far, so that it tells early
in a batch from late. The other parts of a scope (material, process, region, period) are the workers' own words and
count no products. A product that uses the entry without being one of these (it moved to another family, or its row
left the source) counts in both.

A number to weigh, never a threshold: the more models rest on a wrong entry, the more its correction matters too.
"""
from __future__ import annotations

import sqlite3

from prism_lca.orchestration.knowledge_families import concerns

_COUNTED = f"p.delivery = 'present' AND {concerns('p.family_key')}"


def with_reach(conn: sqlite3.Connection, portfolio_id: str, entries: list[dict], product_id: str) -> list[dict]:
    """The entries as they are shown to the worker of ``product_id``, each with its ``used_by``."""
    row = conn.execute("SELECT family_key FROM product WHERE id = ?", (product_id,)).fetchone()
    own = row["family_key"] if row else None
    out = []
    for e in entries:
        meant = conn.execute(f"SELECT COUNT(*) FROM product p JOIN knowledge k ON k.id = ? WHERE p.portfolio_id = ? "
                             f"AND {_COUNTED}", (e["id"], portfolio_id)).fetchone()[0]
        used, elsewhere = conn.execute(
            f"SELECT COUNT(DISTINCT p.id), COUNT(DISTINCT CASE WHEN {_COUNTED} THEN NULL ELSE p.id END) "
            "FROM knowledge_use u JOIN knowledge k ON k.id = u.knowledge_id JOIN binding b ON b.id = u.binding_id "
            "JOIN product p ON p.id = b.product_id WHERE u.knowledge_id = ? AND b.state != 'deleted' AND p.id != ?",
            (e["id"], product_id)).fetchone()
        home = (e.get("scope") or {}).get("family")
        out.append({**e, "used_by": f"{used} of {meant + elsewhere} products",
                    **({"written_in": home} if home and home != own else {})})
    return out
