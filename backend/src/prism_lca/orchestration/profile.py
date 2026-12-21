"""A portfolio's processing profile and its fixed rules, each kept as numbered revisions nobody changes.

The **profile** is what every product of a batch is built against: purpose, background, methods, the
convention of the functional unit, system boundary, stages, electricity, transport fallbacks, the models
per role, concurrency and budgets, and how a batch keeps its products consistent: pilots per family before
the rest, whether the rest start as a copy of a released model, and whether a product's model is shown to
the worker of another at all. Keys ending in ``_defaults`` are fallbacks for where the product data is
silent; every other key is a method setting and binds like a rule. Keys this build does not know are kept,
so a newer build's setting survives an older one.

The **fixed rules** are the workspace's own skills (Settings → AI → Skills), chosen per portfolio, plus a
few lines of the portfolio's own. A revision freezes a copy of each chosen skill (name, text, sha256), so a
run started on revision 3 works on what revision 3 said even after somebody edits the skill; the current
skill text is compared against the copy to say which skills changed since.

Writing a body equal to the current one makes no new revision.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.engine.skills_store import SkillStore
from prism_lca.errors import PrismError
from prism_lca.orchestration import basis, bindings, store
from prism_lca.orchestration.portfolios import check_portfolio

BOUNDARIES = ("cradle-to-gate", "cradle-to-grave", "gate-to-gate")
SOURCES = ("product data", "knowledge base", "background database", "web research")
#: ``research`` looks for a literature range per family before the pilots, when ``reference_research`` is on.
ROLES = ("classify", "pilot", "follower", "review", "research")
FOLLOWER_STARTS = ("copy", "new")
MAX_RULES = 50
MAX_RULE_CHARS = 2_000
MAX_TEXT = 1_000

DEFAULT_STAGES = ["raw materials", "manufacturing", "packaging", "distribution", "use", "end of life"]


#: Products a batch run builds at a time when the profile names no number: the profile page's starting value, and
#: what a run reads from a revision written before the setting existed (runs.py ``get_run``).
DEFAULT_CONCURRENCY = 4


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
        "allowed_sources": ["product data", "knowledge base", "background database"],
        "web_research": False,
        "reference_research": False,
        "roles": {role: "" for role in ROLES},
        "concurrency": DEFAULT_CONCURRENCY,
        "budget_usd": 50,
        "cost_cap_per_product_usd": {"pilot": 4.0, "follower": 1.5},
        "pilots_per_family": 2,
        "followers_start": "copy",
        "share_precedents": True,
        "done": {"methods_computed": "all", "health_errors": 0, "review": "required"},
    }


def indicators(body: dict) -> list[list[str]]:
    """The indicators a run computes for this profile: those ticked, or, with none ticked, every indicator of
    the chosen family, as the profile page promises. Empty when neither names one."""
    ticked = [list(m) for m in body.get("methods") or [] if m]
    family = str(body.get("method_family") or "")
    if ticked or not family:
        return ticked
    from prism_lca.engine.bootstrap import get_bd

    return sorted(([*m] for m in get_bd().methods if m[0] == family), key=lambda m: " · ".join(m).lower())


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
    allowed = body.get("allowed_sources") or []
    if not isinstance(allowed, list) or not all(s in SOURCES for s in allowed):
        raise _bad(f"Allowed sources are among: {', '.join(SOURCES)}.")
    out["allowed_sources"] = [s for s in SOURCES if s in allowed]
    out["web_research"] = body.get("web_research") is True
    out["reference_research"] = body.get("reference_research") is True
    roles = body.get("roles") or {}
    out["roles"] = {role: _text(roles.get(role), f"The {role} model", 200) for role in ROLES}
    concurrency = body.get("concurrency", DEFAULT_CONCURRENCY)
    if isinstance(concurrency, bool) or not isinstance(concurrency, int) or not 1 <= concurrency <= 8:
        raise _bad("Products at a time is a whole number from 1 to 8.")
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


def _latest(conn: sqlite3.Connection | None, table: str, portfolio_id: str) -> sqlite3.Row | None:
    if conn is None:
        return None
    return conn.execute(
        f"SELECT * FROM {table} WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1", (portfolio_id,)
    ).fetchone()


def _history(conn: sqlite3.Connection, table: str, portfolio_id: str) -> list[dict]:
    return [
        {"rev": r["rev"], "created_at": r["created_at"], "created_by": r["created_by"]}
        for r in conn.execute(
            f"SELECT rev, created_at, created_by FROM {table} WHERE portfolio_id = ? ORDER BY rev DESC",
            (portfolio_id,),
        )
    ]


def current_profile(portfolio_id: str, backgrounds: list[str]) -> dict:
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        row = _latest(conn, "profile_revision", portfolio_id)
        body = json.loads(row["body"]) if row else default_body(backgrounds)
        database = body.get("background", {}).get("database")
        return {
            "rev": row["rev"] if row else 0,
            "body": body,
            "history": _history(conn, "profile_revision", portfolio_id),
            "warnings": [f"'{database}' is no longer a background database of this workspace."]
            if database and database not in backgrounds else [],
        }


def write_profile(portfolio_id: str, body: Any, backgrounds: list[str], author: str = "you",
                  confirm: bool = False) -> dict:
    """A new revision from ``body``. One that changes what models are built against (basis.py) makes the
    portfolio's reviewed and accepted models built on the earlier state outdated — and is refused with their
    count unless ``confirm`` says the person knows (bindings.py ``outdate_behind``)."""
    clean = validate(body, backgrounds)
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        row = _latest(conn, "profile_revision", portfolio_id)
        if row and json.loads(row["body"]) == clean:
            return {"rev": row["rev"], "created": False, "outdated": 0}
        rev = (row["rev"] if row else 0) + 1
        conn.execute(
            "INSERT INTO profile_revision (id, portfolio_id, rev, body, created_at, created_by) VALUES (?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), portfolio_id, rev, json.dumps(clean, ensure_ascii=False), now_iso(), author),
        )
        changes = basis.profile_changes(json.loads(row["body"]), clean) if row else []
        outdated = bindings.outdate_behind(conn, portfolio_id, f"the {basis.named(changes)}", confirm) \
            if changes else 0
    return {"rev": rev, "created": True, "outdated": outdated}


# -- fixed rules -------------------------------------------------------------------------------------
def _sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def current_rules(portfolio_id: str) -> dict:
    """The latest rule revision, and which of its frozen skills have changed or gone since."""
    live = {s["id"]: s for s in SkillStore().list(audience="all")}
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        row = _latest(conn, "rule_revision", portfolio_id)
        skills = json.loads(row["skills"]) if row else []
        for skill in skills:
            now = live.get(skill["id"])
            skill["state"] = "gone" if now is None else (
                "changed" if _sha(now.get("content") or "") != skill["sha256"] else "same")
            skill.pop("body", None)  # the frozen text is the run's; the page shows names and states
        return {
            "rev": row["rev"] if row else 0,
            "skills": skills,
            "rules": json.loads(row["rules"]) if row else [],
            "history": _history(conn, "rule_revision", portfolio_id),
        }


def write_rules(portfolio_id: str, skill_ids: list[str], rules: list[Any], author: str = "you",
                refresh: bool = False, confirm: bool = False) -> dict:
    """A new revision from the chosen skills and the portfolio's own lines.

    A skill chosen now is copied now. One the latest revision already holds keeps its frozen copy — also
    when it was edited or deleted in Settings since — unless ``refresh`` asks for the current text of
    every chosen skill that still exists: a portfolio must not change its rules as a side effect of an
    unrelated edit on the same page.

    Like a profile change, a rule change makes the models built on the earlier rules outdated, and is refused
    with their count unless ``confirm`` (:func:`write_profile`).
    """
    if not isinstance(skill_ids, list) or not all(isinstance(s, str) for s in skill_ids):
        raise PrismError("Skills are named by their ids.", code="rules_invalid")
    if not isinstance(rules, list) or len(rules) > MAX_RULES:
        raise PrismError(f"A portfolio has at most {MAX_RULES} rules of its own.", code="rules_invalid")
    live = {s["id"]: s for s in SkillStore().list(audience="all")}
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        latest = _latest(conn, "rule_revision", portfolio_id)
    held = {s["id"]: s for s in (json.loads(latest["skills"]) if latest else [])}
    unknown = [s for s in skill_ids if s not in live and s not in held]
    if unknown:
        raise PrismError(f"No skill with the id {', '.join(unknown)}.", code="rules_invalid", status_code=404)
    frozen = []
    for sid in dict.fromkeys(skill_ids):
        if sid in held and not (refresh and sid in live):
            frozen.append({k: held[sid][k] for k in ("id", "name", "sha256", "body")})
        else:
            body = live[sid].get("content") or ""
            frozen.append({"id": sid, "name": live[sid].get("name") or sid, "sha256": _sha(body), "body": body})
    # A rule keeps its id across revisions, so "R2" names the same rule after R1 was deleted; a new line
    # gets the next free number.
    given = [r.get("id") for r in rules if isinstance(r, dict) and isinstance(r.get("id"), str)]
    numbers = [int(i[1:]) for i in given if i[:1] == "R" and i[1:].isdigit()]
    next_number = max(numbers, default=0) + 1
    lines, seen = [], set()
    for rule in rules:
        text = rule.get("text") if isinstance(rule, dict) else rule
        if not isinstance(text, str):
            raise PrismError("A rule is a line of text.", code="rules_invalid")
        text = text.strip()[:MAX_RULE_CHARS]
        if not text:
            continue
        rid = rule.get("id") if isinstance(rule, dict) and isinstance(rule.get("id"), str) else None
        if not rid or rid in seen:
            rid, next_number = f"R{next_number}", next_number + 1
        seen.add(rid)
        lines.append({"id": rid, "text": text})
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        row = _latest(conn, "rule_revision", portfolio_id)
        if row and json.loads(row["skills"]) == frozen and json.loads(row["rules"]) == lines:
            return {"rev": row["rev"], "created": False, "outdated": 0}
        rev = (row["rev"] if row else 0) + 1
        new = {"skills": json.dumps(frozen, ensure_ascii=False), "rules": json.dumps(lines, ensure_ascii=False)}
        conn.execute(
            "INSERT INTO rule_revision (id, portfolio_id, rev, skills, rules, created_at, created_by) "
            "VALUES (?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), portfolio_id, rev, new["skills"], new["rules"], now_iso(), author),
        )
        # The rules bind as a whole: any change leaves the models built on the earlier ones behind (basis.py).
        changes = basis.rule_changes(row, new)
        outdated = bindings.outdate_behind(conn, portfolio_id, f"the fixed rules ({basis.named(changes)})",
                                           confirm) if changes else 0
    return {"rev": rev, "created": True, "outdated": outdated}
