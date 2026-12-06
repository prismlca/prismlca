"""A portfolio's results: every product with the result of each indicator, the spread within each family, and
the export.

A result belongs to a product, the product data revision its model was built on, the model state that was
checked (its fingerprint), the reference it was computed for, the method and the background. An accepted
model gives what was accepted (``accepted_result``, never changed); a model waiting for review gives what
it was published with (``idx_result`` under its fingerprint). An indicator without a result stays empty,
with the reason — never zero. No ranking across families: products of different kinds do not compare.

**The export contract** is one row per product and indicator, in this column order; XLSX and CSV are two
ways of writing it. Columns are only ever added at the end.
"""
from __future__ import annotations

import base64
import json
import sqlite3
from typing import Any

from prism_lca.engine import export as export_engine
from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import review, scoring, store
from prism_lca.orchestration.portfolios import check_portfolio

COLUMNS = [
    "Product key", "Product", "Family", "Product data revision", "Model", "Model state", "Review light",
    "Review priority", "Worker's own score", "Reference", "Indicator", "Value", "Unit", "Value per kg or l",
    "Per", "Status", "Origin", "Fingerprint", "Background", "Note",
]
STATUS = {"accepted": "accepted", "needs_review": "checked, not accepted yet", "stale": "outdated"}


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _accepted(conn: sqlite3.Connection, binding_id: str) -> tuple[dict[str, dict], dict]:
    """The latest acceptance of the model, by method key, and what it depended on. Only that one: an
    indicator an earlier acceptance had and the latest has not is no longer a result of this model."""
    out: dict[str, dict] = {}
    dependency: dict = {}
    for r in conn.execute("SELECT * FROM accepted_result WHERE binding_id = ? AND accepted_at = "
                          "(SELECT MAX(accepted_at) FROM accepted_result WHERE binding_id = ?)",
                          (binding_id, binding_id)):
        out[r["method"]] = {"score": r["score"], "unit": r["unit"], "accepted_at": r["accepted_at"],
                            "accepted_by": r["accepted_by"], "demand": _load(r["demand"])}
        dependency = _load(r["dependency"]) or {}
    return out, dependency


def _background_of(conn: sqlite3.Connection, dependency: dict, known: dict[str, str]) -> str:
    """The background of the profile revision a result was calculated against, not the one selected now."""
    rev = dependency.get("profile_revision")
    if rev not in known:
        row = conn.execute("SELECT body FROM profile_revision WHERE id = ?", (rev,)).fetchone() if rev else None
        known[rev] = ((_load(row["body"]) or {}).get("background") or {}).get("database") or "" if row else ""
    return known[rev]


def _gather(conn: sqlite3.Connection, portfolio_id: str) -> dict:
    ev = review.evaluate(conn, portfolio_id)
    profile = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                           (portfolio_id,)).fetchone()
    body = (_load(profile["body"]) if profile else None) or {}
    background = (body.get("background") or {}).get("database") or ""
    # The profile's indicators in its order; without ticked ones the lead indicator first.
    order = [review.method_key(m) for m in body.get("methods") or [] if m] or \
        ([review.method_key(ev["lead"])] if ev["lead"] else [])
    seen: list[str] = list(order)
    backgrounds: dict[str, str] = {}
    products = []
    for e in ev["entries"]:
        values: dict[str, dict] = {}
        if e["kind"] == "published":
            binding = conn.execute("SELECT * FROM binding WHERE id = ?", (e["binding_id"],)).fetchone()
            accepted, dependency = _accepted(conn, e["binding_id"]) if e["state"] == "accepted" else ({}, {})
            source = accepted or e.get("results") or {}
            e["background"] = _background_of(conn, dependency if accepted else _load(binding["dependency"]) or {},
                                             backgrounds)
            for key, r in source.items():
                values[key] = r | {"origin": "accepted" if accepted else "published"}
                if key not in seen:
                    seen.append(key)
            e["fingerprint"] = binding["fingerprint"]
            e["product_revision_id"] = binding["product_revision_id"]
            ref = (e.get("signals") or {}).get("reference") or {}
            e["reference"] = _reference_text(ref)
        e["values"] = values
        products.append(e)
    return {"entries": products, "methods": seen, "lead": ev["lead"], "background": background,
            "thresholds": ev["thresholds"]}


def _reference_text(ref: dict) -> str:
    amount = ref.get("amount")
    name = ref.get("name") or ref.get("code") or ""
    unit = ref.get("unit") or ""
    if amount is None:
        return name
    return f"{amount:g} {unit} {name}".replace("  ", " ").strip()


def _why_empty(e: dict) -> str:
    if e["kind"] == "attention":
        return f"No result: the gates gave up on it. {e.get('note') or ''}".strip()
    if e["kind"] == "deferred":
        return f"No result: deferred by the worker. {e.get('summary') or ''}".strip()
    if e["kind"] == "published":
        return "Not calculated for this indicator."
    if e.get("state") == "incomplete":
        return "No result: its model is still being built."
    return "No result: no model built yet."


def _state(e: dict) -> str:
    if e["kind"] == "attention":
        return "needs attention"
    if e["kind"] == "deferred":
        return "deferred"
    return (e.get("state") or "not built").replace("_", " ")


def table(portfolio_id: str) -> dict:
    """Products × indicators, and the spread of the lead indicator in each family."""
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        check_portfolio(conn, portfolio_id)
        g = _gather(conn, portfolio_id)
    methods = g["methods"]
    rows = []
    for e in g["entries"]:
        rows.append({
            "product_id": e["product_id"], "key": e["key"], "name": e["name"], "family": e["family"],
            "model": e.get("model"), "state": _state(e), "light": e.get("light"), "priority": e.get("priority"),
            "self_score": e.get("self_score"), "reference": e.get("reference"), "chat_id": e.get("chat_id"),
            "values": {k: {"score": v.get("score"), "unit": v.get("unit"), "origin": v["origin"]}
                       for k, v in e["values"].items()},
            "empty": None if e["values"] else _why_empty(e),
        })
    return {"methods": [json.loads(m) for m in methods], "method_keys": methods, "rows": rows,
            "families": _families(g), "lead": g["lead"], "background": g["background"]}


def _families(g: dict) -> list[dict]:
    lead = review.method_key(g["lead"]) if g["lead"] else None
    fams: dict[str | None, dict] = {}
    for e in g["entries"]:
        f = fams.setdefault(e["family"], {"family": e["family"], "products": 0, "with_result": 0,
                                          "per_piece": [], "per_kg": [], "per_l": [], "unit": None})
        f["products"] += 1
        v = e["values"].get(lead) if lead else None
        if v and isinstance(v.get("score"), (int, float)):
            f["with_result"] += 1
            f["per_piece"].append(float(v["score"]))
            f["unit"] = f["unit"] or v.get("unit")
            per, basis = scoring.per_quantity(v["score"], e.get("quantity"), (e.get("signals") or {}).get("reference"))
            if per is not None:
                f["per_kg" if basis == "kg" else "per_l"].append(per)
    out = []
    for f in fams.values():
        spread = {}
        for key in ("per_piece", "per_kg", "per_l"):
            vals = sorted(f.pop(key))
            spread[key] = {"n": len(vals), "min": vals[0], "median": scoring.median(vals), "max": vals[-1]} if vals \
                else None
        out.append(f | spread)
    out.sort(key=lambda f: (f["family"] is None, str(f["family"] or "").lower()))
    return out


def export_rows(portfolio_id: str) -> list[list]:
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        check_portfolio(conn, portfolio_id)
        g = _gather(conn, portfolio_id)
    names = {k: " › ".join(json.loads(k)) for k in g["methods"]}
    rows = []
    for e in g["entries"]:
        keys = g["methods"] or [None]
        for key in keys:
            v = e["values"].get(key) if key else None
            score = v.get("score") if v else None
            per, basis = scoring.per_quantity(score, e.get("quantity"), (e.get("signals") or {}).get("reference")) \
                if v else (None, None)
            if v and v["origin"] == "accepted":
                origin = f"accepted {v.get('accepted_at') or ''} by {v.get('accepted_by') or ''}".strip()
            elif v:
                origin = "published after the gates and review_model"
            else:
                origin = ""
            note = "" if v and score is not None else (_why_empty(e) if not v else "No finite result.")
            rows.append([
                e["key"], e["name"] or "", e["family"] or "", (e.get("product_revision_id") or "")[:8],
                e.get("model") or "", _state(e), e.get("light") or "", e.get("priority"), e.get("self_score"),
                e.get("reference") or "", names.get(key, "") if key else "", score, (v or {}).get("unit") or "",
                per, basis or "", STATUS.get(e.get("state") or "", _state(e)) if v else _state(e), origin,
                (e.get("fingerprint") or "")[:12], e.get("background") or "" if v else "", note,
            ])
    return rows


def export_file(portfolio_id: str, fmt: str, name: str) -> dict:
    """The export as a file to hand to the person: ``{filename, base64, mime}``."""
    if fmt not in ("xlsx", "csv"):
        raise PrismError("The export is written as xlsx or csv.", code="export_invalid")
    rows = export_rows(portfolio_id)
    stem = "".join(c if c.isalnum() or c in "-_ " else "_" for c in (name or "portfolio")).strip()[:80] or "portfolio"
    stem = f"{stem} results {now_iso()[:10]}"
    if fmt == "xlsx":
        data = export_engine.rows_to_xlsx(COLUMNS, rows, "Results")
        mime = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    else:
        data = export_engine.rows_to_csv(COLUMNS, rows).encode("utf-8")
        mime = "text/csv"
    return {"filename": f"{stem}.{fmt}", "base64": base64.b64encode(data).decode("ascii"), "mime": mime}
