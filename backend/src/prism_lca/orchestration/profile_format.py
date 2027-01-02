"""The processing profile's format: the keys a profile body holds, the values each may take (:func:`validate`), what a
new portfolio starts from (:func:`default_body`), and what a key means in a revision written without it
(:data:`ABSENT`).

The profile is what every product of a batch is built against: purpose, background, methods, the convention of the
functional unit, system boundary, stages, electricity, transport fallbacks, the models per role, concurrency and
budgets, and how a batch keeps its products consistent: pilots per family before the rest, whether the rest start as
a copy of a released model, and whether a product's model is shown to the worker of another at all. Keys ending in
``_defaults`` are fallbacks for where the product data is silent; every other key is a method setting and binds like
a rule. Keys this build does not know are kept, so a newer build's setting survives an older one.

**A revision is never rewritten**, so one written before a key existed lacks it for good. Comparing two revisions
(profile.py ``write_profile``, basis.py ``profile_changes``) reads such a gap as :data:`ABSENT` says; read as a
change, it would make every model built on an older revision outdated at the next revision, even one that only
raised the budget.
"""
from __future__ import annotations

import copy
from typing import Any

from prism_lca.errors import PrismError

BOUNDARIES = ("cradle-to-gate", "cradle-to-grave", "gate-to-gate")
SOURCES = ("product data", "knowledge base", "background database", "web research")
#: The sources a new profile allows, and a body that names none (main/orchestration/briefing.ts ``allowedSources``).
DEFAULT_SOURCES = ("product data", "knowledge base", "background database")
#: ``research`` looks for a literature range per family before the pilots, when ``reference_research`` is on.
ROLES = ("classify", "pilot", "follower", "review", "research")
FOLLOWER_STARTS = ("copy", "new")
#: Who releases a family once its pilots are built: a person, or the run itself (pilot_release.py).
PILOT_RELEASES = ("manual", "automatic")
#: The sales figure that names a family's best seller where a list gives both (best_seller.py).
BEST_SELLER_BY = ("units", "revenue")
MAX_TEXT = 1_000

DEFAULT_STAGES = ["raw materials", "manufacturing", "packaging", "distribution", "use", "end of life"]

#: Products a batch run builds at a time when the profile names no number: the profile page's starting value, and
#: what a run reads from a revision written before the setting existed (runs.py ``get_run``).
DEFAULT_CONCURRENCY = 4
#: The most it may name (frontend shared/orchestration.ts, MAX_WORKERS).
MAX_CONCURRENCY = 12


def default_body(backgrounds: list[str]) -> dict:
    """The profile a portfolio starts from: four products at a time (eight at most, see :func:`validate`)."""
    return {
        "purpose": "",
        "background": {"database": backgrounds[0] if backgrounds else ""},
        "methods": [],
        "method_family": "",
        "functional_unit": {"primary": "1 piece as sold", "secondary": "per kg of product"},
        "boundary": "cradle-to-grave",
        "stages": list(DEFAULT_STAGES),
        "electricity": "consumption mix of the country of sale",
        "transport_defaults": {"distribution_km": 300, "mode": "lorry, unspecified"},
        "country_of_sale": "",
        "allowed_sources": list(DEFAULT_SOURCES),
        "web_research": False,
        "reference_research": False,
        "roles": {role: "" for role in ROLES},
        "concurrency": DEFAULT_CONCURRENCY,
        "budget_usd": 50,
        "cost_cap_per_product_usd": {"pilot": 4.0, "follower": 1.5},
        "pilots_per_family": 1,
        "best_seller_by": "units",
        "pilot_release": "manual",
        "followers_start": "copy",
        "share_precedents": True,
        "done": {"methods_computed": "all", "health_errors": 0, "review": "required"},
    }


class _NoEquivalent:
    def __repr__(self) -> str:
        return "NO_EQUIVALENT"


#: An :data:`ABSENT` entry for a key whose absence no value means: the readers take a revision without it otherwise
#: than any value :func:`validate` writes, so a gap stays a gap and counts as a change against every value.
NO_EQUIVALENT: Any = _NoEquivalent()

#: What each key means in a revision written without it: the value the readers take in its place — the worker's
#: briefing and the review frame (main/orchestration/briefing.ts, reviewFrame.ts, provision.ts, gates.ts, taskWork.ts,
#: costs.ts) and the backend's (runs.py, pilots.py, pilot_release.py,
#: precedents.py) — and :func:`validate` writes when a body leaves
#: it out, so saving an older revision unchanged makes no new one. Nested like the body.
#:
#: A key added to the profile gets its entry here in the same change, with the value runs were built with while
#: revisions lacked it — usually its readers' fallback, not the profile page's starting value — or
#: :data:`NO_EQUIVALENT`; main/orchestration/profileAbsence.test.ts holds the readers to the same table. An entry,
#: once made, never changes: it says what older revisions meant.
ABSENT: dict[str, Any] = {
    "purpose": "",
    "background": {"database": ""},
    "methods": [],
    "method_family": "",
    "functional_unit": {"primary": "", "secondary": ""},
    "boundary": "",
    "stages": [],
    "electricity": "",
    # The briefing says "? km" for a missing distance and the review frame leaves the line out, where validate
    # writes 0 km; no revision ever lacked it, because validate has written it from the first.
    "transport_defaults": {"distribution_km": NO_EQUIVALENT, "mode": ""},
    "country_of_sale": "",
    "allowed_sources": list(DEFAULT_SOURCES),
    "web_research": False,
    "reference_research": False,
    "roles": {role: "" for role in ROLES},
    "concurrency": DEFAULT_CONCURRENCY,
    "budget_usd": 0.0,
    "cost_cap_per_product_usd": {"pilot": 0.0, "follower": 0.0},
    "pilots_per_family": 2,
    "best_seller_by": "units",
    "pilot_release": "manual",
    "followers_start": "copy",
    "share_precedents": True,
    "done": {"methods_computed": "all", "health_errors": 0, "review": "required"},
}


def filled(body: Any) -> Any:
    """A copy of ``body`` with every known key it lacks as :data:`ABSENT` says, in nested settings too. A value it
    holds is kept as it is, a key this build does not know as well, and anything but an object comes back unchanged:
    a stored revision is read, never judged."""
    return _fill(body, ABSENT)


def _fill(value: Any, absent: dict[str, Any]) -> Any:
    if not isinstance(value, dict):
        return value
    out = dict(value)
    for key, meaning in absent.items():
        if key not in out:
            if meaning is not NO_EQUIVALENT:
                out[key] = _fill({}, meaning) if isinstance(meaning, dict) else copy.deepcopy(meaning)
        elif isinstance(meaning, dict):
            out[key] = _fill(out[key], meaning)
    return out


def _bad(message: str) -> PrismError:
    return PrismError(message, code="profile_invalid")


def _text(value: Any, name: str, limit: int = MAX_TEXT) -> str:
    if value is None:
        return ""
    if not isinstance(value, str):
        raise _bad(f"{name} must be text.")
    return value.strip()[:limit]


def _number(value: Any, name: str, low: float = 0, high: float = 1e9) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float) or not low <= value <= high:
        raise _bad(f"{name} must be a number from {low:g} to {high:g}.")
    return float(value)


def validate(body: Any, backgrounds: list[str]) -> dict:
    if not isinstance(body, dict):
        raise _bad("The profile must be an object.")
    out = dict(body)  # unknown keys are kept (see the module docstring)
    out["purpose"] = _text(body.get("purpose"), "The purpose")
    database = _text((body.get("background") or {}).get("database"), "The background database", 200)
    if database and database not in backgrounds:
        raise PrismError(
            f"'{database}' is not a background database of this workspace.",
            code="profile_invalid",
            hint="Choose one of the workspace's background databases.",
        )
    out["background"] = {"database": database}
    methods = body.get("methods") or []
    if not isinstance(methods, list) or len(methods) > 50 or not all(
        isinstance(m, list) and 1 <= len(m) <= 4 and all(isinstance(p, str) for p in m) for m in methods
    ):
        raise _bad("Methods are a list of method names, each as its parts (family, category, indicator).")
    out["methods"] = methods
    out["method_family"] = _text(body.get("method_family"), "The method family", 200)
    fu = body.get("functional_unit") or {}
    out["functional_unit"] = {
        "primary": _text(fu.get("primary"), "The functional unit", 200),
        "secondary": _text(fu.get("secondary"), "The second reference", 200),
    }
    boundary = _text(body.get("boundary"), "The system boundary", 80)
    if boundary and boundary not in BOUNDARIES:
        raise _bad(f"The system boundary is one of: {', '.join(BOUNDARIES)}.")
    out["boundary"] = boundary
    stages = body.get("stages") or []
    if not isinstance(stages, list) or len(stages) > 20 or not all(isinstance(s, str) and s.strip() for s in stages):
        raise _bad("Stages are a list of up to 20 names.")
    out["stages"] = [" ".join(s.split())[:60] for s in stages]
    out["electricity"] = _text(body.get("electricity"), "Electricity", 200)
    td = body.get("transport_defaults") or {}
    out["transport_defaults"] = {
        "distribution_km": _number(td.get("distribution_km", 0), "The distribution distance", 0, 50_000),
        "mode": _text(td.get("mode"), "The transport mode", 200),
    }
    out["country_of_sale"] = _text(body.get("country_of_sale"), "The country of sale", 80)
    # A body that names no sources allows what a new profile does, as the readers take one; an empty list allows none.
    allowed = body.get("allowed_sources")
    allowed = list(DEFAULT_SOURCES) if allowed is None else allowed or []
    if not isinstance(allowed, list) or not all(s in SOURCES for s in allowed):
        raise _bad(f"Allowed sources are among: {', '.join(SOURCES)}.")
    out["allowed_sources"] = [s for s in SOURCES if s in allowed]
    out["web_research"] = body.get("web_research") is True
    out["reference_research"] = body.get("reference_research") is True
    roles = body.get("roles") or {}
    out["roles"] = {role: _text(roles.get(role), f"The {role} model", 200) for role in ROLES}
    concurrency = body.get("concurrency", DEFAULT_CONCURRENCY)
    if isinstance(concurrency, bool) or not isinstance(concurrency, int) or not 1 <= concurrency <= MAX_CONCURRENCY:
        raise _bad(f"Products at a time is a whole number from 1 to {MAX_CONCURRENCY}.")
    out["concurrency"] = concurrency
    out["budget_usd"] = _number(body.get("budget_usd", 0), "The budget", 0, 1e6)
    caps = body.get("cost_cap_per_product_usd") or {}
    out["cost_cap_per_product_usd"] = {
        "pilot": _number(caps.get("pilot", 0), "The cost cap per pilot", 0, 1e4),
        "follower": _number(caps.get("follower", 0), "The cost cap per follower", 0, 1e4),
    }
    pilots = body.get("pilots_per_family", 2)
    if isinstance(pilots, bool) or not isinstance(pilots, int) or not 0 <= pilots <= 3:
        raise _bad("Pilots per family is a whole number from 0 to 3.")
    out["pilots_per_family"] = pilots
    by = body.get("best_seller_by", "units")
    if by not in BEST_SELLER_BY:
        raise _bad("The best seller goes by units sold or by sales revenue ('units' or 'revenue').")
    out["best_seller_by"] = by
    release = body.get("pilot_release", "manual")
    if release not in PILOT_RELEASES:
        raise _bad("Pilots are released by hand or automatically ('manual' or 'automatic').")
    out["pilot_release"] = release
    start = body.get("followers_start", "copy")
    if start not in FOLLOWER_STARTS:
        raise _bad("Followers start as a copy of a released model or as a new model ('copy' or 'new').")
    out["followers_start"] = start
    out["share_precedents"] = body.get("share_precedents", True) is not False
    done = body.get("done") or {}
    # "review" is kept so a revision reads back as it was written; nothing reads it, and the page no longer offers
    # it: review_model is a gate for every product, and a person accepts every model.
    review = done.get("review", "required")
    if review not in ("required", "optional"):
        raise _bad("Review is required or optional.")
    out["done"] = {
        "methods_computed": _text(done.get("methods_computed", "all"), "Methods computed", 40) or "all",
        "health_errors": int(_number(done.get("health_errors", 0), "Health errors allowed", 0, 1000)),
        "review": review,
    }
    return out
