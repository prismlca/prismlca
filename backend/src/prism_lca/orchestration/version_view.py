"""A saved version as a person reads it: its products with their results, page by page, and one product with its data,
assumptions, knowledge and model.

**Everything comes from the version.** Its rows hold what stood then; product data and knowledge are read at the
revision and version its rows name, never at the current one. The mode's other readers (results.py, review.py,
portfolios.py) answer for today and are not asked here: an old number under a new name would look like history and be
none. Two things are the product's own and follow it: its key, and that a column withdrawn since is gone from its data
(versions.py)."""
from __future__ import annotations

import base64
import json
import sqlite3
from typing import Any

from prism_lca.engine import model_archive
from prism_lca.errors import PrismError
from prism_lca.orchestration import store
from prism_lca.orchestration.versions import check_version

MAX_PAGE = 200
_JSON = ("place", "background", "reference", "results", "assumptions", "knowledge", "withdrawn")


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _item(row: sqlite3.Row) -> dict:
    out = dict(row)
    out.update({k: _load(out[k]) for k in _JSON})
    out["fields"] = _load(out.pop("normalized")) or {}
    out["name"] = out["fields"].get("name")
    return out


def items(conn: sqlite3.Connection, version_id: str, product_id: str | None = None) -> list[dict]:
    """The version's products as :func:`version_state.collect` made them, each with the key, name and product data it
    had: by family, then name."""
    only, args = (" AND i.product_id = ?", [version_id, product_id]) if product_id else ("", [version_id])
    rows = [_item(r) for r in conn.execute(
        "SELECT i.*, p.external_key AS key, r.normalized FROM portfolio_version_item i JOIN product p ON "
        f"p.id = i.product_id LEFT JOIN product_revision r ON r.id = i.revision_id WHERE i.version_id = ?{only}", args)]
    return ordered(rows)


def ordered(rows: list[dict]) -> list[dict]:
    return sorted(rows, key=lambda e: (not e["family"], str(e["family"] or "").lower(),
                                       str(e["name"] or e["key"]).lower(), e["key"]))


def matches(row: dict, q: str | None) -> bool:
    needle = (q or "").strip().lower()
    return not needle or any(needle in str(row.get(k) or "").lower() for k in ("name", "key", "family"))


def head(v: sqlite3.Row) -> dict:
    return {"id": v["id"], "name": v["name"], "note": v["note"], "created_at": v["created_at"], "program": v["program"],
            "counts": _load(v["counts"])}


def table(version_id: str, *, q: str | None = None, family: str | None = None, offset: int = 0,
          limit: int = 100) -> dict:
    """One page of the version's products × indicators; ``family`` "" for products without one."""
    limit, offset = max(1, min(MAX_PAGE, limit)), max(0, offset)
    with store.reading() as conn:
        v = check_version(conn, version_id)
        rows = items(conn, version_id)
    found = [r for r in rows if matches(r, q) and (family is None or (r["family"] or "") == family)]
    return {
        **head(v), "method_keys": _load(v["methods"]), "lead": v["lead"], "products": len(rows), "total": len(found),
        "offset": offset, "limit": limit, "families": sorted({r["family"] or "" for r in rows}, key=str.lower),
        "withdrawn": sorted({c for r in rows for c in r["withdrawn"] or []}),
        "rows": [{k: r[k] for k in ("product_id", "key", "name", "family", "state", "model", "calculated", "reference",
                                    "results", "why_empty", "delivery")} for r in found[offset:offset + limit]],
    }


def product(version_id: str, product_id: str) -> dict:
    """One product of the version, with its model as tables."""
    with store.reading() as conn:
        v = check_version(conn, version_id)
        found = items(conn, version_id, product_id)
        if not found:
            raise PrismError("That product is not in this version.", code="product_missing", status_code=404)
        item = found[0]
        built = item["built_revision_id"]
        if built and built != item["revision_id"]:
            row = conn.execute("SELECT normalized FROM product_revision WHERE id = ?", (built,)).fetchone()
            item["built_fields"] = _load(row["normalized"]) if row else None
        profile = conn.execute("SELECT rev, body FROM profile_revision WHERE id = ?",
                               (item["profile_revision_id"],)).fetchone()
        body = (_load(profile["body"]) if profile else None) or {}
        item["basis"] = {"profile_revision": profile["rev"], "functional_unit": body.get("functional_unit"),
                         "boundary": body.get("boundary"), "stages": body.get("stages")} if profile else None
        item["knowledge"] = [_knowledge(conn, k) for k in item["knowledge"]]
        packed = conn.execute("SELECT data FROM portfolio_version_model WHERE key = ?", (item["model_key"],)).fetchone()
    item["content"] = model_archive.table(model_archive.unpack(packed["data"]), (item["reference"] or {}).get("code")) \
        if packed else None
    return {**item, "version": head(v), "method_keys": _load(v["methods"])}


def packed_model(version_id: str, product_id: str) -> dict:
    """The stored model of one product as it is kept, packed: what a copy of it is written from
    (engine/model_from_archive.py)."""
    with store.reading() as conn:
        check_version(conn, version_id)
        row = conn.execute(
            "SELECT i.model, m.data FROM portfolio_version_item i LEFT JOIN portfolio_version_model m ON "
            "m.key = i.model_key WHERE i.version_id = ? AND i.product_id = ?", (version_id, product_id)).fetchone()
    if row is None or row["data"] is None:
        raise PrismError("This version holds no model of that product.", code="version_no_model", status_code=404)
    return {"model": row["model"], "archive": base64.b64encode(row["data"]).decode("ascii")}


def _knowledge(conn: sqlite3.Connection, used: dict) -> dict:
    row = conn.execute("SELECT body FROM knowledge_version WHERE knowledge_id = ? AND version = ?",
                       (used["id"], used["version"])).fetchone()
    body = (_load(row["body"]) if row else None) or {}
    return {**used, "topic": body.get("topic"), "statement": body.get("statement")}
