"""The footprint of everything a portfolio sells: each product's units sold times its result per piece sold, added up
over the portfolio's tree and browsed node by node down to the product.

**A sum, no ranking.** Results of products of different kinds do not compare (results.py); their contributions to one
total do add up. The largest contribution comes first because it says where the total comes from, not which product is
better.

**Only what is certain counts.** Nothing is extrapolated. A product is left out, with the reason, when a figure is
missing, or when one is there but would give a wrong product of the two (:data:`REASONS`): sales in a unit nobody can
read as pieces, a model of an amount the product data cannot scale to a piece, a pack that changed its size since the
model was built, a result for another system boundary than the profile's. Each sum says how many products and how
many of the known pieces sold it covers.

**Which result counts** is what the Results tab shows: the accepted one, else the published one, an outdated model's
too. **Which sales figure counts** is the one of the last delivery that had the column (confidential.py ``deliveries``).
The program does not know which period a figure is for; it names the file and the day.

**One piece of each** (``each``) puts one piece in the place of the units sold: the same tree and the same rules for a
list without sales figures. That sum says what the range is made of, not what was sold, and it holds no sales figure.

**Beside the sum**, two ratios: per currency unit of revenue, over the products that also have a revenue from the same
delivery, and per kg or l of product sold. Each divides the contributions of exactly the products it has both for.

**No language model may see any of this.** A contribution divided by the result per piece is the number of units sold.
Only this package's own route and export read it (tests/test_orchestration_assortment.py).
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
from collections import Counter
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    confidential,
    product_doubts,
    reference_check,
    results,
    review,
    scoring,
    store,
    tree,
)
from prism_lca.orchestration.portfolios import check_portfolio

MAX_PAGE = 200
#: The node of the products without a place in the tree.
UNPLACED = "none"

#: Why a product is not in the sum: code → the words of a product's row.
REASONS = {
    "no_sales": "No units sold in the list.",
    "old_sales": "Its units sold are from an earlier delivery.",
    "sales_unit": "Its units sold are in a unit that cannot be read as pieces.",
    "no_result": "No result.",
    "boundary": "Its result is for another system boundary than the profile's.",
    "size_changed": "Its pack size changed since the model was built.",
    "not_convertible": "Its result cannot be put per piece sold.",
    "other_unit": "Its result is in another unit than the others.",
    "doubtful": "A delivered quantity it needs is confirmed wrong.",
}
_IN_HEADER = re.compile(r"[(\[]\s*([^()\[\]]+?)\s*[)\]]")
#: A year, a quarter or a half-year: what a header's brackets hold besides a unit.
_PERIOD = re.compile(r"\b(?:19|20)\d\d\b|\b(?:FY|GJ)\s?\d\d\b|\b[QH][1-4]\b", re.I)
#: Two pack sizes this close are the same one, written with another rounding.
_SAME = 1e-6


def _number(x: Any) -> bool:
    return isinstance(x, int | float) and not isinstance(x, bool) and math.isfinite(x)


# -- one product ------------------------------------------------------------------------------------------------
def _sales_unit(figure: dict, column: str) -> str:
    """The unit of a units-sold figure: the cell's own, else what its column's header has in brackets, "Absatz (kg)" and
    "Units sold (Tsd)" alike — thousands read as pieces would be a sum a thousand times too small. Only a period
    ("Units sold (Q1 2025)") is no unit."""
    if figure["unit"]:
        return str(figure["unit"]).strip()
    return next((u for u in _IN_HEADER.findall(column) if not _PERIOD.search(u)), "")


def _resized(built: dict, now: dict) -> bool:
    """Whether the product data give another content now than the one the model was built from."""
    pairs = [(built.get(k), now.get(k)) for k in scoring.BASES]
    counts = built.get("count"), now.get("count")
    if all(counts) and scoring.basis_key(counts[0]["unit"]) == scoring.basis_key(counts[1]["unit"]):
        pairs.append((counts[0]["value"], counts[1]["value"]))
    return any(a and b and not math.isclose(a, b, rel_tol=_SAME) for a, b in pairs)


def _money(figure: dict | None, units: dict, last: dict) -> dict | None:
    """The revenue that goes with a units-sold figure: from the same delivery, above zero, in a known currency."""
    if not figure or not figure["unit"] or not figure["value"] > 0 or not last["revenue"] or \
            not figure["snapshot"] == units["snapshot"] == last["revenue"]["snapshot"]:
        return None
    return {"value": figure["value"], "unit": "EUR" if figure["unit"] == "€" else figure["unit"]}


def _per_sold(score: float, e: dict, unit: str, now: dict, delivered: dict) -> tuple[float | None, float | None, str]:
    """The result per unit sold and how many base units (kg, l, …) or pieces a figure of 1 stands for; without the
    first, why."""
    reference = (e.get("signals") or {}).get("reference") or {}
    measured = scoring.reference_basis(unit)
    if measured:
        factor, basis = measured
        same = scoring.reference_basis(str(reference.get("unit") or ""))
        if same and same[1] == basis:  # a model of 1 kg, sold by the kg: no pack in between
            per, _basis = scoring.per_quantity(score, None, reference)
        else:
            piece, _one, why = _per_sold(score, e, "", now, delivered)
            if piece is None:
                return None, None, why
            per = piece / now[basis] if now.get(basis) else None
        if per is None:
            return None, None, f"It is sold by {unit}, and its result cannot be put per {basis}."
        return per * factor, factor, ""
    if not isinstance(reference.get("amount"), int | float) or not reference["amount"] > 0:
        return None, None, "The model's reference amount is not known."
    ref_unit = str(reference.get("unit") or "").strip()
    count = now.get("count")
    counted = bool(count) and scoring.basis_key(count["unit"]) == scoring.basis_key(ref_unit)
    if not (scoring.is_piece(ref_unit) or scoring.reference_basis(ref_unit) or counted):
        return None, None, (f"The model is for {reference['amount']:g} {ref_unit}, and the product data do not say how "
                            "many a piece holds.")
    per, why = reference_check.per_piece(score, reference, now, delivered)
    return per, 1.0, "" if per is not None else why[:1].upper() + why[1:] + "."


def _line(e: dict, facts: dict, figures: dict, last: dict | None, key: str | None, unit: str | None, boundary: str,
          boundaries: dict[int, str], each: bool = False) -> dict:
    """What one product adds to the sum, or the reason why it adds nothing. ``each`` counts one piece of it, whatever
    was sold."""
    line: dict[str, Any] = {
        "product_id": e["product_id"], "key": e["key"], "name": e["name"], "family": e["family"],
        "node_id": facts["node_id"], "model": e.get("model"), "chat_id": e.get("chat_id"), "state": results.state(e),
        "origin": None, "units": None, "sales_unit": "", "pieces": None, "per_piece": None, "footprint": None,
        "money": None, "quantity": None, "quantity_doubt": None, "delivery": None, "reason": None, "why": None}

    def out(reason: str, why: str = "") -> dict:
        return line | {"reason": reason, "why": why or REASONS[reason]}

    sold = {"value": 1.0} if each else figures.get("units")
    if each:
        line |= {"units": 1.0, "pieces": 1.0}
    current = each or bool(sold and last and last["units"] and sold["snapshot"] == last["units"]["snapshot"])
    if current and not each:
        column = last["units"]["column"]
        line |= {"units": sold["value"], "sales_unit": _sales_unit(sold, column), "delivery": last["units"]["file"]}
        if scoring.is_piece(line["sales_unit"]):
            line["pieces"] = max(sold["value"], 0.0)  # more returned than sold is nothing sold
    v = e["values"].get(key) if key else None
    now = facts["quantities"]
    if not sold:
        return out("no_sales")
    if not current:
        return out("old_sales")
    if line["pieces"] is None and not scoring.reference_basis(line["sales_unit"]):
        return out("sales_unit", f"Its units sold are in “{line['sales_unit']}”, which cannot be read as pieces.")
    if not v or not _number(v.get("score")):
        return out("no_result", results.why_empty(e) if not v else "No finite result.")
    line["origin"] = v["origin"]
    if boundaries.get(e.get("profile_revision"), boundary) != boundary:
        return out("boundary")
    if _resized(e.get("delivered_quantities") or {}, facts["delivered"]):
        return out("size_changed")
    same = reference_check.unit_factor(v.get("unit") or "", unit or "") if v.get("unit") != unit else 1.0
    if same is None:
        return out("other_unit", f"Its result is in {v.get('unit') or 'no unit'}, not in {unit}.")
    per, base, why = _per_sold(float(v["score"]) * same, e, line["sales_unit"], now, facts["delivered"])
    if per is None and facts["withheld"]:
        return out("doubtful", f"{why[:-1]}: {facts['withheld']}.")
    if per is None:
        return out("not_convertible", why)
    amount = max(sold["value"], 0.0)
    line |= {"per_piece": per, "footprint": per * amount,
             "money": None if each else _money(figures.get("revenue"), sold, last)}
    if line["pieces"] is None:
        line["quantity"] = {"value": amount * base, "unit": scoring.reference_basis(line["sales_unit"])[1]}
    else:
        size = product_doubts.basis_quantity(now, facts["delivered"])
        if size is None and facts["withheld"]:
            line["quantity_doubt"] = f"Not put per kg or l: {facts['withheld']}."
        if size and size["unit"] in ("kg", "l") and size.get("kind") != "count":
            line["quantity"] = {"value": amount * size["value"], "unit": size["unit"]}
    return line


# -- sums ---------------------------------------------------------------------------------------------------------
def _ratios(lines: list[dict], field: str) -> list[dict]:
    """Footprint per unit of ``field`` (money, quantity), one per currency or basis, over the products that have both,
    the one most products give first."""
    sums: dict[str, list[float]] = {}
    for x in lines:
        if x["footprint"] is not None and x[field] and x[field]["value"] > 0:
            s = sums.setdefault(x[field]["unit"], [0.0, 0.0, 0])
            s[0] += x["footprint"]
            s[1] += x[field]["value"]
            s[2] += 1
    return [{"unit": u, "value": f / d, "products": n} for u, (f, d, n) in sorted(sums.items(), key=lambda i: (-i[1][2], i[0]))]


def summed(lines: list[dict], whole: float | None = None) -> dict:
    """The sum over some products with what it covers. ``footprint`` is None when none counts, never zero for none;
    ``share`` its part of ``whole``, only where that is above zero."""
    counted = [x for x in lines if x["footprint"] is not None]
    total = math.fsum(x["footprint"] for x in counted) if counted else None
    whole = total if whole is None else whole
    states: dict[str, float] = {}
    for x in counted:
        states[x["state"]] = states.get(x["state"], 0.0) + x["footprint"]
    return {
        "footprint": total, "share": total / whole if total is not None and whole and whole > 0 else None,
        "products": len(lines), "counted": len(counted),
        "pieces": math.fsum(x["pieces"] or 0 for x in lines), "pieces_counted": math.fsum(x["pieces"] or 0 for x in counted),
        "per_money": _ratios(counted, "money"), "per_quantity": _ratios(counted, "quantity"),
        "states": states, "reasons": dict(Counter(x["reason"] for x in lines if x["reason"])),
    }


def _largest_first(item: dict) -> tuple:
    f = item["footprint"]
    return f is None, -(f or 0.0), str(item.get("name") or item.get("key") or "").lower()


class Assortment:
    """Every listed product of a portfolio with what it adds to the sum of one indicator, by its place in the tree."""

    def __init__(self, conn: sqlite3.Connection, portfolio_id: str, method: str | None = None,
                 each: bool = False) -> None:
        self.name = check_portfolio(conn, portfolio_id)["name"]
        g = results.gather(conn, portfolio_id)
        self.methods: list[str] = g["methods"]
        lead = review.method_key(g["lead"]) if g["lead"] else None
        self.method = method or lead or next(iter(self.methods), None)
        if method and method not in self.methods:
            raise PrismError("No result of this portfolio is for that indicator.", code="assortment_method",
                             status_code=404)
        self.deliveries = confidential.deliveries(conn, portfolio_id)
        last = {d["source_id"]: d for d in self.deliveries}
        figures = confidential.sales(conn, portfolio_id)
        facts, self.delisted = self._facts(conn, portfolio_id)
        boundaries, boundary = self._boundaries(conn, portfolio_id)
        units = Counter(v["unit"] for e in g["entries"] if (v := e["values"].get(self.method)) and v.get("unit"))
        self.unit = units.most_common(1)[0][0] if units else None
        self.lines = [
            _line(e, facts[e["product_id"]], figures.get(e["product_id"], {}), last.get(facts[e["product_id"]]["source_id"]),
                  self.method, self.unit, boundary, boundaries, each)
            for e in g["entries"] if e["product_id"] in facts]
        self.nodes = {n["id"]: n for n in tree.listing(conn, portfolio_id)}
        self.children: dict[str | None, list[str]] = {}
        for n in self.nodes.values():
            self.children.setdefault(n["parent_id"], []).append(n["id"])
        self.direct: dict[str, list[dict]] = {}
        for x in self.lines:
            self.direct.setdefault(x["node_id"] or UNPLACED, []).append(x)

    @staticmethod
    def _facts(conn: sqlite3.Connection, portfolio_id: str) -> tuple[dict[str, dict], int]:
        """Each product of the last delivery of its list: its list, its place and its content as delivered last, with
        and without the quantities confirmed as wrong; and how many products are no longer in their list."""
        out, delisted, doubts = {}, 0, product_doubts.Doubts(conn, portfolio_id)
        for r in conn.execute("SELECT p.id, p.source_id, p.node_id, p.delivery, r.normalized FROM product p LEFT JOIN "
                              "product_revision r ON r.id = p.current_revision_id WHERE p.portfolio_id = ?", (portfolio_id,)):
            if r["delivery"] == "missing":
                delisted += 1
                continue
            usable, delivered, withheld = doubts.usable(r["id"], json.loads(r["normalized"]) if r["normalized"] else None)
            out[r["id"]] = {"source_id": r["source_id"], "node_id": r["node_id"], "quantities": usable,
                            "delivered": delivered, "withheld": withheld}
        return out, delisted

    @staticmethod
    def _boundaries(conn: sqlite3.Connection, portfolio_id: str) -> tuple[dict[int, str], str]:
        """The system boundary of every profile revision, and of the present one."""
        found = {r["rev"]: json.loads(r["body"]).get("boundary") or "" for r in conn.execute(
            "SELECT rev, body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev", (portfolio_id,))}
        return found, found[max(found)] if found else ""

    def below(self, node: str) -> list[dict]:
        """The products at a node and everywhere below it."""
        out, open_ = [], [node]
        while open_:
            n = open_.pop()
            out += self.direct.get(n, [])
            open_ += self.children.get(n, [])
        return out

    def path(self, node: str | None) -> list[dict]:
        """The nodes from the top down to this one."""
        if node == UNPLACED:
            return [{"id": UNPLACED, "name": "Without a place"}]
        out: list[dict] = []
        while node is not None:
            out.append({"id": node, "name": self.nodes[node]["name"]})
            node = self.nodes[node]["parent_id"]
        return out[::-1]

    def under(self, node: str | None, whole: float | None) -> list[dict]:
        """The nodes right below one, each with the sum over everything in it, the largest first. At the top the
        products without a place are one of them."""
        out = []
        for n in self.children.get(node, []) if node != UNPLACED else []:
            lines = self.below(n)
            if lines:  # a node a person keeps empty has nothing to add
                out.append({"id": n, "name": self.nodes[n]["name"], "is_family": bool(self.nodes[n]["family_key"])}
                           | summed(lines, whole or 0.0))
        out.sort(key=_largest_first)
        if node is None and self.direct.get(UNPLACED):
            out.append({"id": UNPLACED, "name": "Without a place", "is_family": False}
                       | summed(self.direct[UNPLACED], whole or 0.0))
        return out


def read(conn: sqlite3.Connection | None, portfolio_id: str, method: str | None = None, each: bool = False) -> Assortment:
    if conn is None:
        raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found", status_code=404)
    return Assortment(conn, portfolio_id, method, each)


def check_node(a: Assortment, node: str | None) -> None:
    if node not in (None, UNPLACED) and node not in a.nodes:
        raise PrismError("That node is not in this portfolio's tree.", code="tree_node_missing", status_code=404)


def view(portfolio_id: str, *, node: str | None = None, method: str | None = None, offset: int = 0,
         limit: int = 100, each: bool = False) -> dict:
    """One node of the tree (None: the whole portfolio): its sum, the nodes right below it, and a page of the products
    placed directly in it. Each product is in exactly one of the two."""
    limit, offset = max(1, min(MAX_PAGE, int(limit))), max(0, int(offset))
    with store.reading() as conn:
        a = read(conn, portfolio_id, method, each)
    check_node(a, node)
    whole = summed(a.lines)
    direct = sorted(a.direct.get(node, []), key=_largest_first) if node else []
    total = whole["footprint"] or 0.0
    rows = [x | {"share": x["footprint"] / total if x["footprint"] is not None and total > 0 else None,
                 "per_money": _ratios([x], "money"), "per_quantity": _ratios([x], "quantity")}
            for x in direct[offset:offset + limit]]
    return {
        "methods": [json.loads(m) for m in a.methods], "method_keys": a.methods, "method": a.method, "unit": a.unit,
        "whole": whole, "here": summed(a.below(node), total) if node else whole, "path": a.path(node),
        "nodes": a.under(node, whole["footprint"]), "rows": rows, "total": len(direct), "offset": offset, "limit": limit,
        "delisted": a.delisted, "deliveries": a.deliveries,
    }
