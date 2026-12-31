"""Another try for a product that stopped before any worker began on it.

Such a task needs a person (``needs_attention``) without an attempt: its model could not be made — the store was
locked, its precedent was gone. Nothing was spent and nothing decided, so the person's look can end in "again": the
task goes back to the queue of its run, or waits with a paused run for Resume. After an attempt the limit on attempts
holds (runs.py ``MAX_ATTEMPTS``), and a work order's target is taken up again by its follow-up. A run that has ended
takes nothing up again; the product then goes into a new one.
"""
from __future__ import annotations

import sqlite3

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import pilot_release, runs, store

#: Why a run paused for the pilots' release waits once one of its products is to be tried again.
WAITS = "A product to try again waits for Resume."


def refusal(conn: sqlite3.Connection, task: sqlite3.Row, run: sqlite3.Row) -> str | None:
    """Why this task gets no other try, as a sentence; None when it does."""
    if task["state"] != "needs_attention":
        return "It does not wait for a person's look any more."
    if task["attempts"]:
        return "A worker has already tried it in this run."
    if run["kind"] is not None:
        return "It belongs to a work order: follow the order up instead."
    if run["state"] not in ("running", "interrupted"):
        return "Its run has ended: build it in a new run."
    if why := runs.why_left_out(conn, run["portfolio_id"], task["product_id"], run["id"]):
        return f"{why[0].upper()}{why[1:]}."
    return None


def _take_up_step(conn: sqlite3.Connection, task: sqlite3.Row, now: str) -> None:
    """The step that makes the task's model, taken up where it stopped: under its old birth id the next try finds
    what a copy cut off has left and clears it away, instead of leaving it among the models. A model that was made and
    then deleted is a step of the past — trying again is the person's word to build it anew."""
    gone = conn.execute("SELECT 1 FROM binding WHERE id = ? AND state = 'deleted'", (task["binding_id"],)).fetchone()
    if gone:
        conn.execute("UPDATE task SET binding_id = NULL WHERE id = ?", (task["id"],))
        conn.execute("UPDATE operation SET state = 'conflict', updated_at = ? "
                     "WHERE task_id = ? AND kind = 'provision' AND state = 'planned'", (now, task["id"]))
        return
    last = conn.execute("SELECT id, state FROM operation WHERE task_id = ? AND kind = 'provision' "
                        "ORDER BY created_at DESC, rowid DESC LIMIT 1", (task["id"],)).fetchone()
    if last is not None and last["state"] == "conflict":
        conn.execute("UPDATE operation SET state = 'planned', note = NULL, updated_at = ? WHERE id = ?",
                     (now, last["id"]))


def retry(task_id: str) -> dict:
    """Put the task back into its run's queue. Raises, with nothing changed, when it gets no other try."""
    with store.writing() as conn:
        task = conn.execute("SELECT * FROM task WHERE id = ?", (task_id,)).fetchone()
        if task is None:
            raise PrismError("No task with this id in this workspace.", code="orchestration_not_found",
                             status_code=404)
        run = conn.execute("SELECT * FROM run WHERE id = ?", (task["run_id"],)).fetchone()
        if why := refusal(conn, task, run):
            raise PrismError(f"This product cannot be tried again. {why}", code="retry_refused", status_code=409)
        for_pilots = run["state"] == "interrupted" and pilot_release.waiting_for_release(conn, run["id"])
        now, to = now_iso(), "queued" if run["state"] == "running" else "interrupted"
        conn.execute("UPDATE task SET state = ?, note = NULL, lease = lease + 1, updated_at = ? WHERE id = ?",
                     (to, now, task_id))
        _take_up_step(conn, task, now)
        conn.execute("UPDATE run SET updated_at = ? WHERE id = ?", (now, run["id"]))
        if for_pilots and not pilot_release.waiting_for_release(conn, run["id"]):
            conn.execute("UPDATE run SET pause_rule = 'user', note = ? WHERE id = ?", (WAITS, run["id"]))
        runs.event(conn, run["id"], task_id, "tried_again", {"note": task["note"]})
        return runs.task_inside(conn, task_id)
