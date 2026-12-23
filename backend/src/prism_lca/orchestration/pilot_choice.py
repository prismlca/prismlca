"""The pilots a person chooses for a run, in place of the ones the program suggests (pilots.py ``plan_roles``).

Before a run starts, a person may swap a family's pilot, add one (up to ``MAX_PILOTS``) or take one out: the product
the customer wants to see first, or one known to be difficult. The choice names the family's pilots in the order they
are built, holds for this run only and is made by nobody but a person: it comes from the start dialog. A suggested
pilot that is kept keeps its reason; the others say they were chosen.

A family that was released before takes no pilot: its followers are built from what that release settled. A product
without a family is its own pilot, so there is nothing to choose. Every chosen product must be one the run builds:
a choice that no longer fits (its model was built meanwhile, its family changed) is refused, never quietly replaced.
"""
from __future__ import annotations

from prism_lca.errors import PrismError

MAX_PILOTS = 3
CHOSEN = "Chosen by you."
FOLLOWS = "It follows its family's pilots."
#: A product's size as the product table shows it: the first of these its data give.
_SIZES = ("volume", "mass_net", "area", "length", "count")


def _refused(message: str) -> PrismError:
    return PrismError(message, code="run_pilot_choice", status_code=409)


def apply(roles: dict[str, dict], products: list[dict], choice: list[dict], released: set[str]) -> dict[str, dict]:
    """``roles`` with the families of ``choice`` (``{family, product_ids}``) built as chosen. ``products`` are the
    products the run builds, as ``plan_roles`` takes them."""
    out = dict(roles)
    members: dict[str, list[str]] = {}
    for p in products:
        if p["family"]:
            members.setdefault(p["family"], []).append(p["id"])
    if len({c["family"] for c in choice}) != len(choice):
        raise _refused("A family's pilots are named twice. Choose the pilots again.")
    for c in choice:
        family, ids = c["family"], c["product_ids"]
        if not ids or len(ids) > MAX_PILOTS or len(set(ids)) != len(ids):
            raise _refused(f"“{family}” takes one to {MAX_PILOTS} different products as pilots. Choose them again.")
        if family in released:
            raise _refused(f"“{family}” was released meanwhile: its products are built from what that settled, "
                           "without new pilots. Open the start of the run again.")
        if not set(ids) <= set(members.get(family, [])):
            raise _refused(f"A pilot chosen for “{family}” is not among the products of that family this run builds: "
                           "its model is built already, another run holds it, or its family changed. "
                           "Open the start of the run again and choose anew.")
        for pid in members[family]:
            if pid not in ids:
                out[pid] = {"role": "follower", "reason": FOLLOWS}
                continue
            suggested = roles[pid]["role"] == "pilot"
            out[pid] = {"role": "pilot", "rank": ids.index(pid) + 1,
                        "reason": roles[pid]["reason"] if suggested else CHOSEN}
    return out


def in_order(roles: dict[str, dict], products: list[dict]) -> list[dict]:
    """The pilots among ``products``, a family's first pilot before its later ones, else in the run's order."""
    return sorted((p for p in products if roles[p["id"]]["role"] == "pilot"),
                  key=lambda p: roles[p["id"]].get("rank", 1))


def check_shown(roles: dict[str, dict], products: list[dict], shown: dict) -> None:
    """Refuse a run that would build something else than the dialog it was confirmed in said (``shown``: how many
    ``products``, and its ``pilots`` in order): a product became free or was taken, a family was released, or the
    profile or the data changed meanwhile."""
    if shown["products"] != len(products) or shown["pilots"] != [p["id"] for p in in_order(roles, products)]:
        raise PrismError("What this run would build has changed since you were asked: its products or its pilots are "
                         "others now. Choose Build models again to see them.", code="run_changed", status_code=409)


def families(roles: dict[str, dict], products: list[dict], released: set[str]) -> list[dict]:
    """The families whose pilots can be chosen, for the start dialog: the products to choose from, and the pilots
    ``roles`` (the program's own) suggest, in their order. A family with one product leaves no choice."""
    members: dict[str, list[dict]] = {}
    for p in products:
        if p["family"] and p["family"] not in released:
            members.setdefault(p["family"], []).append(p)
    out = []
    for family, theirs in sorted(members.items(), key=lambda kv: kv[0].casefold()):
        if len(theirs) < 2:
            continue
        pilots = [m["id"] for m in theirs if roles[m["id"]]["role"] == "pilot"]
        out.append({
            "family": family,
            "suggested": sorted(pilots, key=lambda pid: roles[pid]["rank"]),
            "products": sorted(({"id": m["id"], "name": m["fields"].get("name"), "key": m.get("key"),
                                 "size": next((m["fields"][f] for f in _SIZES if m["fields"].get(f)), None)}
                                for m in theirs), key=lambda x: str(x["name"] or "").casefold()),
        })
    return out
