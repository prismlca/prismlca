"""How far a correction of a knowledge entry reaches, as a worker sees it beside every entry it is shown:
``used_by``: "3 of 400 products".

The first number counts the other products whose model uses the entry, at whatever version: what a correction
would send back for review. The worker's own model is not among them, for its own correction does not. The second
counts the products the entry is for: those of its family, or of the whole portfolio for an entry written for
every family; not the models built so far, so that it tells early in a batch from late. The other parts of a scope
(material, process, region, period) are the workers' own words and count no products. A product that uses the entry
without being one of these (it moved to another family, or its row left the source) counts in both.

A number to weigh, never a threshold: the more models rest on a wrong entry, the more its correction matters too.
"""
from __future__ import annotations

import sqlite3


def _products(conn: sqlite3.Connection, portfolio_id: str, family: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM product WHERE portfolio_id = ? AND delivery = 'present' AND (? = '' OR family_key = ?)",
        (portfolio_id, family, family)).fetchone()[0]


def with_reach(conn: sqlite3.Connection, portfolio_id: str, entries: list[dict], product_id: str) -> list[dict]:
    """The entries as they are shown to the worker of ``product_id``, each with its ``used_by``."""
    products: dict[str, int] = {}
    out = []
    for e in entries:
        family = (e.get("scope") or {}).get("family") or ""
        if family not in products:
            products[family] = _products(conn, portfolio_id, family)
        used, elsewhere = conn.execute(
            "SELECT COUNT(DISTINCT p.id), COUNT(DISTINCT CASE WHEN p.delivery = 'present' AND (? = '' OR p.family_key = ?) "
            "THEN NULL ELSE p.id END) FROM knowledge_use u JOIN binding b ON b.id = u.binding_id "
            "JOIN product p ON p.id = b.product_id WHERE u.knowledge_id = ? AND b.state != 'deleted' AND p.id != ?",
            (family, family, e["id"], product_id)).fetchone()
        out.append({**e, "used_by": f"{used} of {products[family] + elsewhere} products"})
    return out
