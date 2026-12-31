"""What a person reviews after a batch run: every product's review priority with its reasons, and the review
queue built from them.

**Signals** are recorded when a model is published (bindings.py ``publish``): the main process measured them
on the model as it passed its gates — health counts, the review findings left open, its results, and each
assumption standing in the model with its input's share of the lead result. Its results go to
``idx_result`` under the published fingerprint; a row whose fingerprint is not the binding's is someone
else's (a namesake model) and never read as this model's.

**Scores** are computed when they are read (scoring.py): a model's own components from its signals and its
attempts, the comparing ones (outlier in the family, near-duplicate apart) from the other models of the
portfolio as they are now.

**The queue** (concept §9): the models given back to review without a run (returning.py), each to be looked at;
every red model (also the products the gates gave up on); confident but odd
(the worker's own score high, the priority too); every product with a supplier value and every model off a
reference (reference_check.py); a stratified sample of the rest — 5 % of each
family, at least one — drawn by a fixed hash over all published models of the family, accepted ones
included, so accepting a sampled model does not pull in another; with it the best seller of each family, where the list
gave sales figures (best_seller.py), told over all its published models for the same reason; green models the worker itself doubted;
products the worker deferred; and models that went stale. Decision needs and pilot releases are listed with it
(decisions.py, pilot_release.py).
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.engine.review_log import ReviewLogStore, grades_at
from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    best_seller,
    confidential,
    family_behind,
    pilot_marks,
    reference_check,
    references,
    scoring,
    setting_doubts,
    store,
)
from prism_lca.orchestration import profile as profiles
from prism_lca.orchestration.normalize import (
    CONTENT_TARGET,
    MEASURED_BASES,
    UNITS,
    unit_key,
    unit_kind,
)
from prism_lca.orchestration.portfolios import check_portfolio

#: Share of each family's yellow and green models in the sample, at least one.
SAMPLE_SHARE = 0.05
#: The worker's own score at or above this, with a priority at or above ODD_PRIORITY: confident but odd.
CONFIDENT = 80
ODD_PRIORITY = 50
#: A green model whose worker gave itself this or less goes into the sample.
DOUBTFUL = 40
#: Binding states that carry a published model (with results and signals).
PUBLISHED = ("needs_review", "accepted", "stale")
MAX_ITEMS = 200
MAX_TEXT = 300


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def method_key(method: Any) -> str:
    return json.dumps([str(p) for p in method] if isinstance(method, (list, tuple)) else [str(method)],
                      ensure_ascii=False)


# -- recorded at publication ---------------------------------------------------------------------------
def clean_signals(conn: sqlite3.Connection, raw: Any, binding_id: str | None = None) -> dict:
    """The signals as they are kept: known fields with their types, sizes bounded. Each assumption is checked
    against the records (it must be one of them) and marked ``sourced`` when it rests on a knowledge entry
    that is not an estimate — the half weight of the priority's A. One whose range was measured (``move``) keeps the
    range with it, for a person to read."""
    raw = raw if isinstance(raw, dict) else {}
    out: dict[str, Any] = {}
    h = raw.get("health") if isinstance(raw.get("health"), dict) else {}
    out["health"] = {"errors": int(_num(h.get("errors")) or 0), "warnings": int(_num(h.get("warnings")) or 0)}
    r = raw.get("review") if isinstance(raw.get("review"), dict) else {}
    out["review"] = {
        "findings": int(_num(r.get("findings")) or 0),
        "open": [_open_finding(f, f.get("grade")) for f in (r.get("open") or [])[:MAX_ITEMS] if isinstance(f, dict)],
    }
    ref = raw.get("reference") if isinstance(raw.get("reference"), dict) else {}
    out["reference"] = {"code": str(ref.get("code") or "")[:200], "amount": _num(ref.get("amount")),
                        "unit": str(ref.get("unit") or "")[:40], "name": str(ref.get("name") or "")[:MAX_TEXT]}
    out["results"] = [
        {"method": [str(p) for p in m["method"]][:6], "score": _num(m.get("score")), "unit": str(m.get("unit") or "")[:40]}
        for m in (raw.get("results") or [])[:MAX_ITEMS]
        if isinstance(m, dict) and isinstance(m.get("method"), list)
    ]
    out["lead"] = [str(p) for p in raw["lead"]][:6] if isinstance(raw.get("lead"), list) else None
    out["deviations"] = [str(d)[:MAX_TEXT] for d in (raw.get("deviations") or [])[:10] if str(d).strip()]
    assumptions = []
    for a in (raw.get("assumptions") or [])[:MAX_ITEMS]:
        if not isinstance(a, dict) or not a.get("id"):
            continue
        row = conn.execute("SELECT id, target, body FROM assumption WHERE id = ?", (str(a["id"]),)).fetchone()
        if row is None:
            continue
        target, body = _load(row["target"]) or {}, _load(row["body"]) or {}
        share, move = _num(a.get("share")), _num(a.get("move"))
        ranged = move is not None and _num(body.get("low")) is not None and _num(body.get("high")) is not None
        assumptions.append({
            "id": row["id"],
            "input": "|".join(str(target.get(k) or "") for k in ("kind", "code", "exchange", "name")),
            "share": share,
            "share_basis": str(a.get("share_basis") or "")[:40],
            "sourced": _sourced(conn, body.get("knowledge_id"), binding_id),
            **({"move": abs(move), "low": body["low"], "high": body["high"],
                "unit": str(body.get("unit") or "")[:40]} if ranged else {}),
        })
    out["assumptions"] = assumptions
    return out


def _open_finding(f: dict, grade: Any) -> dict:
    """An open finding as it is kept, with its grade (scoring.py ``GRADES``); the line that collects the doubts
    about the run's settings is a grade of its own, whatever group the reviewer put it in, and so is the finding
    the program appends about the literature range (main/ai/tools/groups/reviewRange.ts), which no group holds."""
    text = str(f.get("finding") or "")[:MAX_TEXT]
    if setting_doubts.is_settings_line(text):
        grade = "run_settings"
    elif text.startswith("Reference range:"):
        grade = "reference_range"
    return {"id": str(f.get("id") or "")[:40], "finding": text,
            "grade": grade if isinstance(grade, str) and grade in scoring.GRADES else None}


def _with_grades(entries: list[dict], hashes: dict[tuple[str, str], str]) -> None:
    """Open findings recorded without a grade get it from the review log, so models published earlier are scored
    like the others — only from the review that judged the published state and raised these findings."""
    old = [e for e in entries if any(isinstance(f, dict) and "grade" not in f
                                     for f in (e["signals"].get("review") or {}).get("open") or [])]
    if not old:
        return
    logs = ReviewLogStore().lists([e["model"] for e in old])
    for e in old:
        review = e["signals"]["review"]
        found = [f for f in review["open"] if isinstance(f, dict)]
        grades = grades_at(logs[e["model"]], hashes.get((e["model"], e["fingerprint"])) or "", found)
        review["open"] = [_open_finding(f, grades.get(f.get("id"))) for f in found]


def _sourced(conn: sqlite3.Connection, ref: Any, binding_id: str | None) -> bool:
    """Whether the entry an assumption rests on was, at the version this model used, more than an estimate:
    a value with its basis."""
    if not ref:
        return False
    kid = str(ref).split()[0].upper()
    used = conn.execute("SELECT version FROM knowledge_use WHERE knowledge_id = ? AND binding_id = ?",
                        (kid, binding_id)).fetchone() if binding_id else None
    if used is None:
        used = conn.execute("SELECT version FROM knowledge WHERE id = ?", (kid,)).fetchone()
    if used is None:
        return False
    row = conn.execute("SELECT body FROM knowledge_version WHERE knowledge_id = ? AND version = ?",
                       (kid, used["version"])).fetchone()
    body = (_load(row["body"]) if row else None) or {}
    return not body.get("estimated") and bool(str(body.get("basis") or "").strip())


def published_model_hash(rows: list, fingerprint: str | None) -> str | None:
    """The model hash a publication stored beside its results (:func:`store_results`), from a model's ``idx_result``
    rows — as they stand, or as a backup copied them: the hash of the model as it was published under
    ``fingerprint``, without the methods it was calculated with. None when no row of that publication carries one."""
    if not fingerprint:
        return None
    found = (dict(r) for r in rows)  # a backup taken before the column existed has rows without it
    return next((r["model_hash"] for r in found if not r.get("scenario") and r.get("model_hash")
                 and r.get("fingerprint") == fingerprint), None)


def store_results(conn: sqlite3.Connection, model: str, signals: dict, fingerprint: str | None,
                  model_hash: str | None = None) -> None:
    """The model's results as published replace its earlier ones (idx_result holds the current state).

    Each row also carries the model hash and its method's own hash, so a filter's ``result("…")`` can tell a
    result of the model and method as they are from one of an earlier state (model_index/fields.py)."""
    if not fingerprint:
        return
    from prism_lca.engine import model_fingerprint

    ref = signals.get("reference") or {}
    demand = json.dumps({"code": ref.get("code") or "", "amount": ref.get("amount")}, ensure_ascii=False)
    conn.execute("DELETE FROM idx_result WHERE model = ? AND scenario = ''", (model,))
    now = now_iso()
    for r in signals.get("results") or []:
        key = method_key(r["method"])
        try:
            method_hash = model_fingerprint.methods_digest([tuple(json.loads(key))])
        except Exception:  # noqa: BLE001 - a method that cannot be read leaves its result without a hash: unknown
            method_hash = None
        conn.execute(
            "INSERT OR REPLACE INTO idx_result (model, scenario, demand, method, score, unit, fingerprint, computed_at, "
            "model_hash, method_hash) VALUES (?, '', ?, ?, ?, ?, ?, ?, ?, ?)",
            (model, demand, key, r.get("score"), r.get("unit"), fingerprint, now, model_hash, method_hash),
        )


def results_of(conn: sqlite3.Connection, model: str, fingerprint: str | None) -> dict[str, dict]:
    """The model's results under exactly this fingerprint, by method key."""
    if not fingerprint:
        return {}
    rows = conn.execute("SELECT method, score, unit, demand FROM idx_result WHERE model = ? AND fingerprint = ? "
                        "AND scenario = ''", (model, fingerprint))
    return {r["method"]: {"score": r["score"], "unit": r["unit"], "demand": _load(r["demand"])} for r in rows}


# -- what each product stands at -----------------------------------------------------------------------
_PRODUCTS = (
    "SELECT p.id, p.external_key, p.family_key, p.near_duplicate_of, p.current_revision_id, "
    f"json_extract(rv.normalized, '$.name') AS name, {family_behind.BEHIND} AS family_behind FROM product p "
    "LEFT JOIN product_revision rv ON rv.id = p.current_revision_id WHERE p.portfolio_id = ?"
)


def quantities_in(data: dict | None) -> dict[str, Any]:
    """The product's net mass (kg), volume (l), area (m²) and length (m), as far as its data gave them, keyed by
    their base unit, its gross mass (``gross_kg``) and its declared count (``count``: value and unit). Results
    are put per the first of the measured ones (normalize.py ``MEASURED_BASES``), else per counted unit, never
    per gross mass: that holds the packaging too.

    A count kept in a unit that is a measured one by now ("5 Liter", imported before the word was read) is that
    quantity here too, so the product compares the same before its next import as after it."""
    out: dict[str, Any] = {}
    for field, base in (*MEASURED_BASES, ("mass_gross", "kg")):
        q = (data or {}).get(field)
        if isinstance(q, dict) and _num(q.get("value")) and q.get("unit") == base:
            out["gross_kg" if field == "mass_gross" else base] = float(q["value"])
    count = (data or {}).get("count")
    if isinstance(count, dict) and _num(count.get("value")) and isinstance(count.get("unit"), str) \
            and count["unit"]:
        kind = unit_kind(count["unit"])
        if kind:
            base = dict(MEASURED_BASES)[CONTENT_TARGET[kind]]
            out.setdefault(base, float(count["value"]) * UNITS[kind][unit_key(count["unit"])])
            return out
        out["count"] = {"value": float(count["value"]), "unit": count["unit"]}
    return out


class _Portfolio:
    """What the products of one portfolio stand at, read in a few queries over the whole portfolio rather than
    several per product: the live bindings, each product's latest task, the published attempts' finish, the
    attempt facts of the tasks that published, their chats, the products' quantities and the models' results.
    A portfolio of thousands of products is read at every queue, score table and results export. With ``only``, just
    these products are read."""

    def __init__(self, conn: sqlite3.Connection, portfolio_id: str, only: set[str] | None = None) -> None:
        mine, some = "SELECT id FROM product WHERE portfolio_id = ?", ""
        args = [portfolio_id]
        if only is not None:
            some = " AND product_id IN (SELECT value FROM json_each(?))"
            args.append(json.dumps(sorted(only)))
        self.bindings = {b["product_id"]: b for b in conn.execute(
            f"SELECT * FROM binding WHERE state != 'deleted' AND product_id IN ({mine}){some}", args)}
        self.latest_tasks = {t["product_id"]: t for t in conn.execute(
            "SELECT * FROM (SELECT t.*, r.title AS run_title, ROW_NUMBER() OVER (PARTITION BY t.product_id "
            "ORDER BY r.created_at DESC, t.updated_at DESC) AS rn FROM task t JOIN run r ON r.id = t.run_id "
            f"WHERE r.portfolio_id = ?{some}) WHERE rn = 1", args)}
        published = [b for b in self.bindings.values() if b["state"] in PUBLISHED and b["signals"]]
        self._finishes = dict(self._many(conn, "SELECT id, finish FROM attempt WHERE id IN ({})",
                                         [b["attempt_id"] for b in published if b["attempt_id"]]))
        self._facts: dict[str, tuple[int, bool]] = {}
        for a in self._many(conn, "SELECT task_id, outcome, gate_report FROM attempt WHERE task_id IN ({})",
                            [b["task_id"] for b in published if b["task_id"]]):
            rounds, capped = self._facts.get(a["task_id"], (0, False))
            report = _load(a["gate_report"])
            self._facts[a["task_id"]] = (rounds + (isinstance(report, dict) and report.get("passed") is False),
                                         capped or a["outcome"] == "cost")
        self.chats = dict(self._many(conn, "SELECT id, chat_id FROM task WHERE id IN ({})",
                                     [b["task_id"] for b in published if b["task_id"]]))
        # From every task of the model, not only the one that published: a later run may have finished it. One
        # discarded since the model was last accepted counts; the latest wins.
        self._discarded: dict[str, dict] = {}
        since = {b["id"]: b["accepted_at"] or "" for b in published}
        for binding_id, plan in self._many(conn, "SELECT binding_id, plan FROM task WHERE binding_id IN ({})",
                                           list(since)):
            d = ((_load(plan) or {}).get("start") or {}).get("discarded")
            if d and str(d.get("at") or "") > since[binding_id] and str(d.get("at") or "") >= str(
                    (self._discarded.get(binding_id) or {}).get("at") or ""):
                self._discarded[binding_id] = d
        self._revisions = dict(self._many(conn, "SELECT id, normalized FROM product_revision WHERE id IN ({})",
                                          [b["product_revision_id"] for b in published]))
        self._results: dict[tuple[str, str], dict[str, dict]] = {}
        #: The model hash each publication stored beside its results, by model and fingerprint.
        self.model_hashes: dict[tuple[str, str], str] = {}
        for r in self._many(conn, "SELECT model, fingerprint, method, score, unit, demand, model_hash FROM idx_result "
                                  "WHERE scenario = '' AND model IN ({})", [b["database"] for b in published]):
            self._results.setdefault((r["model"], r["fingerprint"]), {})[r["method"]] = {
                "score": r["score"], "unit": r["unit"], "demand": _load(r["demand"])}
            if r["model_hash"]:
                self.model_hashes[(r["model"], r["fingerprint"])] = r["model_hash"]
        deferred = [t["id"] for t in self.latest_tasks.values()
                    if t["state"] == "finished" and t["result"] == "deferred"]
        self._last_finishes = {r["task_id"]: r["finish"] for r in self._many(
            conn, "SELECT a.task_id, a.finish FROM attempt a WHERE a.task_id IN ({}) AND a.n = "
                  "(SELECT MAX(n) FROM attempt b WHERE b.task_id = a.task_id)", deferred)}

    @staticmethod
    def _many(conn: sqlite3.Connection, sql: str, keys: list) -> list[sqlite3.Row]:
        """``sql`` with its ``IN ({})`` over the keys, in parts SQLite's variable limit allows."""
        keys = list(dict.fromkeys(k for k in keys if k is not None))
        rows: list[sqlite3.Row] = []
        for i in range(0, len(keys), 500):
            part = keys[i:i + 500]
            rows.extend(conn.execute(sql.format(",".join("?" * len(part))), part).fetchall())
        return rows

    def finish(self, attempt_id: str | None) -> dict:
        return (_load(self._finishes.get(attempt_id)) if attempt_id else None) or {}

    def last_finish(self, task_id: str) -> dict:
        return _load(self._last_finishes.get(task_id)) or {}

    def attempt_facts(self, task_id: str | None) -> tuple[int, bool]:
        """Failed gate rounds and whether the cost cap stopped an attempt, for the task that published."""
        rounds, capped = self._facts.get(task_id, (0, False)) if task_id else (0, False)
        return int(rounds), bool(capped)

    def discarded(self, binding_id: str) -> dict | None:
        """The record of the copy the model's worker discarded since it was last accepted, if one did
        (precedents.py)."""
        return self._discarded.get(binding_id)

    def quantities(self, revision_id: str | None) -> dict[str, Any]:
        """The quantities of a product revision, as :func:`quantities_in` reads them."""
        return quantities_in(_load(self._revisions.get(revision_id)) if revision_id else None)

    def results(self, model: str, fingerprint: str | None) -> dict[str, dict]:
        """The model's results under exactly this fingerprint, by method key (like :func:`results_of`)."""
        return dict(self._results.get((model, fingerprint), {})) if fingerprint else {}


def quantity_of(quantities: dict[str, Any]) -> dict | None:
    """The quantity a result is put per: the mass, without one the volume, then the area, then the length, without
    any of them the declared count."""
    for _, unit in MEASURED_BASES:
        if unit in quantities:
            return {"value": quantities[unit], "unit": unit}
    count = quantities.get("count")
    return {"value": count["value"], "unit": count["unit"], "kind": "count"} if count else None


def _measured_only(quantities: dict[str, Any]) -> dict | None:
    """The area or length the product data give, for M's reason, when they give neither mass nor volume."""
    unit = next((u for u in ("m²", "m") if u in quantities), None)
    return {"value": quantities[unit], "unit": unit} if unit else None


def _lead_method(profile_body: dict, entries: list[dict]) -> list[str] | None:
    ticked = [list(m) for m in profile_body.get("methods") or [] if m]
    if ticked:
        return [str(p) for p in ticked[0]]
    counts: dict[str, int] = {}
    for e in entries:
        lead = (e.get("signals") or {}).get("lead")
        if lead:
            counts[method_key(lead)] = counts.get(method_key(lead), 0) + 1
    return json.loads(max(counts, key=lambda k: counts[k])) if counts else None


def _settings(conn: sqlite3.Connection, portfolio_id: str) -> tuple[dict, dict]:
    """The portfolio's profile as it stands now, and its review settings."""
    profile = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                           (portfolio_id,)).fetchone()
    settings = conn.execute("SELECT review_settings FROM portfolio WHERE id = ?", (portfolio_id,)).fetchone()
    return ((_load(profile["body"]) if profile else None) or {},
            (_load(settings["review_settings"]) if settings else None) or {})


def evaluate(conn: sqlite3.Connection, portfolio_id: str) -> dict:
    """Every product of the portfolio with what a person reviews of it: published models with their priority,
    products the gates gave up on, deferred ones, and each checked against its reference values — plus the lead
    method, the thresholds used and what the references say of whole families."""
    body, settings = _settings(conn, portfolio_id)
    limits = scoring.thresholds(settings)
    known = _Portfolio(conn, portfolio_id)
    entries = _entries(conn, portfolio_id, known)
    _with_statements(conn, [e for e in entries if e["kind"] == "published"])
    _with_grades([e for e in entries if e["kind"] == "published"], known.model_hashes)
    lead = _lead_method(body, [e for e in entries if e["kind"] == "published"])
    _per_quantity_all(entries, lead)
    refs = reference_check.gather(conn, portfolio_id, body, entries, method_key(lead) if lead else None, settings)
    _score_all(entries, refs, limits)
    return {"entries": entries, "lead": lead, "thresholds": limits, "settings": settings, "refs": refs,
            "family_hints": reference_check.family_hints(entries, refs)}


def far_off_references(conn: sqlite3.Connection, portfolio_id: str, product_ids: list[str]) -> dict[str, str]:
    """Of these products' published models, those whose result is far off a reference value, with which one
    (reference_check.py ``far_off``). Reads only them and the anchor models they are measured against: a run asks each
    time it takes a product."""
    anchors = {a["product_id"] for a in references.anchors(conn, portfolio_id) if a["active"]}
    if not product_ids or not (anchors or references.supplier_values(conn, portfolio_id)
                               or references.current_ranges(conn, portfolio_id)):
        return {}
    body, settings = _settings(conn, portfolio_id)
    only = set(product_ids) | anchors
    entries = _entries(conn, portfolio_id, _Portfolio(conn, portfolio_id, only), only)
    lead = _lead_method(body, [e for e in entries if e["kind"] == "published"])
    _per_quantity_all(entries, lead)
    refs = reference_check.gather(conn, portfolio_id, body, entries, method_key(lead) if lead else None, settings)
    out = {}
    for e in entries:
        if e["product_id"] in product_ids and e["kind"] == "published":
            reference_check.check(e, refs)
            if why := reference_check.far_off(e["reference_check"]):
                out[e["product_id"]] = why
    return out


def _entries(conn: sqlite3.Connection, portfolio_id: str, known: _Portfolio,
             only: set[str] | None = None) -> list[dict]:
    """Every product of the portfolio (with ``only``: these) with what its latest state gives a person to review."""
    entries: list[dict] = []
    some, args = "", [portfolio_id]
    if only is not None:
        some = " AND p.id IN (SELECT value FROM json_each(?))"
        args.append(json.dumps(sorted(only)))
    for p in conn.execute(_PRODUCTS + some, args).fetchall():
        e: dict[str, Any] = {
            "product_id": p["id"], "key": p["external_key"], "name": p["name"], "family": p["family_key"],
            "near_duplicate_of": p["near_duplicate_of"], "kind": None,
            "family_behind": bool(p["family_behind"]),
        }
        binding = known.bindings.get(p["id"])
        task = known.latest_tasks.get(p["id"])
        if binding is not None:
            e.update(binding_id=binding["id"], model=binding["database"], state=binding["state"],
                     stale_reason=binding["stale_reason"], accepted_at=binding["accepted_at"],
                     after_build=_load(binding["after_build"]))
        if binding is not None and binding["state"] in PUBLISHED and binding["signals"]:
            finish = known.finish(binding["attempt_id"])
            rounds, capped = known.attempt_facts(binding["task_id"])
            e.update(kind="published", signals=_load(binding["signals"]) or {}, gate_rounds=rounds, capped=capped,
                     discarded_copy=known.discarded(binding["id"]),
                     self_score=finish.get("self_score"), self_reason=finish.get("self_reason"),
                     summary=finish.get("summary"), chat_id=known.chats.get(binding["task_id"]),
                     task_id=binding["task_id"], fingerprint=binding["fingerprint"],
                     quantities=known.quantities(binding["product_revision_id"]),
                     results=known.results(binding["database"], binding["fingerprint"]))
        elif task is not None and task["state"] in ("needs_attention", "failed"):
            e.update(kind="attention", task_id=task["id"], chat_id=task["chat_id"], note=task["note"],
                     task_state=task["state"], run_title=task["run_title"])
        elif task is not None and task["state"] == "finished" and task["result"] == "deferred":
            finish = known.last_finish(task["id"])
            e.update(kind="deferred", task_id=task["id"], chat_id=task["chat_id"], summary=finish.get("summary"),
                     self_score=finish.get("self_score"), self_reason=finish.get("self_reason"))
        entries.append(e)
    for e in entries:
        if "quantities" in e:
            e["quantity"] = quantity_of(e["quantities"])
    return entries


def _with_statements(conn: sqlite3.Connection, entries: list[dict]) -> None:
    """Each assumption in these entries' signals with what it assumes, read from its record: the reason that counts
    them lists them too. The signals keep only what the priority weighs."""
    assumptions = [a for e in entries for a in (e.get("signals") or {}).get("assumptions") or [] if isinstance(a, dict)]
    said = dict(_Portfolio._many(conn, "SELECT id, statement FROM assumption WHERE id IN ({})",
                                 [a.get("id") for a in assumptions]))
    for a in assumptions:
        if said.get(a.get("id")):
            a["statement"] = said[a["id"]]


def _per_quantity_all(entries: list[dict], lead: list[str] | None) -> None:
    """Each published model's lead result, and that result per kg, l, m², m or counted unit."""
    lead_key = method_key(lead) if lead else None
    for e in entries:
        if e["kind"] != "published":
            continue
        result = (e.get("results") or {}).get(lead_key) if lead_key else None
        e["lead_result"] = result
        per, basis = scoring.per_quantity(result.get("score") if result else None, e.get("quantity"),
                                          (e.get("signals") or {}).get("reference"))
        e["per_quantity"] = {"value": per, "basis": basis} if per is not None else None


def _score_all(entries: list[dict], refs: dict, limits: dict) -> None:
    published = [e for e in entries if e["kind"] == "published"]
    # Family medians per basis (kg, l, m², m or a counted unit, the latter without case), over the models that have one.
    family_values: dict[tuple, list[float]] = {}
    for e in published:
        if e["per_quantity"] and e["family"]:
            key = (e["family"], scoring.basis_key(e["per_quantity"]["basis"]))
            family_values.setdefault(key, []).append(e["per_quantity"]["value"])
    by_product = {e["product_id"]: e for e in entries}
    partners: dict[str, set[str]] = {}
    for e in entries:
        if e["near_duplicate_of"] and e["near_duplicate_of"] in by_product:
            partners.setdefault(e["product_id"], set()).add(e["near_duplicate_of"])
            partners.setdefault(e["near_duplicate_of"], set()).add(e["product_id"])
    for e in published:
        s = e["signals"]
        quantities = e.get("quantities") or {}
        lines = [
            scoring.health_points(s),
            scoring.review_points(s),
            scoring.assumption_points(s.get("assumptions") or []),
            scoring.quantity_points("kg" in quantities or "l" in quantities, bool(quantities.get("gross_kg")),
                                    quantities.get("count"), _measured_only(quantities)),
            scoring.deviation_points(s),
            scoring.run_points(e["gate_rounds"], e["capped"], e.get("discarded_copy")),
        ]
        pq = e["per_quantity"]
        outlier = None
        if pq and e["family"]:
            values = family_values.get((e["family"], scoring.basis_key(pq["basis"])), [])
            outlier = scoring.outlier_points(pq["value"], scoring.median(values), len(values), pq["basis"])
        reference, bonus = reference_check.check(e, refs)
        lines.extend(scoring.once(outlier, reference))
        for pid in sorted(partners.get(e["product_id"], ())):
            other = by_product[pid]
            opq = other.get("per_quantity") if other["kind"] == "published" else None
            if pq and opq and scoring.basis_key(opq["basis"]) == scoring.basis_key(pq["basis"]) \
                    and scoring.packed_alike(quantities, other.get("quantities") or {}):
                line = scoring.near_duplicate_points(pq["value"], opq["value"], other["name"] or other["key"],
                                                     pq["basis"])
                if line:
                    lines.append(line)
                    break
        e.update(scoring.score(lines, gate_failed=False, limits=limits, bonus=bonus,
                               blocking=scoring.blocking_open(s),
                               at_least_yellow=bool(e.get("discarded_copy"))))
    for e in entries:
        if e["kind"] == "attention":
            scored = scoring.score([], gate_failed=True, limits=limits)
            if e.get("note"):
                scored["reasons"].append({"signal": "note", "points": 0, "detail": e["note"]})
            e.update(scored)
        if e["kind"] != "published":
            reference_check.check(e, refs)


# -- the queue -----------------------------------------------------------------------------------------
def _item(e: dict) -> dict:
    keys = ("product_id", "key", "name", "family", "binding_id", "model", "state", "kind", "priority", "light",
            "reasons", "self_score", "self_reason", "summary", "stale_reason", "chat_id", "task_id", "note",
            "lead_result", "per_quantity", "reference_check", "accepted_at", "task_state", "run_title",
            "after_build", "family_behind", "pilot")
    return {k: e.get(k) for k in keys}


def _rank(e: dict) -> str:
    return hashlib.sha256(f"{e['product_id']}".encode()).hexdigest()


#: Items per group in one answer of the queue; ``counts`` always counts them all.
GROUP_PAGE = 50
GROUPS = ("back", "red", "odd", "references", "sample", "yellow", "deferred", "stale")


def queue(portfolio_id: str, *, group: str | None = None, offset: int = 0, limit: int = GROUP_PAGE) -> dict:
    """The review queue, each group cut to ``limit`` items; with ``group``, only that group's items from
    ``offset`` (the next page a person asked for) — the order is the same in every answer."""
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found",
                             status_code=404)
        check_portfolio(conn, portfolio_id)
        ev = evaluate(conn, portfolio_id)
        decisions = _decision_groups(conn, portfolio_id)
        pilots = _pilot_runs(conn, portfolio_id)
        sellers = _best_sellers(conn, portfolio_id, ev["entries"])
        marks = pilot_marks.of_portfolio(conn, portfolio_id)
    entries = ev["entries"]
    for e in entries:
        e["pilot"] = marks.get(e["product_id"])
    # Models given back to review without a run (returning.py) wait in a group of their own, each to be looked at:
    # in no other group, and never among the green ones "accept all green" takes.
    everything = [e for e in entries if e["kind"] == "published" and e.get("state") == "needs_review"]
    back = sorted((e for e in everything if e.get("after_build")), key=lambda e: -(e.get("priority") or 0))
    waiting = [e for e in everything if not e.get("after_build")]
    red = [e for e in entries if e["kind"] == "attention"] + [e for e in waiting if e["light"] == "red"]
    for e in red:
        e["confident_but_odd"] = (e.get("self_score") or 0) >= CONFIDENT and e["kind"] == "published"
    red.sort(key=lambda e: (not e.get("confident_but_odd"), -(e.get("priority") or 0)))
    odd = [e for e in waiting if e["light"] != "red" and (e.get("self_score") or 0) >= CONFIDENT
           and (e.get("priority") or 0) >= ODD_PRIORITY]
    odd.sort(key=lambda e: -(e.get("priority") or 0))
    off = [e for e in entries if _off_reference(e)]
    off.sort(key=_reference_order)
    shown = {e["product_id"] for e in back + red + odd + off}
    sample: list[dict] = []
    families: dict[str | None, list[dict]] = {}
    for e in entries:
        if e["kind"] == "published" and e.get("state") in ("needs_review", "accepted") and e["light"] != "red":
            families.setdefault(e["family"], []).append(e)
    for members in families.values():
        n = max(1, math.ceil(SAMPLE_SHARE * len(members)))
        for e in sorted(members, key=_rank)[:n]:
            if e.get("state") == "needs_review" and e["product_id"] not in shown:
                e["sampled"] = "best_seller" if e["product_id"] in sellers else "drawn"
                sample.append(e)
                shown.add(e["product_id"])
    for e in waiting:
        if e["product_id"] in sellers and e["product_id"] not in shown:
            e["sampled"] = "best_seller"
            sample.append(e)
            shown.add(e["product_id"])
    for e in waiting:
        if e["light"] == "green" and e.get("self_score") is not None and e["self_score"] <= DOUBTFUL \
                and e["product_id"] not in shown:
            e["sampled"] = "doubted"
            sample.append(e)
            shown.add(e["product_id"])
    # Every other yellow model waiting, so none is out of sight: weightiest first.
    yellow = sorted((e for e in waiting if e["light"] == "yellow" and e["product_id"] not in shown),
                    key=lambda e: -(e.get("priority") or 0))
    deferred = [e for e in entries if e["kind"] == "deferred"]
    stale = [e for e in entries if e["kind"] == "published" and e.get("state") == "stale"]
    groups = {
        "back": [_item(e) for e in back],
        "red": [_item(e) | {"confident_but_odd": e.get("confident_but_odd", False)} for e in red],
        "odd": [_item(e) for e in odd],
        "references": [_item(e) for e in off],
        "sample": [_item(e) | {"sampled": e.get("sampled")} for e in sample],
        "yellow": [_item(e) for e in yellow],
        "deferred": [_item(e) for e in deferred],
        "stale": [_item(e) for e in stale],
    }
    green = [e["binding_id"] for e in waiting if e["light"] == "green"]
    counts = {k: len(v) for k, v in groups.items()} | {"decisions": len(decisions), "pilots": len(pilots),
                                                       "waiting": len(everything), "green": len(green)}
    pages = {k: v[offset:offset + limit] if k == group else ([] if group else v[:limit]) for k, v in groups.items()}
    return {
        "thresholds": ev["thresholds"], "lead": ev["lead"], "groups": pages, "decisions": decisions,
        "pilots": pilots, "green_waiting": green, "counts": counts, "offset": offset if group else 0,
    }


def _best_sellers(conn: sqlite3.Connection, portfolio_id: str, entries: list[dict]) -> set[str]:
    """The best-selling product of each family among all its published models, accepted, red and outdated ones too: once
    it is accepted, no runner-up takes its place in the sample. Only their ids leave here, never a figure."""
    figures = confidential.sales(conn, portfolio_id)
    if not figures:
        return set()
    profile = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                           (portfolio_id,)).fetchone()
    by = best_seller.figure_of(_load(profile["body"]) if profile else None)
    families: dict[str, list[dict]] = {}
    for e in sorted(entries, key=_rank):
        if e["kind"] == "published" and e["family"]:
            families.setdefault(e["family"], []).append(e)
    found = (best_seller.best(members, figures, by, "product_id") for members in families.values())
    return {f[0]["product_id"] for f in found if f}


def _off_reference(e: dict) -> bool:
    """In the group "Off a reference": a product with a supplier value, or a model a reference counts against."""
    checks = e.get("reference_check") or {}
    return "supplier" in checks or any(c.get("points") for c in checks.values())


def _reference_order(e: dict) -> tuple:
    checks = (e.get("reference_check") or {}).values()
    state = min(({"off": 0, "no_result": 1, "not_comparable": 1, "other_boundary": 2, "within": 3,
                  "not_built": 4}.get(c.get("state"), 5) for c in checks), default=5)
    return -max((c.get("points") or 0 for c in checks), default=0), state, -(e.get("priority") or 0)


def scores(portfolio_id: str, ids: list[str] | None = None) -> dict:
    """Each product's priority, light and the worker's own score, for the product table and panel; with its
    model, state, supplier value and reference checks, and the indicators a supplier value can be given for. With ``ids``, only those
    products' — the page on screen; the scoring itself still sees the whole portfolio (family medians)."""
    with store.reading() as conn:
        if conn is None:
            return {"scores": {}, "methods": []}
        check_portfolio(conn, portfolio_id)
        ev = evaluate(conn, portfolio_id)
        profile = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                               (portfolio_id,)).fetchone()
    # What the run computes: the ticked indicators, or with none ticked every one of the chosen family.
    computed = profiles.indicators((_load(profile["body"]) if profile else None) or {})
    out = {}
    wanted = set(ids) if ids is not None else None
    for e in ev["entries"]:
        if wanted is not None and e["product_id"] not in wanted:
            continue
        supplier = ev["refs"]["supplier"].get(e["product_id"])
        if e["kind"] in ("published", "attention") or supplier:
            out[e["product_id"]] = {"priority": e.get("priority"), "light": e.get("light"),
                                    "self_score": e.get("self_score"), "reasons": e.get("reasons") or [],
                                    "lead_result": e.get("lead_result"), "per_quantity": e.get("per_quantity"),
                                    "binding_id": e.get("binding_id"), "state": e.get("state"),
                                    "after_build": e.get("after_build"),
                                    "supplier": supplier, "reference_check": e.get("reference_check")}
    methods = computed or ([ev["lead"]] if ev["lead"] else [])
    return {"scores": out, "thresholds": ev["thresholds"], "lead": ev["lead"], "methods": methods}


def _pilot_runs(conn: sqlite3.Connection, portfolio_id: str) -> list[dict]:
    from prism_lca.orchestration import pilot_release

    out = []
    for r in conn.execute("SELECT id, title, updated_at FROM run WHERE portfolio_id = ? AND state = 'interrupted' "
                          "AND phase = 'pilots' ORDER BY created_at", (portfolio_id,)):
        if pilot_release.waiting_for_release(conn, r["id"]):
            out.append({"run_id": r["id"], "title": r["title"], "updated_at": r["updated_at"]})
    return out


def _decision_groups(conn: sqlite3.Connection, portfolio_id: str) -> list[dict]:
    from prism_lca.orchestration import decisions

    return decisions.open_groups(conn, portfolio_id)
