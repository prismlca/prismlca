"""The classification run's backend half: which products wait, what the model is shown of them, and how its
proposals — and a person's decisions — land on the products.

The model runs in the main process (keys and providers live there); this side hands out the waiting
products, takes the proposals back and keeps the states honest:

    pending ──(model)──► proposed ──(person)──► confirmed
       │                    └──(person: another family)──► confirmed
       └──(model: the data does not say)──► unclassifiable

A proposed family is in use at once: runs, pilots, knowledge and precedents go by ``family_key`` and never ask
who set it, so confirming only marks the proposal. A proposal only ever lands on a product that is still
pending: a run that answers late never overwrites what was decided in the meantime, proposed or confirmed. Families are grown from the list itself (a family is a leaf of the
portfolio's tree, below the product's category); the model is shown the families so far and reuses them.
"""
from __future__ import annotations

import json
import sqlite3

from prism_lca.errors import PrismError
from prism_lca.orchestration import store, tree
from prism_lca.orchestration.portfolios import check_portfolio

MAX_PENDING = 5_000
MAX_FAMILY_NAME = 60
STATES = ("pending", "proposed", "confirmed", "unclassifiable")


def _clip(text: str | None, limit: int) -> str | None:
    if not text:
        return None
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _category(levels: list[str] | None) -> str | None:
    return " > ".join(levels or []) or None


def _size(fields: dict) -> str | None:
    parts = []
    for name in ("volume", "mass_net", "area", "length", "count"):
        q = fields.get(name)
        if q:
            parts.append(f"{q['value']:g} {q['unit']}")
    return ", ".join(parts) or None


def families(conn: sqlite3.Connection, portfolio_id: str) -> list[dict]:
    return [
        {"name": r["family_key"], "products": r["n"]}
        for r in conn.execute(
            "SELECT family_key, COUNT(*) AS n FROM product WHERE portfolio_id = ? AND family_key IS NOT NULL "
            "GROUP BY lower(family_key) ORDER BY n DESC, lower(family_key)",
            (portfolio_id,),
        )
    ]


def _families_shown(conn: sqlite3.Connection, portfolio_id: str) -> list[dict]:
    """Every family with the categories its products come from, written as a pending product's category is. None is
    left out here: the run shows each batch the families of its own categories first (classifyBatches.ts)."""
    categories: dict[str, set[str]] = {}
    for r in conn.execute(
        "SELECT DISTINCT p.family_key, json_extract(r.normalized, '$.category_hints') AS hints "
        "FROM product p JOIN product_revision r ON r.id = p.current_revision_id "
        "WHERE p.portfolio_id = ? AND p.family_key IS NOT NULL",
        (portfolio_id,),
    ):
        path = _category(json.loads(r["hints"]) if r["hints"] else None)
        if path:
            categories.setdefault(r["family_key"].lower(), set()).add(path)
    return [{**f, "categories": sorted(categories.get(f["name"].lower(), ()))} for f in families(conn, portfolio_id)]


def pending(portfolio_id: str, limit: int = MAX_PENDING) -> dict:
    """The products waiting for a family, as the model will see them, sorted so that variants of one
    product sit next to each other (and land in the same batch, where near-duplicates can be seen)."""
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        total = conn.execute(
            "SELECT COUNT(*) FROM product WHERE portfolio_id = ? AND classification = 'pending' "
            "AND delivery = 'present'",
            (portfolio_id,),
        ).fetchone()[0]
        items = []
        for r in conn.execute(
            "SELECT p.id, p.external_key, r.id AS revision_id, r.normalized FROM product p JOIN product_revision r "
            "ON r.id = p.current_revision_id WHERE p.portfolio_id = ? AND p.classification = 'pending' "
            "AND p.delivery = 'present'",
            (portfolio_id,),
        ):
            f = json.loads(r["normalized"])
            items.append({
                "product_id": r["id"],
                "revision_id": r["revision_id"],
                "key": r["external_key"],
                "name": f.get("name"),
                "brand": f.get("brand"),
                "category": _category(f.get("category_hints")),
                "size": _size(f),
                "description": _clip(f.get("description"), 400),
                "ingredients": _clip(f.get("ingredients"), 200),
                "materials": _clip(f.get("materials"), 200),
                "packaging": _clip(f.get("packaging"), 120),
            })
        items.sort(key=lambda i: ((i["category"] or "").lower(), (i["brand"] or "").lower(),
                                  (i["name"] or "").lower(), i["key"]))
        return {
            "total": total,
            "items": items[: max(1, min(limit, MAX_PENDING))],
            "families": _families_shown(conn, portfolio_id),
        }


def family_name(conn: sqlite3.Connection, portfolio_id: str, proposed: str) -> str:
    """The spelling a family already has in this portfolio, or the proposal cleaned up."""
    text = " ".join(str(proposed).split())[:MAX_FAMILY_NAME]
    if not text:
        raise PrismError("A family needs a name.", code="family_empty")
    row = conn.execute(
        "SELECT family_key FROM product WHERE portfolio_id = ? AND lower(family_key) = lower(?) LIMIT 1",
        (portfolio_id, text),
    ).fetchone()
    return row["family_key"] if row else text


def _place(conn: sqlite3.Connection, portfolio_id: str, product_id: str, family: str | None) -> None:
    row = conn.execute(
        "SELECT p.node_origin, r.normalized FROM product p LEFT JOIN product_revision r "
        "ON r.id = p.current_revision_id WHERE p.id = ?",
        (product_id,),
    ).fetchone()
    if row["node_origin"] == "user":
        return
    levels = (json.loads(row["normalized"]) if row["normalized"] else {}).get("category_hints") or []
    node = tree.placement(conn, portfolio_id, levels, family)
    origin = "classify" if family else ("import" if node else None)
    conn.execute("UPDATE product SET node_id = ?, node_origin = ? WHERE id = ?", (node, origin, product_id))


def apply(portfolio_id: str, decisions: list[dict]) -> dict:
    """Proposals from the model. Each lands only on a product that is still pending. ``revision_id`` is the product
    data the model was shown: a delivery may have changed them while it answered, and the family is recorded as set on
    what it was proposed for (family_behind.py)."""
    applied = skipped = 0
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        for d in decisions:
            product_id = d.get("product_id")
            row = conn.execute(
                "SELECT classification FROM product WHERE id = ? AND portfolio_id = ?", (product_id, portfolio_id)
            ).fetchone()
            if row is None or row["classification"] != "pending":
                skipped += 1
                continue
            note = _clip(str(d.get("note") or "").strip(), 300)
            family = d.get("family")
            duplicate = d.get("duplicate_of")
            if duplicate == product_id or not (duplicate and conn.execute(
                "SELECT 1 FROM product WHERE id = ? AND portfolio_id = ?", (duplicate, portfolio_id)
            ).fetchone()):
                duplicate = None
            if family:
                family = family_name(conn, portfolio_id, family)
                conn.execute(
                    "UPDATE product SET family_key = ?, classification = 'proposed', classification_note = ?, "
                    "near_duplicate_of = ?, family_revision_id = COALESCE((SELECT x.id FROM product_revision x "
                    "WHERE x.id = ? AND x.product_id = product.id), current_revision_id) WHERE id = ?",
                    (family, note, duplicate, d.get("revision_id"), product_id),
                )
                _place(conn, portfolio_id, product_id, family)
            else:
                conn.execute(
                    "UPDATE product SET family_key = NULL, family_revision_id = NULL, classification = 'unclassifiable', "
                    "classification_note = ?, near_duplicate_of = ? WHERE id = ?",
                    (note, duplicate, product_id),
                )
            applied += 1
        tree.prune_empty(conn, portfolio_id)
    return {"applied": applied, "skipped": skipped}


def confirm(portfolio_id: str, product_ids: list[str] | None) -> dict:
    """A person accepts proposals: the listed products, or every proposal when none are listed. Listed products are
    ones the person looked at: their family now stands for the product data as they are (family_behind.py), also where
    it was confirmed before. "Every proposal" says nothing about a single product, so it leaves that open."""
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        if product_ids is None:
            n = conn.execute(
                "UPDATE product SET classification = 'confirmed' WHERE portfolio_id = ? AND classification = 'proposed'",
                (portfolio_id,),
            ).rowcount
        else:
            n = 0
            for start in range(0, len(product_ids), 500):
                ids = product_ids[start:start + 500]
                n += conn.execute(
                    f"UPDATE product SET classification = 'confirmed', family_revision_id = current_revision_id "
                    f"WHERE portfolio_id = ? AND (classification = 'proposed' OR (classification = 'confirmed' "
                    f"AND family_revision_id IS NOT current_revision_id)) AND id IN ({','.join('?' * len(ids))})",
                    [portfolio_id, *ids],
                ).rowcount
    return {"confirmed": n}


def decide(portfolio_id: str, product_ids: list[str], family: str | None, state: str) -> dict:
    """A person's own decision on products: a family (confirmed), "the data does not say"
    (unclassifiable), or back to pending for the next run."""
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        return {"changed": set_family(conn, portfolio_id, product_ids, family, state)}


def set_family(conn: sqlite3.Connection, portfolio_id: str, product_ids: list[str], family: str | None,
               state: str) -> int:
    """:func:`decide` inside a transaction of the caller's (a person's answer to a family report sets it too);
    returns how many products changed."""
    if state not in ("confirmed", "unclassifiable", "pending"):
        raise PrismError(f"'{state}' is not a classification a person sets.", code="classification_invalid")
    if state == "confirmed" and not family:
        raise PrismError("Name the family to confirm.", code="family_empty")
    changed = 0
    name = family_name(conn, portfolio_id, family) if state == "confirmed" else None
    note = "set by hand" if state != "pending" else None
    for product_id in product_ids:
        n = conn.execute(
            "UPDATE product SET family_key = ?, classification = ?, classification_note = ?, "
            "family_revision_id = CASE WHEN ? = 'confirmed' THEN current_revision_id END, "
            "near_duplicate_of = CASE WHEN ? = 'pending' THEN NULL ELSE near_duplicate_of END "
            "WHERE id = ? AND portfolio_id = ?",
            (name, state, note, state, state, product_id, portfolio_id),
        ).rowcount
        if n:
            changed += 1
            _place(conn, portfolio_id, product_id, name)
    tree.prune_empty(conn, portfolio_id)
    return changed


def family_list(portfolio_id: str) -> dict:
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        return {"families": families(conn, portfolio_id)}
