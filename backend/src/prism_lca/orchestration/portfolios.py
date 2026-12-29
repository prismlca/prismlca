"""Portfolios and their products as the Portfolio page reads and arranges them.

A portfolio is a named set of products from one or more sources, with its own tree, profile and rules.
Products are listed in pages (a list of thousands is never sent whole), filtered by a node and its
subtree, by text and by state; a product's detail carries every revision with what changed between them.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from pathlib import Path

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    backups,
    confidential,
    family_behind,
    knowledge_precheck,
    references,
    store,
    tree,
    version_rows,
)
from prism_lca.orchestration.normalize import diff

#: The most ids one "select all matching" returns: what the bulk actions take at once (router.py).
MAX_IDS = 20_000
MAX_PAGE = 500
_SORTS = {
    "name": "lower(json_extract(r.normalized, '$.name'))",
    "key": "p.external_key",
    "family": "lower(COALESCE(p.family_key, ''))",
    "classification": "p.classification",
}


def check_portfolio(conn: sqlite3.Connection | None, portfolio_id: str) -> sqlite3.Row:
    row = None if conn is None else conn.execute("SELECT * FROM portfolio WHERE id = ?", (portfolio_id,)).fetchone()
    if row is None:
        raise PrismError("That portfolio is not in this workspace.", code="portfolio_missing", status_code=404,
                         hint="It may belong to another workspace, or its data was removed.")
    return row


def _name(name: str) -> str:
    text = " ".join(str(name or "").split())
    if not text:
        raise PrismError("A portfolio needs a name.", code="portfolio_name_empty")
    return text[:120]


def _unique_name(conn: sqlite3.Connection, name: str, own_id: str | None = None) -> None:
    clash = conn.execute(
        "SELECT 1 FROM portfolio WHERE lower(name) = lower(?) AND id IS NOT ?", (name, own_id)
    ).fetchone()
    if clash:
        raise PrismError(f"There is already a portfolio named '{name}'.", code="portfolio_name_taken",
                         status_code=409)


def create(name: str) -> dict:
    name = _name(name)
    with store.writing() as conn:
        _unique_name(conn, name)
        portfolio_id = str(uuid.uuid4())
        conn.execute("INSERT INTO portfolio (id, name, created_at) VALUES (?, ?, ?)", (portfolio_id, name, now_iso()))
    return {"id": portfolio_id, "name": name}


def rename(portfolio_id: str, name: str) -> dict:
    name = _name(name)
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        _unique_name(conn, name, portfolio_id)
        conn.execute("UPDATE portfolio SET name = ? WHERE id = ?", (name, portfolio_id))
    return {"id": portfolio_id, "name": name}


def folder(portfolio_id: str) -> dict:
    """What a run needs to file a portfolio's models together in the model list: the overview folder it made
    for them before (``folder_id``, none yet for a portfolio no run has built for), the portfolio's name to
    name a new one after, and the models built for its products so far (as the bindings name them; the route
    leaves out one that no longer exists).

    The folder itself is the core's (engine/model_folders.py) and an ordinary one: a person may rename it,
    move models out of it or delete it, and it stays when the portfolio's data is removed. Here is only the
    note which one it is.
    """
    with store.reading() as conn:
        row = check_portfolio(conn, portfolio_id)
        models = [
            r["database"] for r in conn.execute(
                "SELECT b.database FROM binding b JOIN product p ON p.id = b.product_id "
                "WHERE p.portfolio_id = ? AND b.state != 'deleted' ORDER BY b.database", (portfolio_id,)
            )
        ]
    return {"name": row["name"], "folder_id": row["overview_folder_id"], "models": models}


def set_folder(portfolio_id: str, folder_id: str | None) -> dict:
    """Note the overview folder a run files this portfolio's models in (none: it is gone)."""
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        conn.execute("UPDATE portfolio SET overview_folder_id = ? WHERE id = ?", (folder_id or None, portfolio_id))
    return {"folder_id": folder_id or None}


def delete(portfolio_id: str) -> dict:
    """Remove a portfolio's rows and the originals no other portfolio's import refers to. No model is
    touched — none belongs to the portfolio's data.

    The sweep runs in the same workspace and under the same lock as the deletion: an import committing in
    between would otherwise have its new original swept, and a workspace switch would sweep the other
    workspace's folder by this one's list."""
    with store.pinned() as folder:
        kept = _delete_rows(folder, portfolio_id)
        sources = folder / "sources"
        if sources.exists():
            for path in sources.iterdir():
                if path.is_file() and path.stem not in kept:
                    path.unlink(missing_ok=True)
    return {"deleted": True}


def _delete_rows(folder: Path, portfolio_id: str) -> set[str]:
    """Delete the portfolio's rows; the hashes of the originals the remaining imports refer to."""
    with store.writing(folder) as conn:
        check_portfolio(conn, portfolio_id)
        version_rows.delete_of_portfolio(conn, portfolio_id)
        products = "SELECT id FROM product WHERE portfolio_id = ?"
        sources = "SELECT id FROM source WHERE portfolio_id = ?"
        # The runs first: their rows name the products. The models they built stay — they are the
        # workspace's, not the portfolio's — only the record of which product they were built for goes.
        runs_ = "SELECT id FROM run WHERE portfolio_id = ?"
        tasks = f"SELECT id FROM task WHERE run_id IN ({runs_})"
        for table in ("knowledge_use", "knowledge_seen", "knowledge_conflict"):
            conn.execute(f"DELETE FROM {table} WHERE binding_id IN (SELECT id FROM binding WHERE product_id IN "
                         f"({products}))", (portfolio_id,))
        # Its reference values (references.py) name its products and runs, its pre-checks its models and orders.
        for sql in (*references.DELETE_FIRST, *knowledge_precheck.DELETE_FIRST, *confidential.DELETE_FIRST):
            conn.execute(sql, (portfolio_id,))
        # A work order's backups go with its runs; their files are removed once the rows are (below).
        removed = [r[0] for r in conn.execute(f"SELECT id FROM backup WHERE task_id IN ({tasks})", (portfolio_id,))]
        # What names an attempt (the ledger's requests, assumptions, decision needs) before the attempts.
        for table in ("ledger", "assumption", "decision_need", "operation", "attempt", "backup"):
            conn.execute(f"DELETE FROM {table} WHERE task_id IN ({tasks})", (portfolio_id,))
        conn.execute("DELETE FROM work_target WHERE work_order_id IN (SELECT id FROM work_order WHERE portfolio_id = ?)",
                     (portfolio_id,))
        conn.execute("DELETE FROM work_order WHERE portfolio_id = ?", (portfolio_id,))
        conn.execute(f"DELETE FROM event WHERE run_id IN ({runs_})", (portfolio_id,))
        conn.execute(f"DELETE FROM task WHERE run_id IN ({runs_})", (portfolio_id,))
        conn.execute("DELETE FROM pilot_release WHERE portfolio_id = ?", (portfolio_id,))  # before the run it names
        conn.execute("DELETE FROM run WHERE portfolio_id = ?", (portfolio_id,))
        conn.execute(f"DELETE FROM accepted_result WHERE product_id IN ({products})", (portfolio_id,))
        conn.execute(f"DELETE FROM binding WHERE product_id IN ({products})", (portfolio_id,))
        conn.execute("DELETE FROM knowledge_version WHERE knowledge_id IN (SELECT id FROM knowledge WHERE "
                     "portfolio_id = ?)", (portfolio_id,))
        conn.execute("DELETE FROM knowledge WHERE portfolio_id = ?", (portfolio_id,))
        conn.execute("DELETE FROM claim WHERE portfolio_id = ?", (portfolio_id,))
        conn.execute("UPDATE product SET near_duplicate_of = NULL WHERE portfolio_id = ?", (portfolio_id,))
        conn.execute(f"DELETE FROM product_revision WHERE product_id IN ({products})", (portfolio_id,))
        conn.execute("DELETE FROM product WHERE portfolio_id = ?", (portfolio_id,))
        conn.execute(f"DELETE FROM source_snapshot WHERE source_id IN ({sources})", (portfolio_id,))
        conn.execute("DELETE FROM source WHERE portfolio_id = ?", (portfolio_id,))
        # Children before parents: the tree references itself.
        while conn.execute(
            "DELETE FROM tree_node WHERE portfolio_id = ? AND id NOT IN "
            "(SELECT parent_id FROM tree_node WHERE parent_id IS NOT NULL)",
            (portfolio_id,),
        ).rowcount:
            pass
        conn.execute("DELETE FROM profile_revision WHERE portfolio_id = ?", (portfolio_id,))
        conn.execute("DELETE FROM rule_revision WHERE portfolio_id = ?", (portfolio_id,))
        conn.execute("DELETE FROM portfolio WHERE id = ?", (portfolio_id,))
        kept = {json.loads(r["origin"]).get("sha256") for r in conn.execute("SELECT origin FROM source_snapshot")}
    for backup_id in removed:
        backups.remove(backup_id, folder)
    return kept


def listing() -> dict:
    """Every portfolio with its sources, their latest import, and how far classification has come."""
    with store.reading() as conn:
        if conn is None:
            return {"exists": False, "portfolios": []}
        out = []
        for p in conn.execute("SELECT * FROM portfolio WHERE archived_at IS NULL ORDER BY lower(name)"):
            counts = {
                r["classification"]: r["n"]
                for r in conn.execute(
                    "SELECT classification, COUNT(*) AS n FROM product WHERE portfolio_id = ? "
                    "GROUP BY classification",
                    (p["id"],),
                )
            }
            missing = conn.execute(
                "SELECT COUNT(*) FROM product WHERE portfolio_id = ? AND delivery = 'missing'", (p["id"],)
            ).fetchone()[0]
            sources = []
            for s in conn.execute("SELECT * FROM source WHERE portfolio_id = ? ORDER BY created_at", (p["id"],)):
                last = conn.execute(
                    "SELECT * FROM source_snapshot WHERE source_id = ? ORDER BY taken_at DESC LIMIT 1", (s["id"],)
                ).fetchone()
                sources.append({
                    "id": s["id"],
                    "label": s["label"],
                    "adapter": s["adapter"],
                    "products": conn.execute(
                        "SELECT COUNT(*) FROM product WHERE source_id = ? AND delivery = 'present'", (s["id"],)
                    ).fetchone()[0],
                    "last_import": None if last is None else {
                        "taken_at": last["taken_at"],
                        "origin": json.loads(last["origin"]),
                        "stats": {k: v for k, v in json.loads(last["stats"]).items() if isinstance(v, int)},
                    },
                })
            out.append({
                "id": p["id"],
                "name": p["name"],
                "created_at": p["created_at"],
                "products": sum(counts.values()),
                "missing": missing,
                "family_behind": family_behind.count(conn, p["id"]),
                "classification": {k: counts.get(k, 0) for k in ("pending", "proposed", "confirmed", "unclassifiable")},
                "sources": sources,
                "versions": conn.execute("SELECT COUNT(*) FROM portfolio_version WHERE portfolio_id = ?",
                                         (p["id"],)).fetchone()[0],
            })
        return {"exists": True, "portfolios": out}


def _subtree(conn: sqlite3.Connection, portfolio_id: str, node_id: str) -> list[str]:
    children: dict[str | None, list[str]] = {}
    for r in conn.execute("SELECT id, parent_id FROM tree_node WHERE portfolio_id = ?", (portfolio_id,)):
        children.setdefault(r["parent_id"], []).append(r["id"])
    out, stack = [], [node_id]
    while stack:
        current = stack.pop()
        out.append(current)
        stack.extend(children.get(current, []))
    return out


def contains_pattern(q: str) -> str:
    """A ``LIKE … ESCAPE '\\'`` pattern for text containing ``q`` (lower case), its wildcards taken literally."""
    return "%" + q.strip().lower().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"


def products(portfolio_id: str, *, node: str | None = None, q: str | None = None,
             classification: str | None = None, delivery: str | None = None, sort: str = "name",
             offset: int = 0, limit: int = 200, ids_only: bool = False, behind: bool = False) -> dict:
    """One page of products. ``node`` = a node and its subtree, or "none" for products without a place.
    ``behind``: only products whose name or category changed since their family was set (family_behind.py).
    ``ids_only``: the ids of every matching product instead (at most :data:`MAX_IDS`) — what "select all
    matching" checks, so a selection is never only the rows that happen to be loaded."""
    limit = max(1, min(MAX_PAGE, limit))
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        where, args = ["p.portfolio_id = ?"], [portfolio_id]
        if node == "none":
            where.append("p.node_id IS NULL")
        elif node:
            tree.check_node(conn, portfolio_id, node)
            ids = _subtree(conn, portfolio_id, node)
            where.append(f"p.node_id IN ({','.join('?' * len(ids))})")
            args.extend(ids)
        if classification:
            where.append("p.classification = ?")
            args.append(classification)
        if delivery:
            where.append("p.delivery = ?")
            args.append(delivery)
        if behind:
            where.append(family_behind.BEHIND)
        if q and q.strip():
            needle = contains_pattern(q)
            where.append(
                "(lower(json_extract(r.normalized, '$.name')) LIKE ? ESCAPE '\\' OR lower(p.external_key) LIKE ? "
                "ESCAPE '\\' OR lower(COALESCE(json_extract(r.normalized, '$.brand'), '')) LIKE ? ESCAPE '\\' "
                "OR lower(COALESCE(p.family_key, '')) LIKE ? ESCAPE '\\')"
            )
            args.extend([needle] * 4)
        clause = " AND ".join(where)
        base = f"FROM product p LEFT JOIN product_revision r ON r.id = p.current_revision_id WHERE {clause}"
        total = conn.execute(f"SELECT COUNT(*) {base}", args).fetchone()[0]
        order = _SORTS.get(sort, _SORTS["name"])
        if ids_only:
            ids = [r[0] for r in conn.execute(f"SELECT p.id {base} ORDER BY {order}, p.external_key LIMIT ?",
                                              [*args, MAX_IDS])]
            return {"total": total, "ids": ids}
        rows = conn.execute(
            f"SELECT p.*, r.normalized, r.created_at AS revised_at, {family_behind.SINCE} AS family_since, "
            f"(SELECT COUNT(*) FROM product_revision x WHERE x.product_id = p.id) AS revisions, "
            f"(SELECT label FROM source s WHERE s.id = p.source_id) AS source_label, "
            f"(SELECT b.database FROM binding b WHERE b.product_id = p.id AND b.state != 'deleted') AS model_db, "
            f"(SELECT b.state FROM binding b WHERE b.product_id = p.id AND b.state != 'deleted') AS model_state, "
            f"(SELECT b.stale_reason FROM binding b WHERE b.product_id = p.id AND b.state = 'stale') AS model_why {base} "
            f"ORDER BY {order}, p.external_key LIMIT ? OFFSET ?",
            [*args, limit, max(0, offset)],
        ).fetchall()
        return {"total": total, "offset": offset, "products": [_row(r) for r in rows]}


def _row(r: sqlite3.Row) -> dict:
    fields = json.loads(r["normalized"]) if r["normalized"] else {}
    return {
        "id": r["id"],
        "key": r["external_key"],
        "name": fields.get("name"),
        "brand": fields.get("brand"),
        "category": fields.get("category_hints") or [],
        "mass_net": fields.get("mass_net"),
        "volume": fields.get("volume"),
        "area": fields.get("area"),
        "length": fields.get("length"),
        "count": fields.get("count"),
        "family": r["family_key"],
        # The name and category the family was set on, when a delivery changed one of them since.
        "family_since": family_behind.since(r["family_since"]),
        "classification": r["classification"],
        "classification_note": r["classification_note"],
        "near_duplicate_of": r["near_duplicate_of"],
        "delivery": r["delivery"],
        "node_id": r["node_id"],
        "node_origin": r["node_origin"],
        "revisions": r["revisions"],
        "revised_at": r["revised_at"],
        "source": r["source_label"],
        # The model a batch run built for it, and where that model stands (orchestration/bindings.py).
        "model": {"database": r["model_db"], "state": r["model_state"], "stale_reason": r["model_why"]}
        if "model_db" in r.keys() and r["model_db"] else None,
    }


def product(portfolio_id: str, product_id: str) -> dict:
    """A product with its current fields, where each came from, and every revision with its changes."""
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        row = conn.execute(
            f"SELECT p.*, r.normalized, r.created_at AS revised_at, {family_behind.SINCE} AS family_since, "
            "0 AS revisions, s.label AS source_label "
            "FROM product p LEFT JOIN product_revision r ON r.id = p.current_revision_id "
            "JOIN source s ON s.id = p.source_id WHERE p.id = ? AND p.portfolio_id = ?",
            (product_id, portfolio_id),
        ).fetchone()
        if row is None:
            raise PrismError("That product is not in this portfolio.", code="product_missing", status_code=404)
        revisions = conn.execute(
            "SELECT r.*, s.taken_at, s.origin FROM product_revision r JOIN source_snapshot s ON s.id = r.snapshot_id "
            "WHERE r.product_id = ? ORDER BY r.created_at",
            (product_id,),
        ).fetchall()
        current = next((r for r in revisions if r["id"] == row["current_revision_id"]), None)
        history, before = [], {}
        for number, rev in enumerate(revisions, start=1):
            fields = json.loads(rev["normalized"])
            history.append({
                "rev": number,
                "id": rev["id"],
                "taken_at": rev["taken_at"],
                "file": json.loads(rev["origin"]).get("file"),
                "changes": diff(before, fields) if number > 1 else [],
            })
            before = fields
        duplicate = None
        if row["near_duplicate_of"]:
            d = conn.execute(
                "SELECT p.id, p.external_key, json_extract(r.normalized, '$.name') AS name FROM product p "
                "LEFT JOIN product_revision r ON r.id = p.current_revision_id WHERE p.id = ?",
                (row["near_duplicate_of"],),
            ).fetchone()
            if d:
                duplicate = {"id": d["id"], "key": d["external_key"], "name": d["name"]}
        out = _row(row)
        out.update(
            revisions=len(revisions),
            fields=json.loads(current["normalized"]) if current else {},
            provenance=json.loads(current["provenance"]) if current else {},
            raw=json.loads(current["raw"]) if current else {},
            history=list(reversed(history)),
            duplicate=duplicate,
            confidential=confidential.of_product(conn, product_id),
        )
        return out


def move(portfolio_id: str, product_ids: list[str], node_id: str | None) -> dict:
    """Place products by hand. From now on an import or the classification leaves their place alone."""
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        if node_id is not None:
            tree.check_node(conn, portfolio_id, node_id)
        moved = 0
        for chunk in range(0, len(product_ids), 500):
            ids = product_ids[chunk:chunk + 500]
            moved += conn.execute(
                f"UPDATE product SET node_id = ?, node_origin = 'user' WHERE portfolio_id = ? "
                f"AND id IN ({','.join('?' * len(ids))})",
                [node_id, portfolio_id, *ids],
            ).rowcount
        tree.prune_empty(conn, portfolio_id)
    return {"moved": moved}


def tree_listing(portfolio_id: str) -> dict:
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        unplaced = conn.execute(
            "SELECT COUNT(*) FROM product WHERE portfolio_id = ? AND node_id IS NULL", (portfolio_id,)
        ).fetchone()[0]
        return {"nodes": tree.listing(conn, portfolio_id), "unplaced": unplaced}


def tree_edit(portfolio_id: str, action: str, node_id: str | None, parent_id: str | None, name: str | None) -> dict:
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        if action == "create":
            return {"id": tree.create(conn, portfolio_id, parent_id, name or "")}
        if node_id is None:
            raise PrismError("Name the node to change.", code="tree_node_missing")
        if action == "rename":
            tree.rename(conn, portfolio_id, node_id, name or "")
        elif action == "remove":
            tree.remove(conn, portfolio_id, node_id)
        else:
            raise PrismError(f"'{action}' is not a tree action.", code="tree_action_unknown")
    return {"id": node_id}
