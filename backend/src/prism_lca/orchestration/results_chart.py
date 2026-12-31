"""A portfolio's results as the chart of the Results tab draws them: every product with a result for one indicator, in
one answer, where the table (results.py) reads a page at a time.

A product has its result per piece as built and, where its data give a quantity, per kg, l, m², m or counted unit: the
same figures the spread per family is made of. For the lead indicator each family has its literature range beside it.
One axis has one unit: the one most results are in, with the others converted to it, or left out and counted where
they are of another kind.
No ranking across families: the page lists them by name."""
from __future__ import annotations

import json
import math
from collections import Counter

from prism_lca.errors import PrismError
from prism_lca.orchestration import reference_check, results, review, scoring, store
from prism_lca.orchestration.portfolios import check_portfolio


def chart(portfolio_id: str, method: str | None = None) -> dict:
    """The points of one indicator, the lead one unless ``method`` names another by its key."""
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        check_portfolio(conn, portfolio_id)
        g = results.gather(conn, portfolio_id)
    if method and method not in g["methods"]:
        raise PrismError("No result of this portfolio is for that indicator.", code="results_method", status_code=404)
    lead = review.method_key(g["lead"]) if g["lead"] else None
    key = method or lead or next(iter(g["methods"]), None)
    found = {e["product_id"]: v for e in g["entries"] if (v := e["values"].get(key) if key else None)
             and isinstance(v.get("score"), int | float) and math.isfinite(v["score"])}
    units = Counter(v["unit"] for v in found.values() if v.get("unit"))
    unit = units.most_common(1)[0][0] if units else ""
    points, other_unit = [], 0
    for e in results.ordered(g["entries"]):
        v = found.get(e["product_id"])
        if not v:
            continue
        factor = 1.0 if (v.get("unit") or "") == unit else reference_check.unit_factor(v.get("unit") or "", unit)
        if factor is None:
            other_unit += 1
            continue
        score = float(v["score"]) * factor
        per, basis = scoring.per_quantity(score, e.get("quantity"), (e.get("signals") or {}).get("reference"))
        points.append({
            "product_id": e["product_id"], "name": e["name"] or e["key"], "family": e["family"],
            "state": results.state(e), "light": e.get("light"), "model": e.get("model"), "chat_id": e.get("chat_id"),
            "score": score, "per_quantity": {"value": per, "basis": basis} if per is not None and basis else None})
    return {"methods": [json.loads(m) for m in g["methods"]], "method_keys": g["methods"], "method": key, "unit": unit,
            "products": len(g["entries"]), "states": dict(Counter(results.state(e) for e in g["entries"])),
            "lights": dict(Counter(e["light"] for e in g["entries"] if e["kind"] == "published" and e.get("light"))),
            "points": points, "other_unit": other_unit, "ranges": _ranges(g, unit) if key and key == lead else []}


def _ranges(g: dict, unit: str) -> list[dict]:
    """Every family's literature range per basis, in the unit of the points; an end that is open stays None."""
    out = []
    for family, known in g["refs"]["ranges"].items():
        for r in known["ranges"]:
            factor = reference_check.unit_factor(r["unit"], unit) if r.get("unit") else 1.0
            if factor is not None:
                out.append({"family": family, "basis": r["basis"], "studies": r["n"],
                            "low": None if r["low"] is None else r["low"] * factor,
                            "high": None if r["high"] is None else r["high"] * factor})
    return out
