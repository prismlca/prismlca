"""Work orders: one change carried out on many models — the selection, the plan, the dry run, the start.

A work order is a draft until it starts: a filter that selects products (selection.py), what should change in
words (``intent``) and as typed steps (work_plan.py), and the dry run that turned the plan into exact operations
per target model (dry_run.py) and stored them in ``work_target``. **Start** freezes exactly those targets and
creates one run of kind ``maintenance`` with a task per target; from then on the run machinery carries it (pause,
stop, the board, the reservation). A target the dry run found ambiguous waits for a person's answer — an option,
the AI worker, or skip — and the answered ones start as a follow-up run of the same order.

Start refuses when the dry run is not of the selection and plan as they are now, or when a target model changed
since (its model hash is not the one the dry run read): the operations were materialized against that state, and
"dry run again" is the only honest answer.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    dry_run,
    family_behind,
    knowledge_precheck,
    knowledge_recheck,
    order_knowledge,
    selection,
    storage,
    store,
)
from prism_lca.orchestration import work_plan as wp
from prism_lca.orchestration.model_index import index
from prism_lca.orchestration.portfolios import check_portfolio
from prism_lca.orchestration.runs import FINAL, event

ORIGINS = ("user", "resync", "knowledge")
#: What a target's task starts as, by the dry run's verdict (and the answer, for an ambiguous one).
_STRATEGY = {"would_change": "apply_plan", "unchanged": "apply_plan"}


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _order(conn: sqlite3.Connection, order_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM work_order WHERE id = ?", (order_id,)).fetchone() if conn else None
    if row is None:
        raise PrismError("That work order no longer exists.", code="work_order_missing", status_code=404)
    return row


def _draft(row: sqlite3.Row) -> None:
    if row["state"] != "draft":
        raise PrismError("This work order has started; it is no longer changed.", code="work_order_started",
                         status_code=409, hint="Create a new work order for another change.")


# -- the draft ------------------------------------------------------------------------------------------
def create(portfolio_id: str, title: str, *, selection_text: str = "", intent: str = "", plan: Any = None,
           origin: str = "user", detail: dict | None = None) -> dict:
    if plan is not None:
        wp.parse(plan)
    with store.writing() as conn:
        order_id = insert(conn, portfolio_id, title, selection_text=selection_text, intent=intent, plan=plan,
                           origin=origin, detail=detail)
    return get(order_id)


def insert(conn: sqlite3.Connection, portfolio_id: str, title: str, *, selection_text: str, intent: str,
           plan: Any, origin: str, detail: dict | None, ambiguous: str = "decide") -> str:
    """A new draft, written in the caller's transaction; its id."""
    if origin not in ORIGINS:
        raise ValueError(origin)
    now, order_id = now_iso(), f"wo-{uuid.uuid4()}"
    portfolio = check_portfolio(conn, portfolio_id)
    conn.execute(
        "INSERT INTO work_order (id, portfolio_id, title, origin, state, selection, intent, plan, dry_run, ambiguous, "
        "created_at, updated_at) VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?, ?)",
        (order_id, portfolio_id, (title.strip() or f"Work order in {portfolio['name']}")[:200], origin,
         selection_text, intent, _dump(plan) if plan is not None else None,
         _dump({"origin_detail": detail}) if detail else None, ambiguous, now, now),
    )
    return order_id


def update(order_id: str, *, title: str | None = None, selection_text: str | None = None, intent: str | None = None,
           plan: Any = None, ambiguous: str | None = None, clear_plan: bool = False) -> dict:
    """Change a draft; ``clear_plan`` takes its plan away (the change then goes to the AI worker in words)."""
    if plan is not None:
        wp.parse(plan)
    with store.writing() as conn:
        row = _order(conn, order_id)
        _draft(row)
        fields: dict[str, Any] = {}
        if row["origin"] == "knowledge" and (plan is not None or clear_plan or ambiguous not in (None, "agent")):
            raise PrismError("A knowledge re-check has no plan: every target goes to the AI worker, which checks the "
                             "model against its open entries.", code="invalid_value", status_code=409)
        if title is not None:
            fields["title"] = title.strip()[:200] or row["title"]
        if selection_text is not None:
            fields["selection"] = selection_text
        if intent is not None:
            fields["intent"] = intent
        if plan is not None:
            fields["plan"] = _dump(plan)
        elif clear_plan:
            fields["plan"] = None
        if ambiguous is not None:
            if ambiguous not in ("decide", "agent"):
                raise PrismError("ambiguous is decide or agent.", code="invalid_value", status_code=400)
            fields["ambiguous"] = ambiguous
        if fields:
            sets = ", ".join(f"{k} = ?" for k in fields)
            conn.execute(f"UPDATE work_order SET {sets}, updated_at = ? WHERE id = ?",
                         (*fields.values(), now_iso(), order_id))
    return get(order_id)


def cancel(order_id: str) -> dict:
    with store.writing() as conn:
        _draft(_order(conn, order_id))
        conn.execute("UPDATE work_order SET state = 'cancelled', updated_at = ? WHERE id = ?", (now_iso(), order_id))
    return get(order_id)


# -- reading --------------------------------------------------------------------------------------------
_TARGETS = """
    SELECT wt.*, COALESCE(json_extract(pr.normalized, '$.name'), p.external_key) AS product_name,
           t.id AS task_id, t.state AS task_state, t.outcome AS task_outcome, t.strategy AS task_strategy,
           t.result AS task_result, t.note AS task_note, t.report AS task_report,
           bk.id AS backup_id, bk.restored_at AS restored_at, bk.freed_at AS backup_freed_at,
           CASE WHEN wt.entries IS NOT NULL THEN (SELECT a.finish FROM attempt a WHERE a.task_id = t.id
             AND a.finish_status IS NOT NULL ORDER BY a.n DESC LIMIT 1) END AS task_finish
    FROM work_target wt JOIN product p ON p.id = wt.product_id
    LEFT JOIN product_revision pr ON pr.id = p.current_revision_id
    LEFT JOIN task t ON t.run_id = wt.run_id AND t.product_id = wt.product_id
    LEFT JOIN backup bk ON bk.task_id = t.id AND bk.kind = 'before_task'
    WHERE wt.work_order_id = ? ORDER BY wt.sort
"""


def _target(r: sqlite3.Row, prechecks: dict[str, list[dict]] | None = None) -> dict:
    task = None
    if r["task_id"]:
        task = {"id": r["task_id"], "state": r["task_state"], "strategy": r["task_strategy"],
                "outcome": _outcome(r), "note": r["task_note"], "report": _load(r["task_report"])}
    return {
        "product_id": r["product_id"], "product_name": r["product_name"], "binding_id": r["binding_id"],
        "model": r["model"], "verdict": r["verdict"], "ops": _load(r["ops"]) or [], "detail": _load(r["detail"]),
        "question": _load(r["question"]), "choice": _load(r["choice"]), "run_id": r["run_id"], "task": task,
        "entries": _load(r["entries"]),
        # A knowledge re-check: what a pre-check said of its entries (knowledge_precheck.py), for this state.
        "precheck": (prechecks or {}).get(r["product_id"]) or None,
        # A knowledge re-check: the worker's answer per entry, from its last finish.
        "answers": (_load(r["task_finish"]) or {}).get("knowledge") if r["task_finish"] else None,
        "backup": {"id": r["backup_id"], "restored_at": r["restored_at"], "freed_at": r["backup_freed_at"]}
        if r["backup_id"] else None,
    }


#: Targets in one answer; a work order over a thousand products is read page by page.
TARGET_PAGE = 100


def _outcome(r: sqlite3.Row) -> str | None:
    from prism_lca.orchestration import maintenance

    return maintenance.outcome_for(r["task_state"], r["task_result"], r["task_outcome"], r["task_strategy"]) \
        if r["task_id"] else None


def _all_targets(conn: sqlite3.Connection, order_id: str) -> list[sqlite3.Row]:
    return conn.execute(_TARGETS, (order_id,)).fetchall()


def get(order_id: str) -> dict:
    """The order with complete counts and its first page of targets (:func:`targets` reads the others)."""
    with store.reading() as conn:
        row = _order(conn, order_id)
        rows = _all_targets(conn, order_id)
        runs = [dict(r) for r in conn.execute(
            "SELECT id, state, created_at FROM run WHERE work_order_id = ? ORDER BY created_at", (order_id,))]
        knowledge = row["origin"] == "knowledge"
        changes = order_knowledge.changes(conn, order_id)
        prechecks = knowledge_precheck.verdicts(conn, order_id) if knowledge else {}
        precheck = knowledge_precheck.summary(conn, order_id) if knowledge else None
        # Before it starts, a family can still be corrected: its AI workers are briefed with the family of that moment.
        behind = family_behind.count_to_update(conn, row["portfolio_id"]) \
            if row["origin"] == "resync" and row["state"] == "draft" else 0
    dry = _load(row["dry_run"]) or {}
    outcomes = [_outcome(r) for r in rows]
    return {
        "id": row["id"], "portfolio_id": row["portfolio_id"], "title": row["title"], "origin": row["origin"],
        "state": row["state"], "selection": row["selection"], "intent": row["intent"], "plan": _load(row["plan"]),
        "ambiguous": row["ambiguous"], "dry_run": dry, "dry_run_current": _current(row, dry),
        "run_id": row["run_id"], "runs": runs, "targets": [_target(r, prechecks) for r in rows[:TARGET_PAGE]],
        "targets_total": len(rows), "counts": _counts(rows, outcomes),
        "answered_waiting": sum(1 for r, o in zip(rows, outcomes, strict=True) if r["choice"] and o == "needs_decision"),
        "family_behind": behind, "knowledge_changes": changes, "precheck": precheck, "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def targets(order_id: str, *, verdict: str | None = None, outcome: str | None = None, q: str | None = None,
            precheck: str | None = None, offset: int = 0, limit: int = TARGET_PAGE) -> dict:
    """One page of the order's targets, optionally only one verdict, one outcome, names containing ``q``, or what a
    pre-check's verdicts come to (``nothing`` or ``work``, knowledge_precheck.standing);
    ``total`` counts every target the filter keeps."""
    with store.reading() as conn:
        row = _order(conn, order_id)
        rows = _all_targets(conn, order_id)
        prechecks = knowledge_precheck.verdicts(conn, order_id) if row["origin"] == "knowledge" else {}
    needle = (q or "").strip().casefold()
    kept = [r for r in rows
            if (verdict is None or r["verdict"] == verdict) and (outcome is None or _outcome(r) == outcome)
            and (precheck is None or precheck == knowledge_precheck.standing(_load(r["entries"]),
                                                                             prechecks.get(r["product_id"]) or []))
            and (not needle or needle in (r["product_name"] or "").casefold() or needle in (r["model"] or "").casefold())]
    return {"targets": [_target(r, prechecks) for r in kept[offset:offset + limit]], "total": len(kept), "offset": offset,
            "limit": limit}


def _counts(rows: list[sqlite3.Row], outcomes: list[str | None]) -> dict:
    out: dict[str, dict[str, int]] = {"verdict": {}, "outcome": {}}
    for r, outcome in zip(rows, outcomes, strict=True):
        out["verdict"][r["verdict"]] = out["verdict"].get(r["verdict"], 0) + 1
        if outcome:
            out["outcome"][outcome] = out["outcome"].get(outcome, 0) + 1
    return out


def listing(portfolio_id: str) -> list[dict]:
    with store.reading() as conn:
        if conn is None:
            return []
        check_portfolio(conn, portfolio_id)
        rows = conn.execute(
            "SELECT o.id, o.title, o.origin, o.state, o.run_id, o.created_at, o.updated_at, "
            "(SELECT COUNT(*) FROM work_target wt WHERE wt.work_order_id = o.id) AS targets, "
            "(SELECT r.state FROM run r WHERE r.id = o.run_id) AS run_state "
            "FROM work_order o WHERE o.portfolio_id = ? AND o.state != 'cancelled' ORDER BY o.created_at DESC",
            (portfolio_id,)).fetchall()
    return [dict(r) for r in rows]


# -- the dry run ----------------------------------------------------------------------------------------
def _plan_text(row: sqlite3.Row) -> str | None:
    """The plan as one text; "" for an order without one whose targets all go to the AI worker — an update of
    product data, or a change described in words and handed to the worker."""
    if not row["plan"]:
        return "" if row["origin"] in ("resync", "knowledge") or (row["intent"].strip() and row["ambiguous"] == "agent") \
            else None
    try:
        return wp.canonical(wp.parse(_load(row["plan"])))
    except PrismError:
        return None


def _current(row: sqlite3.Row, dry: dict) -> bool:
    """Whether the stored dry run was made for the selection and plan as they are now."""
    plan = _plan_text(row)
    return bool(dry.get("at")) and plan is not None and dry.get("selection") == row["selection"] \
        and dry.get("plan") == plan


#: The question an update of product data asks of each target: there is no plan, the AI worker reads the change.
RESYNC_QUESTION = {"inputs": [], "why": "The product data changed since the model was built; the AI worker "
                                        "updates the model to it.", "options": []}
#: The same for a change described in words only.
WORDS_QUESTION = {"inputs": [], "why": "There is no plan; the AI worker makes the change as described.", "options": []}


def _background(conn: sqlite3.Connection, portfolio_id: str) -> str | None:
    profile = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                           (portfolio_id,)).fetchone()
    body = _load(profile["body"]) if profile else {}
    return ((body or {}).get("background") or {}).get("database") or None


def _bindings(conn: sqlite3.Connection, product_ids: list[str]) -> dict[str, sqlite3.Row]:
    out = {}
    for i in range(0, len(product_ids), 500):
        part = product_ids[i:i + 500]
        for b in conn.execute(f"SELECT * FROM binding WHERE product_id IN ({','.join('?' * len(part))}) "
                              "AND state != 'deleted'", part):
            out[b["product_id"]] = b
    return out


def _materialize_one(conn: sqlite3.Connection, model: str, plan: wp.Plan, background: str | None,
                     forced: dict | None = None) -> tuple[str | None, dict]:
    im = conn.execute("SELECT fingerprint, stale FROM idx_model WHERE model = ?", (model,)).fetchone()
    if im is None or im["stale"]:
        return None, {"verdict": "not_ready", "ops": [], "question": None,
                      "detail": [{"note": "the model could not be read, so nothing is known about it"}]}
    return im["fingerprint"], dry_run.materialize(conn, model, plan, background=background, forced=forced)


#: Targets materialized under one hold of the store: between batches the workers and the board get their turn.
_DRY_BATCH = 50


def _dry_target(conn: sqlite3.Connection, row: sqlite3.Row, plan: wp.Plan | None, background: str | None,
                b: sqlite3.Row | None) -> tuple[str | None, dict]:
    if b is None:
        return None, {"verdict": "not_ready", "ops": [], "question": None,
                      "detail": [{"note": "the product has no model yet"}]}
    if plan is None:
        im = conn.execute("SELECT fingerprint FROM idx_model WHERE model = ? AND stale = 0",
                          (b["database"],)).fetchone()
        if row["origin"] == "knowledge":
            return knowledge_recheck.dry(conn, b, im["fingerprint"] if im else None)
        why = RESYNC_QUESTION if row["origin"] == "resync" else WORDS_QUESTION
        return (im["fingerprint"] if im else None,
                {"verdict": "ambiguous" if im else "not_ready", "ops": [], "detail": [],
                 "question": why if im else None})
    return _materialize_one(conn, b["database"], plan, background)


def run_dry(order_id: str) -> dict:
    """Select the targets, bring their index up to date, and materialize the plan for each; replaces the order's
    earlier dry run. Writes no model.

    Each model is compared with its index once — the selection's comparison counts for the targets — and the
    plan is materialized in batches, so a thousand targets never hold the store for the whole dry run. The
    targets are written in one short write at the end, which refuses if the order changed meanwhile."""
    with store.reading() as conn:
        row = _order(conn, order_id)
        _draft(row)
    if _plan_text(row) is None:
        raise PrismError("Write the plan first: what should change in every target model — or describe the change "
                         "and hand every target to the AI worker.", code="plan_invalid", status_code=400,
                         hint="To hand them over, set Ambiguous targets to “go to the AI worker”.")
    plan = wp.parse(_load(row["plan"])) if row["plan"] else None
    began = now_iso()
    picked = selection.select(row["portfolio_id"], row["selection"])
    with store.reading() as conn:
        bound = _bindings(conn, picked["ids"])
        background = _background(conn, row["portfolio_id"])
    index.refresh([b["database"] for b in bound.values()], checked_since=began)
    counts: dict[str, int] = {}
    rows: list[tuple] = []
    for i in range(0, len(picked["ids"]), _DRY_BATCH):
        with store.reading() as conn:
            for sort, pid in enumerate(picked["ids"][i:i + _DRY_BATCH], start=i):
                b = bound.get(pid)
                fingerprint, out = _dry_target(conn, row, plan, background, b)
                counts[out["verdict"]] = counts.get(out["verdict"], 0) + 1
                rows.append((order_id, pid, b["id"] if b else None, b["database"] if b else None, fingerprint,
                             out["verdict"], _dump(out["ops"]), _dump(out["detail"]),
                             _dump(out["question"]) if out["question"] else None,
                             _dump(out["entries"]) if out.get("entries") is not None else None, sort))
    with store.writing() as conn:
        now = _order(conn, order_id)
        _draft(now)
        if (now["selection"], now["plan"], now["intent"], now["ambiguous"]) != \
                (row["selection"], row["plan"], row["intent"], row["ambiguous"]):
            raise PrismError("The work order changed during its dry run.", code="dry_run_outdated", status_code=409,
                             hint="Dry run again.")
        left_out = knowledge_precheck.left_out(conn, order_id)
        conn.execute("DELETE FROM work_target WHERE work_order_id = ? AND run_id IS NULL", (order_id,))
        conn.executemany(
            "INSERT INTO work_target (work_order_id, product_id, binding_id, model, fingerprint, verdict, ops, "
            "detail, question, entries, sort) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
        knowledge_precheck.keep_left_out(conn, order_id, left_out)
        dry = {"at": now_iso(), "selection": row["selection"], "plan": wp.canonical(plan) if plan else "",
               "counts": counts,
               "unknown": len(picked["unknown"]), "no": picked["counts"]["no"]}
        conn.execute("UPDATE work_order SET dry_run = ? WHERE id = ?", (_dump(dry), order_id))
    return get(order_id)


def answer(order_id: str, product_id: str, choice: dict) -> dict:
    """A person's answer for an ambiguous target: ``{"kind": "option", "database", "code"}`` (that dataset for its
    ambiguous inputs — materialized again at once), ``{"kind": "agent"}`` or ``{"kind": "skip"}``."""
    kind = choice.get("kind")
    if kind not in ("option", "agent", "skip"):
        raise PrismError("The answer is an option, agent or skip.", code="invalid_value", status_code=400)
    with store.reading() as conn:
        order = _order(conn, order_id)
        t = conn.execute("SELECT * FROM work_target WHERE work_order_id = ? AND product_id = ?",
                         (order_id, product_id)).fetchone()
    if t is None or t["verdict"] != "ambiguous":
        raise PrismError("Only an ambiguous target takes an answer.", code="invalid_value", status_code=409)
    forced = None
    if kind == "option":
        if not choice.get("database") or not choice.get("code"):
            raise PrismError("An option names its database and code.", code="invalid_value", status_code=400)
        question = _load(t["question"]) or {}
        forced = {dry_run.choice_key(i["step"], i["process"], i["uid"]):
                  {"database": choice["database"], "code": choice["code"]}
                  for i in question.get("inputs", []) if i.get("uid")}
        index.refresh([t["model"]])
    with store.writing() as conn:
        updates: dict[str, Any] = {"choice": _dump(choice)}
        if kind == "option":
            plan = wp.parse(_load(order["plan"]))
            fingerprint, out = _materialize_one(conn, t["model"], plan, _background(conn, order["portfolio_id"]),
                                                forced)
            if out["verdict"] == "ambiguous":
                raise PrismError("That choice still leaves the target ambiguous: " + "; ".join(
                    i["why"] for i in out["question"]["inputs"])[:400], code="invalid_value", status_code=409)
            updates.update(fingerprint=fingerprint, ops=_dump(out["ops"]), detail=_dump(out["detail"]))
        sets = ", ".join(f"{k} = ?" for k in updates)
        conn.execute(f"UPDATE work_target SET {sets} WHERE work_order_id = ? AND product_id = ?",
                     (*updates.values(), order_id, product_id))
    return get(order_id)


# -- starting -------------------------------------------------------------------------------------------
def _plan_task(t: sqlite3.Row, mode: str) -> tuple[str | None, str | None, str | None]:
    """(strategy, outcome, note) of a target's task: a strategy for one that is worked, an outcome for one that
    ends at once."""
    choice = _load(t["choice"]) or {}
    if t["verdict"] in _STRATEGY:
        return _STRATEGY[t["verdict"]], None, None
    if t["verdict"] == "ambiguous":
        if choice.get("kind") == "option":
            return "apply_plan", None, None
        if choice.get("kind") == "agent" or (not choice and mode == "agent"):
            return "agent", None, None
        if choice.get("kind") == "skip":
            return None, "skipped", "Skipped by a person's answer."
        if knowledge_precheck.is_left_out(t):
            return None, "skipped", "Left out: the pre-check found nothing to change."
        return None, "needs_decision", "Ambiguous: " + "; ".join(
            i.get("why", "") for i in (_load(t["question"]) or {}).get("inputs", []))[:1500]
    if t["verdict"] == "no_match":  # checked, and the plan has nothing to do here: the model is as it should be
        return None, "unchanged", "Nothing in the model matched the plan."
    return None, "skipped", "; ".join(d.get("note", "") for d in (_load(t["detail"]) or []) if d.get("note"))[:1500]


def _held(conn: sqlite3.Connection, product_id: str, run_id: str | None = None) -> bool:
    """Whether a run that has not ended, other than ``run_id``, still holds the product: its target is skipped."""
    return conn.execute(
        "SELECT 1 FROM task k JOIN run r ON r.id = k.run_id WHERE k.product_id = ? AND k.run_id IS NOT ? "
        f"AND r.state IN ('running','interrupted') AND k.state NOT IN ({','.join('?' * len(FINAL))})",
        (product_id, run_id, *FINAL)).fetchone() is not None


def _create_run(conn: sqlite3.Connection, order: sqlite3.Row, targets: list[sqlite3.Row], settings: dict,
                title: str, shown: tuple[int, int | None] | None) -> str:
    """The order's run over ``targets``. ``shown``: how many targets go to an AI worker and how many the run takes in
    all, by what the person was shown before the start (``start_preview``). When more would go now — a run that held
    a product ended in between — nothing is written and the start is refused: no target costs money it was not shown
    to cost, and the run has no more workers sharing the AI worker's requests than were shown."""
    profile = conn.execute("SELECT id FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                           (order["portfolio_id"],)).fetchone()
    if profile is None:
        raise PrismError("This portfolio has no processing profile yet. Save one on the Profile tab first.",
                         code="run_no_profile", status_code=409)
    rules = conn.execute("SELECT id FROM rule_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                         (order["portfolio_id"],)).fetchone()
    run_id, now = str(uuid.uuid4()), now_iso()
    conn.execute(
        "INSERT INTO run (id, portfolio_id, title, state, profile_revision_id, rule_revision_id, settings, kind, "
        "work_order_id, created_at, updated_at) VALUES (?, ?, ?, 'running', ?, ?, ?, 'maintenance', ?, ?, ?)",
        (run_id, order["portfolio_id"], title[:200], profile["id"], rules["id"] if rules else None, _dump(settings),
         order["id"], now, now),
    )
    queued = agents = 0
    # A knowledge re-check hands each worker the entries open for its model now; what is written later stays open.
    frozen = knowledge_recheck.freeze(conn, order, targets) if order["origin"] == "knowledge" else None
    if frozen is not None:
        knowledge_precheck.settle(conn, order["id"])
    for t in targets:
        product = conn.execute("SELECT current_revision_id FROM product WHERE id = ?", (t["product_id"],)).fetchone()
        strategy, outcome, note = _plan_task(t, order["ambiguous"])
        if strategy and _held(conn, t["product_id"], run_id):
            strategy, outcome, note = None, "skipped", "Another run that has not ended holds this product."
        if frozen is not None and (outcome == "unchanged" or (
                (strategy or knowledge_precheck.is_left_out(t)) and not frozen.get(t["product_id"]))):
            strategy, outcome, note = None, "unchanged", "No knowledge entry is open for this model."
        state = "queued" if strategy else "finished"
        conn.execute(
            "INSERT INTO task (id, run_id, product_id, product_revision_id, sort, state, binding_id, strategy, outcome, "
            "note, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (str(uuid.uuid4()), run_id, t["product_id"], product["current_revision_id"], t["sort"], state,
             t["binding_id"], strategy or "skip", outcome, note, now),
        )
        conn.execute("UPDATE work_target SET run_id = ? WHERE work_order_id = ? AND product_id = ?",
                     (run_id, order["id"], t["product_id"]))
        queued += bool(strategy)
        agents += strategy == "agent"
    if shown is not None and (agents > shown[0] or (agents and shown[1] is not None and queued > shown[1])):
        raise PrismError(f"Something changed since the start was shown: it would now give {agents} target(s) to an AI "
                         f"worker ({shown[0]} shown) and take {queued} in all. Start again to see what it may cost.",
                         code="start_preview_outdated", status_code=409)
    if not queued:
        conn.execute("UPDATE run SET state = 'done', updated_at = ? WHERE id = ?", (now, run_id))
    event(conn, run_id, None, "created", {"work_order": order["id"], "targets": len(targets), "queued": queued})
    return run_id


def _check_fresh(targets: list[sqlite3.Row]) -> None:
    models = [t["model"] for t in targets if t["model"] and t["verdict"] != "not_ready"]
    index.refresh(models)
    with store.reading() as conn:
        changed = []
        for t in targets:
            if not t["model"] or t["verdict"] == "not_ready":
                continue
            im = conn.execute("SELECT fingerprint, stale FROM idx_model WHERE model = ?", (t["model"],)).fetchone()
            if im is None or im["stale"] or im["fingerprint"] != t["fingerprint"]:
                changed.append(t["model"])
    if changed:
        raise PrismError(f"{len(changed)} target model(s) changed since the dry run ({', '.join(changed[:3])}).",
                         code="dry_run_outdated", status_code=409, hint="Dry run again, then start.")


def start(order_id: str, settings: dict, shown: tuple[int, int | None] | None = None) -> dict:
    """Freeze the dry run's targets and start the order's run. Starting it again answers with the same run.
    ``shown``: see ``_create_run``."""
    with store.reading() as conn:
        order = _order(conn, order_id)
        if order["state"] == "started":
            return {"order": get(order_id), "run_id": order["run_id"]}
        _draft(order)
        if not _current(order, _load(order["dry_run"]) or {}):
            raise PrismError("The dry run is not of the selection and plan as they are now.", code="dry_run_outdated",
                             status_code=409, hint="Dry run again, then start.")
        targets = _unstarted(conn, order_id)
    if not targets:
        raise PrismError("The dry run found no targets.", code="run_nothing_to_do", status_code=409)
    _check_fresh(targets)
    with store.writing() as conn:
        order = _order(conn, order_id)
        if order["state"] == "started":  # a second start got here first
            return {"order": get(order_id), "run_id": order["run_id"]}
        _draft(order)
        targets = _unstarted(conn, order_id)
        run_id = _create_run(conn, order, targets, settings, order["title"], shown)
        conn.execute("UPDATE work_order SET state = 'started', run_id = ?, updated_at = ? WHERE id = ?",
                     (run_id, now_iso(), order_id))
    storage.tidy()  # each start takes new backups: the ones past their time make room
    return {"order": get(order_id), "run_id": run_id}


def _unstarted(conn: sqlite3.Connection, order_id: str) -> list[sqlite3.Row]:
    """The targets a start freezes: those of the dry run that no run has taken yet."""
    return conn.execute("SELECT * FROM work_target WHERE work_order_id = ? AND run_id IS NULL ORDER BY sort",
                        (order_id,)).fetchall()


def _answered(conn: sqlite3.Connection, order_id: str) -> list[sqlite3.Row]:
    """The targets a person has answered since the order's last run left them waiting for a decision."""
    return conn.execute(
        "SELECT wt.* FROM work_target wt JOIN task t ON t.run_id = wt.run_id AND t.product_id = wt.product_id "
        "WHERE wt.work_order_id = ? AND wt.choice IS NOT NULL AND t.outcome = 'needs_decision' ORDER BY wt.sort",
        (order_id,)).fetchall()


def start_preview(order_id: str, follow: bool = False) -> dict:
    """What starting the order — or, with ``follow``, running its answered targets — would hand out, said before
    anything is spent: how many targets go to an AI worker (``agent``), how many the run carries out step by step
    from the plan at no cost (``plan``), and how many end at once (``none``: skipped, unchanged, waiting for a
    decision, or held by a run that has not ended). Writes nothing."""
    with store.reading() as conn:
        order = _order(conn, order_id)
        rows = _answered(conn, order_id) if follow else _unstarted(conn, order_id)
        counts = {"agent": 0, "plan": 0, "none": 0}
        for t in rows:
            strategy = _plan_task(t, order["ambiguous"])[0]
            if strategy and _held(conn, t["product_id"]):
                strategy = None
            counts["agent" if strategy == "agent" else "plan" if strategy else "none"] += 1
    return {"portfolio_id": order["portfolio_id"], **counts}


def follow_up(order_id: str, settings: dict, shown: tuple[int, int | None] | None = None) -> dict:
    """A run of the targets a person has answered since the order's last run left them waiting for a decision.
    ``shown``: see ``_create_run``."""
    with store.reading() as conn:
        order = _order(conn, order_id)
        if order["state"] != "started":
            raise PrismError("Start the work order first.", code="invalid_value", status_code=409)
        rows = _answered(conn, order_id)
    if not rows:
        raise PrismError("No answered target waits for a run.", code="run_nothing_to_do", status_code=409)
    _check_fresh([r for r in rows if (_load(r["choice"]) or {}).get("kind") == "option"])
    with store.writing() as conn:
        order = _order(conn, order_id)
        rows = _answered(conn, order_id)
        run_id = _create_run(conn, order, rows, settings, f"{order['title']} — answered targets", shown)
        conn.execute("UPDATE work_order SET run_id = ?, updated_at = ? WHERE id = ?", (run_id, now_iso(), order_id))
    storage.tidy()
    return {"order": get(order_id), "run_id": run_id}


def propose_resync(conn: sqlite3.Connection, portfolio_id: str) -> str | None:
    """After an import: a work order "Product data updated" for the products whose data changed since their model
    was built — unless a draft one waits already (its filter finds the new ones too). It never starts itself, and
    its ambiguous targets go to the AI worker. Written in the import's own transaction, so a crash leaves the
    delivery and its proposal both or neither; the id of the new draft, if one was written."""
    changed = conn.execute(
        "SELECT COUNT(*) FROM product p JOIN binding b ON b.product_id = p.id AND b.state != 'deleted' "
        "WHERE p.portfolio_id = ? AND p.current_revision_id <> b.product_revision_id", (portfolio_id,)).fetchone()[0]
    waiting = conn.execute("SELECT id FROM work_order WHERE portfolio_id = ? AND origin = 'resync' AND "
                           "state = 'draft'", (portfolio_id,)).fetchone()
    if not changed or waiting:
        return None
    return insert(conn, portfolio_id, "Product data updated", selection_text="source_changed",
                   intent="Update each model to its product's changed data.", plan=None, origin="resync",
                   detail=None, ambiguous="agent")
