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
from prism_lca.orchestration import dry_run, selection, store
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
    if origin not in ORIGINS:
        raise ValueError(origin)
    if plan is not None:
        wp.parse(plan)
    now, order_id = now_iso(), f"wo-{uuid.uuid4()}"
    with store.writing() as conn:
        portfolio = check_portfolio(conn, portfolio_id)
        conn.execute(
            "INSERT INTO work_order (id, portfolio_id, title, origin, state, selection, intent, plan, dry_run, "
            "created_at, updated_at) VALUES (?, ?, ?, ?, 'draft', ?, ?, ?, ?, ?, ?)",
            (order_id, portfolio_id, (title.strip() or f"Work order in {portfolio['name']}")[:200], origin,
             selection_text, intent, _dump(plan) if plan is not None else None,
             _dump({"origin_detail": detail}) if detail else None, now, now),
        )
    return get(order_id)


def update(order_id: str, *, title: str | None = None, selection_text: str | None = None, intent: str | None = None,
           plan: Any = None, ambiguous: str | None = None, clear_plan: bool = False) -> dict:
    """Change a draft; ``clear_plan`` takes its plan away (the change then goes to the AI worker in words)."""
    if plan is not None:
        wp.parse(plan)
    with store.writing() as conn:
        row = _order(conn, order_id)
        _draft(row)
        fields: dict[str, Any] = {}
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
           (SELECT bk.id FROM backup bk WHERE bk.task_id = t.id AND bk.kind = 'before_task') AS backup_id,
           (SELECT bk.restored_at FROM backup bk WHERE bk.task_id = t.id AND bk.kind = 'before_task') AS restored_at
    FROM work_target wt JOIN product p ON p.id = wt.product_id
    LEFT JOIN product_revision pr ON pr.id = p.current_revision_id
    LEFT JOIN task t ON t.run_id = wt.run_id AND t.product_id = wt.product_id
    WHERE wt.work_order_id = ? ORDER BY wt.sort
"""


def _target(r: sqlite3.Row) -> dict:
    from prism_lca.orchestration import maintenance

    task = None
    if r["task_id"]:
        task = {"id": r["task_id"], "state": r["task_state"], "strategy": r["task_strategy"],
                "outcome": maintenance.outcome_for(r["task_state"], r["task_result"], r["task_outcome"],
                                                   r["task_strategy"]),
                "note": r["task_note"], "report": _load(r["task_report"])}
    return {
        "product_id": r["product_id"], "product_name": r["product_name"], "binding_id": r["binding_id"],
        "model": r["model"], "verdict": r["verdict"], "ops": _load(r["ops"]) or [], "detail": _load(r["detail"]),
        "question": _load(r["question"]), "choice": _load(r["choice"]), "run_id": r["run_id"], "task": task,
        "backup": {"id": r["backup_id"], "restored_at": r["restored_at"]} if r["backup_id"] else None,
    }


def get(order_id: str) -> dict:
    with store.reading() as conn:
        row = _order(conn, order_id)
        targets = [_target(r) for r in conn.execute(_TARGETS, (order_id,))]
        runs = [dict(r) for r in conn.execute(
            "SELECT id, state, created_at FROM run WHERE work_order_id = ? ORDER BY created_at", (order_id,))]
    dry = _load(row["dry_run"]) or {}
    return {
        "id": row["id"], "portfolio_id": row["portfolio_id"], "title": row["title"], "origin": row["origin"],
        "state": row["state"], "selection": row["selection"], "intent": row["intent"], "plan": _load(row["plan"]),
        "ambiguous": row["ambiguous"], "dry_run": dry, "dry_run_current": _current(row, dry),
        "run_id": row["run_id"], "runs": runs, "targets": targets, "counts": _counts(targets),
        "created_at": row["created_at"], "updated_at": row["updated_at"],
    }


def _counts(targets: list[dict]) -> dict:
    out: dict[str, dict[str, int]] = {"verdict": {}, "outcome": {}}
    for t in targets:
        out["verdict"][t["verdict"]] = out["verdict"].get(t["verdict"], 0) + 1
        outcome = (t["task"] or {}).get("outcome")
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
        return "" if row["origin"] == "resync" or (row["intent"].strip() and row["ambiguous"] == "agent") else None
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
    for pid in product_ids:
        b = conn.execute("SELECT * FROM binding WHERE product_id = ? AND state != 'deleted'", (pid,)).fetchone()
        if b is not None:
            out[pid] = b
    return out


def _materialize_one(conn: sqlite3.Connection, model: str, plan: wp.Plan, background: str | None,
                     forced: dict | None = None) -> tuple[str | None, dict]:
    im = conn.execute("SELECT fingerprint, stale FROM idx_model WHERE model = ?", (model,)).fetchone()
    if im is None or im["stale"]:
        return None, {"verdict": "not_ready", "ops": [], "question": None,
                      "detail": [{"note": "the model could not be read, so nothing is known about it"}]}
    return im["fingerprint"], dry_run.materialize(conn, model, plan, background=background, forced=forced)


def run_dry(order_id: str) -> dict:
    """Select the targets, bring their index up to date, and materialize the plan for each; replaces the order's
    earlier dry run. Writes no model."""
    with store.reading() as conn:
        row = _order(conn, order_id)
        _draft(row)
    if _plan_text(row) is None:
        raise PrismError("Write the plan first: what should change in every target model — or describe the change "
                         "and hand every target to the AI worker.", code="plan_invalid", status_code=400)
    plan = wp.parse(_load(row["plan"])) if row["plan"] else None
    picked = selection.select(row["portfolio_id"], row["selection"])
    with store.reading() as conn:
        bound = _bindings(conn, picked["ids"])
    index.refresh([b["database"] for b in bound.values()])
    counts: dict[str, int] = {}
    with store.writing() as conn:
        row = _order(conn, order_id)
        _draft(row)
        background = _background(conn, row["portfolio_id"])
        conn.execute("DELETE FROM work_target WHERE work_order_id = ? AND run_id IS NULL", (order_id,))
        for sort, pid in enumerate(picked["ids"]):
            b = bound.get(pid)
            if b is None:
                fingerprint, out = None, {"verdict": "not_ready", "ops": [], "question": None,
                                          "detail": [{"note": "the product has no model yet"}]}
            elif plan is None:
                im = conn.execute("SELECT fingerprint FROM idx_model WHERE model = ? AND stale = 0",
                                  (b["database"],)).fetchone()
                fingerprint = im["fingerprint"] if im else None
                why = RESYNC_QUESTION if row["origin"] == "resync" else WORDS_QUESTION
                out = {"verdict": "ambiguous" if im else "not_ready", "ops": [], "detail": [],
                       "question": why if im else None}
            else:
                fingerprint, out = _materialize_one(conn, b["database"], plan, background)
            counts[out["verdict"]] = counts.get(out["verdict"], 0) + 1
            conn.execute(
                "INSERT INTO work_target (work_order_id, product_id, binding_id, model, fingerprint, verdict, ops, "
                "detail, question, sort) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (order_id, pid, b["id"] if b else None, b["database"] if b else None, fingerprint, out["verdict"],
                 _dump(out["ops"]), _dump(out["detail"]), _dump(out["question"]) if out["question"] else None, sort),
            )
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
        return None, "needs_decision", "Ambiguous: " + "; ".join(
            i.get("why", "") for i in (_load(t["question"]) or {}).get("inputs", []))[:1500]
    if t["verdict"] == "no_match":  # checked, and the plan has nothing to do here: the model is as it should be
        return None, "unchanged", "Nothing in the model matched the plan."
    return None, "skipped", "; ".join(d.get("note", "") for d in (_load(t["detail"]) or []) if d.get("note"))[:1500]


def _create_run(conn: sqlite3.Connection, order: sqlite3.Row, targets: list[sqlite3.Row], settings: dict,
                title: str) -> str:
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
    queued = 0
    for t in targets:
        product = conn.execute("SELECT current_revision_id FROM product WHERE id = ?", (t["product_id"],)).fetchone()
        strategy, outcome, note = _plan_task(t, order["ambiguous"])
        busy = conn.execute(
            "SELECT 1 FROM task k JOIN run r ON r.id = k.run_id WHERE k.product_id = ? AND k.run_id != ? "
            f"AND r.state IN ('running','interrupted') AND k.state NOT IN ({','.join('?' * len(FINAL))})",
            (t["product_id"], run_id, *FINAL)).fetchone()
        if strategy and busy:
            strategy, outcome, note = None, "skipped", "Another run that has not ended holds this product."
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


def start(order_id: str, settings: dict) -> dict:
    """Freeze the dry run's targets and start the order's run. Starting it again answers with the same run."""
    with store.reading() as conn:
        order = _order(conn, order_id)
        if order["state"] == "started":
            return {"order": get(order_id), "run_id": order["run_id"]}
        _draft(order)
        if not _current(order, _load(order["dry_run"]) or {}):
            raise PrismError("The dry run is not of the selection and plan as they are now.", code="dry_run_outdated",
                             status_code=409, hint="Dry run again, then start.")
        targets = conn.execute("SELECT * FROM work_target WHERE work_order_id = ? AND run_id IS NULL ORDER BY sort",
                               (order_id,)).fetchall()
    if not targets:
        raise PrismError("The dry run found no targets.", code="run_nothing_to_do", status_code=409)
    _check_fresh(targets)
    with store.writing() as conn:
        order = _order(conn, order_id)
        if order["state"] == "started":  # a second start got here first
            return {"order": get(order_id), "run_id": order["run_id"]}
        _draft(order)
        targets = conn.execute("SELECT * FROM work_target WHERE work_order_id = ? AND run_id IS NULL ORDER BY sort",
                               (order_id,)).fetchall()
        run_id = _create_run(conn, order, targets, settings, order["title"])
        conn.execute("UPDATE work_order SET state = 'started', run_id = ?, updated_at = ? WHERE id = ?",
                     (run_id, now_iso(), order_id))
    return {"order": get(order_id), "run_id": run_id}


def follow_up(order_id: str, settings: dict) -> dict:
    """A run of the targets a person has answered since the order's last run left them waiting for a decision."""
    with store.reading() as conn:
        order = _order(conn, order_id)
        if order["state"] != "started":
            raise PrismError("Start the work order first.", code="invalid_value", status_code=409)
        rows = conn.execute(
            "SELECT wt.* FROM work_target wt JOIN task t ON t.run_id = wt.run_id AND t.product_id = wt.product_id "
            "WHERE wt.work_order_id = ? AND wt.choice IS NOT NULL AND t.outcome = 'needs_decision' ORDER BY wt.sort",
            (order_id,)).fetchall()
    if not rows:
        raise PrismError("No answered target waits for a run.", code="run_nothing_to_do", status_code=409)
    _check_fresh([r for r in rows if (_load(r["choice"]) or {}).get("kind") == "option"])
    with store.writing() as conn:
        order = _order(conn, order_id)
        rows = conn.execute(
            "SELECT wt.* FROM work_target wt JOIN task t ON t.run_id = wt.run_id AND t.product_id = wt.product_id "
            "WHERE wt.work_order_id = ? AND wt.choice IS NOT NULL AND t.outcome = 'needs_decision' ORDER BY wt.sort",
            (order_id,)).fetchall()
        run_id = _create_run(conn, order, rows, settings, f"{order['title']} — answered targets")
        conn.execute("UPDATE work_order SET run_id = ?, updated_at = ? WHERE id = ?", (run_id, now_iso(), order_id))
    return {"order": get(order_id), "run_id": run_id}


def propose_resync(portfolio_id: str) -> dict | None:
    """After an import: a work order "Product data updated" for the products whose data changed since their model
    was built — unless a draft one waits already (its filter finds the new ones too). It never starts itself."""
    with store.reading() as conn:
        if conn is None:
            return None
        changed = conn.execute(
            "SELECT COUNT(*) FROM product p JOIN binding b ON b.product_id = p.id AND b.state != 'deleted' "
            "WHERE p.portfolio_id = ? AND p.current_revision_id <> b.product_revision_id", (portfolio_id,)).fetchone()[0]
        waiting = conn.execute("SELECT id FROM work_order WHERE portfolio_id = ? AND origin = 'resync' AND "
                               "state = 'draft'", (portfolio_id,)).fetchone()
    if not changed or waiting:
        return None
    order = create(portfolio_id, "Product data updated", selection_text="source_changed",
                   intent="Update each model to its product's changed data.", origin="resync")
    return update(order["id"], ambiguous="agent")
