"""How a model is measured against its reference values (references.py): its result next to its product's supplier
value, its family's anchors and its family's literature range, each at the same basis, with C — the review priority's
signal for a result off a reference (scoring.py) — and B, the small deduction for a result inside the literature range.

Everything is computed when it is read, like the rest of the priority: a new anchor or supplier value counts for every
model at once, accepted ones included, and changes nothing a model was built from. An accepted model off a new anchor
stays accepted; the check on it says so.

Comparisons are at one basis only: a supplier value per piece as sold against the model's result for one piece, one per
kg, l, m², m or counted unit against the result per that quantity (scoring.per_quantity); an anchor or a range against the
models of its family whose result is per the same basis. Units are brought together over their prefix (g, kg, t); a
unit that cannot be brought to the result's makes the reference "not comparable", and it counts nothing.
"""
from __future__ import annotations

import re
import sqlite3
from typing import Any

from prism_lca.orchestration import references, scoring

#: Mass prefixes a result's unit may carry, as factors to kg.
_PREFIX = {"mg": 1e-6, "g": 1e-3, "kg": 1.0, "t": 1e3, "tonne": 1e3, "tonnes": 1e3}


def _norm_rest(rest: str) -> str:
    """A unit's quantity part as units are compared: without case, spaces, dots and dashes; CO2 equivalents in any
    of their usual spellings as one."""
    r = re.sub(r"[\s._\-–]+", "", rest.casefold()).replace("₂", "2")
    return re.sub(r"^co2(eq|e|equivalents?|equiv)?$", "co2eq", r)


def unit_factor(source: str, target: str) -> float | None:
    """What a value in ``source`` is multiplied by to be in ``target``; None when the two cannot be brought together.
    "kg CO2-Eq", "kg CO2e" and "1000 g CO2 eq" units meet; "kg CO2-Eq" and "kg SO2-Eq" do not."""
    a, b = (" ".join(str(u or "").split()) for u in (source, target))
    if not a or not b:
        return None
    if _norm_rest(a) == _norm_rest(b):
        return 1.0
    pa, pb = a.split(" ", 1), b.split(" ", 1)
    if len(pa) == 2 and len(pb) == 2 and pa[0].casefold() in _PREFIX and pb[0].casefold() in _PREFIX \
            and _norm_rest(pa[1]) == _norm_rest(pb[1]):
        return _PREFIX[pa[0].casefold()] / _PREFIX[pb[0].casefold()]
    return None


#: What the product data would have to give to scale a model of a measured basis to one piece.
_BASIS_WORD = {"kg": "net mass", "l": "volume", "m²": "area", "m": "length"}


def per_piece(score: float, reference: dict, quantities: dict[str, Any],
              delivered: dict[str, Any] | None = None) -> tuple[float | None, str]:
    """The model's result for one piece as sold: a model of a mass, volume, area or length (1 kg, 250 ml, 1 meter) is
    scaled by the product data's quantity in the same basis, one of the unit the product data count the content in
    (1 Wl of a pack of 20 Wl) by that count, a model of n pieces divided by n. None with the reason when the product
    data cannot convert it. A unit that means a piece is always the product as sold, also where the content is
    counted in pieces: that is what a profile's functional unit asks for. ``delivered`` are the quantities with those
    confirmed as wrong: a model of a counted unit whose count is one of these is not taken for the whole pack."""
    unit = str(reference.get("unit") or "").strip()
    amount = reference.get("amount")
    if scoring.reference_basis(unit):
        per, basis = scoring.per_quantity(score, None, reference)
        if per is None or not quantities.get(basis or ""):
            what = _BASIS_WORD.get(basis or "", "quantity")
            return None, (f"the model is for {amount:g} {reference.get('unit')} and the product data give no "
                          f"{what} to scale it to one piece" if isinstance(amount, int | float) else
                          "the model's reference amount is not known")
        return per * quantities[basis], ""
    pieces = amount if isinstance(amount, int | float) and not isinstance(amount, bool) and amount > 0 else 1.0
    count, listed = quantities.get("count"), (delivered or {}).get("count")

    def by(c: dict | None) -> bool:
        return bool(c) and not scoring.is_piece(unit) and scoring.basis_key(unit) == scoring.basis_key(c["unit"])

    if by(count):
        return score / float(pieces) * count["value"], ""
    if by(listed):
        return None, f"the model is for {pieces:g} {unit} and the product data give no count to scale it to one piece"
    return score / float(pieces), ""


def _num(x: float) -> str:
    return f"{x:.3g}"


def is_above(value: float, low: float | None, high: float | None) -> bool:
    """Whether a result outside a range lies beyond its upper end, by value, not by size: -30 lies below -10 – -5. A
    range open on one side has only its other."""
    if high is None:
        return False
    if low is None:
        return True
    return value > max(low, high)


def _how_far(factor: float | None, other_sign: bool, value: float, low: float | None, high: float | None) -> str:
    if other_sign:
        return "another sign or zero"
    if factor is None or factor <= 1 + 1e-9:
        return "inside"
    above = is_above(value, low, high)
    return f"{factor:.1f}× {'above its upper' if above else 'below its lower'} end"


def range_words(rng: dict) -> str:
    """A literature range as a person reads it: both ends, or the one end a range open on a side has."""
    low, high = rng.get("low"), rng.get("high")
    if low is None:
        return f"of at most {_num(high)}"
    if high is None:
        return f"of at least {_num(low)}"
    return f"{_num(low)} – {_num(high)}"


#: Each kind of reference in a person's words, where a reason lists the ones it did not count.
KIND_LABEL = {"anchor": "Anchor model", "supplier": "Supplier value", "literature": "Literature range"}


# -- each kind -----------------------------------------------------------------------------------------------
def _quantity_per(e: dict, per: str) -> dict | None:
    """The product data's quantity in the supplier value's own basis, where they give it: a product declaring both net
    mass and volume is put per litre for a value per litre. Otherwise the quantity results are put per."""
    want = scoring.basis_key(per)
    quantities = e.get("quantities") or {}
    if want in scoring.BASES and quantities.get(want):
        return {"value": quantities[want], "unit": want}
    count = quantities.get("count")
    if count and scoring.basis_key(str(count.get("unit") or "")) == want:
        return {"value": count["value"], "unit": count["unit"], "kind": "count"}
    return e.get("quantity")


def _supplier(e: dict, sv: dict, boundary: str) -> dict:
    """The model's result against its product's supplier value."""
    result = (e.get("results") or {}).get(sv["method_key"]) if sv.get("method_key") else None
    if not result or not isinstance(result.get("score"), int | float):
        return {"kind": "supplier", "state": "no_result",
                "detail": "The model has no result in the supplier value's indicator."}
    factor = unit_factor(result.get("unit") or "", sv["unit"])
    if factor is None:
        return {"kind": "supplier", "state": "not_comparable",
                "detail": f"Not comparable: the supplier value is in {sv['unit']}, the model's result in "
                          f"{result.get('unit') or 'no unit'}."}
    if sv["per"] == references.PIECE:
        built, why = per_piece(float(result["score"]), (e.get("signals") or {}).get("reference") or {},
                               e.get("quantities") or {}, e.get("delivered_quantities") or {})
    else:
        per, basis = scoring.per_quantity(result["score"], _quantity_per(e, sv["per"]),
                                          (e.get("signals") or {}).get("reference"))
        built, why = per, ""
        if per is None or scoring.basis_key(basis or "") != scoring.basis_key(sv["per"]):
            built, why = None, (f"the model's result is per {basis}" if per is not None
                                else "the product data give no quantity to put the result per")
    if built is None:
        why = f"{why}; {e['withheld']}" if e.get("withheld") else why
        return {"kind": "supplier", "state": "not_comparable", "detail": f"Not comparable: {why}."}
    built *= factor
    t, v = sv["tolerance"], sv["value"]
    low, high = sorted((v / t, v * t))
    out = {"kind": "supplier", "built": built, "reference": v, "unit": sv["unit"], "per": sv["per"],
           "tolerance": t, "low": low, "high": high}
    if sv.get("boundary") and boundary and sv["boundary"] != boundary:
        return out | {"state": "other_boundary",
                      "detail": f"{_num(built)} against the supplier value {_num(v)} {sv['unit']} per {sv['per']}, "
                                f"given for {sv['boundary']} while the profile says {boundary}: shown, not counted."}
    f, sign = scoring.distance(built, low, high)
    points = scoring.reference_points("supplier", f, sign)
    return out | {"state": "off" if points else "within", "factor": f, "points": points, "itself": [v, v],
                  "detail": f"{_num(built)} {sv['unit']} per {sv['per']} against the supplier value {_num(v)}, "
                            f"tolerated {_num(low)} – {_num(high)} (×{t:g} either way): "
                            f"{_how_far(f, sign, built, low, high)}."}


def _anchor_band(anchors: list[dict]) -> tuple[float, float]:
    """The anchors' band: the hull of each anchor's value widened by its own tolerance."""
    lows, highs = [], []
    for a in anchors:
        lo, hi = sorted((a["value"] / a["tolerance"], a["value"] * a["tolerance"]))
        lows.append(lo)
        highs.append(hi)
    return min(lows), max(highs)


def _withheld(kind: str, e: dict) -> dict | None:
    """A model without a result per quantity is not checked; one that has none because a delivered value is confirmed
    wrong says so."""
    return {"kind": kind, "state": "not_comparable", "detail": f"Not comparable: {e['withheld']}."} \
        if e.get("quantity_doubt") else None


def _anchor(e: dict, anchors: list[dict]) -> dict | None:
    """The model's result per its basis against the anchor band of its family at that basis."""
    pq = e.get("per_quantity")
    if not anchors:
        return None
    if not pq:
        return _withheld("anchor", e)
    if any(a["binding_id"] == e.get("binding_id") for a in anchors):
        return {"kind": "anchor", "state": "is_anchor", "detail": "This model is its family's anchor."}
    same = [a for a in anchors if scoring.basis_key(a["basis"]) == scoring.basis_key(pq["basis"])]
    if not same:
        return {"kind": "anchor", "state": "not_comparable",
                "detail": f"Not comparable: the family's anchor is put per {anchors[0]['basis']}, this model per "
                          f"{pq['basis']}."}
    low, high = _anchor_band(same)
    value = pq["value"]
    f, sign = scoring.distance(value, low, high)
    points = scoring.reference_points("anchor", f, sign)
    values = [a["value"] for a in same]
    names = ", ".join(a["name"] or a["model"] or "?" for a in same[:3])
    unit = (e.get("lead_result") or {}).get("unit") or ""
    return {"kind": "anchor", "state": "off" if points else "within", "built": value, "low": low, "high": high,
            "per": pq["basis"], "factor": f, "points": points,
            "itself": [min(values), max(values)], "anchors": [a["binding_id"] for a in same],
            "detail": f"{_num(value)}{f' {unit}' if unit else ''} per {pq['basis']} against the band of its family's "
                      f"anchor{'s' if len(same) > 1 else ''} "
                      f"{_num(low)} – {_num(high)} ({names}): {_how_far(f, sign, value, low, high)}."}


def _literature(e: dict, row: dict | None) -> dict | None:
    """The model's result per its basis against its family's literature range at that basis."""
    pq = e.get("per_quantity")
    if not row:
        return None
    if not pq:
        return _withheld("literature", e)
    rng = next((r for r in row["ranges"] if scoring.basis_key(r["basis"]) == scoring.basis_key(pq["basis"])), None)
    if rng is None:
        return {"kind": "literature", "state": "not_comparable",
                "detail": f"The family's literature range has no value per {pq['basis']}."}
    unit = (e.get("lead_result") or {}).get("unit") or ""
    factor = unit_factor(unit, rng["unit"]) if rng.get("unit") else 1.0
    if factor is None:
        return {"kind": "literature", "state": "not_comparable",
                "detail": f"Not comparable: the range is in {rng['unit']}, the model's result in {unit}."}
    value = pq["value"] * factor
    low, high, n = rng.get("low"), rng.get("high"), rng["n"]
    f, sign = scoring.distance_open(value, low, high)
    points = scoring.reference_points("literature" if n >= 2 else "literature_one", f, sign)
    inside = f is not None and f <= 1 + 1e-9
    state = "within" if inside else "off"
    shown = f" {rng.get('unit') or unit}" if rng.get("unit") or unit else ""
    detail = (f"{_num(value)}{shown} per {pq['basis']} against the literature range {range_words(rng)} "
              f"from {n} stud{'y' if n == 1 else 'ies'}: {_how_far(f, sign, value, low, high)}.")
    if rng.get("approx"):
        detail += " Its boundary is approximated: studies with a wider boundary bound it from above, narrower ones from below."
    if n == 1:
        detail += " One study alone counts with fewer points."
    # Inside earns the bonus only where it says something: two studies or more, and an end on both sides.
    bonus = n >= 2 and low is not None and high is not None
    return {"kind": "literature", "state": state, "built": value, "low": low, "high": high, "n": n,
            "approx": bool(rng.get("approx")), "per": pq["basis"], "factor": f, "points": points,
            "itself": [low, high], "bonus": bonus,
            "detail": detail}


# -- the portfolio ---------------------------------------------------------------------------------------
def gather(conn: sqlite3.Connection, portfolio_id: str, body: dict, entries: list[dict], lead_key: str | None,
           settings: dict) -> dict:
    """The reference values the models are checked against now: supplier values by product, the fitting literature
    range of each family, and the active anchors of each family with their accepted value per their basis."""
    fit = references.fit_of(body)
    ranges = {f: r for f, r in references.current_ranges(conn, portfolio_id).items()
              if r["outcome"] == "found" and references.fits(r, fit) and fit.get("method") == lead_key}
    default = references.anchor_tolerance(settings)
    by_binding = {e.get("binding_id"): e for e in entries if e.get("binding_id")}
    anchors: dict[str, list[dict]] = {}
    resting: list[dict] = []
    for a in references.anchors(conn, portfolio_id):
        if not a["active"]:
            resting.append(a)
            continue
        e = by_binding.get(a["binding_id"])
        row = conn.execute("SELECT score FROM accepted_result WHERE binding_id = ? AND accepted_at = ? AND method = ?",
                           (a["binding_id"], a["accepted_at"], lead_key)).fetchone() if lead_key else None
        if e is None or row is None or not isinstance(row["score"], int | float):
            resting.append(a | {"rests": "Its model has no accepted result in the lead indicator."})
            continue
        per, basis = scoring.per_quantity(row["score"], e.get("quantity"), (e.get("signals") or {}).get("reference"))
        if per is None:
            resting.append(a | {"rests": e.get("quantity_doubt") or
                                "Its product data give no quantity to put its result per."})
            continue
        anchors.setdefault(a["family"], []).append(a | {"value": per, "basis": basis,
                                                       "tolerance": a["tolerance"] or default})
    return {"supplier": references.supplier_values(conn, portfolio_id), "ranges": ranges, "anchors": anchors,
            "resting": resting, "boundary": str(body.get("boundary") or "")}


def check(e: dict, refs: dict) -> tuple[dict | None, dict | None]:
    """The model's checks against each reference it has, kept on the entry (``reference_check``), with the line C
    gives it and the bonus B, each None when it does not apply."""
    checks = {}
    sv = refs["supplier"].get(e["product_id"])
    if sv:
        checks["supplier"] = _supplier(e, sv, refs["boundary"]) if e["kind"] == "published" else \
            {"kind": "supplier", "state": "not_built", "detail": "Not built yet."}
    if e["kind"] == "published" and e.get("family"):
        for kind, made in (("anchor", _anchor(e, refs["anchors"].get(e["family"], []))),
                           ("literature", _literature(e, refs["ranges"].get(e["family"])))):
            if made:
                checks[kind] = made
    e["reference_check"] = checks or None
    if e["kind"] != "published":
        return None, None
    scored = sorted((c for c in checks.values() if c.get("points")), key=lambda c: -c["points"])
    line = None
    if scored:
        top = scored[0]
        items = [{"label": KIND_LABEL[c["kind"]], "text": c["detail"]} for c in scored[1:]]
        line = {"signal": "reference", "points": int(top["points"]),
                "detail": f"Off its {top['kind'].replace('literature', 'literature range').replace('supplier', 'supplier value')}: {top['detail']}"}
        if items:
            line["items"] = items
    lit = checks.get("literature")
    bonus = None
    if line is None and lit and lit.get("bonus") and lit["state"] == "within":
        bonus = {"signal": "reference_bonus", "points": -scoring.WITHIN_LITERATURE_BONUS,
                 "detail": f"Inside its family's literature range: {lit['detail']}"}
    return line, bonus


#: A result this many times off a reference value is taken for an error of calculation, unit or data until a person has
#: looked. Measured from the value itself (a range: from its end), not from the edge of what is tolerated around it.
FAR_OFF = 5.0
_ITSELF = {"supplier": "its supplier value", "anchor": "its family's anchor", "literature": "its family's literature range"}


def far_off(checks: dict | None) -> str | None:
    """Which of a model's references its result is far off, in words that follow its name; None when it is near them
    all, or inside what a person tolerates."""
    for kind, c in (checks or {}).items():
        if c.get("state") != "off":
            continue
        low, high = c["itself"]
        factor, sign = scoring.distance_open(c["built"], low, high)
        if sign:
            return f"its result has another sign than {_ITSELF[kind]}, or is zero"
        if factor is not None and factor >= FAR_OFF:
            return (f"its result lies {factor:.1f}× {'above' if is_above(c['built'], low, high) else 'below'} "
                    f"{_ITSELF[kind]}")
    return None


def family_hints(entries: list[dict], refs: dict) -> dict[str, dict]:
    """Families whose median lies outside their anchor band, as a whole: the hint names the factor, so a person
    checks the knowledge entries the family shares. Shown only."""
    out: dict[str, dict] = {}
    for family, anchors in refs["anchors"].items():
        for basis in {scoring.basis_key(a["basis"]) for a in anchors}:
            values = [e["per_quantity"]["value"] for e in entries if e["kind"] == "published"
                      and e.get("family") == family and e.get("per_quantity")
                      and scoring.basis_key(e["per_quantity"]["basis"]) == basis]
            med = scoring.median(values)
            if med is None:
                continue
            low, high = _anchor_band([a for a in anchors if scoring.basis_key(a["basis"]) == basis])
            f, sign = scoring.distance(med, low, high)
            if sign or (f and f > 1 + 1e-9):
                how = "has another sign than" if sign else f"lies {f:.1f}× {'above' if is_above(med, low, high) else 'below'}"
                out[family] = {"basis": basis, "median": med, "low": low, "high": high, "factor": f,
                               "detail": f"The family as a whole {how} its anchor band per {basis} (median "
                                         f"{_num(med)} against {_num(low)} – {_num(high)}): check the knowledge entries "
                                         f"its models share."}
    return out


def preview(entries: list[dict], refs: dict, binding_id: str, tolerance: float | None, settings: dict) -> dict:
    """What making ``binding_id`` its family's anchor would do, before it is done: its distance to the family's median
    and how many models of the family would then be off it."""
    e = next((x for x in entries if x.get("binding_id") == binding_id), None)
    if e is None or not e.get("family") or not e.get("per_quantity"):
        return {"possible": False, "detail": "This model has no result per kg, l, m², m or counted unit to anchor its family."}
    pq = e["per_quantity"]
    t = tolerance or references.anchor_tolerance(settings)
    new = {"binding_id": binding_id, "value": pq["value"], "basis": pq["basis"], "tolerance": t,
           "name": e.get("name"), "model": e.get("model")}
    anchors = [a for a in refs["anchors"].get(e["family"], []) if a["binding_id"] != binding_id] + [new]
    members = [x for x in entries if x["kind"] == "published" and x.get("family") == e["family"]
               and x.get("per_quantity") and scoring.basis_key(x["per_quantity"]["basis"]) == scoring.basis_key(pq["basis"])]
    med = scoring.median([x["per_quantity"]["value"] for x in members])
    off = 0
    for x in members:
        c = _anchor(x, anchors)
        off += bool(c and c.get("points"))
    f = scoring.distance(pq["value"], med, med)[0] if med else None
    return {"possible": True, "family": e["family"], "basis": pq["basis"], "value": pq["value"], "median": med,
            "unit": str((e.get("lead_result") or {}).get("unit") or ""),
            "factor_to_median": f, "members": len(members), "off": off, "tolerance": t,
            "accepted": e.get("state") == "accepted"}
