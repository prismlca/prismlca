"""Products whose name or category changed since their family was set.

An import never touches a product's family: a new name or category is often a mere renaming, and only a person can
tell. But a product that became another kind (a shampoo delivered as a conditioner) is then built by the pilots and
knowledge of a family it no longer belongs to. This module says which products to look at, and nothing more: it
changes no family and holds nothing back.

The comparison is between the product data the family was set on (``product.family_revision_id``, written by
classify.py whenever a model proposes or a person decides) and the data as they are now. So it holds over any number
of deliveries, a name changed back is no change, and setting or confirming the family of the product as it is now
settles it.
"""
from __future__ import annotations

import json
import sqlite3

#: The product fields that say what kind of product it is.
FIELDS = ("name", "category_hints")

_DIFFERS = " OR ".join(
    f"json_extract(fw.normalized, '$.{f}') IS NOT json_extract(fn.normalized, '$.{f}')" for f in FIELDS)

#: SQL over a product ``p``: 1 when its name or category changed since its family was set, else 0.
BEHIND = (
    "(p.family_key IS NOT NULL AND p.family_revision_id IS NOT NULL "
    "AND p.family_revision_id <> p.current_revision_id AND EXISTS ("
    "SELECT 1 FROM product_revision fw JOIN product_revision fn ON fn.id = p.current_revision_id "
    f"WHERE fw.id = p.family_revision_id AND ({_DIFFERS})))"
)

#: SQL over a product ``p``: the data its family was set on, for a product that is behind (NULL for any other).
SINCE = (f"(CASE WHEN {BEHIND} THEN (SELECT fs.normalized FROM product_revision fs "
         "WHERE fs.id = p.family_revision_id) END)")


def since(normalized: str | None) -> dict | None:
    """The name and category the family was set on, from :data:`SINCE`; None for a product that is not behind."""
    if not normalized:
        return None
    fields = json.loads(normalized)
    return {"name": fields.get("name"), "category": fields.get("category_hints") or []}


def changed(fields: list[str]) -> bool:
    """Whether a delivery that changes these fields changes what kind of product it may be."""
    return any(f in FIELDS for f in fields)


def count(conn: sqlite3.Connection, portfolio_id: str) -> int:
    """How many products of the portfolio are behind."""
    return conn.execute(f"SELECT COUNT(*) FROM product p WHERE p.portfolio_id = ? AND {BEHIND}",
                        (portfolio_id,)).fetchone()[0]


def count_to_update(conn: sqlite3.Connection, portfolio_id: str) -> int:
    """How many of the products an update of product data is for — with a model built from earlier data — are behind."""
    return conn.execute(
        "SELECT COUNT(*) FROM product p JOIN binding b ON b.product_id = p.id AND b.state != 'deleted' "
        f"WHERE p.portfolio_id = ? AND p.current_revision_id <> b.product_revision_id AND {BEHIND}",
        (portfolio_id,)).fetchone()[0]
