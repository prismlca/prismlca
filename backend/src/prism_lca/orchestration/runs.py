"""Runs that build models: a run, its tasks (one per product), their attempts (one chat turn each) and the
events that tell what happened — and every move between their states.

Every move is a conditional update: it names the state it expects and, for a task, the lease the caller
holds; whoever finds something else loses and does nothing. The lease rises each time a worker takes a
task, so a write of a worker that was stopped, restarted or taken over can never land on the task's
next life. The states and their moves are the table in the module's tests (tests/test_orchestration_runs.py).

The worker itself lives in the main process; this module only keeps its records. It never writes a model.
"""
from __future__ import annotations

import json
import sqlite3
import uuid
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    basis,
    claims,
    knowledge_conflicts,
    knowledge_seen,
    ledger,
    model_past,
    pilot_release,
    pilot_revision,
    pilots,
    references,
    run_health,
    store,
    task_order,
)
from prism_lca.orchestration.portfolios import check_portfolio, contains_pattern
from prism_lca.orchestration.profile_format import DEFAULT_CONCURRENCY

#: Task states a worker is in the middle of; a restart finds them interrupted.
ACTIVE = ("provisioning", "running", "gating", "publishing")
#: Task states nothing more happens in without a person.
FINAL = ("finished", "taken_over", "failed", "cancelled", "needs_attention")
#: How many attempts a task gets before a person has to look at it.
MAX_ATTEMPTS = 3
FINISH_STATUSES = ("done", "deferred", "waiting")


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _not_found(what: str) -> PrismError:
    return PrismError(f"No {what} with this id in this workspace.", code="orchestration_not_found", status_code=404)


def event(conn: sqlite3.Connection, run_id: str, task_id: str | None, kind: str, detail: Any = None) -> None:
    conn.execute(
        "INSERT INTO event (run_id, task_id, at, kind, detail) VALUES (?, ?, ?, ?, ?)",
        (run_id, task_id, now_iso(), kind, _dump(detail) if detail is not None else None),
    )


# -- runs --------------------------------------------------------------------------------------------
def why_left_out(conn: sqlite3.Connection, portfolio_id: str, product_id: str, run_id: str = "") -> str | None:
    """Why a run (``run_id``; none yet, for a run not started) does not take this product, or None when it does."""
    from prism_lca.orchestration.family_report import waits_for_move  # it imports this module

    product = conn.execute(
        "SELECT current_revision_id FROM product WHERE id = ? AND portfolio_id = ?", (product_id, portfolio_id)
    ).fetchone()
    if product is None or product["current_revision_id"] is None:
        return "not in this portfolio"
    if waits_for_move(conn, product_id):
        return "it waits for a person to move it to another family"
    live = conn.execute(
        "SELECT state FROM binding WHERE product_id = ? AND state IN ('needs_review', 'accepted')", (product_id,)
    ).fetchone()
    if live:
        return f"its model is {live['state'].replace('_', ' ')}"
    # Two tasks on one product would build on one model at once, as soon as the other run resumed. A run that has
    # ended works no more, whatever its tasks wait for.
    if conn.execute(
        "SELECT 1 FROM task t JOIN run r ON r.id = t.run_id WHERE t.product_id = ? AND t.run_id != ? "
        f"AND r.state IN ('running','interrupted') AND t.state NOT IN ({','.join('?' * len(FINAL))})",
        (product_id, run_id, *FINAL),
    ).fetchone():
        return "another run that has not ended holds it"
    return None


def create_run(portfolio_id: str, product_ids: list[str], title: str, settings: dict,
               pilot_choice: list[dict] | None = None, shown: dict | None = None) -> dict:
    """A run over the chosen products, under the portfolio's current profile and rules, with the pilots a person
    chose for it (``pilot_choice``, pilot_choice.py). With ``shown``, what the start dialog said, a run that would
    build something else is refused.

    A product whose model is already waiting for review or accepted is left out (said in ``skipped``), and
    so is one that a run not ended yet still holds, or that waits for a person to move it to another family
    (family_report.py); one with an incomplete model is taken, and its next
    attempt continues that model. Without a title the
    run is named after its portfolio, which is the name a refused edit elsewhere reads.
    """
    if not product_ids:
        raise PrismError("Choose the products to build models for.", code="run_invalid")
    with store.writing() as conn:
        portfolio = check_portfolio(conn, portfolio_id)
        profile = conn.execute(
            "SELECT id, body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1", (portfolio_id,)
        ).fetchone()
        if profile is None:
            raise PrismError(
                "This portfolio has no processing profile yet. Save one on the Profile tab first.",
                code="run_no_profile",
                status_code=409,
            )
        rules = conn.execute(
            "SELECT id FROM rule_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1", (portfolio_id,)
        ).fetchone()
        run_id, now = str(uuid.uuid4()), now_iso()
        conn.execute(
            "INSERT INTO run (id, portfolio_id, title, state, profile_revision_id, rule_revision_id, settings, "
            "created_at, updated_at) VALUES (?, ?, ?, 'running', ?, ?, ?, ?, ?)",
            (run_id, portfolio_id, title.strip()[:200] or portfolio["name"], profile["id"],
             rules["id"] if rules else None, _dump(settings), now, now),
        )
        taken, skipped = [], []
        for sort, pid in enumerate(dict.fromkeys(product_ids)):
            reason = why_left_out(conn, portfolio_id, pid, run_id)
            if reason:
                skipped.append({"product_id": pid, "reason": reason})
                continue
            # A model an earlier run left incomplete is continued, never built a second time beside it.
            task_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO task (id, run_id, product_id, product_revision_id, sort, state, binding_id, updated_at) "
                "SELECT ?, ?, p.id, p.current_revision_id, ?, 'queued', (SELECT b.id FROM binding b WHERE "
                "b.product_id = p.id AND b.state != 'deleted'), ? FROM product p WHERE p.id = ?",
                (task_id, run_id, sort, now, pid),
            )
            _take_over_waiting(conn, pid, task_id, run_id)
            taken.append(pid)
        if not taken:
            raise PrismError(
                "None of the chosen products can be built now: " + "; ".join(s["reason"] for s in skipped[:3]) + ".",
                code="run_nothing_to_do",
                status_code=409,
            )
        # Pilots first where a family has not been released before (pilots.py).
        phase = pilots.assign(conn, run_id, portfolio_id, _load(profile["body"]) or {}, pilot_choice or [],
                              shown)
        event(conn, run_id, None, "created", {"products": len(taken), "skipped": skipped, "phase": phase,
                                              **({"pilots_chosen": pilot_choice} if pilot_choice else {})})
    return {"run": get_run(run_id), "skipped": skipped}


def _take_over_waiting(conn: sqlite3.Connection, product_id: str, task_id: str, run_id: str) -> None:
    """An earlier task of the product still waiting for a decision (its run has ended) is closed, and its open
    decision needs become the new task's: one task owns a product's open questions, so its worker cannot finish
    the model as done while one is open, and the answer, when it comes, sends the new task on (decisions.py). A
    task cancelled with its run while it waited left its open needs behind; they become the new task's too, or a
    run started anew after a cancel would publish the model with its questions still open."""
    conn.execute("UPDATE decision_need SET task_id = ? WHERE state = 'open' AND task_id IN (SELECT id FROM task "
                 "WHERE product_id = ? AND id != ? AND state = 'cancelled')", (task_id, product_id, task_id))
    title = conn.execute("SELECT title FROM run WHERE id = ?", (run_id,)).fetchone()["title"]
    for old in conn.execute("SELECT id, run_id FROM task WHERE product_id = ? AND id != ? AND state = "
                            "'waiting_for_decision'", (product_id, task_id)).fetchall():
        conn.execute("UPDATE decision_need SET task_id = ? WHERE task_id = ? AND state = 'open'", (task_id, old["id"]))
        conn.execute("UPDATE task SET state = 'cancelled', note = ?, updated_at = ? WHERE id = ?",
                     (f"Continued by the run “{title}”, with its open decisions.", now_iso(), old["id"]))
        event(conn, old["run_id"], old["id"], "cancelled", {"continued_by": task_id})


def maintenance_outcome(state: str, result: str | None, outcome: str | None, strategy: str | None) -> str | None:
    from prism_lca.orchestration.maintenance import outcome_for

    return outcome_for(state, result, outcome, strategy)


def _task_row(r: sqlite3.Row) -> dict:
    return {
        "id": r["id"], "product_id": r["product_id"], "product_name": r["product_name"], "state": r["state"],
        "result": r["result"], "attempts": r["attempts"], "lease": r["lease"], "chat_id": r["chat_id"],
        "database": r["database"], "binding_state": r["binding_state"], "cost_usd": r["cost_usd"],
        "note": r["note"], "updated_at": r["updated_at"], "role": r["role"], "family": r["family_key"],
        "plan": _load(r["plan"]), "stale_reason": r["stale_reason"],
        # Maintenance (a work order's run): how the task works, and what it came to (maintenance.py).
        "strategy": r["strategy"],
        "outcome": maintenance_outcome(r["state"], r["result"], r["outcome"], r["strategy"]),
    }


_TASKS = """
    SELECT t.*, b.database AS database, b.state AS binding_state, b.stale_reason AS stale_reason,
           json_extract(pr.normalized, '$.name') AS product_name
    FROM task t
    LEFT JOIN binding b ON b.id = t.binding_id
    LEFT JOIN product_revision pr ON pr.id = t.product_revision_id
"""


#: The board's groups of a run's products, by task state (``task_page``).
SHOW: dict[str, tuple[str, ...]] = {
    "working": ACTIVE,
    "attention": ("waiting_for_decision", "needs_attention", "failed"),
    "waiting": ("queued", "interrupted"),
    "finished": ("finished",),
    "other": ("taken_over", "cancelled"),
}
MAX_TASK_PAGE = 500


def get_run(run_id: str, with_tasks: bool = True) -> dict:
    """The run with its limits, its counts per task state and, unless left out, every task. The board reads it
    without the tasks and pages them (``task_page``): a run of thousands of products is read at every step.

    ``moved_on`` says, for a run that has not ended, what of the profile and fixed rules it builds against has
    changed since it started (basis.py): every model it publishes from now on is outdated for that, so the window
    asks before it goes on."""
    with store.reading() as conn:
        row = conn.execute("SELECT * FROM run WHERE id = ?", (run_id,)).fetchone() if conn else None
        if row is None:
            raise _not_found("run")
        tasks = [_task_row(t) for t in conn.execute(_TASKS + " WHERE t.run_id = ? ORDER BY t.sort", (run_id,))] \
            if with_tasks else None
        counts = {r["state"]: r["n"] for r in conn.execute(
            "SELECT state, COUNT(*) AS n FROM task WHERE run_id = ? GROUP BY state", (run_id,))}
        profile = conn.execute("SELECT body FROM profile_revision WHERE id = ?", (row["profile_revision_id"],)).fetchone()
        dearest, requests = ledger.dearest_request(conn, row["portfolio_id"])
        waiting = pilot_release.waiting_for_release(conn, run_id)
        wave = pilot_release.figures(conn, run_id, row["phase"])
        moved = basis.moved_on(conn, row["portfolio_id"], row["profile_revision_id"], row["rule_revision_id"]) \
            if row["state"] in ("running", "interrupted") else []
    body = _load(profile["body"]) if profile else {}
    caps = body.get("cost_cap_per_product_usd") or {}
    out = {
        "id": row["id"], "portfolio_id": row["portfolio_id"], "title": row["title"], "state": row["state"],
        "settings": _load(row["settings"]), "spent_usd": row["spent_usd"], "note": row["note"],
        "pause_rule": row["pause_rule"], "created_at": row["created_at"], "updated_at": row["updated_at"],
        "phase": row["phase"] or "series", "waiting_for_release": waiting,
        "kind": row["kind"] or "build", "work_order_id": row["work_order_id"],
        # What the run was started under, frozen with its profile revision: the board's limits.
        "limits": {"workers": int(body.get("concurrency") or DEFAULT_CONCURRENCY),
                   "budget_usd": float(body.get("budget_usd") or 0),
                   "cap_usd": float(caps.get("pilot") or 0),
                   "follower_cap_usd": float(caps.get("follower") or caps.get("pilot") or 0)},
        "dearest_request_usd": dearest, "ledger_requests": requests, "moved_on": moved,
        # Whether the run looks for a literature range of its pilots' families first, and on which model.
        "research": {"on": body.get("reference_research") is True,
                     "model": str((body.get("roles") or {}).get("research") or "")},
        "counts": counts, "total": sum(counts.values()),
        "pilots": wave,
    }
    if tasks is not None:
        out["tasks"] = tasks
    return out


def task_page(run_id: str, show: str = "all", q: str | None = None, offset: int = 0,
              limit: int = 100) -> dict:
    """One page of the run's products, in the run's order: all of them, or one group of the board (``SHOW``),
    optionally those whose name contains ``q``; with how many there are."""
    if show != "all" and show not in SHOW:
        raise PrismError(f"Unknown group “{show}”.", code="invalid_request", status_code=400,
                         hint=f"One of: all, {', '.join(SHOW)}.")
    limit = max(1, min(int(limit), MAX_TASK_PAGE))
    where, args = ["t.run_id = ?"], [run_id]
    if show != "all":
        where.append(f"t.state IN ({','.join('?' * len(SHOW[show]))})")
        args.extend(SHOW[show])
    if q and q.strip():
        where.append("lower(COALESCE(json_extract(pr.normalized, '$.name'), '')) LIKE ? ESCAPE '\\'")
        args.append(contains_pattern(q))
    with store.reading() as conn:
        if conn is None or conn.execute("SELECT 1 FROM run WHERE id = ?", (run_id,)).fetchone() is None:
            raise _not_found("run")
        joined = " FROM task t LEFT JOIN product_revision pr ON pr.id = t.product_revision_id WHERE "
        total = conn.execute("SELECT COUNT(*)" + joined + " AND ".join(where), args).fetchone()[0]
        rows = conn.execute(_TASKS + " WHERE " + " AND ".join(where) + " ORDER BY t.sort LIMIT ? OFFSET ?",
                            (*args, limit, max(0, int(offset)))).fetchall()
    return {"tasks": [_task_row(t) for t in rows], "total": total, "offset": max(0, int(offset)), "limit": limit}


def list_runs(portfolio_id: str) -> list[dict]:
    with store.reading() as conn:
        if conn is None:
            return []
        check_portfolio(conn, portfolio_id)
        rows = conn.execute(
            "SELECT r.id, r.title, r.state, r.pause_rule, r.note, r.spent_usd, r.created_at, r.updated_at, "
            "COALESCE(r.kind, 'build') AS kind, r.work_order_id, "
            "(SELECT COUNT(*) FROM task t WHERE t.run_id = r.id) AS tasks, "
            "(SELECT COUNT(*) FROM task t WHERE t.run_id = r.id AND t.state = 'finished') AS finished "
            "FROM run r WHERE r.portfolio_id = ? ORDER BY r.created_at DESC",
            (portfolio_id,),
        ).fetchall()
    return [dict(r) for r in rows]


#: Why a run waits (``run.pause_rule``): a person; its budget; too many red products early in a family; the
#: same gate failing again and again; its provider failing; a restart; the mode switched off; an error.
PAUSE_RULES = ("user", "budget", "family_red", "same_gate", "provider", "restart", "off", "error", "pilots",
               "decisions")


def set_run_state(run_id: str, to: str, note: str | None = None, rule: str | None = None) -> dict:
    """Stop (→ interrupted, with why: ``rule``), resume (→ running) or cancel a run; queued tasks follow the
    run. Cancelling a run that still works leaves its tasks in hand to finish; the rest are cancelled — and
    cancelling it again, once those have ended, cancels what they left waiting."""
    moves = {"interrupted": ("running",), "running": ("interrupted",), "cancelled": ("running", "interrupted")}
    if rule is not None and rule not in PAUSE_RULES:
        raise PrismError(f"A run does not pause for '{rule}'.", code="run_invalid")
    if to not in moves:
        raise PrismError(f"A run cannot be set to '{to}'.", code="run_invalid")
    with store.writing() as conn:
        row = conn.execute("SELECT state FROM run WHERE id = ?", (run_id,)).fetchone()
        if row is None:
            raise _not_found("run")
        if row["state"] == to:
            if to == "cancelled":
                _cancel_waiting(conn, run_id)
            return get_run_inside(conn, run_id)
        if row["state"] not in moves[to]:
            raise PrismError(f"The run is {row['state']}; it cannot become {to}.", code="run_state", status_code=409)
        if to == "running" and pilot_release.waiting_for_release(conn, run_id):
            raise PrismError(
                "Families wait for you: look at their pilots on the run board and release them; the followers start with "
                "the release.", code="run_pilots_waiting", status_code=409)
        paused_for = (rule or "user") if to == "interrupted" else None
        if paused_for and pilot_release.waiting_for_release(conn, run_id):
            # Paused (or stopped) as the last pilots ended: what it waits for now is their release.
            paused_for, note = "pilots", pilot_release.note(conn, run_id)
        conn.execute("UPDATE run SET state = ?, note = ?, pause_rule = ?, updated_at = ? WHERE id = ?",
                     (to, note, paused_for, now_iso(), run_id))
        if to == "running":
            run_health.acknowledge(conn, run_id)
        if to == "interrupted":
            conn.execute("UPDATE task SET state = 'interrupted', updated_at = ? WHERE run_id = ? AND state = 'queued'",
                         (now_iso(), run_id))
        elif to == "running":
            conn.execute("UPDATE task SET state = 'queued', updated_at = ? WHERE run_id = ? AND state = 'interrupted'",
                         (now_iso(), run_id))
        else:
            _cancel_waiting(conn, run_id)
        event(conn, run_id, None, to, {k: v for k, v in (("note", note), ("rule", paused_for)) if v} or None)
        return get_run_inside(conn, run_id)


def _cancel_waiting(conn: sqlite3.Connection, run_id: str) -> None:
    pilot_revision.give_back(conn, run_id)
    conn.execute("UPDATE task SET state = 'cancelled', updated_at = ? WHERE run_id = ? AND state IN "
                 "('queued','interrupted','waiting_for_decision')", (now_iso(), run_id))


def get_run_inside(conn: sqlite3.Connection, run_id: str) -> dict:
    row = conn.execute("SELECT id, state, note FROM run WHERE id = ?", (run_id,)).fetchone()
    return dict(row) if row else {}


def sweep_after_restart() -> dict:
    """What a restart leaves: every task a worker was in the middle of is interrupted, every attempt that
    was running too, and every running run. Nothing resumes by itself (no network without a click)."""
    with store.reading() as conn:
        if conn is None:
            return {"tasks": 0, "runs": 0}
    with store.writing() as conn:
        now = now_iso()
        marks = ",".join("?" * len(ACTIVE))
        tasks = conn.execute(
            f"UPDATE task SET state = 'interrupted', updated_at = ? WHERE state IN ({marks})", (now, *ACTIVE)
        ).rowcount
        # An attempt cut off ends with what its requests booked: the task and the run hold that already.
        conn.execute("UPDATE attempt SET state = 'interrupted', ended_at = ?, cost_usd = MAX(cost_usd, (SELECT "
                     "COALESCE(SUM(l.cost_usd), 0) FROM ledger l WHERE l.attempt_id = attempt.id)) "
                     "WHERE state = 'running'", (now,))
        tasks += conn.execute("UPDATE task SET state = 'interrupted', updated_at = ? WHERE state = 'queued' AND run_id "
                              "IN (SELECT id FROM run WHERE state = 'running')", (now,)).rowcount
        were = [r[0] for r in conn.execute("SELECT id FROM run WHERE state = 'running'")]
        runs = conn.execute(
            "UPDATE run SET state = 'interrupted', pause_rule = 'restart', note = 'The app was closed while the run "
            "worked.', updated_at = ? WHERE state = 'running'", (now,)
        ).rowcount
        for run_id in were:
            # Closed as the last pilots ended: what the run waits for is their release, not Resume.
            if pilot_release.waiting_for_release(conn, run_id):
                conn.execute("UPDATE run SET pause_rule = 'pilots', note = ? WHERE id = ?",
                             (pilot_release.note(conn, run_id), run_id))
        researches = references.fail_unfinished(conn)
    return {"tasks": tasks, "runs": runs, "researches": researches}


# -- tasks -------------------------------------------------------------------------------------------
def take_next(run_id: str) -> dict | None:
    """The next queued task of a running run, now the caller's: provisioning, lease raised. None: nothing
    is queued (the run is then done if nothing else is under way)."""
    with store.writing() as conn:
        run = conn.execute("SELECT state, phase, kind, portfolio_id FROM run WHERE id = ?", (run_id,)).fetchone()
        if run is None:
            raise _not_found("run")
        if run["state"] != "running":
            return None
        # A product reported to belong to another family waits for a person to move it, whatever sent its task
        # back to the queue (a restart, a Stop in the reporting turn): nothing is provisioned for it before that.
        from prism_lca.orchestration.decisions import FAMILY_REPORT  # it imports this module

        conn.execute("UPDATE task SET state = 'waiting_for_decision', updated_at = ? WHERE run_id = ? AND state = "
                     "'queued' AND id IN (SELECT task_id FROM decision_need WHERE state = 'open' AND "
                     "json_extract(body, '$.kind') = ?)", (now_iso(), run_id, FAMILY_REPORT))
        # In the pilot wave the pilots are taken first, a family's one after another, and followers only of
        # families that wait for no release; the others wait for it. Otherwise the workers spread over the
        # families (task_order.py).
        # A run that releases its families itself does so here, before it chooses (pilot_release.py).
        wave = run["phase"] == "pilots" and pilot_release.settle(conn, run_id)
        queued = task_order.queued()
        in_order = f" ORDER BY {pilots.WAVE_ORDER + ', ' if wave else ''}{task_order.SPREAD} LIMIT 1"
        row = conn.execute(
            queued + (f" AND {pilots.IN_WAVE} AND {pilots.after_earlier_pilots()}" if wave else "") + in_order,
            (run_id,),
        ).fetchone()
        if row is None:
            busy = conn.execute(
                f"SELECT 1 FROM task WHERE run_id = ? AND state IN ({','.join('?' * len(ACTIVE))})", (run_id, *ACTIVE)
            ).fetchone()
            if busy:
                return None
            if wave:
                # A pilot still to build never lets the run end or wait: with nothing in hand, one that waits for
                # an earlier pilot of its family is taken all the same (pilots.after_earlier_pilots says why
                # none should be left waiting here).
                row = conn.execute(f"{queued} AND {pilots.IN_WAVE}{in_order}", (run_id,)).fetchone()
        if row is None:
            # A product stopped on its own (Stop in its chat) still waits: the run waits with it, not done.
            waiting = conn.execute(
                "SELECT COUNT(*) FROM task t WHERE t.run_id = ? AND t.state = 'interrupted'"
                + (f" AND {pilots.IN_WAVE}" if wave else ""), (run_id,)
            ).fetchone()[0]
            if not waiting and wave and pilot_release.waiting_for_release(conn, run_id):
                note = pilot_release.note(conn, run_id)
                conn.execute("UPDATE run SET state = 'interrupted', pause_rule = 'pilots', note = ?, updated_at = ? "
                             "WHERE id = ?", (note, now_iso(), run_id))
                conn.execute("UPDATE task SET state = 'interrupted', updated_at = ? WHERE run_id = ? AND state = "
                             "'queued'", (now_iso(), run_id))
                event(conn, run_id, None, "interrupted", {"note": note, "rule": "pilots"})
                return None
            if waiting:
                note = ("A product stopped on its own waits for Resume." if waiting == 1
                        else f"{waiting} products stopped on their own wait for Resume.")
                conn.execute("UPDATE run SET state = 'interrupted', pause_rule = 'user', note = ?, updated_at = ? "
                             "WHERE id = ?", (note, now_iso(), run_id))
                event(conn, run_id, None, "interrupted", {"note": note})
            else:
                conn.execute("UPDATE run SET state = 'done', updated_at = ? WHERE id = ?", (now_iso(), run_id))
                event(conn, run_id, None, "done")
                if run["kind"] is None:  # what a run that builds models learned may be news to those built before
                    from prism_lca.orchestration import knowledge_recheck

                    knowledge_recheck.propose(conn, run["portfolio_id"])
            return None
        conn.execute(
            "UPDATE task SET state = 'provisioning', lease = lease + 1, updated_at = ? WHERE id = ? AND state = 'queued'",
            (now_iso(), row["id"]),
        )
        event(conn, run_id, row["id"], "taken", {"lease": row["lease"] + 1})
        return task_inside(conn, row["id"])


def task_inside(conn: sqlite3.Connection, task_id: str) -> dict:
    row = conn.execute(_TASKS + " WHERE t.id = ?", (task_id,)).fetchone()
    if row is None:
        raise _not_found("task")
    out = _task_row(row)
    out.update(run_id=row["run_id"], product_revision_id=row["product_revision_id"], binding_id=row["binding_id"])
    return out


def get_task(task_id: str) -> dict:
    with store.reading() as conn:
        if conn is None:
            raise _not_found("task")
        task = task_inside(conn, task_id)
        task["attempts_list"] = [
            {**dict(a), "finish": _load(a["finish"]), "gate_report": _load(a["gate_report"])}
            for a in conn.execute("SELECT * FROM attempt WHERE task_id = ? ORDER BY n", (task_id,))
        ]
        task["decisions"] = [
            {**dict(d), "body": _load(d["body"])}
            for d in conn.execute("SELECT * FROM decision_need WHERE task_id = ? ORDER BY created_at", (task_id,))
        ]
    return task


def move_task(task_id: str, lease: int, expect: list[str], to: str, **fields: Any) -> bool:
    """Move a task the caller holds (``lease``) from one of ``expect`` to ``to``. False: someone else moved
    it first, or the caller no longer holds it — then nothing was written."""
    allowed = {"result", "note", "chat_id", "binding_id"}
    if not set(fields) <= allowed:
        raise ValueError(f"unknown task fields: {set(fields) - allowed}")
    sets = "".join(f", {k} = ?" for k in fields)
    marks = ",".join("?" * len(expect))
    with store.writing() as conn:
        row = conn.execute("SELECT run_id FROM task WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise _not_found("task")
        moved = conn.execute(
            f"UPDATE task SET state = ?, updated_at = ?{sets} WHERE id = ? AND lease = ? AND state IN ({marks})",
            (to, now_iso(), *fields.values(), task_id, lease, *expect),
        ).rowcount
        if moved:
            event(conn, row["run_id"], task_id, to, {k: v for k, v in fields.items() if k in ("result", "note")} or None)
    return bool(moved)


def take_over(task_id: str) -> dict:
    """A person takes the task's model: whatever the worker was doing, the task ends here (``taken_over``),
    and the lease rises so no late write of the worker lands."""
    with store.writing() as conn:
        row = conn.execute("SELECT run_id, state FROM task WHERE id = ?", (task_id,)).fetchone()
        if row is None:
            raise _not_found("task")
        if row["state"] in ("finished", "taken_over", "cancelled"):
            return task_inside(conn, task_id)
        conn.execute(
            "UPDATE task SET state = 'taken_over', lease = lease + 1, updated_at = ? WHERE id = ?", (now_iso(), task_id)
        )
        conn.execute("UPDATE attempt SET state = 'interrupted', ended_at = ? WHERE task_id = ? AND state = 'running'",
                     (now_iso(), task_id))
        event(conn, row["run_id"], task_id, "taken_over")
        return task_inside(conn, task_id)


# -- attempts ----------------------------------------------------------------------------------------
def start_attempt(task_id: str, lease: int, turn_id: str, chat_id: str) -> dict:
    """The task's next attempt, under a turn id chosen now: the task goes to ``running``."""
    with store.writing() as conn:
        task = conn.execute("SELECT run_id, attempts, lease, state FROM task WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise _not_found("task")
        if task["lease"] != lease or task["state"] not in ("provisioning", "queued"):
            raise PrismError("This task is no longer this worker's.", code="task_lost", status_code=409)
        n = task["attempts"] + 1
        attempt_id = str(uuid.uuid4())
        conn.execute(
            "INSERT INTO attempt (id, task_id, n, turn_id, state, started_at) VALUES (?, ?, ?, ?, 'running', ?)",
            (attempt_id, task_id, n, turn_id, now_iso()),
        )
        conn.execute(
            "UPDATE task SET state = 'running', attempts = ?, chat_id = ?, updated_at = ? WHERE id = ?",
            (n, chat_id, now_iso(), task_id),
        )
        event(conn, task["run_id"], task_id, "attempt", {"n": n, "turn_id": turn_id})
    return {"id": attempt_id, "n": n, "turn_id": turn_id}


def _attempt(conn: sqlite3.Connection, attempt_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT a.*, t.run_id, t.lease FROM attempt a JOIN task t ON t.id = a.task_id WHERE a.id = ?", (attempt_id,)
    ).fetchone()
    if row is None:
        raise _not_found("attempt")
    return row


#: How an attempt ended when the worker is not to blame: stopped by a person or a run, or cut off by the
#: provider failing (an outage, a refused key, no credit). They do not count against ``MAX_ATTEMPTS``.
NOT_THE_WORKERS = ("cancelled", "provider")


def _tries(conn: sqlite3.Connection, task_id: str) -> int:
    """The attempts that count against ``MAX_ATTEMPTS``: those the worker ended itself, or that finished. An
    attempt a person stopped, a restart cut short or the provider failed, before it finished, does not count:
    the limit bounds a worker that does not get there, not a pause or an outage. A pilot sent back for revision
    starts anew: only its attempts since then count (pilot_revision.py)."""
    sent = pilot_revision.last(conn.execute("SELECT plan FROM task WHERE id = ?", (task_id,)).fetchone()[0])
    return conn.execute(
        "SELECT COUNT(*) FROM attempt WHERE task_id = ? AND n > ? AND (finish_status IS NOT NULL OR "
        f"(state = 'ended' AND COALESCE(outcome, '') NOT IN ({','.join('?' * len(NOT_THE_WORKERS))})))",
        (task_id, sent["after"] if sent else 0, *NOT_THE_WORKERS),
    ).fetchone()[0]


def task_of_attempt(attempt_id: str) -> str:
    with store.reading() as conn:
        row = conn.execute("SELECT task_id FROM attempt WHERE id = ?", (attempt_id,)).fetchone() if conn else None
    if row is None:
        raise _not_found("attempt")
    return row["task_id"]


def end_attempt(attempt_id: str, outcome: str, cost_usd: float) -> dict:
    """The attempt's turn is over: how it ended and what it cost. The task and the run hold the attempt's
    requests already, as they were booked (ledger.py); only what its own total says beyond them is added."""
    cost = max(0.0, float(cost_usd or 0))
    # Read before the write: a transcript may hold megabytes.
    read = model_past.read_by(attempt_id)
    with store.writing() as conn:
        row = _attempt(conn, attempt_id)
        if row["state"] != "running":
            return {"ended": False, "finish_status": row["finish_status"]}
        model_past.keep_opened(conn, attempt_id, row["turn_id"], read)
        booked = ledger.booked_for(conn, attempt_id)
        extra = max(0.0, cost - booked)
        conn.execute("UPDATE attempt SET state = 'ended', outcome = ?, cost_usd = ?, ended_at = ? WHERE id = ?",
                     (str(outcome)[:40], max(cost, booked), now_iso(), attempt_id))
        conn.execute("UPDATE task SET cost_usd = cost_usd + ? WHERE id = ?", (extra, row["task_id"]))
        conn.execute("UPDATE run SET spent_usd = spent_usd + ?, updated_at = ? WHERE id = ?",
                     (extra, now_iso(), row["run_id"]))
        claims.release_attempt(conn, attempt_id)
        event(conn, row["run_id"], row["task_id"], "attempt_ended", {"outcome": outcome, "cost_usd": max(cost, booked)})
    return {"ended": True, "finish_status": row["finish_status"]}


def record_finish(attempt_id: str, status: str, payload: dict) -> dict:
    """The worker's ``finish``, for exactly this attempt. Repeated: the first one stands. ``done`` while a
    decision need of the task is open (this attempt's, or one a stopped attempt left) is refused with what to do
    instead."""
    if status not in FINISH_STATUSES:
        raise PrismError(f'status is one of {", ".join(FINISH_STATUSES)}.', code="finish_invalid")
    with store.writing() as conn:
        row = _attempt(conn, attempt_id)
        if row["finish_status"]:
            return {"recorded": False, "status": row["finish_status"], "repeat": True}
        if row["state"] != "running":
            raise PrismError("This attempt has already ended.", code="attempt_ended", status_code=409)
        if status == "done":
            # Any open need of the task, not only this attempt's: a stopped attempt's question stays open.
            open_need = conn.execute(
                "SELECT id FROM decision_need WHERE task_id = ? AND state = 'open' LIMIT 1", (row["task_id"],)
            ).fetchone()
            if open_need:
                raise PrismError(
                    f'Decision {open_need["id"]} is open: finish with status "waiting".',
                    code="finish_open_decision",
                    status_code=409,
                )
            # A knowledge re-check's worker answers every entry it was handed (knowledge_seen.py).
            # So does one that revises a pilot whose entries changed (pilot_revision.py).
            if why := knowledge_seen.unanswered(conn, row["task_id"], attempt_id, payload.get("knowledge")) \
                    or pilot_revision.unanswered(conn, row["task_id"], payload.get("knowledge")):
                raise PrismError(why, code="finish_knowledge_unanswered", status_code=409)
        # In the form a marking keeps, or refused with what can be named (knowledge_conflicts.py).
        if why := knowledge_conflicts.clean(conn, row["task_id"], payload.get("knowledge") or []):
            raise PrismError(why, code="finish_knowledge_unanswered", status_code=409)
        conn.execute("UPDATE attempt SET finish_status = ?, finish = ? WHERE id = ?",
                     (status, _dump(payload), attempt_id))
        event(conn, row["run_id"], row["task_id"], "finish", {"status": status})
    return {"recorded": True, "status": status}


def after_turn(task_id: str, lease: int, attempt_id: str) -> dict:
    """Where a task goes once its attempt's turn has ended, read from that attempt's own ``finish``:
    ``done`` → gating; ``deferred`` → finished (its own completion); ``waiting`` → waiting for a decision,
    or straight back to the queue when every need is already answered (one statement: no lost answer);
    no ``finish`` → another attempt, or a person after the last one."""
    with store.writing() as conn:
        row = _attempt(conn, attempt_id)
        if row["task_id"] != task_id:
            raise _not_found("attempt")
        task = conn.execute("SELECT state, lease, attempts FROM task WHERE id = ?", (task_id,)).fetchone()
        if task["lease"] != lease or task["state"] != "running":
            return {"state": task["state"], "moved": False}
        status, now = row["finish_status"], now_iso()
        if status == "done":
            to, fields = "gating", {}
        elif status == "deferred":
            to, fields = "finished", {"result": "deferred"}
        elif status == "waiting" and conn.execute(
            "SELECT 1 FROM decision_need WHERE task_id = ? AND state = 'open'", (task_id,)
        ).fetchone():
            to, fields = "waiting_for_decision", {}
        elif status == "waiting" and _tries(conn, task_id) < MAX_ATTEMPTS:
            # Every need is answered already: straight back to the queue, no answer lost.
            to, fields = "queued", {}
        elif status == "waiting":
            to, fields = "needs_attention", {"note": "The worker waited without an open question, on every attempt."}
        elif _tries(conn, task_id) >= MAX_ATTEMPTS:
            to, fields = "needs_attention", {"note": "The worker ended without finishing, on every attempt."}
        else:
            to, fields = "queued", {"note": "The last attempt ended without finish."}
        sets = "".join(f", {k} = ?" for k in fields)
        conn.execute(f"UPDATE task SET state = ?, updated_at = ?{sets} WHERE id = ? AND lease = ? AND state = 'running'",
                     (to, now, *fields.values(), task_id, lease))
        event(conn, row["run_id"], task_id, to, fields or None)
        return {"state": to, "moved": True}


def gate_failed(task_id: str, lease: int, attempt_id: str, report: dict) -> dict:
    """The gates said no: the report goes to the attempt, the task to another attempt or to a person."""
    with store.writing() as conn:
        row = _attempt(conn, attempt_id)
        conn.execute("UPDATE attempt SET gate_report = ? WHERE id = ?", (_dump(report), attempt_id))
        to = "needs_attention" if _tries(conn, task_id) >= MAX_ATTEMPTS else "queued"
        note = report.get("first") if isinstance(report, dict) else None
        moved = conn.execute(
            "UPDATE task SET state = ?, note = ?, updated_at = ? WHERE id = ? AND lease = ? AND state = 'gating'",
            (to, note, now_iso(), task_id, lease),
        ).rowcount
        if moved:
            event(conn, row["run_id"], task_id, "gate_failed", report)
    return {"state": to if moved else None, "moved": bool(moved)}


def previous_attempt(task_id: str) -> dict | None:
    """The last attempt of a task, for the next attempt's briefing: its finish, gate report, turn id and how
    it ended, and the answers to the task's decision needs. A task that continues a model an earlier run
    left incomplete, and has no attempt of its own yet, gets that run's last attempt on the model, marked
    ``inherited``: it informs the briefing, and nothing of this task settles it."""
    with store.reading() as conn:
        if conn is None:
            return None
        row = conn.execute("SELECT * FROM attempt WHERE task_id = ? ORDER BY n DESC LIMIT 1", (task_id,)).fetchone()
        inherited = row is None
        if row is None:
            row = conn.execute(
                "SELECT a.* FROM attempt a JOIN task t ON t.id = a.task_id JOIN task me ON me.binding_id = t.binding_id "
                "WHERE me.id = ? AND t.id != me.id ORDER BY a.started_at DESC LIMIT 1",
                (task_id,),
            ).fetchone()
        if row is None:
            return None
        # Answers belong to the product, not to the task that asked: one given after a later run took the
        # product over reaches that run's attempts too (decisions.py).
        answers = [
            {"id": d["id"], "question": d["question"], "answer": d["answer"]}
            for d in conn.execute(
                "SELECT d.id, d.question, d.answer FROM decision_need d JOIN task t ON t.id = d.task_id "
                "WHERE t.product_id = (SELECT product_id FROM task WHERE id = ?) AND d.state = 'answered' "
                "ORDER BY d.answered_at",
                (task_id,),
            )
        ]
        # Open questions this task took over from an earlier run's task (create_run): still waiting for a person.
        still_open = [
            {"id": d["id"], "question": d["question"]}
            for d in conn.execute("SELECT id, question FROM decision_need WHERE task_id = ? AND state = 'open' "
                                  "ORDER BY created_at", (task_id,))
        ]
    return {
        "id": row["id"], "n": row["n"], "turn_id": row["turn_id"], "state": row["state"], "outcome": row["outcome"],
        "finish_status": row["finish_status"], "finish": _load(row["finish"]),
        "gate_report": _load(row["gate_report"]), "answers": answers, "inherited": inherited, "open": still_open,
    }
