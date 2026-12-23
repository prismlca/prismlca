"""Which products of a family sell best, by the sales figures a product list delivered (confidential.py).

A list may give the units sold, the sales revenue or both; the profile's ``best_seller_by`` says which one counts where
both are there. The other one stands in for a family without it. Figures are only ever compared within a family, and
revenues only in one currency. A product without a figure is unknown, never zero, and an unsold one is no best seller.
"""
from __future__ import annotations

FIGURES = ("units", "revenue")
#: What a profile without the setting means: impacts follow the amount sold, not its price.
DEFAULT_FIGURE = "units"
WORDS = {"units": "units sold", "revenue": "sales revenue"}


def figure_of(profile: dict | None) -> str:
    chosen = (profile or {}).get("best_seller_by")
    return chosen if chosen in FIGURES else DEFAULT_FIGURE


def best(members: list[dict], sales: dict[str, dict], preferred: str, key: str = "id") -> tuple[dict, str] | None:
    """The member with the highest figure and the figure's name; of equal ones the first. None when no member has a
    figure to go by. ``key`` names the members' product id."""
    for name in (preferred, *(f for f in FIGURES if f != preferred)):
        known = [(m, f) for m in members if (f := sales.get(m[key], {}).get(name)) and f["value"] > 0]
        if name == "revenue" and len({f["unit"] for _, f in known if f["unit"]}) > 1:
            continue
        if known:
            return max(known, key=lambda k: k[1]["value"])[0], name
    return None


def carries(members: list[dict], sales: dict[str, dict], preferred: str) -> tuple[dict, str] | None:
    """The best seller and the figure's name when it alone makes up at least two thirds of what these members sell.
    None as well when one of them has no figure: its share would then be a guess. More returned than sold counts as
    nothing sold."""
    found = best(members, sales, preferred)
    if found is None:
        return None
    top, name = found
    values = [max(f["value"], 0) for m in members if (f := sales.get(m["id"], {}).get(name))]
    return found if len(values) == len(members) and 3 * sales[top["id"]][name]["value"] >= 2 * sum(values) else None
