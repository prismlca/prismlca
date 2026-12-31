"""The assortment's footprint as its charts draw it: everything below one node of the tree in one answer, down to the
product, and beside it how the footprint and the revenue split over the nodes right below.

The table (assortment.py ``view``) reads one level and a page at a time; a treemap or a sunburst needs the levels at
once. Products that are not in the sum are not in the tree either; the table says why. The comparison with revenue
covers only the products that have both, in the currency most of them give, so the two shares are of the same products.

Like every reading of the footprint, this gives sales figures away (tests/test_orchestration_assortment.py): the page
shows it to a person, and nothing that writes a prompt or answers a tool may ask."""
from __future__ import annotations

import math
from collections import Counter

from prism_lca.orchestration import assortment, store


def _leaf(x: dict) -> dict:
    return {"id": x["product_id"], "name": x["name"] or x["key"], "kind": "product", "footprint": x["footprint"],
            "model": x["model"], "chat_id": x["chat_id"], "state": x["state"]}


def _branch(a: assortment.Assortment, node: str) -> dict:
    """A node with everything in the sum below it, the largest first; only what holds a product of the sum."""
    below = [b for n in a.children.get(node, []) if (b := _branch(a, n))["children"]]
    below += [_leaf(x) for x in a.direct.get(node, []) if x["footprint"] is not None]
    known = a.nodes.get(node)
    return {"id": node, "name": known["name"] if known else "Without a place",
            "kind": "family" if known and known["family_key"] else "category",
            "footprint": math.fsum(b["footprint"] for b in below), "children": _ordered(below)}


def _ordered(items: list[dict]) -> list[dict]:
    return sorted(items, key=lambda i: (-i["footprint"], str(i["name"]).lower()))


def _against_revenue(groups: list[tuple[str, str, list[dict]]]) -> dict | None:
    """Each group's part of the footprint and of the revenue; None with fewer than two groups to set side by side."""
    currencies = Counter(x["money"]["unit"] for _, _, lines in groups for x in lines if x["footprint"] is not None and x["money"])
    if not currencies:
        return None
    unit = currencies.most_common(1)[0][0]
    rows = []
    for gid, name, lines in groups:
        both = [x for x in lines if x["footprint"] is not None and x["money"] and x["money"]["unit"] == unit]
        if both:
            rows.append((gid, name, len(both), math.fsum(x["footprint"] for x in both),
                         math.fsum(x["money"]["value"] for x in both)))
    footprint, revenue = math.fsum(r[3] for r in rows), math.fsum(r[4] for r in rows)
    if len(rows) < 2 or footprint <= 0 or revenue <= 0:
        return None
    return {"unit": unit, "products": sum(r[2] for r in rows), "rows": sorted(
        ({"id": gid, "name": name, "footprint": f / footprint, "revenue": m / revenue} for gid, name, _, f, m in rows),
        key=lambda r: (-r["footprint"], r["name"].lower()))}


def chart(portfolio_id: str, *, node: str | None = None, method: str | None = None, each: bool = False) -> dict:
    """The tree below ``node`` (None: the whole portfolio) with the footprint of everything in it."""
    with store.reading() as conn:
        a = assortment.read(conn, portfolio_id, method, each)
    assortment.check_node(a, node)
    if node is None:
        tops = [*a.children.get(None, []), *([assortment.UNPLACED] if a.direct.get(assortment.UNPLACED) else [])]
        children = _ordered([b for n in tops if (b := _branch(a, n))["children"]])
    else:
        tops = a.children.get(node, [])
        children = _branch(a, node)["children"]
    groups = [(n, a.nodes[n]["name"] if n in a.nodes else "Without a place", a.below(n)) for n in tops]
    groups += [(x["product_id"], x["name"] or x["key"], [x]) for x in a.direct.get(node, [])] if node else []
    return {"unit": a.unit, "children": children, "against_revenue": _against_revenue(groups)}
