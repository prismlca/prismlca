"""A portfolio's own tree: categories from the list, families from the classification, and whatever a
person rearranges — with stable node IDs, so a renamed node keeps its products and a later import finds
the same node again.

The overview's folders are a tree of their own, for models; this one holds products, is the orchestration's
own and goes with it. Every product
has exactly one place in it. Where that place came from (``node_origin``) decides who may move it: an
import or the classification re-places a product they placed, never one a person moved.
"""
from __future__ import annotations

import sqlite3
import uuid

from prism_lca.errors import PrismError

MAX_NAME = 120


def _clean(name: str) -> str:
    text = " ".join(str(name or "").split())
    if not text:
        raise PrismError("A node needs a name.", code="tree_name_empty")
    return text[:MAX_NAME]


def child(conn: sqlite3.Connection, portfolio_id: str, parent_id: str | None, name: str,
          family_key: str | None = None) -> str:
    """The node an import means by ``name`` under ``parent_id``, created when it is not there yet.

    Found by the text the import placed it for first, so a node a person renamed is still the one the next
    import fills; then by its name (case aside, as a person reads it), so an import fills a node a person
    made ahead of it.
    """
    name = _clean(name)
    for column in ("import_name", "name"):
        row = conn.execute(
            f"SELECT id, family_key, import_name FROM tree_node WHERE portfolio_id = ? AND parent_id IS ? "
            f"AND lower({column}) = lower(?) ORDER BY origin = 'user' LIMIT 1",
            (portfolio_id, parent_id, name),
        ).fetchone()
        if row:
            if family_key and not row["family_key"]:
                conn.execute("UPDATE tree_node SET family_key = ? WHERE id = ?", (family_key, row["id"]))
            if row["import_name"] is None:
                conn.execute("UPDATE tree_node SET import_name = ? WHERE id = ?", (name, row["id"]))
            return row["id"]
    node_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO tree_node (id, portfolio_id, parent_id, name, family_key, import_name, origin, sort) "
        "VALUES (?, ?, ?, ?, ?, ?, 'import', ?)",
        (node_id, portfolio_id, parent_id, name, family_key, name, _next_sort(conn, portfolio_id, parent_id)),
    )
    return node_id


def _next_sort(conn: sqlite3.Connection, portfolio_id: str, parent_id: str | None) -> int:
    return conn.execute(
        "SELECT COALESCE(MAX(sort), -1) + 1 FROM tree_node WHERE portfolio_id = ? AND parent_id IS ?",
        (portfolio_id, parent_id),
    ).fetchone()[0]


def path(conn: sqlite3.Connection, portfolio_id: str, levels: list[str]) -> str | None:
    """The node at the end of a category path, created level by level; None for an empty path."""
    parent = None
    for level in levels:
        parent = child(conn, portfolio_id, parent, level)
    return parent


def placement(conn: sqlite3.Connection, portfolio_id: str, levels: list[str], family: str | None) -> str | None:
    """Where a product belongs from its data: its category path, and its family as a leaf below it."""
    node = path(conn, portfolio_id, levels)
    if family:
        node = child(conn, portfolio_id, node, family, family_key=family)
    return node


def check_node(conn: sqlite3.Connection, portfolio_id: str, node_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT * FROM tree_node WHERE id = ? AND portfolio_id = ?", (node_id, portfolio_id)
    ).fetchone()
    if row is None:
        raise PrismError("That node is not in this portfolio's tree.", code="tree_node_missing", status_code=404)
    return row


def rename(conn: sqlite3.Connection, portfolio_id: str, node_id: str, name: str) -> None:
    node = check_node(conn, portfolio_id, node_id)
    name = _clean(name)
    clash = conn.execute(
        "SELECT 1 FROM tree_node WHERE portfolio_id = ? AND parent_id IS ? AND lower(name) = lower(?) AND id != ?",
        (portfolio_id, node["parent_id"], name, node_id),
    ).fetchone()
    if clash:
        raise PrismError(f"There is already a node named '{name}' here.", code="tree_name_taken", status_code=409)
    # Renamed by a person, the node is theirs: pruning keeps it even when it runs empty.
    conn.execute("UPDATE tree_node SET name = ?, origin = 'user' WHERE id = ?", (name, node_id))


def remove(conn: sqlite3.Connection, portfolio_id: str, node_id: str) -> None:
    """Remove an empty node — one without products and without nodes below it."""
    check_node(conn, portfolio_id, node_id)
    if conn.execute("SELECT 1 FROM tree_node WHERE parent_id = ?", (node_id,)).fetchone():
        raise PrismError("This node has nodes below it.", code="tree_node_not_empty", status_code=409,
                         hint="Move or remove them first.")
    if conn.execute("SELECT 1 FROM product WHERE node_id = ?", (node_id,)).fetchone():
        raise PrismError("Products are placed in this node.", code="tree_node_not_empty", status_code=409,
                         hint="Move them to another node first.")
    conn.execute("DELETE FROM tree_node WHERE id = ?", (node_id,))


def prune_empty(conn: sqlite3.Connection, portfolio_id: str) -> None:
    """Drop nodes an import or classification left empty (no products, no children), bottom up. Nodes a
    person made or renamed are kept: an empty node someone created is a place they intend to fill."""
    while True:
        gone = conn.execute(
            "DELETE FROM tree_node WHERE portfolio_id = ? AND origin = 'import' "
            "AND id NOT IN (SELECT node_id FROM product WHERE node_id IS NOT NULL) "
            "AND id NOT IN (SELECT parent_id FROM tree_node WHERE parent_id IS NOT NULL)",
            (portfolio_id,),
        ).rowcount
        if not gone:
            return


def listing(conn: sqlite3.Connection, portfolio_id: str) -> list[dict]:
    """Every node with the number of products placed directly in it (the client sums the subtrees)."""
    counts = {
        r["node_id"]: r["n"]
        for r in conn.execute(
            "SELECT node_id, COUNT(*) AS n FROM product WHERE portfolio_id = ? GROUP BY node_id", (portfolio_id,)
        )
    }
    return [
        {
            "id": r["id"],
            "parent_id": r["parent_id"],
            "name": r["name"],
            "family_key": r["family_key"],
            "products": counts.get(r["id"], 0),
            "own": r["origin"] == "user",
        }
        for r in conn.execute(
            "SELECT * FROM tree_node WHERE portfolio_id = ? ORDER BY sort, lower(name)", (portfolio_id,)
        )
    ]


def create(conn: sqlite3.Connection, portfolio_id: str, parent_id: str | None, name: str) -> str:
    """A node a person makes; pruning never takes it."""
    if parent_id is not None:
        check_node(conn, portfolio_id, parent_id)
    name = _clean(name)
    if conn.execute(
        "SELECT 1 FROM tree_node WHERE portfolio_id = ? AND parent_id IS ? AND lower(name) = lower(?)",
        (portfolio_id, parent_id, name),
    ).fetchone():
        raise PrismError(f"There is already a node named '{name}' here.", code="tree_name_taken", status_code=409)
    node_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO tree_node (id, portfolio_id, parent_id, name, origin, sort) VALUES (?, ?, ?, ?, 'user', ?)",
        (node_id, portfolio_id, parent_id, name, _next_sort(conn, portfolio_id, parent_id)),
    )
    return node_id
