"""The review priority of a model: where a person should look first, as a number from 0 to 100 with its
reasons and a light.

Additive, every component a figure an LCA practitioner can check, nothing weighted by a model and no
Monte Carlo or pedigree values:

    P = max(0, min(100, G + H + R + A + M + D + max(O, C) + X + L) − B)

G  the gates still failed after the last attempt ............ 100 (red, the rest does not matter)
H  health: 25 per error (at most 50) + 4 per warning (at most 16)
R  findings of the last AI review left open, by the reviewer's grade: 25 per "Blocking" (at most 50)
   + 2 per "Should fix" (at most 10); "Worth a look", doubts about the run's settings and the finding about the
   literature range (C counts that) 0; a finding whose grade is not known counts as "Should fix". What was fixed or rejected counts nothing
A  assumptions, at most 40, in two parts added up. Those whose plausible range was calculated: a point per percent
   the range moves the lead result, several combined as the root of their squares. All others — no range, no number,
   a range that could not be calculated — count in full: min(1, |share|) × 40 × q each, share = the input's part of
   the lead method's result (1 when it is not known), q = 1 for an estimate, 0.5 when it rests on a knowledge entry
   with a source. Several assumptions on one input count once
M  the product data gives neither net mass nor volume ....... 15 (a gross weight, an area, a length or a count
   alone does not count)
D  a deviation from the profile the worker flagged ......... 5 each (at most 15)
O  outlier in its family (lead method per kg or l of product, else per m² or m, else per counted unit such as a
   wash load where the data declare only a count): factor 3 from the median → 15 in a family of 6 or more;
   factor 10 → 40 and other sign than the median or a zero → 50 in a family of 3 or more
C  off a reference value (reference_check.py): the distance outside it as a factor, in steps, by how far the kind of
   reference can be trusted (:data:`REFERENCE_POINTS`) — the largest of the three kinds; O and C count once together,
   the larger of them, as one result off both its family's median and its anchor is one finding; a literature range
   from a single study counts with fewer points, and one built only from bounds (studies with a wider or narrower
   boundary) is open on the side no study bounds, so it counts only in the direction the studies are sure of
X  near-duplicate differs from its partner by more than 30 % (per kg, l, m², m or counted unit), both packed alike
   as far as their gross weights tell: a bottle and its refill pouch differ by nature ... 15
L  how the run went: 5 per failed gate round, 10 when the cost cap stopped an attempt, 25 when the worker discarded
   the copy it started as (precedents.py): its reason may say the product is in the wrong family, so the model is
   yellow on its own and a person reads the reason
B  inside its family's literature range while no reference counts against it ........... 5 off
   (only a range from two studies or more, bounded on both sides)

The light: red when G applies or P before B reaches the red threshold (B never takes a model out of red), yellow from
the yellow threshold, green below; B never turns a model with an open blocking finding green either.
The thresholds are the portfolio's review settings — not part of its profile, so changing how models are shown
never outdates a model. The worker's own score is kept beside P, never in it.

Everything here is pure: the inputs are the signals recorded when the model was published (bindings.py) and
the family figures review.py gathers when it lists the portfolio.
"""
from __future__ import annotations

import math
from typing import Any

from prism_lca.orchestration.normalize import CASED_UNITS, unit_key
from prism_lca.orchestration.normalize import UNITS as IMPORT_UNITS

#: The thresholds a portfolio starts with. A model whose assumptions count in full and whose review left lesser
#: findings open reaches 50 with nothing odd about it (A at 40, R at 10): that is yellow. Red starts above it, so it
#: takes something heavier on top: a blocking finding, an outlier. Failed gates turn a model red alone; so do two health
#: errors with three warnings, and two blocking findings with five lesser ones. One open blocking finding alone reaches yellow, so
#: such a model is never among the green ones accepted together.
DEFAULT_THRESHOLDS = {"red": 60, "yellow": 25}
#: A family needs this many models with a comparable result before a gross outlier — another sign, a zero, a
#: factor of ten — means anything. With two the median is their average, which the larger one dominates: the
#: smaller would be flagged whichever of them is wrong. From three on the middle models set it, not an extreme one.
FAMILY_MIN_GROSS = 3
#: And this many before a factor of three does: products of one family can differ that much by nature (a
#: concentrate, another formulation), which a few models cannot tell from a mistake.
FAMILY_MIN_MODERATE = 6
#: Near-duplicates whose results per kg, l, m², m or counted unit differ by more than this share are worth a look.
NEAR_DUPLICATE_SPREAD = 0.30
#: Near-duplicates are packed alike when their gross weights per content differ by at most this share. A bottle
#: and a refill pouch of the same liquid are further apart than that.
PACKED_ALIKE = 0.05


#: Items a reason lists at most (open findings, assumptions); the detail counts them all.
MAX_REASON_ITEMS = 12

#: C by the kind of reference: points when the result lies outside it at all, 3 and 10 times outside, and when it has
#: another sign or is zero. An accepted model of the family a person chose comes first, the customer's own value
#: next — both make a model yellow on their own once it leaves their tolerance, so "accept all green" never takes it
#: — and a range from the literature last: studies with other functional units and boundaries make it a loose
#: bracket, so only a result three times outside it counts.
REFERENCE_POINTS = {"anchor": (25, 45, 50, 50), "supplier": (25, 40, 50, 50), "literature": (0, 15, 30, 40),
                    "literature_one": (0, 10, 20, 30)}
#: B: points off for a result inside its family's literature range when no reference counts against it.
WITHIN_LITERATURE_BONUS = 5


def _line(signal: str, points: int, detail: str, items: list[dict] | None = None) -> dict:
    """One reason; ``items`` (``label`` and ``text`` each) list what it counts, for a person to read them."""
    line = {"signal": signal, "points": int(points), "detail": detail}
    if items:
        line["items"] = items[:MAX_REASON_ITEMS]
    return line


def thresholds(settings: dict | None) -> dict:
    raw = (settings or {}).get("thresholds") or {}
    red = raw.get("red", DEFAULT_THRESHOLDS["red"])
    yellow = raw.get("yellow", DEFAULT_THRESHOLDS["yellow"])
    try:
        red, yellow = int(red), int(yellow)
    except (TypeError, ValueError):
        return dict(DEFAULT_THRESHOLDS)
    if not 0 < yellow < red <= 100:
        return dict(DEFAULT_THRESHOLDS)
    return {"red": red, "yellow": yellow}


# -- the components a model has on its own ---------------------------------------------------------------
def health_points(signals: dict) -> dict | None:
    h = signals.get("health") or {}
    errors, warnings = int(h.get("errors") or 0), int(h.get("warnings") or 0)
    points = min(50, 25 * errors) + min(16, 4 * warnings)
    if not points:
        return None
    return _line("health", points, f"Model health: {errors} error(s), {warnings} warning(s).")


#: The grades of an open finding, heaviest first, in the reviewer's words; None = the grade is not known.
GRADES = {"blocking": "Blocking", "should_fix": "Should fix", None: "grade not known",
          "worth_a_look": "Worth a look", "run_settings": "Run settings", "reference_range": "Reference range"}


def review_points(signals: dict) -> dict | None:
    """R: the findings the model's last AI review (review_model) left open — the review its gate checked, not
    the earlier ones a worker may count in its summary — weighed by the grade the reviewer gave them.

    Every model has several findings of the lower grades, so their number says little; a blocking one is rare
    and weighs as much as a health error. Findings that weigh nothing are still listed, with 0 points."""
    review = signals.get("review") or {}
    open_ = [(f.get("grade") if f.get("grade") in GRADES else None, f)
             for f in review.get("open") or [] if isinstance(f, dict)]
    if not open_:
        return None
    order = list(GRADES)
    open_.sort(key=lambda pair: order.index(pair[0]))
    by_grade = {g: sum(1 for grade, _ in open_ if grade == g) for g in order}
    points = min(50, 25 * by_grade["blocking"]) + min(10, 2 * (by_grade["should_fix"] + by_grade[None]))
    n, total = len(open_), int(review.get("findings") or 0)
    counted = f"{n} of {total} findings" if total >= n else f"{n} finding{'' if n == 1 else 's'}"
    grades = ", ".join(f"{by_grade[g]} {GRADES[g]}" for g in order if by_grade[g])
    items = [{"label": f"{f.get('id') or '?'} · {GRADES[grade]}", "text": str(f.get("finding") or "")}
             for grade, f in open_]
    return _line("review", points, f"{counted} of its last AI review left open: {grades}.", items)


def blocking_open(signals: dict) -> bool:
    """Whether the model's last AI review left a blocking finding open."""
    return any(isinstance(f, dict) and f.get("grade") == "blocking"
               for f in (signals.get("review") or {}).get("open") or [])


def assumption_points(assumptions: list[dict]) -> dict | None:
    """``assumptions``: one entry per assumption with ``input`` (what it touches), ``share`` (that input's
    part of the lead result, None when unknown) and ``sourced`` (it rests on a knowledge entry that is not an
    estimate); ``move`` where its plausible range was calculated: the larger relative change of the lead result over
    it. ``statement``, where the caller read it, is listed with its weight."""
    by_input: dict[str, dict] = {}
    for a in assumptions:
        one = by_input.setdefault(str(a.get("input") or a.get("id") or ""), {"move": None, "whole": None, "share": 0.0})
        move, share = _finite(a.get("move")), _finite(a.get("share"))
        if move is not None:
            one["move"] = max(one["move"] or 0.0, abs(move))
            continue
        weight = (min(1.0, abs(share)) if share is not None else 1.0) * 40 * (0.5 if a.get("sourced") else 1.0)
        if one["whole"] is None or weight > one["whole"]:
            one["whole"], one["share"] = weight, share
    if not by_input:
        return None
    # An input counts once. An assumption without a calculated range on it keeps the whole input out of the combined
    # ranges: what is known of one of its assumptions says nothing about the other.
    ranged = [v for v in by_input.values() if v["whole"] is None]
    whole = [v for v in by_input.values() if v["whole"] is not None]
    together = math.hypot(*(v["move"] for v in ranged))
    points = round(min(40.0, 100 * min(1.0, together) + sum(max(v["whole"], min(40.0, 100 * (v["move"] or 0.0)))
                                                           for v in whole)))
    if not points:
        return None
    parts = [f"{len(assumptions)} assumption(s) on {len(by_input)} input(s)"]
    if ranged:
        parts.append(f"the plausible ranges of {len(ranged)} move the lead result by {together:.0%}, combined "
                     "as the root of their squares")
    if whole:
        heavy = max(1.0 if v["share"] is None else min(1.0, abs(v["share"])) for v in whole)
        parts.append(f"{len(whole)} without a calculated range, the weightiest carrying {heavy:.0%} of the lead result")
    if unknown := sum(1 for v in whole if v["share"] is None):
        parts.append(f"{unknown} input(s) without a known share, counted in full")
    return _line("assumptions", points, "; ".join(parts) + ".", _assumption_items(assumptions))


def _finite(value: Any) -> float | None:
    ok = isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
    return float(value) if ok else None


def _assumption_items(assumptions: list[dict]) -> list[dict]:
    """Each assumption as a person reads it: how far its range moves the lead result, or its input's share of it,
    then what it assumes — weightiest first."""
    def weight(a: dict) -> float:
        move, share = _finite(a.get("move")), _finite(a.get("share"))
        return min(40.0, 100 * abs(move)) if move is not None else 40 * (1.0 if share is None else min(1.0, abs(share)))

    items = []
    for a in sorted(assumptions, key=lambda a: -weight(a)):
        move, share = _finite(a.get("move")), _finite(a.get("share"))
        parts = str(a.get("input") or "").split("|")
        name = parts[3] if len(parts) == 4 and parts[0] == "parameter" else ""
        text = str(a.get("statement") or "").strip() or name or str(a.get("id") or "")
        if name and text != name:
            text = f"{name}: {text}"
        if move is not None and _finite(a.get("low")) is not None and _finite(a.get("high")) is not None:
            text += f" (plausible: {a['low']:g} to {a['high']:g}{' ' + a['unit'] if a.get('unit') else ''})"
        if a.get("sourced"):
            text += " (rests on a knowledge entry with a source)"
        label = f"moves it up to {abs(move):.0%}" if move is not None else (
            f"{min(1.0, abs(share)):.0%}" if share is not None else "share unknown")
        items.append({"label": label, "text": text})
    return items


_KIND_WORD = {"m²": "an area", "m": "a length"}


def quantity_points(has_quantity: bool, has_gross_mass: bool = False, count: dict | None = None,
                    measured: dict | None = None) -> dict | None:
    """M: whether the model's net amount had to be estimated. ``has_quantity``: the data give a net mass or a
    volume; a declared area or length (``measured``: 30 m of foil) or count (20 wash loads) still leaves the amount
    to the model."""
    if has_quantity:
        return None
    if measured:
        return _line("mass", 15, f"The product data give the content only as {_KIND_WORD[measured['unit']]} "
                                 f"({measured['value']:g} {measured['unit']}), no mass or volume.")
    if count:
        return _line("mass", 15, f"The product data give the content only as a count ({count['value']:g} "
                                 f"{count['unit']}), no mass or volume: the model's net amount is estimated.")
    if has_gross_mass:
        return _line("mass", 15, "The product data gives only the gross weight, packaging included: the model's "
                                 "net amount is estimated.")
    return _line("mass", 15, "The product data gives neither mass nor volume: the model's amount is estimated.")


def deviation_points(signals: dict) -> dict | None:
    items = [str(d) for d in signals.get("deviations") or [] if str(d).strip()]
    if not items:
        return None
    return _line("deviation", min(15, 5 * len(items)), "Deviates from the profile: " + "; ".join(items[:3]) + ".")


#: L for a copy the worker discarded: yellow on its own with DEFAULT_THRESHOLDS; :func:`score` keeps it yellow anyway.
DISCARDED_COPY_POINTS = 25


def run_points(gate_rounds: int, capped: bool, discarded: dict | None = None) -> dict | None:
    """L; ``discarded`` is the start's record of a discarded copy (``from``, ``reason``)."""
    points = 5 * max(0, int(gate_rounds)) + (10 if capped else 0) + (DISCARDED_COPY_POINTS if discarded else 0)
    if not points:
        return None
    parts = []
    if gate_rounds:
        parts.append(f"{gate_rounds} gate round(s) failed before it passed")
    if capped:
        parts.append("the cost cap stopped an attempt")
    if discarded:
        parts.append(f"the worker discarded its copy of “{discarded.get('from') or 'its precedent'}”, built it anew "
                     f"and said why: {discarded.get('reason') or 'no reason kept'}")
    text = "; ".join(parts)
    return _line("run", points, text[:1].upper() + text[1:] + ("" if text.endswith((".", "!", "?")) else "."))


# -- the components that compare models -------------------------------------------------------------------
def outlier_points(value: float | None, median: float | None, members: int, basis: str) -> dict | None:
    """O: how far the model's result lies from its family's median. Another sign or a zero is almost always a
    mistake (a missing link, a flipped sign), a factor of ten mostly a unit or amount (g for kg, per piece for
    per kg) — the errors that move a result most. They weigh most and count from a family of three: followers copy
    their pilot, so a larger family is hardly more independent, its median is the template's value either way."""
    if value is None or median is None or members < FAMILY_MIN_GROSS:
        return None
    if value == 0 or median == 0 or (value > 0) != (median > 0):
        return _line("outlier", 50, f"Lead result per {basis} has another sign than the family's median, or is "
                                    f"zero ({_num(value)} against {_num(median)}, {members} models).")
    ratio = abs(math.log10(value / median))
    if ratio > 1:
        points = 40
    elif ratio > math.log10(3) and members >= FAMILY_MIN_MODERATE:
        points = 15
    else:
        return None
    return _line("outlier", points, f"Lead result per {basis} is {10 ** ratio:.1f}× "
                                    f"{'above' if abs(value) > abs(median) else 'below'} the family's median "
                                    f"({_num(value)} against {_num(median)}, {members} models).")


def packed_alike(one: dict, other: dict) -> bool:
    """Whether two products' packaging weighs about the same per content, from their quantities (review.py
    ``quantities_in``): gross weight per kg, else per l. True where the data cannot tell."""
    unit = next((u for u in ("kg", "l") if one.get(u) and other.get(u)), None)
    if unit is None or not one.get("gross_kg") or not other.get("gross_kg"):
        return True
    a, b = one["gross_kg"] / one[unit], other["gross_kg"] / other[unit]
    return abs(a - b) <= PACKED_ALIKE * min(a, b)


def near_duplicate_points(value: float | None, partner: float | None, partner_name: str, basis: str) -> dict | None:
    if value is None or partner is None or partner == 0:
        return None
    spread = abs(value / partner - 1)
    if spread <= NEAR_DUPLICATE_SPREAD:
        return None
    return _line("near_duplicate", 15, f"Its near-duplicate “{partner_name}” differs by {spread:.0%} per {basis} "
                                       f"({_num(value)} against {_num(partner)}).")


def _num(x: float) -> str:
    return f"{x:.3g}"


def distance(value: float, low: float, high: float) -> tuple[float | None, bool]:
    """How far ``value`` lies outside ``low … high`` as a factor (1: inside), measured to the nearer end of the same
    sign; ``(None, True)`` when it lies outside and is zero or has another sign than every value of the reference."""
    lo, hi = min(low, high), max(low, high)
    if lo <= value <= hi:
        return 1.0, False
    if value > 0 and hi > 0:
        return (value / hi if value > hi else lo / value), False
    if value < 0 and lo < 0:
        return (value / lo if value < lo else hi / value), False
    return None, True


def distance_open(value: float, low: float | None, high: float | None) -> tuple[float | None, bool]:
    """:func:`distance` to a range that may be open on one side: ``low`` None is "at most ``high``", ``high`` None
    "at least ``low``". A result that keeps the bound is inside, whatever its sign; one beyond it is measured to the end."""
    if low is not None and high is not None:
        return distance(value, low, high)
    end = high if low is None else low
    if end is None:
        return None, False
    if (low is None and value <= end) or (high is None and value >= end):
        return 1.0, False
    return distance(value, end, end)


def reference_points(kind: str, factor: float | None, other_sign: bool) -> int:
    """C's points for one kind of reference at this distance."""
    outside, three, ten, sign = REFERENCE_POINTS[kind]
    if other_sign:
        return sign
    if factor is None or factor <= 1 + 1e-9:
        return 0
    return ten if factor >= 10 else three if factor >= 3 else outside


def once(outlier: dict | None, reference: dict | None) -> list[dict | None]:
    """O and C as they count in P: the larger of them, the other kept as a reason without its points."""
    if not outlier or not reference:
        return [outlier, reference]
    keep, drop = (outlier, reference) if outlier["points"] >= reference["points"] else (reference, outlier)
    under = "its distance from its references" if keep is reference else "its distance from its family"
    return [keep, drop | {"points": 0, "detail": f"{drop['detail']} (counted once, under {under})"}]


# -- the whole -----------------------------------------------------------------------------------------
def score(lines: list[dict | None], *, gate_failed: bool, limits: dict, bonus: dict | None = None,
          blocking: bool = False, at_least_yellow: bool = False) -> dict:
    """The priority from its components (None = the component does not apply), with the light. ``bonus`` (B, its
    points negative) lowers the priority but never below 0, and never takes a model out of red — nor, with
    ``blocking`` (a blocking review finding is open), out of yellow. ``at_least_yellow``: a person has to look at
    this model whatever the thresholds say — its worker discarded its copy (L), and a green model can be accepted
    with all the others at once."""
    reasons = [line for line in lines if line]
    if gate_failed:
        reasons.insert(0, _line("gates", 100, "The gates still failed after the last attempt."))
    before = min(100, sum(r["points"] for r in reasons))
    priority = max(0, before + (bonus["points"] if bonus else 0))
    if bonus:
        reasons.append(bonus)
    light = "red" if gate_failed or before >= limits["red"] else "yellow" if (
        before if blocking else priority) >= limits["yellow"] else "green"
    if at_least_yellow and light == "green":
        light = "yellow"
    return {"priority": priority, "light": light, "reasons": reasons}


def median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


#: A model's reference unit, as a model or Brightway writes it → factor to the base its results are put per. The
#: bases are the import's (normalize.py ``BASE``); the names are a model's, not a product list's.
#: Each kind takes every spelling the import reads (normalize.py), and the names a model writes beside them.
MASS_UNITS = {**IMPORT_UNITS["mass"], "ton": 1000.0}
VOLUME_UNITS = {**IMPORT_UNITS["volume"], "cubic meter": 1000.0}
AREA_UNITS = {**IMPORT_UNITS["area"], "square meter": 1.0, "square metre": 1.0, "square centimeter": 1e-4,
              "ha": 1e4, "hectare": 1e4}
LENGTH_UNITS = IMPORT_UNITS["length"]
REFERENCE_UNITS = {"kg": MASS_UNITS, "l": VOLUME_UNITS, "m²": AREA_UNITS, "m": LENGTH_UNITS}
#: The measured bases a result is put per, in this order (normalize.py ``MEASURED_BASES``).
BASES = tuple(REFERENCE_UNITS)


def reference_basis(unit: str) -> tuple[float, str] | None:
    """A model reference unit as a measured basis: the factor to the basis and the basis; None for a piece."""
    u = unit_key(unit)
    return next(((units[u], basis) for basis, units in REFERENCE_UNITS.items() if u in units), None)


def basis_key(basis: str) -> str:
    """A basis as bases are compared: without case, so "Wl" and "WL" count the same wash loads — but a count in M
    (months) is no metre (normalize.py ``CASED_UNITS``)."""
    return basis if basis.strip() in CASED_UNITS else basis.casefold()


#: How a model or a product list writes one product as sold.
PIECE_UNITS = frozenset({"", "unit", "units", "piece", "pieces", "pc", "pcs", "pce", "item", "items", "ea", "each",
                         "stück", "stücke", "stueck", "stk", "st"})


def is_piece(unit: str | None) -> bool:
    return str(unit or "").strip().rstrip(".").casefold() in PIECE_UNITS


def per_quantity(score_value: Any, quantity: dict | None, reference: dict | None = None) -> tuple[float | None, str | None]:
    """A result per kg, l, m² or m of product, or per counted unit.

    A model whose reference is itself a mass, volume, area or length (1 kg, 250 ml, 1 square meter) is divided by
    that; a model of a piece as sold is divided by the product data's quantity (net mass in kg, else volume in l,
    else area in m², else length in m, else the declared count in its unit: per Wl, per St). No density or
    thickness: the bases never meet, nor does a count meet any of them. Missing, zero or negative amounts give
    nothing."""
    if not isinstance(score_value, (int, float)) or isinstance(score_value, bool):
        return None, None
    ref = reference or {}
    unit = str(ref.get("unit") or "").strip()  # case kept: a model of 1 M (a month) is no model of a metre
    amount = ref.get("amount")
    measured = reference_basis(unit)
    if measured:
        if not isinstance(amount, (int, float)) or amount <= 0:
            return None, None
        factor, basis = measured
        return float(score_value) / (float(amount) * factor), basis
    if not quantity:
        return None, None
    if (quantity.get("kind") == "count" and not is_piece(unit)
            and basis_key(unit) == basis_key(str(quantity.get("unit") or ""))):
        # A model of the counted unit itself (1 Wl) is already per that unit: divided by its own amount, never by
        # the pack's count again. A piece is the product as sold, also where the content is counted in pieces
        # (reference_check.py ``per_piece``).
        if not isinstance(amount, (int, float)) or isinstance(amount, bool) or amount <= 0:
            return None, None
        return float(score_value) / float(amount), quantity["unit"]
    amount, unit = quantity.get("value"), quantity.get("unit")
    counted = quantity.get("kind") == "count" and isinstance(unit, str) and unit != ""
    if not isinstance(amount, (int, float)) or amount <= 0 or (unit not in BASES and not counted):
        return None, None
    pieces = ref.get("amount") if isinstance(ref.get("amount"), (int, float)) and ref.get("amount") > 0 else 1.0
    return float(score_value) / (float(amount) * float(pieces)), unit
