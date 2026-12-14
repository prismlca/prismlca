"""The review priority of a model: where a person should look first, as a number from 0 to 100 with its
reasons and a light.

Additive, every component a figure an LCA practitioner can check, nothing weighted by a model and no
Monte Carlo or pedigree values:

    P = min(100, G + H + R + A + M + D + O + X + L)

G  the gates still failed after the last attempt ............ 100 (red, the rest does not matter)
H  health: 25 per error (at most 50) + 4 per warning (at most 16)
R  review findings left open ................................ 8 each (at most 24)
A  assumptions by weight: sum over the inputs they touch of min(1, |share|) × 40 × q (at most 40);
   share = the input's part of the lead method's result (1 when it is not known), q = 1 for an estimate,
   0.5 when it rests on a knowledge entry with a source; several assumptions on one input count once
M  the product data gives neither net mass nor volume ....... 15 (a gross weight or a count alone does not count)
D  a deviation from the profile the worker flagged ......... 5 each (at most 15)
O  outlier in its family (lead method per kg or l of product, or per counted unit such as a wash load where the
   data declare only a count; family of 8 or more):
   factor 3 from the median → 15, factor 10 → 30, other sign than the median or a zero → 30
X  near-duplicate differs from its partner by more than 30 % (per kg, l or counted unit) ... 15
L  how the run went: 5 per failed gate round, 10 when the cost cap stopped an attempt

The light: red when G applies or P reaches the red threshold, yellow from the yellow threshold, green below.
The thresholds are the portfolio's review settings — not part of its profile, so changing how models are shown
never outdates a model. The worker's own score is kept beside P, never in it.

Everything here is pure: the inputs are the signals recorded when the model was published (bindings.py) and
the family figures review.py gathers when it lists the portfolio.
"""
from __future__ import annotations

import math
from typing import Any

#: The thresholds a portfolio starts with. A model built on estimates whose review left findings open reaches
#: 64 with nothing odd about it (A at 40, R at 24): that is yellow. Red starts above it, so a failed gate or
#: something odd on top — a near-duplicate apart, no quantity, an outlier — is what turns a model red.
DEFAULT_THRESHOLDS = {"red": 75, "yellow": 25}
#: A family needs this many models with a comparable result before an outlier means anything.
FAMILY_MIN = 8
#: Near-duplicates whose results per kg or l differ by more than this share are worth a look.
NEAR_DUPLICATE_SPREAD = 0.30


#: Items a reason lists at most (open findings, assumptions); the detail counts them all.
MAX_REASON_ITEMS = 12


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


def review_points(signals: dict) -> dict | None:
    """R: the findings the model's last AI review (review_model) left open — the review its gate checked, not
    the earlier ones a worker may count in its summary."""
    review = signals.get("review") or {}
    open_ = [f for f in review.get("open") or [] if isinstance(f, dict)]
    if not open_:
        return None
    n, total = len(open_), int(review.get("findings") or 0)
    counted = f"{n} of {total} findings" if total >= n else f"{n} finding{'' if n == 1 else 's'}"
    items = [{"label": str(f.get("id") or "?"), "text": str(f.get("finding") or "")} for f in open_]
    return _line("review", min(24, 8 * n), f"{counted} of its last AI review left open.", items)


def assumption_points(assumptions: list[dict]) -> dict | None:
    """``assumptions``: one entry per assumption with ``input`` (what it touches), ``share`` (that input's
    part of the lead result, None when unknown) and ``sourced`` (it rests on a knowledge entry that is not an
    estimate); ``statement``, where the caller read it, is listed with its share."""
    by_input: dict[str, dict] = {}
    for a in assumptions:
        key = str(a.get("input") or a.get("id") or "")
        share = a.get("share")
        share = 1.0 if share is None or not isinstance(share, (int, float)) or not math.isfinite(share) else share
        weight = min(1.0, abs(float(share)))
        q = 0.5 if a.get("sourced") else 1.0
        cur = by_input.get(key)
        # Several assumptions on one input count once, at the weightier of them.
        if cur is None or weight * q > cur["weight"] * cur["q"]:
            by_input[key] = {"weight": weight, "q": q, "known": a.get("share") is not None}
    if not by_input:
        return None
    total = sum(v["weight"] * 40 * v["q"] for v in by_input.values())
    points = min(40, round(total))
    if not points:
        return None
    unknown = sum(1 for v in by_input.values() if not v["known"])
    heavy = sorted(by_input.values(), key=lambda v: -v["weight"] * v["q"])[0]
    detail = f"{len(assumptions)} assumption(s) on {len(by_input)} input(s); the weightiest carries " \
             f"{heavy['weight']:.0%} of the lead result"
    if unknown:
        detail += f"; {unknown} input(s) without a known share, counted in full"
    return _line("assumptions", points, detail + ".", _assumption_items(assumptions))


def _assumption_items(assumptions: list[dict]) -> list[dict]:
    """Each assumption as a person reads it: its input's share of the lead result, then what it assumes —
    weightiest first."""
    def share(a: dict) -> float | None:
        s = a.get("share")
        return abs(float(s)) if isinstance(s, (int, float)) and math.isfinite(s) else None

    items = []
    for a in sorted(assumptions, key=lambda a: -(share(a) if share(a) is not None else 1.0)):
        s = share(a)
        parts = str(a.get("input") or "").split("|")
        name = parts[3] if len(parts) == 4 and parts[0] == "parameter" else ""
        text = str(a.get("statement") or "").strip() or name or str(a.get("id") or "")
        if name and text != name:
            text = f"{name}: {text}"
        if a.get("sourced"):
            text += " (rests on a knowledge entry with a source)"
        items.append({"label": f"{min(1.0, s):.0%}" if s is not None else "share unknown", "text": text})
    return items


def quantity_points(has_quantity: bool, has_gross_mass: bool = False, count: dict | None = None) -> dict | None:
    """M: whether the model's net amount had to be estimated. ``has_quantity``: the data give a net mass or a
    volume; a declared count (20 wash loads) still leaves the amount to the model."""
    if has_quantity:
        return None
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


def run_points(gate_rounds: int, capped: bool) -> dict | None:
    points = 5 * max(0, int(gate_rounds)) + (10 if capped else 0)
    if not points:
        return None
    parts = []
    if gate_rounds:
        parts.append(f"{gate_rounds} gate round(s) failed before it passed")
    if capped:
        parts.append("the cost cap stopped an attempt")
    return _line("run", points, "; ".join(parts).capitalize() + ".")


# -- the components that compare models -------------------------------------------------------------------
def outlier_points(value: float | None, median: float | None, members: int, basis: str) -> dict | None:
    if value is None or median is None or members < FAMILY_MIN:
        return None
    if value == 0 or median == 0 or (value > 0) != (median > 0):
        return _line("outlier", 30, f"Lead result per {basis} has another sign than the family's median, or is "
                                    f"zero ({_num(value)} against {_num(median)}, {members} models).")
    ratio = abs(math.log10(value / median))
    if ratio > 1:
        points = 30
    elif ratio > 0.5:
        points = 15
    else:
        return None
    return _line("outlier", points, f"Lead result per {basis} is {10 ** ratio:.1f}× "
                                    f"{'above' if abs(value) > abs(median) else 'below'} the family's median "
                                    f"({_num(value)} against {_num(median)}, {members} models).")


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


# -- the whole -----------------------------------------------------------------------------------------
def score(lines: list[dict | None], *, gate_failed: bool, limits: dict) -> dict:
    """The priority from its components (None = the component does not apply), with the light."""
    reasons = [line for line in lines if line]
    if gate_failed:
        reasons.insert(0, _line("gates", 100, "The gates still failed after the last attempt."))
    priority = min(100, sum(r["points"] for r in reasons))
    light = "red" if gate_failed or priority >= limits["red"] else "yellow" if priority >= limits["yellow"] else "green"
    return {"priority": priority, "light": light, "reasons": reasons}


def median(values: list[float]) -> float | None:
    if not values:
        return None
    s = sorted(values)
    mid = len(s) // 2
    return s[mid] if len(s) % 2 else (s[mid - 1] + s[mid]) / 2


MASS_UNITS = {"kg": 1.0, "kilogram": 1.0, "g": 0.001, "gram": 0.001, "t": 1000.0, "ton": 1000.0}
VOLUME_UNITS = {"l": 1.0, "litre": 1.0, "liter": 1.0, "ml": 0.001, "millilitre": 0.001, "milliliter": 0.001,
                "m3": 1000.0, "cubic meter": 1000.0}


def basis_key(basis: str) -> str:
    """A basis as bases are compared: without case, so "Wl" and "WL" count the same wash loads."""
    return basis.casefold()


def per_quantity(score_value: Any, quantity: dict | None, reference: dict | None = None) -> tuple[float | None, str | None]:
    """A result per kg or l of product, or per counted unit.

    A model whose reference is itself a mass or volume (1 kg, 250 ml) is divided by that; a model of a piece
    as sold is divided by the product data's quantity (net mass in kg, else volume in l, else the declared count
    in its unit: per Wl, per St). No density: per kg and per l never meet, nor does a count meet either. Missing,
    zero or negative amounts give nothing."""
    if not isinstance(score_value, (int, float)) or isinstance(score_value, bool):
        return None, None
    ref = reference or {}
    unit = str(ref.get("unit") or "").strip().lower()
    amount = ref.get("amount")
    if unit in MASS_UNITS or unit in VOLUME_UNITS:
        if not isinstance(amount, (int, float)) or amount <= 0:
            return None, None
        factor, basis = (MASS_UNITS[unit], "kg") if unit in MASS_UNITS else (VOLUME_UNITS[unit], "l")
        return float(score_value) / (float(amount) * factor), basis
    if not quantity:
        return None, None
    amount, unit = quantity.get("value"), quantity.get("unit")
    counted = quantity.get("kind") == "count" and isinstance(unit, str) and unit != ""
    if not isinstance(amount, (int, float)) or amount <= 0 or (unit not in ("kg", "l") and not counted):
        return None, None
    pieces = ref.get("amount") if isinstance(ref.get("amount"), (int, float)) and ref.get("amount") > 0 else 1.0
    return float(score_value) / (float(amount) * float(pieces)), unit
