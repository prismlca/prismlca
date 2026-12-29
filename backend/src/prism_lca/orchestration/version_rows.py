"""What other parts of the mode do to a portfolio's saved versions (versions.py): deleting them with their portfolio,
noting in them that a column was withdrawn, and measuring them. Needs nothing but the rows, so whoever deletes, imports
or measures can ask it."""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable


def sweep(conn: sqlite3.Connection) -> None:
    """Drop the model contents no version holds any more."""
    conn.execute("DELETE FROM portfolio_version_model WHERE NOT EXISTS (SELECT 1 FROM portfolio_version_item i "
                 "WHERE i.model_key = portfolio_version_model.key)")


def delete_of_portfolio(conn: sqlite3.Connection, portfolio_id: str) -> None:
    """A portfolio's versions go with it, before the products and revisions they refer to."""
    conn.execute("DELETE FROM portfolio_version_item WHERE version_id IN (SELECT id FROM portfolio_version WHERE "
                 "portfolio_id = ?)", (portfolio_id,))
    conn.execute("DELETE FROM portfolio_version WHERE portfolio_id = ?", (portfolio_id,))
    sweep(conn)


def withdrawn(conn: sqlite3.Connection, revision_id: str, columns: Iterable[str], placed: bool) -> None:
    """``columns`` left the product data ``revision_id``: say so in every version that shows them. ``placed``: the
    product's category came from one of them, so its copied place in the tree goes as well."""
    for i in conn.execute("SELECT version_id, product_id, withdrawn FROM portfolio_version_item WHERE revision_id = ? "
                          "OR built_revision_id = ?", (revision_id, revision_id)).fetchall():
        said = json.dumps(sorted({*json.loads(i["withdrawn"] or "[]"), *columns}), ensure_ascii=False)
        conn.execute("UPDATE portfolio_version_item SET withdrawn = ?" + (", place = NULL" if placed else "") +
                     " WHERE version_id = ? AND product_id = ?", (said, i["version_id"], i["product_id"]))


def stored_bytes(conn: sqlite3.Connection) -> dict:
    """What all versions of the workspace take, and how many there are."""
    count = conn.execute("SELECT COUNT(*) FROM portfolio_version").fetchone()[0]
    models = conn.execute("SELECT COALESCE(SUM(length(data)), 0) FROM portfolio_version_model").fetchone()[0]
    items = conn.execute("SELECT COALESCE(SUM(length(results) + length(assumptions) + length(knowledge)), 0) "
                         "FROM portfolio_version_item").fetchone()[0]
    return {"bytes": models + items, "count": count}
