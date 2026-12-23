"""What of its portfolio's profile and fixed rules a model is built against, and what of that has moved on since.

**Two kinds of profile setting.** Most of the profile says how the portfolio's models are built: purpose,
functional unit, boundary, stages, background, methods, electricity, defaults, the sources a worker may use.
A worker gets exactly these as binding method settings in its briefing (main/orchestration/briefing.ts). The
rest — :data:`RUN_ONLY` — steers how a run works and reaches no model: the models per role, the cost caps, the
budget, products at a time, pilots and followers, the health errors a model may keep. Only a change of the first
kind leaves a model behind; raising the budget so that a paused run can go on must not make the models already
built unacceptable. A key this build does not know (a newer build's setting, kept by profile_format.py ``validate``)
counts as one of the first kind: what it does is not known here. A key a revision lacks because it was written before
the key existed reads as profile_format.py ``ABSENT`` says, on both sides: a gap is no change by itself.

**The fixed rules** bind as a whole: a line or a frozen skill added, changed or removed counts.

Every place that asks whether a model is still built on its portfolio's current profile and rules — publication
and a maintained model (bindings.py), acceptance (accepting.py), a restore (maintenance.py) — asks
:func:`moved_on`, so a model is never current in one place and behind in another.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca.orchestration.profile_format import filled

#: Profile keys that steer how a run works and reach no model: a change to one never leaves a model behind.
RUN_ONLY = frozenset({
    "roles", "concurrency", "budget_usd", "cost_cap_per_product_usd", "pilots_per_family", "pilot_release",
    "best_seller_by", "followers_start", "share_precedents", "done", "reference_research",
})
#: What a stale reason calls a profile key: the profile page's name for it.
LABELS = {
    "purpose": "purpose", "functional_unit": "functional unit", "boundary": "system boundary",
    "stages": "life-cycle stages", "background": "background database", "method_family": "method family",
    "methods": "indicators", "electricity": "electricity", "country_of_sale": "country of sale",
    "transport_defaults": "distribution", "allowed_sources": "allowed sources", "web_research": "web research",
}
#: Changes a reason names before it says how many more there are.
NAMED = 5


def named(items: list[str]) -> str:
    """Up to :data:`NAMED` items, then how many more."""
    more = len(items) - NAMED
    return ", ".join(items[:NAMED]) + (f" and {more} more" if more > 0 else "")


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _canon(key: str, value: Any) -> Any:
    # The ticked indicators are a set: ticking them in another order builds no other model.
    if key == "methods" and isinstance(value, list):
        return sorted(json.dumps(m) for m in value)
    return value


def profile_changes(old: dict | None, new: dict | None) -> list[str]:
    """The settings models are built against that differ between two profile bodies, in the profile page's words.
    ``["profile"]`` when one of them is unknown."""
    if old is None or new is None:
        return [] if old is new else ["profile"]
    old, new = filled(old), filled(new)
    keys = [k for k in dict.fromkeys([*old, *new]) if k not in RUN_ONLY]
    return [LABELS.get(k, k.replace("_", " ")) for k in keys if _canon(k, old.get(k)) != _canon(k, new.get(k))]


def _rules_of(row: sqlite3.Row | None) -> tuple[dict, dict]:
    if row is None:
        return {}, {}
    lines = {r["id"]: r["text"] for r in _load(row["rules"]) or []}
    skills = {s["id"]: (s.get("name") or s["id"], s.get("sha256")) for s in _load(row["skills"]) or []}
    return lines, skills


def rule_changes(old: sqlite3.Row | None, new: sqlite3.Row | None) -> list[str]:
    """What differs between two rule revisions: ``R12 added``, ``R3 changed``, ``skill “Packaging” removed``."""
    old_lines, old_skills = _rules_of(old)
    new_lines, new_skills = _rules_of(new)
    out = []
    for rid in dict.fromkeys([*old_lines, *new_lines]):
        if rid not in old_lines:
            out.append(f"{rid} added")
        elif rid not in new_lines:
            out.append(f"{rid} removed")
        elif old_lines[rid] != new_lines[rid]:
            out.append(f"{rid} changed")
    for sid in dict.fromkeys([*old_skills, *new_skills]):
        name = (new_skills.get(sid) or old_skills[sid])[0]
        if sid not in old_skills:
            out.append(f"skill “{name}” added")
        elif sid not in new_skills:
            out.append(f"skill “{name}” removed")
        elif old_skills[sid][1] != new_skills[sid][1]:
            out.append(f"skill “{name}” changed")
    return out


def _latest(conn: sqlite3.Connection, table: str, portfolio_id: str) -> sqlite3.Row | None:
    return conn.execute(f"SELECT * FROM {table} WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                        (portfolio_id,)).fetchone()


def _revision(conn: sqlite3.Connection, table: str, rev_id: str | None) -> sqlite3.Row | None:
    return conn.execute(f"SELECT * FROM {table} WHERE id = ?", (rev_id,)).fetchone() if rev_id else None


def behind(conn: sqlite3.Connection, portfolio_id: str, profile_rev: str | None,
           rule_rev: str | None) -> dict[str, list[str]]:
    """What has moved on since a model was built on these profile and rule revisions, by the portfolio's latest
    ones: ``{"profile": ["indicators"], "fixed rules": ["R12 added"]}`` (an empty list where the earlier state is
    unknown); empty when nothing a model is built against has."""
    out: dict[str, list[str]] = {}
    latest = _latest(conn, "profile_revision", portfolio_id)
    if latest is not None and latest["id"] != profile_rev:
        built = _revision(conn, "profile_revision", profile_rev)
        changes = profile_changes(_load(built["body"]) if built else None, _load(latest["body"]))
        if changes:
            out["profile"] = [] if changes == ["profile"] else changes
    latest = _latest(conn, "rule_revision", portfolio_id)
    if (latest["id"] if latest else None) != rule_rev:
        changes = rule_changes(_revision(conn, "rule_revision", rule_rev), latest)
        if changes:
            out["fixed rules"] = changes
    return out


def moved_on(conn: sqlite3.Connection, portfolio_id: str, profile_rev: str | None, rule_rev: str | None) -> list[str]:
    """:func:`behind` as the items of a reason: ``profile (indicators)``, ``fixed rules (R12 added)``."""
    return [f"{what} ({named(changes)})" if changes else what
            for what, changes in behind(conn, portfolio_id, profile_rev, rule_rev).items()]


def sentence(moved: dict[str, list[str]]) -> str:
    """:func:`behind` as a stale reason: ``The profile changed: indicators.``; empty when nothing moved."""
    parts = [f"the {what} changed" + (f": {named(changes)}" if changes else "") for what, changes in moved.items()]
    text = "; ".join(parts)
    return text[:1].upper() + text[1:] + "." if text else ""
