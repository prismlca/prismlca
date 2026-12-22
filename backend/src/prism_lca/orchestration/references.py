"""The reference values a portfolio's models are checked against, as they are kept: a value the customer delivered for
a product (**supplier value**), a range a research agent found in the literature for a family (**literature range**),
and accepted models a person made their family's reference (**anchor**).

None of them is product data, profile or knowledge: they sit in tables of their own that no briefing, no product
hash and no profile comparison (basis.py) reads, so none of them can make a model outdated, and none reaches a worker
through its briefing. How a model is measured against them is reference_check.py; the research itself runs in the main
process (main/orchestration/referenceResearch.ts), which sends what it found here.

**Literature ranges** are kept as versions per family. A research starts as a row of its own (``running``) and becomes
the family's ``current`` one only when it finds something or finds that nothing comparable is published; a failed one
leaves the earlier version current. A range fits a profile when it was researched for the same indicator, boundary,
stages and country (:func:`fit_of`); one that does not fit is shown, but neither scored nor given to a reviewer.

What the research is told of a family is built here, from the family's name and its products' sizes: never a brand
(the brands of every product of the portfolio are struck from the name), never a product name, and the person sees the
exact text before it is sent.
"""
from __future__ import annotations

import json
import math
import re
import sqlite3
import uuid
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import store
from prism_lca.orchestration.normalize import BASE, MEASURED_BASES, UNITS, unit_kind

PIECE = "piece"
#: How far from a supplier value a model may be, as a factor either way, when the value names none.
SUPPLIER_TOLERANCE = 1.5
#: How far from its anchor band a model of the family may be when neither the anchor nor the portfolio says.
ANCHOR_TOLERANCE = 2.0
MAX_TOLERANCE = 10.0
#: What one research may spend at most: held back in a run's budget while it works.
RESEARCH_CAP_USD = 1.5
MAX_STUDIES = 20
MAX_TEXT = 600
BOUNDARIES = ("cradle-to-gate", "cradle-to-grave", "gate-to-gate")


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _bad(message: str, code: str = "reference_invalid") -> PrismError:
    return PrismError(message, code=code)


def method_text(method: Any) -> str:
    """A method as it is stored and compared: the JSON list of its name parts (as review.method_key writes it)."""
    parts = method if isinstance(method, list | tuple) else [method]
    return json.dumps([str(p) for p in parts], ensure_ascii=False)


def _method_of(text: str | None) -> str | None:
    """A stored method as the key results are filed under, whatever JSON spacing it was written with."""
    value = _load(text)
    return method_text(value) if isinstance(value, list) and value else None


# -- portfolio settings ------------------------------------------------------------------------------------
def review_settings(conn: sqlite3.Connection, portfolio_id: str) -> dict:
    row = conn.execute("SELECT review_settings FROM portfolio WHERE id = ?", (portfolio_id,)).fetchone()
    value = _load(row["review_settings"]) if row else None
    return value if isinstance(value, dict) else {}


def merge_review_settings(conn: sqlite3.Connection, portfolio_id: str, changes: dict) -> dict:
    """The portfolio's review settings with ``changes`` put in: the thresholds and the anchor tolerance are set apart,
    and saving one keeps the other."""
    settings = review_settings(conn, portfolio_id) | changes
    conn.execute("UPDATE portfolio SET review_settings = ? WHERE id = ?", (json.dumps(settings), portfolio_id))
    return settings


def anchor_tolerance(settings: dict | None) -> float:
    t = (settings or {}).get("anchor_tolerance")
    return float(t) if isinstance(t, int | float) and not isinstance(t, bool) and 1 < t <= MAX_TOLERANCE \
        else ANCHOR_TOLERANCE


# -- supplier values ---------------------------------------------------------------------------------------
def _supplier_row(r: sqlite3.Row) -> dict:
    return {"value": r["value"], "unit": r["unit"], "per": r["per"], "method": _load(r["method"]),
            "method_key": _method_of(r["method"]), "tolerance": r["tolerance"], "source": r["source"],
            "boundary": r["boundary"], "origin": r["origin"], "set_at": r["set_at"], "set_by": r["set_by"]}


def supplier_values(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, dict]:
    """Every supplier value of the portfolio, by product."""
    return {r["product_id"]: _supplier_row(r) for r in conn.execute(
        "SELECT s.* FROM supplier_value s JOIN product p ON p.id = s.product_id WHERE p.portfolio_id = ?",
        (portfolio_id,))}


def _base_spelling(per: str) -> str:
    """A supplier value's ``per`` in the spelling results are put per, where it names an area or length's base unit
    in another spelling ("m2", "qm", "Meter" → m², m), so that it meets the product's basis; "cm" stays: per cm is
    not per m."""
    kind = unit_kind(per)
    return BASE[kind] if kind in ("area", "length") and UNITS[kind][per.lower()] == 1.0 else per


def clean_supplier(raw: dict) -> dict:
    """A supplier value as it is kept, or a refusal that says what is wrong."""
    value = raw.get("value")
    if isinstance(value, bool) or not isinstance(value, int | float) or not math.isfinite(value) or value == 0:
        raise _bad("The supplier value is a number other than zero.")
    unit = " ".join(str(raw.get("unit") or "").split())[:60]
    if not unit:
        raise _bad("Say the supplier value's unit, as the result's unit is written (kg CO2-Eq).")
    per = " ".join(str(raw.get("per") or PIECE).split())[:40]
    per = per.lower() if per.lower() in (PIECE, "kg", "l") else _base_spelling(per)
    method = raw.get("method")
    if not isinstance(method, list) or not method or not all(isinstance(p, str) and p for p in method):
        raise _bad("Choose the indicator the supplier value is for.")
    tolerance = raw.get("tolerance", SUPPLIER_TOLERANCE)
    if isinstance(tolerance, bool) or not isinstance(tolerance, int | float) or not 1 < tolerance <= MAX_TOLERANCE:
        raise _bad(f"The tolerance is a factor above 1 and at most {MAX_TOLERANCE:g} (1.5: from two thirds to "
                   "one and a half times the value).")
    boundary = str(raw.get("boundary") or "").strip()
    if boundary and boundary not in BOUNDARIES:
        raise _bad(f"The boundary is one of: {', '.join(BOUNDARIES)}, or left empty.")
    return {"value": float(value), "unit": unit, "per": per, "method": method_text(method),
            "tolerance": float(tolerance), "source": str(raw.get("source") or "").strip()[:MAX_TEXT],
            "boundary": boundary}


def _write_supplier(conn: sqlite3.Connection, product_id: str, clean: dict, origin: str, origin_ref: str | None,
                    by: str) -> None:
    conn.execute(
        "INSERT OR REPLACE INTO supplier_value (product_id, value, unit, per, method, tolerance, source, boundary, "
        "origin, origin_ref, set_at, set_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (product_id, clean["value"], clean["unit"], clean["per"], clean["method"], clean["tolerance"],
         clean["source"], clean["boundary"], origin, origin_ref, now_iso(), by))


def set_supplier(product_id: str, raw: dict, by: str) -> dict:
    """A person's supplier value for the product; it replaces an imported one, and a later import leaves it."""
    clean = clean_supplier(raw)
    if not clean["source"]:
        raise _bad("Say where the value comes from.")
    with store.writing() as conn:
        _product(conn, product_id)
        _write_supplier(conn, product_id, clean, "person", None, by)
        row = conn.execute("SELECT * FROM supplier_value WHERE product_id = ?", (product_id,)).fetchone()
    return {"product_id": product_id, "supplier": _supplier_row(row)}


def clear_supplier(product_id: str) -> dict:
    with store.writing() as conn:
        _product(conn, product_id)
        conn.execute("DELETE FROM supplier_value WHERE product_id = ?", (product_id,))
    return {"product_id": product_id, "supplier": None}


def write_imported(conn: sqlite3.Connection, product_id: str, cells: dict | None, method: list[str] | None,
                   snapshot_id: str, by: str) -> str | None:
    """An import's supplier columns for one product (``cells``: value, unit, per, source, boundary as read; None or
    no value: the delivery has none). A delivered value replaces an imported one, never a person's; an empty cell
    removes an imported one. Answers why a delivered value was not taken, or None."""
    row = conn.execute("SELECT origin FROM supplier_value WHERE product_id = ?", (product_id,)).fetchone()
    if row is not None and row["origin"] == "person":
        return None
    value = (cells or {}).get("value")
    if value in (None, ""):
        if row is not None:
            conn.execute("DELETE FROM supplier_value WHERE product_id = ?", (product_id,))
        return None
    if not method:
        return "the profile ticks no indicator to file the supplier value under"
    try:
        clean = clean_supplier({**(cells or {}), "method": method})
    except PrismError as e:
        return e.message
    _write_supplier(conn, product_id, clean, "import", snapshot_id, by)
    return None


def _product(conn: sqlite3.Connection, product_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT id, portfolio_id, family_key FROM product WHERE id = ?", (product_id,)).fetchone()
    if row is None:
        raise PrismError("No product with this id in this workspace.", code="orchestration_not_found",
                         status_code=404)
    return row


# -- literature ranges -------------------------------------------------------------------------------------
def _lead(body: dict) -> list[str] | None:
    ticked = [m for m in body.get("methods") or [] if m]
    return [str(p) for p in ticked[0]] if ticked else None


def fit_of(body: dict) -> dict:
    """What of a profile a range is researched for, and must match to count: the lead indicator (the first ticked),
    the boundary, the stages and the country of sale."""
    lead = _lead(body)
    return {"method": method_text(lead) if lead else None, "boundary": str(body.get("boundary") or ""),
            "stages": [str(s) for s in body.get("stages") or []],
            "country": str(body.get("country_of_sale") or "")}


def fits(row: dict, fit: dict) -> bool:
    mine = row.get("fit") or {}
    return bool(fit.get("method")) and all(mine.get(k) == fit.get(k) for k in ("method", "boundary", "stages", "country"))


def _range_row(r: sqlite3.Row) -> dict:
    return {"id": r["id"], "family": r["family_key"], "version": r["version"], "state": r["state"],
            "fit": _load(r["fit"]) or {}, "asked": _load(r["asked"]) or {}, "outcome": r["outcome"],
            "studies": _load(r["studies"]) or [], "ranges": _load(r["ranges"]) or [], "paragraph": r["paragraph"],
            "queries": _load(r["queries"]) or [], "note": r["note"], "model": r["model"], "cost_usd": r["cost_usd"],
            "run_id": r["run_id"], "created_at": r["created_at"], "created_by": r["created_by"]}


def current_ranges(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, dict]:
    """Each family's current literature range (found, or nothing comparable published), by family."""
    return {r["family_key"]: _range_row(r) for r in conn.execute(
        "SELECT * FROM literature_range WHERE portfolio_id = ? AND state = 'current'", (portfolio_id,))}


def latest_attempts(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, dict]:
    """Each family's newest research, whatever came of it (it may be running or have failed)."""
    out: dict[str, dict] = {}
    for r in conn.execute("SELECT * FROM literature_range WHERE portfolio_id = ? ORDER BY version", (portfolio_id,)):
        out[r["family_key"]] = _range_row(r)
    return out


def range_for(conn: sqlite3.Connection, portfolio_id: str, family: str | None, fit: dict) -> dict | None:
    """The family's current range if it fits ``fit`` and found something."""
    if not family:
        return None
    row = current_ranges(conn, portfolio_id).get(family)
    return row if row and row["outcome"] == "found" and fits(row, fit) else None


def quantity_of(fields: dict) -> tuple[str, float] | None:
    """The basis a product's results are put per (as review.py puts them) and its amount: net mass in kg, else volume
    in l, else area in m², else length in m, else the declared count in its unit."""
    for name, basis in MEASURED_BASES:
        q = fields.get(name)
        if isinstance(q, dict) and isinstance(q.get("value"), int | float) and q["value"] > 0 and q.get("unit") == basis:
            return basis, float(q["value"])
    c = fields.get("count")
    if isinstance(c, dict) and isinstance(c.get("value"), int | float) and c["value"] > 0 and c.get("unit"):
        return str(c["unit"]), float(c["value"])
    return None


def _sizes(amounts: dict[str, list[float]]) -> list[str]:
    def text(v: float, basis: str) -> str:
        if basis == "l" and v < 1:
            return f"{v * 1000:g} ml"
        if basis == "kg" and v < 1:
            return f"{v * 1000:g} g"
        return f"{v:g} {basis}"

    out = []
    for basis, vals in amounts.items():
        lo, hi = min(vals), max(vals)
        out.append(text(lo, basis) if lo == hi else f"{text(lo, basis)} – {text(hi, basis)}")
    return out


def _brands(conn: sqlite3.Connection, portfolio_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT DISTINCT json_extract(r.normalized, '$.brand') AS brand FROM product p JOIN product_revision r ON "
        "r.id = p.current_revision_id WHERE p.portfolio_id = ?", (portfolio_id,))
    return sorted({str(r["brand"]).strip() for r in rows if r["brand"] and str(r["brand"]).strip()}, key=len,
                  reverse=True)


def strip_brands(name: str, brands: list[str]) -> str:
    """The family's name without any of the brands, each struck as a whole word, without case."""
    out = name
    for brand in brands:
        out = re.sub(rf"(?<!\w){re.escape(brand)}(?!\w)", " ", out, flags=re.IGNORECASE)
    return " ".join(out.replace(" ,", ",").split()).strip(" ,;-–")


def describe(conn: sqlite3.Connection, portfolio_id: str, family: str, body: dict) -> dict:
    """What the research of a family is told: the product kind (its name without brands), the sizes its products come
    in, the bases their results are put per, and the profile's indicator, boundary, stages and country. ``why`` says
    why it cannot be researched, when it cannot."""
    fields = [_load(r["normalized"]) or {} for r in conn.execute(
        "SELECT r.normalized FROM product p JOIN product_revision r ON r.id = p.current_revision_id "
        "WHERE p.portfolio_id = ? AND p.family_key = ?", (portfolio_id, family))]
    amounts: dict[str, list[float]] = {}
    for f in fields:
        q = quantity_of(f)
        if q:
            amounts.setdefault(q[0], []).append(q[1])
    kind = strip_brands(family, _brands(conn, portfolio_id))
    fit = fit_of(body)
    lead = _load(fit["method"]) if fit["method"] else None
    asked = {"product_kind": kind, "sizes": _sizes(amounts), "bases": list(amounts),
             "indicator": " › ".join(lead) if lead else "", "unit": _method_unit(lead),
             "boundary": fit["boundary"], "stages": fit["stages"], "country": fit["country"]}
    why = None
    if not kind:
        why = "Its name is a brand, and nothing else of it can be said without one."
    elif not lead:
        why = "The profile ticks no indicator: the research needs the one the models are checked in."
    elif not amounts:
        why = "None of its products gives a net mass, a volume or a count to put a result per."
    return {"family": family, "asked": asked, "fit": fit, "why": why}


def _method_unit(method: list[str] | None) -> str:
    if not method:
        return ""
    try:
        from prism_lca.engine.bootstrap import get_bd

        return str(get_bd().Method(tuple(method)).metadata.get("unit") or "")
    except Exception:  # noqa: BLE001 - a method this workspace lacks gives no unit: the research is told none
        return ""


def research_families(conn: sqlite3.Connection, portfolio_id: str, body: dict, families: list[str] | None,
                      redo: bool = False) -> list[dict]:
    """The families to research, each as :func:`describe` puts it: ``families`` (all of the portfolio's when None)
    whose current range does not fit the profile or lacks one of their bases — or every one named, with ``redo``."""
    fit = fit_of(body)
    if families is None:
        families = [r[0] for r in conn.execute(
            "SELECT DISTINCT family_key FROM product WHERE portfolio_id = ? AND family_key IS NOT NULL "
            "ORDER BY family_key", (portfolio_id,))]
    current = current_ranges(conn, portfolio_id)
    out = []
    for family in dict.fromkeys(f for f in families if f):
        d = describe(conn, portfolio_id, family, body)
        row = current.get(family)
        if not redo and row and fits(row, fit):
            have = {r.get("basis") for r in row["ranges"]} if row["outcome"] == "found" else set(d["asked"]["bases"])
            if set(d["asked"]["bases"]) <= have:
                continue
        out.append(d)
    return out


def start_research(portfolio_id: str, family: str, body: dict, run_id: str | None, by: str) -> dict:
    """A research of the family begins: its row, ``running``, with what the search is told. Refused when the family
    cannot be researched (see :func:`describe`), and while another research of it works — two would pay twice."""
    with store.writing() as conn:
        d = describe(conn, portfolio_id, family, body)
        if d["why"]:
            raise _bad(f"“{family}” cannot be researched: {d['why']}", "reference_cannot_research")
        if conn.execute("SELECT 1 FROM literature_range WHERE portfolio_id = ? AND family_key = ? AND outcome = "
                        "'running'", (portfolio_id, family)).fetchone():
            raise _bad(f"“{family}” is being researched already: wait for that research to end.",
                       "reference_research_running")
        version = conn.execute("SELECT COALESCE(MAX(version), 0) + 1 FROM literature_range WHERE portfolio_id = ? "
                               "AND family_key = ?", (portfolio_id, family)).fetchone()[0]
        rid = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO literature_range (id, portfolio_id, family_key, version, state, fit, asked, outcome, run_id, "
            "created_at, created_by) VALUES (?, ?, ?, ?, 'replaced', ?, ?, 'running', ?, ?, ?)",
            (rid, portfolio_id, family, version, json.dumps(d["fit"], ensure_ascii=False),
             json.dumps(d["asked"], ensure_ascii=False), run_id, now_iso(), by))
    return {"id": rid, "family": family, "version": version, "asked": d["asked"]}


def book(research_id: str, row: dict) -> dict:
    """One request of a research, booked as the provider reports it: into its row and, in a run, the run's spend.
    The request's id makes a report seen twice one booking. Once the research has ended, its own total stands
    (:func:`finish_research`) and a late booking is kept on record without being added again."""
    cost = max(0.0, float(row.get("cost_usd") or 0))
    request_id = str(row.get("request_id") or "")[:80] or f"local-{uuid.uuid4()}"
    with store.writing() as conn:
        r = conn.execute("SELECT run_id, outcome FROM literature_range WHERE id = ?", (research_id,)).fetchone()
        if r is None:
            raise PrismError("No research with this id.", code="orchestration_not_found", status_code=404)
        inserted = conn.execute(
            "INSERT OR IGNORE INTO reference_ledger (request_id, research_id, run_id, model, cost_usd, prompt, "
            "cached, completion, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (request_id, research_id, r["run_id"], str(row.get("model") or "")[:200], cost, _count(row.get("prompt")),
             _count(row.get("cached")), _count(row.get("completion")), now_iso())).rowcount
        if inserted and cost and r["outcome"] == "running":
            conn.execute("UPDATE literature_range SET cost_usd = cost_usd + ? WHERE id = ?", (cost, research_id))
            if r["run_id"]:
                conn.execute("UPDATE run SET spent_usd = spent_usd + ? WHERE id = ?", (cost, r["run_id"]))
        spent = conn.execute("SELECT spent_usd FROM run WHERE id = ?", (r["run_id"],)).fetchone() if r["run_id"] \
            else None
    return {"booked": bool(inserted), "spent_usd": spent[0] if spent else None}


def _usd(value: object) -> float:
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value) \
        and value > 0 else 0.0


def _count(value: object) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


OUTCOMES = ("found", "none", "failed")


def finish_research(research_id: str, result: dict) -> dict:
    """What a research came to. Found, or nothing comparable published: it becomes the family's current range and
    the one before is replaced. Failed: the one before stays current. ``cost_usd`` is what the research spent by its
    own count: what its bookings miss (one that failed on the way) is added to it and, in a run, to the run's spend."""
    outcome = result.get("outcome")
    if outcome not in OUTCOMES:
        raise _bad(f"A research ends as one of: {', '.join(OUTCOMES)}.")
    studies = [s for s in result.get("studies") or [] if isinstance(s, dict)][:MAX_STUDIES]
    ranges = [_clean_range(r) for r in result.get("ranges") or [] if isinstance(r, dict)]
    ranges = [r for r in ranges if r]
    if outcome == "found" and not ranges:
        outcome = "none"
    with store.writing() as conn:
        row = conn.execute("SELECT * FROM literature_range WHERE id = ?", (research_id,)).fetchone()
        if row is None:
            raise PrismError("No research with this id.", code="orchestration_not_found", status_code=404)
        if row["outcome"] != "running":
            raise PrismError("This research has ended already.", code="reference_ended", status_code=409)
        extra = max(0.0, _usd(result.get("cost_usd")) - float(row["cost_usd"] or 0))
        if extra:
            conn.execute("UPDATE literature_range SET cost_usd = cost_usd + ? WHERE id = ?", (extra, research_id))
            if row["run_id"]:
                conn.execute("UPDATE run SET spent_usd = spent_usd + ? WHERE id = ?", (extra, row["run_id"]))
        if outcome != "failed":
            conn.execute("UPDATE literature_range SET state = 'replaced' WHERE portfolio_id = ? AND family_key = ? "
                         "AND state = 'current'", (row["portfolio_id"], row["family_key"]))
        conn.execute(
            "UPDATE literature_range SET outcome = ?, state = ?, studies = ?, ranges = ?, paragraph = ?, queries = ?, "
            "note = ?, model = ? WHERE id = ?",
            (outcome, "replaced" if outcome == "failed" else "current", json.dumps(studies, ensure_ascii=False),
             json.dumps(ranges, ensure_ascii=False), str(result.get("paragraph") or "")[:MAX_TEXT],
             json.dumps([str(q)[:300] for q in result.get("queries") or []][:50], ensure_ascii=False),
             str(result.get("note") or "")[:2000] or None, str(result.get("model") or "")[:200] or None,
             research_id))
        out = _range_row(conn.execute("SELECT * FROM literature_range WHERE id = ?", (research_id,)).fetchone())
    return out


def _clean_range(r: dict) -> dict | None:
    """A range as stored: ``low`` or ``high`` may be None — open on that side, when only studies with a wider boundary
    (upper bounds) or a narrower one (lower bounds) give it — never both. ``approx``: a bound went into it."""
    low, high, n = r.get("low"), r.get("high"), r.get("n")
    if low is None and high is None:
        return None
    if not all(v is None or (isinstance(v, int | float) and not isinstance(v, bool) and math.isfinite(v))
               for v in (low, high)):
        return None
    if not str(r.get("basis") or "").strip() or not isinstance(n, int) or isinstance(n, bool) or n < 1:
        return None
    if low is not None and high is not None and low > high:
        return None
    return {"basis": str(r["basis"]).strip()[:40], "low": None if low is None else float(low),
            "high": None if high is None else float(high), "n": n, "unit": str(r.get("unit") or "")[:60],
            "approx": r.get("approx") is True}


def fail_unfinished(conn: sqlite3.Connection) -> int:
    """After a restart: researches still marked running that nothing works on any more are failed; what they booked
    stays spent, and the family's earlier range stays current."""
    return conn.execute("UPDATE literature_range SET outcome = 'failed', note = 'The app was closed while it "
                        "researched.' WHERE outcome = 'running'").rowcount


# -- anchors -----------------------------------------------------------------------------------------------
def anchors(conn: sqlite3.Connection, portfolio_id: str) -> list[dict]:
    """Every anchor of the portfolio, each ``active`` or resting with the reason: its model is no longer accepted,
    was accepted again since it was made the anchor, or its product is in another family now."""
    out = []
    for r in conn.execute(
        "SELECT a.*, b.state AS binding_state, b.accepted_at AS now_accepted, b.database, p.family_key AS now_family, "
        "json_extract(rv.normalized, '$.name') AS name FROM anchor a LEFT JOIN binding b ON b.id = a.binding_id "
        "LEFT JOIN product p ON p.id = a.product_id LEFT JOIN product_revision rv ON rv.id = p.current_revision_id "
        "WHERE a.portfolio_id = ? ORDER BY a.set_at", (portfolio_id,)):
        rests = None
        if r["binding_state"] != "accepted":
            rests = "Its model is no longer accepted."
        elif r["now_accepted"] != r["accepted_at"]:
            rests = "Its model was accepted again since it was made the anchor: make it the anchor again."
        elif r["now_family"] != r["family_key"]:
            rests = "Its product is in another family now."
        out.append({"binding_id": r["binding_id"], "product_id": r["product_id"], "family": r["family_key"],
                    "accepted_at": r["accepted_at"], "tolerance": r["tolerance"], "model": r["database"],
                    "name": r["name"], "set_at": r["set_at"], "set_by": r["set_by"], "active": rests is None,
                    "rests": rests})
    return out


def set_anchor(binding_id: str, tolerance: float | None, by: str) -> dict:
    """Make an accepted model its family's anchor (again: the acceptance it stands on is the current one)."""
    if tolerance is not None and not 1 < tolerance <= MAX_TOLERANCE:
        raise _bad(f"The anchor's tolerance is a factor above 1 and at most {MAX_TOLERANCE:g}.")
    with store.writing() as conn:
        b = conn.execute("SELECT b.id, b.state, b.accepted_at, b.product_id, p.portfolio_id, p.family_key FROM "
                         "binding b JOIN product p ON p.id = b.product_id WHERE b.id = ?", (binding_id,)).fetchone()
        if b is None:
            raise PrismError("No such model in this workspace's portfolios.", code="orchestration_not_found",
                             status_code=404)
        if b["state"] != "accepted" or not b["accepted_at"]:
            raise PrismError("Only an accepted model can be its family's anchor: accept it first.",
                             code="anchor_not_accepted", status_code=409)
        if not b["family_key"]:
            raise PrismError("The product has no family, so its model can anchor none.", code="anchor_no_family",
                             status_code=409)
        conn.execute("INSERT OR REPLACE INTO anchor (binding_id, product_id, portfolio_id, family_key, accepted_at, "
                     "tolerance, set_at, set_by) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                     (binding_id, b["product_id"], b["portfolio_id"], b["family_key"], b["accepted_at"], tolerance,
                      now_iso(), by))
        return next(a for a in anchors(conn, b["portfolio_id"]) if a["binding_id"] == binding_id)


def clear_anchor(binding_id: str) -> dict:
    with store.writing() as conn:
        conn.execute("DELETE FROM anchor WHERE binding_id = ?", (binding_id,))
    return {"binding_id": binding_id, "anchor": None}


#: Deleting a portfolio: these go before its products and runs (portfolios.py).
DELETE_FIRST = (
    "DELETE FROM reference_ledger WHERE research_id IN (SELECT id FROM literature_range WHERE portfolio_id = ?)",
    "DELETE FROM literature_range WHERE portfolio_id = ?",
    "DELETE FROM anchor WHERE portfolio_id = ?",
    "DELETE FROM supplier_value WHERE product_id IN (SELECT id FROM product WHERE portfolio_id = ?)",
)
