"""A portfolio's results: every product with the result of each indicator and where it comes from, the spread
within each family, and the page of products the Results tab shows.

A result belongs to a product, the product data revision its model was built on, the model state that was
checked (its fingerprint), the reference it was computed for, the method and the background. An accepted
model gives what was accepted (``accepted_result``, never changed); a model waiting for review gives what
it was published with (``idx_result`` under its fingerprint). An indicator without a result stays empty,
with the reason — never zero. No ranking across families: products of different kinds do not compare.

The tab reads one page of products at a time; the indicators and the spread per family always cover the whole
portfolio, so neither changes from page to page. The files written from the same facts: results_export.py.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration import pilot_marks, review, scoring, store
from prism_lca.orchestration.portfolios import check_portfolio, contains_pattern

#: The most products one page of the results table holds.
MAX_PAGE = 200


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _accepted(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, dict[str, dict]]:
    """Each accepted model's latest acceptance, by binding and method key. Only that one: an indicator an earlier
    acceptance had and the latest has not is no longer a result of this model."""
    out: dict[str, dict[str, dict]] = {}
    for r in conn.execute(
            "SELECT a.* FROM accepted_result a JOIN binding b ON b.id = a.binding_id WHERE b.state = 'accepted' "
            "AND b.product_id IN (SELECT id FROM product WHERE portfolio_id = ?) AND a.accepted_at = "
            "(SELECT MAX(x.accepted_at) FROM accepted_result x WHERE x.binding_id = a.binding_id)", (portfolio_id,)):
        out.setdefault(r["binding_id"], {})[r["method"]] = {
            "score": r["score"], "unit": r["unit"], "accepted_at": r["accepted_at"], "accepted_by": r["accepted_by"],
            "dependency": _load(r["dependency"]) or {}}
    return out


def _models(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, dict]:
    """What each live binding was published as, by binding: its fingerprint, product revision and dependency
    vector, and the run and task its current state came from — the last finished task that left the model
    changed (its build, or a maintenance task after it), else the task it was bound by. A restore undoes every
    task that ended between its backup and the restore, so those do not count."""
    mine = "SELECT id FROM product WHERE portfolio_id = ?"
    out = {b["id"]: dict(b) for b in conn.execute(
        "SELECT b.id, b.fingerprint, b.product_revision_id, b.dependency, b.task_id, t.run_id FROM binding b "
        f"LEFT JOIN task t ON t.id = b.task_id WHERE b.state != 'deleted' AND b.product_id IN ({mine})",
        (portfolio_id,))}
    for t in conn.execute(
            "SELECT binding_id, id, run_id FROM (SELECT t.binding_id, t.id, t.run_id, ROW_NUMBER() OVER (PARTITION BY "
            "t.binding_id ORDER BY t.updated_at DESC) AS rn FROM task t JOIN run r ON r.id = t.run_id WHERE "
            "r.portfolio_id = ? AND t.state = 'finished' AND t.result = 'done' AND COALESCE(t.outcome, 'changed') = "
            "'changed' AND t.binding_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM backup k WHERE "
            "k.binding_id = t.binding_id AND k.restored_at IS NOT NULL AND k.created_at <= t.updated_at "
            "AND t.updated_at <= k.restored_at)) WHERE rn = 1", (portfolio_id,)):
        if t["binding_id"] in out:
            out[t["binding_id"]].update(task_id=t["id"], run_id=t["run_id"])
    return out


def _profile_of(conn: sqlite3.Connection, dependency: dict, known: dict[str, tuple[str, int | None]]) \
        -> tuple[str, int | None]:
    """The background and number of the profile revision a result was calculated against, not the one selected
    now."""
    rev = dependency.get("profile_revision")
    if rev not in known:
        row = conn.execute("SELECT rev, body FROM profile_revision WHERE id = ?", (rev,)).fetchone() if rev else None
        background = ((_load(row["body"]) or {}).get("background") or {}).get("database") or "" if row else ""
        known[rev] = (background, row["rev"] if row else None)
    return known[rev]


def gather(conn: sqlite3.Connection, portfolio_id: str) -> dict:
    """Every product of the portfolio as the review sees it, with its values by method key and what they were
    calculated from; the indicators in the profile's order, then any other a model gave; the lead indicator."""
    ev = review.evaluate(conn, portfolio_id)
    profile = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                           (portfolio_id,)).fetchone()
    body = (_load(profile["body"]) if profile else None) or {}
    background = (body.get("background") or {}).get("database") or ""
    # The profile's indicators in its order; without ticked ones the lead indicator first.
    order = [review.method_key(m) for m in body.get("methods") or [] if m] or \
        ([review.method_key(ev["lead"])] if ev["lead"] else [])
    seen: list[str] = list(order)
    accepted_all = _accepted(conn, portfolio_id)
    models = _models(conn, portfolio_id)
    profiles: dict[str, tuple[str, int | None]] = {}
    for e in ev["entries"]:
        values: dict[str, dict] = {}
        if e["kind"] == "published":
            model = models.get(e["binding_id"]) or {}
            accepted = accepted_all.get(e["binding_id"], {}) if e["state"] == "accepted" else {}
            source = accepted or e.get("results") or {}
            dependency = next(iter(accepted.values()))["dependency"] if accepted else _load(model.get("dependency"))
            e["background"], e["profile_revision"] = _profile_of(conn, dependency or {}, profiles)
            for key, r in source.items():
                values[key] = r | {"origin": "accepted" if accepted else "published"}
                if key not in seen:
                    seen.append(key)
            e["fingerprint"] = model.get("fingerprint")
            e["product_revision_id"] = model.get("product_revision_id")
            e["run_id"], e["task_id"] = model.get("run_id"), model.get("task_id")
            e["reference_parts"] = (e.get("signals") or {}).get("reference") or {}
            e["reference"] = _reference_text(e["reference_parts"])
            first = next(iter(accepted.values()), None)
            e["accepted_at"], e["accepted_by"] = (first["accepted_at"], first["accepted_by"]) if first else (None, None)
        e["values"] = values
        e["supplier"] = ev["refs"]["supplier"].get(e["product_id"])
    return {"entries": ev["entries"], "methods": seen, "lead": ev["lead"], "background": background,
            "thresholds": ev["thresholds"], "refs": ev["refs"], "family_hints": ev["family_hints"]}


def _reference_text(ref: dict) -> str:
    amount = ref.get("amount")
    name = ref.get("name") or ref.get("code") or ""
    unit = ref.get("unit") or ""
    if amount is None:
        return name
    return f"{amount:g} {unit} {name}".replace("  ", " ").strip()


def why_empty(e: dict) -> str:
    if e["kind"] == "attention":
        return f"No result: the gates gave up on it. {e.get('note') or ''}".strip()
    if e["kind"] == "deferred":
        return f"No result: deferred by the worker. {e.get('summary') or ''}".strip()
    if e["kind"] == "published":
        return "Not calculated for this indicator."
    if e.get("state") == "incomplete":
        return "No result: its model is still being built."
    return "No result: no model built yet."


def state(e: dict) -> str:
    """Where the product stands, in words: its model's state, or why it has none."""
    if e["kind"] == "attention":
        return "needs attention"
    if e["kind"] == "deferred":
        return "deferred"
    return (e.get("state") or "not built").replace("_", " ")


def _matching(conn: sqlite3.Connection, portfolio_id: str, q: str) -> set[str]:
    """The products whose name, key or family contains ``q``."""
    needle = contains_pattern(q)
    return {r["id"] for r in conn.execute(
        "SELECT p.id FROM product p LEFT JOIN product_revision r ON r.id = p.current_revision_id WHERE p.portfolio_id = ? "
        "AND (lower(COALESCE(json_extract(r.normalized, '$.name'), '')) LIKE ? ESCAPE '\\' OR lower(p.external_key) "
        "LIKE ? ESCAPE '\\' OR lower(COALESCE(p.family_key, '')) LIKE ? ESCAPE '\\')",
        (portfolio_id, needle, needle, needle))}


def ordered(entries: list[dict]) -> list[dict]:
    """By family (without one last), then name and key: the order of the table and the files."""
    return sorted(entries, key=lambda e: (not e["family"], str(e["family"] or "").lower(),
                                          str(e["name"] or e["key"]).lower(), e["key"]))


def table(portfolio_id: str, *, q: str | None = None, family: str | None = None, offset: int = 0,
          limit: int = 100) -> dict:
    """One page of products × indicators, those whose name, key or family contains ``q`` and of ``family`` (""
    for products without one); with how many match, every indicator of the portfolio, and the spread of the lead
    indicator in each family over the whole portfolio."""
    limit = max(1, min(MAX_PAGE, int(limit)))
    offset = max(0, int(offset))
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        check_portfolio(conn, portfolio_id)
        g = gather(conn, portfolio_id)
        marks = pilot_marks.of_portfolio(conn, portfolio_id)
        matching = _matching(conn, portfolio_id, q) if q and q.strip() else None
    entries = [e for e in g["entries"] if (matching is None or e["product_id"] in matching)
               and (family is None or (e["family"] or "") == family)]
    rows = []
    for e in ordered(entries)[offset:offset + limit]:
        rows.append({
            "product_id": e["product_id"], "key": e["key"], "name": e["name"], "family": e["family"],
            "pilot": marks.get(e["product_id"]), "model": e.get("model"), "state": state(e), "light": e.get("light"), "priority": e.get("priority"),
            "self_score": e.get("self_score"), "reference": e.get("reference"), "chat_id": e.get("chat_id"),
            "values": {k: {"score": v.get("score"), "unit": v.get("unit"), "origin": v["origin"]}
                       for k, v in e["values"].items()},
            "empty": None if e["values"] else why_empty(e),
            "supplier": e.get("supplier"), "reference_check": e.get("reference_check"),
        })
    return {"methods": [json.loads(m) for m in g["methods"]], "method_keys": g["methods"], "rows": rows,
            "total": len(entries), "offset": offset, "limit": limit, "products": len(g["entries"]),
            "families": _families(g), "lead": g["lead"], "background": g["background"]}


def _families(g: dict) -> list[dict]:
    lead = review.method_key(g["lead"]) if g["lead"] else None
    fams: dict[str | None, dict] = {}
    for e in g["entries"]:
        f = fams.setdefault(e["family"], {"family": e["family"], "products": 0, "with_result": 0,
                                          "per_piece": [], "per_kg": [], "per_l": [], "per_count": {}, "unit": None,
                                          "doubtful": 0})
        f["products"] += 1
        v = e["values"].get(lead) if lead else None
        if v and isinstance(v.get("score"), (int, float)):
            f["with_result"] += 1
            f["per_piece"].append(float(v["score"]))
            f["unit"] = f["unit"] or v.get("unit")
            per, basis = scoring.per_quantity(v["score"], e.get("quantity"), (e.get("signals") or {}).get("reference"))
            f["doubtful"] += per is None and bool(e.get("quantity_doubt"))
            if per is not None and basis in ("kg", "l"):
                f["per_kg" if basis == "kg" else "per_l"].append(per)
            elif per is not None and basis:  # m², m or a counted unit: one spread per unit, compared without case
                f["per_count"].setdefault(scoring.basis_key(basis), [basis, []])[1].append(per)
    out = []
    for f in fams.values():
        # The family's literature range that fits the profile, and the hint when the family as a whole is off its
        # anchors (reference_check.py): shown beside the spread.
        rng = g["refs"]["ranges"].get(f["family"]) if f["family"] else None
        f["literature"] = {"id": rng["id"], "ranges": rng["ranges"], "created_at": rng["created_at"]} if rng else None
        f["anchor_hint"] = g["family_hints"].get(f["family"]) if f["family"] else None
        spread = {key: _spread(f.pop(key)) for key in ("per_piece", "per_kg", "per_l")}
        counted = sorted(f.pop("per_count").values(), key=lambda c: (-len(c[1]), scoring.basis_key(c[0])))
        spread["per_count"] = [{"unit": unit} | _spread(vals) for unit, vals in counted]
        out.append(f | spread)
    out.sort(key=lambda f: (f["family"] is None, str(f["family"] or "").lower()))
    return out


def _spread(values: list[float]) -> dict | None:
    vals = sorted(values)
    return {"n": len(vals), "min": vals[0], "median": scoring.median(vals), "max": vals[-1]} if vals else None
