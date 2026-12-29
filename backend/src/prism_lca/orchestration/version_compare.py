"""Two states of a portfolio side by side: a version against another, or against today.

Per product: whether it is new or gone, which fields of its data changed, whether its model changed, and each
indicator's result on both sides.

**A difference stands only where both numbers mean the same thing.** The results must belong to the models as they
were on each side, and be for the same reference amount and unit, by the same method (its hash, not its name), under
the same functional unit, system boundary and life-cycle stages. What is not on record does not count as equal: the row
then says why there is no difference, never zero. Another background does not stand in the way, since that is often why
one compares; it is named beside the difference.

**Made once, read in pages.** Today's side takes seconds for a thousand models and must not differ from one page to the
next. A comparison is made whole, keeps the time it was made, and stays in memory until :data:`KEPT` newer ones replace
it. What is kept holds no product data: a page reads names and changed fields from the stored revisions, so a column
made private meanwhile (confidential.py ``withdraw``) is gone from the next page too, and a comparison whose portfolio
or version was deleted, or belongs to another workspace, is refused."""
from __future__ import annotations

import json
import math
import sqlite3
import threading
import uuid
from collections import OrderedDict
from typing import Any

from peewee import chunked

from prism_lca.engine import reservation
from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import store, version_state, version_view
from prism_lca.orchestration.normalize import diff
from prism_lca.orchestration.profile_format import filled
from prism_lca.orchestration.versions import check_version

TODAY = "today"
KEPT = 4
MAX_PAGE = 200
#: The settings two results must share, with what a reason calls them.
_SETTINGS = {"functional_unit": "functional unit", "boundary": "system boundary", "stages": "life-cycle stages"}

_kept: OrderedDict[str, dict] = OrderedDict()
_lock = threading.Lock()
#: Two comparisons with today wait for each other instead of refusing each other the workspace.
_reading = threading.Lock()


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


# -- the two sides --------------------------------------------------------------------------------------------
def _version_side(conn: sqlite3.Connection, version_id: str) -> dict:
    v = check_version(conn, version_id)
    return {"id": v["id"], "name": v["name"], "at": v["created_at"], "portfolio": v["portfolio_id"],
            "methods": _load(v["methods"]), "items": version_view.items(conn, version_id)}


def _today_side(portfolio_id: str) -> dict:
    """The portfolio as it is now, read while nothing can change: the workspace is reserved as for saving a version."""
    with _reading:
        token = reservation.acquire("Comparing versions", "PrismLCA is reading this portfolio for a comparison")["token"]
        try:
            read = version_state.models(portfolio_id, lambda _archivist, _database: {})
            at = now_iso()
            with store.reading() as conn:
                now = version_state.collect(conn, portfolio_id, read)
                keys = {r["id"]: r["external_key"] for r in conn.execute(
                    "SELECT id, external_key FROM product WHERE portfolio_id = ?", (portfolio_id,))}
        except version_state.Changed as exc:
            raise PrismError("The portfolio changed while it was being read.", code="version_changed", status_code=409,
                             hint="Compare again.") from exc
        finally:
            reservation.release(token)
    for i in now["items"]:
        i["key"] = keys[i["product_id"]]
    return {"id": TODAY, "name": "Today", "at": at, "portfolio": portfolio_id, "methods": now["methods"],
            "items": now["items"]}


# -- one product ----------------------------------------------------------------------------------------------
def _here(item: dict | None) -> bool:
    return item is not None and item["delivery"] == "present"


def _says(setting: Any) -> bool:
    return any(setting.values()) if isinstance(setting, dict) else bool(setting)


def _why_not(a: dict, b: dict, key: str, bodies: dict[str, dict]) -> str | None:
    """Why the results of ``key`` on the two sides give no difference, or None when they do."""
    ra, rb = a["results"].get(key), b["results"].get(key)
    if not ra or not rb:
        return "No result on one side"
    if not all(isinstance(r["score"], int | float) and math.isfinite(r["score"]) for r in (ra, rb)):
        return "No finite result on one side"
    for side in (a, b):
        if side["calculated"] == "earlier":
            return "The model changed after it was calculated"
        if side["calculated"] != "current":
            return "Not on record whether the result is this model’s"
    fa, fb = a["reference"] or {}, b["reference"] or {}
    if fa.get("amount") is None or fb.get("amount") is None or not fa.get("unit") or not fb.get("unit"):
        return "The reference is not on record"
    if (fa["amount"], fa["unit"]) != (fb["amount"], fb["unit"]):
        return "Another reference amount or unit"
    if ra["unit"] != rb["unit"]:
        return "Another unit"
    if not ra["method_hash"] or not rb["method_hash"]:
        return "The method’s factors are not on record"
    if ra["method_hash"] != rb["method_hash"]:
        return "The method’s factors changed"
    pa, pb = bodies.get(a["profile_revision_id"] or ""), bodies.get(b["profile_revision_id"] or "")
    if pa is None or pb is None:
        return "The profile is not on record"
    if other := [said for k, said in _SETTINGS.items() if pa.get(k) != pb.get(k)]:
        return f"Another {' and '.join(other)}"
    if empty := [said for k, said in _SETTINGS.items() if not _says(pa.get(k))]:
        return f"Not on record for both: {' and '.join(empty)}"
    return None


def _result(a: dict, b: dict, key: str, bodies: dict[str, dict]) -> dict:
    ra, rb = a["results"].get(key) or {}, b["results"].get(key) or {}
    why = _why_not(a, b, key, bodies)
    out = {"before": ra.get("score"), "after": rb.get("score"), "unit": ra.get("unit") or rb.get("unit"), "why": why,
           "difference": None, "relative": None}
    if ra and rb and ra.get("unit") != rb.get("unit"):
        out["after_unit"] = rb.get("unit")
    if why is None:
        out["difference"] = rb["score"] - ra["score"]
        out["relative"] = out["difference"] / abs(ra["score"]) if ra["score"] else None
    return out


def _background(a: dict, b: dict) -> str | None:
    """The change of background between two results, in words; None for the same one."""
    ba, bb = a["background"] or {}, b["background"] or {}
    if ba.get("database") != bb.get("database"):
        return f"{ba.get('database') or 'unknown'} → {bb.get('database') or 'unknown'}"
    if ba.get("release") and bb.get("release") and ba["release"] != bb["release"]:
        return f"{ba['database']}, imported again with other data"
    return None


def _row(a: dict | None, b: dict | None, keys: list[str], bodies: dict[str, dict], fields: dict[str, dict]) -> dict:
    said = b or a
    out = {"product_id": said["product_id"], "key": said["key"], "family": said["family"],
           "revisions": [a and a["revision_id"], b and b["revision_id"]],
           "status": "both" if _here(a) and _here(b) else "new" if _here(b) else "gone" if _here(a) else "absent",
           "states": [a and a["state"], b and b["state"]], "calculated": [a and a["calculated"], b and b["calculated"]],
           "data": False, "model": None, "results": {}, "background": None}
    if a is None or b is None:
        one, at = (a, "before") if a else (b, "after")
        out["results"] = {k: {"before": None, "after": None, "unit": r["unit"], "difference": None, "relative": None,
                              "why": "No result on one side", at: r["score"]} for k, r in one["results"].items()}
        return out
    out["data"] = bool(diff(fields.get(a["revision_id"], {}), fields.get(b["revision_id"], {})))
    if a["model"] or b["model"]:
        out["model"] = "added" if not a["model"] else "removed" if not b["model"] else \
            "unknown" if not a["content"] or not b["content"] else \
            "changed" if a["content"] != b["content"] else "same"
    out["results"] = {k: _result(a, b, k, bodies) for k in keys if k in a["results"] or k in b["results"]}
    if a["results"] and b["results"]:
        out["background"] = _background(a, b)
    return out


def _changed(row: dict) -> bool:
    """Whether anything differs. Equal numbers without a difference to state (:func:`_why_not`) are no change."""
    return bool(row["status"] in ("new", "gone") or row["data"] or row["model"] not in (None, "same")
                or row["background"] or row["states"][0] != row["states"][1]
                or row["calculated"][0] != row["calculated"][1]
                or any(r["before"] != r["after"] or r["unit"] != r.get("after_unit", r["unit"])
                       for r in row["results"].values()))


def _fields(conn: sqlite3.Connection, revisions: set[str | None]) -> dict[str, dict]:
    """The product data of the revisions as they are stored now."""
    wanted = [r for r in revisions if r]
    return {r["id"]: _load(r["normalized"]) or {} for part in chunked(wanted, 500) for r in conn.execute(
        f"SELECT id, normalized FROM product_revision WHERE id IN ({','.join('?' * len(part))})", part)}


# -- made once, read in pages ---------------------------------------------------------------------------------
def compare(version_id: str, other: str) -> dict:
    """Make the comparison of a version with ``other``, a version's id or :data:`TODAY`: the earlier state before the
    later one. Returns its first page (:func:`page`)."""
    with store.reading() as conn:
        a = _version_side(conn, version_id)
        b = None if other == TODAY else _version_side(conn, other)
    if b is None:
        b = _today_side(a["portfolio"])
    if a["portfolio"] != b["portfolio"]:
        raise PrismError("The two versions are of different portfolios.", code="version_other_portfolio")
    if a["at"] > b["at"]:
        a, b = b, a
    with store.reading() as conn:
        bodies = {r["id"]: filled(_load(r["body"]) or {}) for r in conn.execute(
            "SELECT id, body FROM profile_revision WHERE portfolio_id = ?", (a["portfolio"],))}
        before, after = ({i["product_id"]: i for i in side["items"]} for side in (a, b))
        fields = _fields(conn, {i["revision_id"] for side in (before, after) for i in side.values()})
    keys = list(dict.fromkeys([*b["methods"], *a["methods"]]))
    rows = [_row(before.get(p), after.get(p), keys, bodies, fields) for p in {**before, **after}]
    made = {"id": str(uuid.uuid4()), "sides": [{k: s[k] for k in ("id", "name", "at")} for s in (a, b)],
            "method_keys": keys, "rows": rows, "portfolio": a["portfolio"], "counts": {
                "products": len(rows), "new": sum(r["status"] == "new" for r in rows),
                "gone": sum(r["status"] == "gone" for r in rows), "data": sum(r["data"] for r in rows),
                "models": sum(r["model"] in ("changed", "added", "removed") for r in rows),
                "same": sum(not _changed(r) for r in rows)}}
    with _lock:
        _kept[made["id"]] = made
        while len(_kept) > KEPT:
            _kept.popitem(last=False)
    return page(made["id"])


def page(comparison_id: str, *, q: str | None = None, everything: bool = False, offset: int = 0,
         limit: int = 100) -> dict:
    """One page of a comparison: the products that differ, or with ``everything`` all of them."""
    with _lock:
        made = _kept.get(comparison_id)
    gone = PrismError("That comparison is no longer kept.", code="comparison_missing", status_code=404,
                      hint="Compare again.")
    with store.reading() as conn:
        if made is None or conn is None:
            raise gone
        there = {r["id"] for r in conn.execute("SELECT id FROM portfolio_version WHERE portfolio_id = ?",
                                               (made["portfolio"],))}
        if any(side["id"] not in (there | {TODAY}) for side in made["sides"]):
            raise gone
        rows = [r for r in made["rows"] if everything or _changed(r)]
        names = {r["id"]: r["name"] for r in conn.execute(
            "SELECT r.id, json_extract(r.normalized, '$.name') AS name FROM product_revision r JOIN product p ON "
            "p.id = r.product_id WHERE p.portfolio_id = ?", (made["portfolio"],))}
        named = [{**r, "name": names.get(r["revisions"][1] or r["revisions"][0])} for r in rows]
        found = version_view.ordered([r for r in named if version_view.matches(r, q)])
        offset, limit = max(0, offset), max(1, min(MAX_PAGE, limit))
        shown = found[offset:offset + limit]
        fields = _fields(conn, {i for r in shown for i in r["revisions"]})
    for r in shown:
        before, after = r["revisions"]
        r["fields"] = diff(fields.get(before, {}), fields.get(after, {})) if before and after else []
    return {**{k: v for k, v in made.items() if k not in ("rows", "portfolio")}, "rows": shown, "total": len(found),
            "offset": offset, "limit": limit}
