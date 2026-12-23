"""The pre-check of a knowledge re-check: before its start, a model reads each target's finished model against the
knowledge entries open for it and says which would change it. Advice for the person who starts the re-check: by itself
it leaves no target out, lets no entry count as seen and touches no model.

Responsible for four things; the request itself is the main process's (precheck.ts):

- **The dossier** of a target (:func:`dossier`): what the judgement needs and the worker's briefing does not hold —
  the product data, every process with its exchanges (dataset, amount, formula, tags, comment) and the parameters. The
  assumptions that stand are in it as the blocks the workers wrote into those comments (worker_notes.py). Read
  under one hold with the model's hash, so it describes one state. A model too large for :data:`MAX_CHARS` is cut and
  says so: an entry nobody could compare in full is "unclear".
- **The verdicts** (:func:`save`), kept per model and entry with the state they were given for: the entry's version,
  the model's hash, the product's current data and the family. Another state, and the verdict no longer shows
  (:data:`HOLDS`); asked again, only what has no verdict is sent.
- **Leaving out** (:func:`leave_out`): on a person's word, the targets with nothing to change get no worker. Until the
  start that is a mark on the target, taken back as easily; the start (:func:`settle`) records their entries as seen by
  the pre-check, which holds for exactly that state (knowledge_seen.py).
- **The journal** (:func:`book`): one row per provider request, booked as it is reported.
"""
from __future__ import annotations

import json
import math
import sqlite3
import uuid
from typing import Any

from prism_lca.engine import reservation
from prism_lca.engine._store import now_iso
from prism_lca.engine.bootstrap import get_bd
from prism_lca.errors import PrismError
from prism_lca.orchestration import store
from prism_lca.orchestration.knowledge_seen import PRECHECK
from prism_lca.orchestration.model_index import index

RESULTS = ("needs_work", "satisfied", "not_applicable", "unclear")
#: The verdicts that say the entry would change nothing in this model.
NOTHING = ("satisfied", "not_applicable")
#: The model's part of a dossier at most, about 30,000 tokens; a finished product model takes a tenth of it.
MAX_CHARS = 120_000
MAX_REASON = 600

#: A verdict ``v`` still holds for target ``wt``: the dry run read the model it was given for, and product ``p`` has
#: the data — its current ones, which the re-check's worker gets, not those the model was built from — and the family
#: it had then.
HOLDS = ("v.fingerprint = wt.fingerprint AND v.product_revision_id = p.current_revision_id "
         "AND v.family_key IS p.family_key")


def _load(text: str | None) -> Any:
    try:
        return json.loads(text) if text else None
    except ValueError:
        return None


def _order(conn: sqlite3.Connection | None, order_id: str) -> sqlite3.Row:
    row = None if conn is None else conn.execute("SELECT * FROM work_order WHERE id = ?", (order_id,)).fetchone()
    if row is None:
        raise PrismError("No such work order.", code="orchestration_not_found", status_code=404)
    if row["origin"] != "knowledge":
        raise PrismError("Only a check against newer knowledge has a pre-check.", code="invalid_value",
                         status_code=409)
    return row


def _draft(row: sqlite3.Row) -> None:
    if row["state"] != "draft":
        raise PrismError("This check has started already: its workers answer each entry now.",
                         code="work_order_started", status_code=409)


def verdicts(conn: sqlite3.Connection, order_id: str) -> dict[str, list[dict]]:
    """Per product of the order, the verdicts that hold for its target's entries as the dry run found them."""
    out: dict[str, dict[tuple[str, int], dict]] = {}
    for r in conn.execute(
            "SELECT wt.product_id, v.* FROM work_target wt JOIN binding b ON b.id = wt.binding_id "
            f"JOIN product p ON p.id = wt.product_id JOIN knowledge_precheck v ON v.binding_id = b.id AND {HOLDS} "
            "WHERE wt.work_order_id = ?", (order_id,)):
        out.setdefault(r["product_id"], {})[(r["knowledge_id"], r["version"])] = {
            "id": r["knowledge_id"], "version": r["version"], "result": r["result"], "reason": r["reason"],
            "model": r["model"], "at": r["at"]}
    held = {}
    for r in conn.execute("SELECT product_id, entries FROM work_target WHERE work_order_id = ?", (order_id,)):
        mine = out.get(r["product_id"], {})
        held[r["product_id"]] = [mine[k] for e in _load(r["entries"]) or []
                                 if (k := (e.get("id"), e.get("version"))) in mine]
    return held


def standing(entries: list[dict] | None, given: list[dict]) -> str | None:
    """What a target's verdicts come to: ``nothing`` (every entry judged to change nothing), ``work`` (every entry
    judged, one of them not so), None while an entry has no verdict or there is none."""
    if not entries or len(given) < len(entries):
        return None
    return "nothing" if all(v["result"] in NOTHING for v in given) else "work"


def is_left_out(target: sqlite3.Row) -> bool:
    return (_load(target["choice"]) or {}).get("kind") == PRECHECK


def _nothing(conn: sqlite3.Connection, order_id: str) -> set[str]:
    """The products whose target could be left out: every entry judged to change nothing, no other answer given, and
    no newer product data waiting — a worker brings the model up to those, whatever the entries say."""
    given = verdicts(conn, order_id)
    return {t["product_id"] for t in conn.execute(
        "SELECT wt.product_id, wt.entries, wt.choice FROM work_target wt JOIN binding b ON b.id = wt.binding_id "
        "JOIN product p ON p.id = wt.product_id WHERE wt.work_order_id = ? AND wt.verdict = 'ambiguous' "
        "AND b.product_revision_id = p.current_revision_id", (order_id,))
        if (not t["choice"] or is_left_out(t))
        and standing(_load(t["entries"]), given.get(t["product_id"], [])) == "nothing"}


def left_out(conn: sqlite3.Connection, order_id: str) -> set[str]:
    """The products a person left out on the pre-check's word."""
    return {t["product_id"] for t in conn.execute(
        "SELECT product_id, choice FROM work_target WHERE work_order_id = ? AND choice IS NOT NULL", (order_id,))
        if is_left_out(t)}


def summary(conn: sqlite3.Connection, order_id: str) -> dict:
    """How far the pre-check of an order is: its targets by what the verdicts come to, those still to ask, how many
    a person left out and how many more could be, and what its requests have cost."""
    given = verdicts(conn, order_id)
    counts = {"nothing": 0, "work": 0, "open": 0}
    for t in conn.execute("SELECT product_id, entries FROM work_target WHERE work_order_id = ? AND "
                          "verdict = 'ambiguous'", (order_id,)):
        if entries := _load(t["entries"]):
            counts[standing(entries, given.get(t["product_id"], [])) or "open"] += 1
    spent = conn.execute("SELECT COALESCE(SUM(cost_usd), 0) FROM precheck_ledger WHERE work_order_id = ?",
                         (order_id,)).fetchone()[0]
    out = left_out(conn, order_id)
    return {**counts, "left_out": len(out), "can_leave_out": len(_nothing(conn, order_id) - out), "spent_usd": spent}


def waiting(order_id: str) -> dict:
    """The targets of a draft the pre-check would ask about: those with an entry that has no verdict yet."""
    with store.reading() as conn:
        order = _order(conn, order_id)
        _draft(order)
        given = verdicts(conn, order_id)
        out = []
        for t in conn.execute("SELECT product_id, entries FROM work_target WHERE work_order_id = ? AND "
                              "verdict = 'ambiguous' ORDER BY sort", (order_id,)):
            entries = _load(t["entries"]) or []
            if entries and standing(entries, given[t["product_id"]]) is None:
                out.append(t["product_id"])
    return {"portfolio_id": order["portfolio_id"], "products": out}


# -- leaving targets out ---------------------------------------------------------------------------------
_MARK = json.dumps({"kind": PRECHECK})


def leave_out(order_id: str, out: bool, product_id: str | None = None) -> None:
    """Leave the draft's targets with nothing to change out of the check, or take that back (``out`` False): all of
    them, or one product's. A mark on the target; nothing counts as seen before the start."""
    with store.writing() as conn:
        _draft(_order(conn, order_id))
        products = _nothing(conn, order_id) if out else left_out(conn, order_id)
        if product_id is not None:
            if out and product_id not in products:
                raise PrismError("The pre-check does not say that nothing is to change in this model as it is now.",
                                 code="invalid_value", status_code=409)
            products &= {product_id}
        _mark(conn, order_id, products, _MARK if out else None)


def _mark(conn: sqlite3.Connection, order_id: str, products: set[str], mark: str | None) -> None:
    conn.executemany("UPDATE work_target SET choice = ? WHERE work_order_id = ? AND product_id = ?",
                     [(mark, order_id, p) for p in products])


def keep_left_out(conn: sqlite3.Connection, order_id: str, before: set[str]) -> None:
    """After a new dry run: what was left out ``before`` stays so where the verdicts still say nothing is to change."""
    if before:
        _mark(conn, order_id, before & _nothing(conn, order_id), _MARK)


def settle(conn: sqlite3.Connection, order_id: str) -> None:
    """At the start, in its transaction, after the entries were frozen: the entries of the targets left out count as
    seen by the pre-check. Refused when one of them is in another state than the verdicts were given for, or has other
    entries open: nobody judged those."""
    out = left_out(conn, order_id)
    # A target with nothing open any more ends unchanged by itself.
    moved = out - _nothing(conn, order_id) - {t["product_id"] for t in conn.execute(
        "SELECT product_id FROM work_target WHERE work_order_id = ? AND entries = '[]'", (order_id,))}
    if moved:
        raise PrismError(f"{len(moved)} model(s) left out by the pre-check, or the entries open for them, changed since "
                         "the dry run.", code="dry_run_outdated", status_code=409, hint="Dry run again, then start.")
    given = verdicts(conn, order_id)
    for t in conn.execute("SELECT wt.product_id, wt.binding_id, wt.fingerprint, p.current_revision_id, p.family_key "
                          "FROM work_target wt JOIN product p ON p.id = wt.product_id WHERE wt.work_order_id = ?",
                          (order_id,)).fetchall():
        if t["product_id"] in out:
            conn.executemany(
                "INSERT OR REPLACE INTO knowledge_seen (binding_id, knowledge_id, version, how, reason, "
                "product_revision_id, family_key, fingerprint, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                [(t["binding_id"], v["id"], v["version"], PRECHECK, v["reason"], t["current_revision_id"],
                  t["family_key"], t["fingerprint"], now_iso()) for v in given[t["product_id"]]])


# -- the dossier ----------------------------------------------------------------------------------------
def _model_of(database: str) -> dict:
    """The model as data: parameters and processes with their exchanges, tags included."""
    from prism_lca.engine import params
    from prism_lca.engine.tags import TagStore

    bd = get_bd()
    if database not in bd.databases:
        raise PrismError(f"The model “{database}” is not in this workspace.", code="model_missing", status_code=404)
    tags = TagStore().load_map()

    def tagged(code: str) -> list[str]:
        return [f"{t.get('dimension')}: {t.get('value')}" for t in tags.get(f"{database}/{code}", [])]

    processes = []
    for act in bd.Database(database):
        exchanges = []
        for ex in act.exchanges():
            source, uid = ex.input, ex.get("prism_uid")
            exchanges.append({
                "type": ex.get("type"), "amount": ex.get("amount"), "unit": source.get("unit"),
                "formula": ex.get("formula"), "name": source.get("name"),
                "product": source.get("reference product"), "location": source.get("location"),
                "code": None if source.key[0] == database else source.key[1],
                "tags": tagged(TagStore.exchange_code(act.key[1], uid)) if uid else [],
                "comment": ex.get("comment")})
        processes.append({"name": act.get("name"), "unit": act.get("unit"), "product": act.get("reference product"),
                          "location": act.get("location"), "comment": act.get("comment"), "tags": tagged(act.key[1]),
                          "exchanges": exchanges})
    processes.sort(key=lambda p: str(p["name"] or ""))
    parameters = [{k: p.get(k) for k in ("name", "amount", "unit", "formula", "description")}
                  for p in params.list_params(database)]
    return {"parameters": parameters, "processes": processes}


def _fit(model: dict) -> bool:
    """Cut the model's part to :data:`MAX_CHARS`, process by process from the end; whether anything was cut."""
    size = len(json.dumps({k: v for k, v in model.items() if k != "processes"}, ensure_ascii=False))
    kept = []
    for p in model["processes"]:
        size += len(json.dumps(p, ensure_ascii=False))
        if size > MAX_CHARS:
            break
        kept.append(p)
    cut = len(kept) < len(model["processes"])
    model["processes"] = kept
    return cut


def _fingerprint(model: str) -> str | None:
    index.refresh([model])
    with store.reading() as conn:
        row = conn.execute("SELECT fingerprint FROM idx_model WHERE model = ? AND stale = 0", (model,)).fetchone()
    return row["fingerprint"] if row else None


def dossier(order_id: str, product_id: str) -> dict:
    """What the model that judges a target reads: its product, its model, and the entries without a verdict; with it the
    state it shows (``fingerprint``, ``revision``, ``family``), which goes back with the verdicts. Refused when the
    model is not the one the dry run read."""
    with store.reading() as conn:
        _draft(_order(conn, order_id))
        t = conn.execute("SELECT wt.*, pr.id AS revision, pr.normalized, p.family_key FROM work_target wt "
                         "JOIN product p ON p.id = wt.product_id JOIN product_revision pr ON "
                         "pr.id = p.current_revision_id WHERE wt.work_order_id = ? AND wt.product_id = ? AND "
                         "wt.verdict = 'ambiguous'", (order_id, product_id)).fetchone()
        if t is None:
            raise PrismError("This product is no target of the check.", code="orchestration_not_found",
                             status_code=404)
        done = {(v["id"], v["version"]) for v in verdicts(conn, order_id).get(product_id, [])}
    entries = [e for e in _load(t["entries"]) or [] if (e.get("id"), e.get("version")) not in done]
    # Under one hold: a scenario or a sensitivity run lends the model other values while it calculates.
    with reservation.still():
        fingerprint = _fingerprint(t["model"])
        model = _model_of(t["model"])
    if fingerprint is None or fingerprint != t["fingerprint"]:
        raise PrismError(f"The model “{t['model']}” changed since the dry run.", code="dry_run_outdated",
                         status_code=409, hint="Dry run again, then pre-check.")
    cut = _fit(model)
    return {"product_id": product_id, "fingerprint": fingerprint, "revision": t["revision"], "family": t["family_key"],
            "model": t["model"], "product": _load(t["normalized"]) or {}, **model, "cut": cut, "entries": entries}


# -- the verdicts and the journal -----------------------------------------------------------------------
def save(order_id: str, product_id: str, shown: dict, answers: list[dict], *, model: str, cut: bool) -> dict:
    """Keep the verdicts for a target, as given for the state its dossier ``shown`` had (``fingerprint``, ``revision``,
    ``family``); refused when the target is in another by now, or its verdicts would pass for that one's. Only answers to entries the target
    holds, at their version, count, the first for each; an entry without one is ``unclear``. On a dossier that was
    ``cut``, an answer that nothing changes is ``unclear`` too: what was cut may say otherwise."""
    given: dict[tuple[Any, Any], dict] = {}
    for a in answers:
        given.setdefault((str(a.get("id") or "").upper(), a.get("version")), a)
    with store.writing() as conn:
        _draft(_order(conn, order_id))
        t = conn.execute("SELECT wt.binding_id, wt.fingerprint, wt.entries, p.current_revision_id, p.family_key FROM "
                         "work_target wt JOIN product p ON p.id = wt.product_id "
                         "WHERE wt.work_order_id = ? AND wt.product_id = ? AND wt.verdict = 'ambiguous'",
                         (order_id, product_id)).fetchone()
        state = (shown.get("fingerprint"), shown.get("revision"), shown.get("family"))
        if t is None or (t["fingerprint"], t["current_revision_id"], t["family_key"]) != state:
            raise PrismError("The model or its product changed while it was pre-checked.", code="dry_run_outdated",
                             status_code=409, hint="Dry run again, then pre-check.")
        done = {(v["id"], v["version"]) for v in verdicts(conn, order_id).get(product_id, [])}
        rows = []
        for e in _load(t["entries"]) or []:
            key = (e.get("id"), e.get("version"))
            if key in done:
                continue
            a = given.get(key) or {}
            result, reason = a.get("result"), str(a.get("reason") or "").strip()
            if result not in RESULTS:
                result, reason = "unclear", "The model gave no answer to this entry."
            elif cut and result in NOTHING:
                result, reason = "unclear", f"The model was too large to compare in full. {reason}"
            rows.append((t["binding_id"], *key, result, reason[:MAX_REASON] or None, model[:200], *state, now_iso()))
        conn.executemany(
            "INSERT OR REPLACE INTO knowledge_precheck (binding_id, knowledge_id, version, result, reason, model, "
            "fingerprint, product_revision_id, family_key, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    return {"saved": len(rows)}


def _count(value: Any) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) and value > 0 else 0


def book(order_id: str, row: dict) -> dict:
    """One provider request of an order's pre-check; its id makes a report seen twice one row."""
    cost = float(row.get("cost_usd") or 0)
    with store.writing() as conn:
        order = _order(conn, order_id)
        inserted = conn.execute(
            "INSERT OR IGNORE INTO precheck_ledger (request_id, work_order_id, portfolio_id, model, cost_usd, prompt, "
            "cached, completion, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (str(row.get("request_id") or "")[:80] or f"local-{uuid.uuid4()}", order_id, order["portfolio_id"],
             str(row.get("model") or "")[:200], cost if math.isfinite(cost) and cost > 0 else 0.0,
             _count(row.get("prompt")), _count(row.get("cached")), _count(row.get("completion")), now_iso())).rowcount
    return {"booked": bool(inserted)}


#: Run for a portfolio before its bindings and work orders go (portfolios.py).
DELETE_FIRST = (
    "DELETE FROM knowledge_precheck WHERE binding_id IN (SELECT b.id FROM binding b JOIN product p ON "
    "p.id = b.product_id WHERE p.portfolio_id = ?)",
    "DELETE FROM precheck_ledger WHERE portfolio_id = ?",
)
