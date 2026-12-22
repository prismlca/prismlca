"""A portfolio's processing profile and its fixed rules, each kept as numbered revisions nobody changes.

The **profile** is what every product of a batch is built against; what a body holds and what each key means is its
format (profile_format.py). A revision written before a key existed lacks it for good and reads as
``profile_format.ABSENT`` says — for the page, and when it is compared with the next.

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
from prism_lca.orchestration import basis, bindings, knowledge_conflicts, store
from prism_lca.orchestration.portfolios import check_portfolio
from prism_lca.orchestration.profile_format import default_body, filled, validate

MAX_RULES = 50
MAX_RULE_CHARS = 2_000


def indicators(body: dict) -> list[list[str]]:
    """The indicators a run computes for this profile: those ticked, or, with none ticked, every indicator of
    the chosen family, as the profile page promises. Empty when neither names one."""
    ticked = [list(m) for m in body.get("methods") or [] if m]
    family = str(body.get("method_family") or "")
    if ticked or not family:
        return ticked
    from prism_lca.engine.bootstrap import get_bd

    return sorted(([*m] for m in get_bd().methods if m[0] == family), key=lambda m: " · ".join(m).lower())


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
        # The page shows, and sends back, an older revision with what its gaps meant (profile_format.py ``ABSENT``).
        body = filled(json.loads(row["body"])) if row else default_body(backgrounds)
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
        # A revision written before a key existed equals this one if the gap meant what ``clean`` says now.
        if row and filled(json.loads(row["body"])) == clean:
            return {"rev": row["rev"], "created": False, "outdated": 0}
        rev = (row["rev"] if row else 0) + 1
        conn.execute(
            "INSERT INTO profile_revision (id, portfolio_id, rev, body, created_at, created_by) VALUES (?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), portfolio_id, rev, json.dumps(clean, ensure_ascii=False), now_iso(), author),
        )
        knowledge_conflicts.settings_moved(conn, portfolio_id)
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
        knowledge_conflicts.settings_moved(conn, portfolio_id)
        # The rules bind as a whole: any change leaves the models built on the earlier ones behind (basis.py).
        changes = basis.rule_changes(row, new)
        outdated = bindings.outdate_behind(conn, portfolio_id, f"the fixed rules ({basis.named(changes)})",
                                           confirm) if changes else 0
    return {"rev": rev, "created": True, "outdated": outdated}
