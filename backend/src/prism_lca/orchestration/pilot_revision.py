"""A pilot sent back before its family is released: its worker improves the same model, and the family waits again.

**The record.** A revision is an entry of the task's plan (``revisions``, the last one counts): the person's ``note``
(or None when the pilot is only brought up to date with knowledge entries that changed), ``after`` — the number of the
task's last attempt then, so everything later belongs to the revision —, ``spent``, what the task had cost, and
``entries``, the knowledge entries the model used at a version that no longer holds. The task goes back to the queue
and works on the model it built; attempts and the cost cap count from the revision (runs.py ``_tries``,
main/orchestration/taskWork.ts), and stay the same revision's over a stop, a restart or an answered decision.

**The model** waiting for review or accepted is ``stale`` from the click on, so nobody accepts it meanwhile and the
run's writes pass by as on any model being rebuilt. A run cancelled before the revision began gives it back as it was
(:func:`give_back`).

**What changed in the knowledge base** is answered entry by entry in the worker's finish, as a knowledge re-check's
entries are (:func:`unanswered`). Only an explicit "not_applicable" takes the use of an entry back (:func:`settle_uses`);
silence never does, and "unclear" leaves the model outdated.

**Who releases it.** A pilot sent back with a note waits for a person also in a run that releases its families itself:
that its checks pass does not say that the note was followed (:func:`to_be_seen`).
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (  # runs as a module: it imports this one
    basis,
    bindings,
    knowledge,
    runs,
)

MAX_NOTE = 2000
#: The states of a model a revision takes from a person's review.
REVIEWED = ("needs_review", "accepted")
#: How a model sent back reads in the review queue until its revision is published.
SENT_BACK = "Sent back at the pilots' release"
#: What a pilot sent back with a note keeps its family waiting for in a run that releases its families itself.
TO_BE_SEEN = "you sent it back: see what its worker changed for your note"


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def of_plan(plan: str | dict | None) -> list[dict]:
    """The revisions of a task, oldest first, from its plan."""
    body = _load(plan) if isinstance(plan, str) else plan
    return (body or {}).get("revisions") or []


def last(plan: str | dict | None) -> dict | None:
    found = of_plan(plan)
    return found[-1] if found else None


def to_be_seen(plan: str | None) -> bool:
    """Whether the task's last revision carries a person's note, whose result that person has to see."""
    return bool((last(plan) or {}).get("note"))


def changed_entries(conn: sqlite3.Connection, binding_id: str) -> list[dict]:
    """The entries the model used at a version that no longer holds: ``{id, used, version, how}``, ``version`` the
    entry's present one."""
    return [{"id": r["knowledge_id"], "used": r["used"], "version": r["version"], "how": r["how"]}
            for r in conn.execute(
                "SELECT u.knowledge_id, u.version AS used, u.how, k.version FROM knowledge_use u JOIN knowledge k "
                "ON k.id = u.knowledge_id WHERE u.binding_id = ? AND (k.state != 'active' OR k.version != u.version) "
                "ORDER BY u.knowledge_id", (binding_id,))]


# -- whether a pilot can be sent back --------------------------------------------------------------------------------
def refusal(conn: sqlite3.Connection, task: sqlite3.Row) -> str | None:
    """Why this pilot cannot be sent back, as a sentence; None when it can. ``task`` is a row of ``task``."""
    state = task["state"]
    if state == "waiting_for_decision":
        return "It waits for a decision: answer that, and its worker goes on."
    if state == "taken_over":
        return "You took its model over: change it yourself."
    if state not in ("finished", "needs_attention"):
        return "It is not built yet." if state not in runs.FINAL else "It was not built in this run."
    b = conn.execute("SELECT state, task_id FROM binding WHERE id = ?", (task["binding_id"],)).fetchone() \
        if task["binding_id"] else None
    if b is None or b["state"] == "deleted":
        return "It has no model."
    if b["task_id"] != task["id"] or conn.execute(
            "SELECT 1 FROM task t JOIN run r ON r.id = t.run_id WHERE t.product_id = ? AND t.id != ? AND r.state IN "
            f"('running','interrupted') AND t.state NOT IN ({','.join('?' * len(runs.FINAL))})",
            (task["product_id"], task["id"], *runs.FINAL)).fetchone():
        return "Another run has worked on its model since, or is about to."
    run = conn.execute("SELECT portfolio_id, profile_revision_id, rule_revision_id FROM run WHERE id = ?",
                       (task["run_id"],)).fetchone()
    product = conn.execute("SELECT current_revision_id FROM product WHERE id = ?", (task["product_id"],)).fetchone()
    moved = [] if product and product[0] == task["product_revision_id"] else ["product data"]
    moved += basis.moved_on(conn, run["portfolio_id"], run["profile_revision_id"], run["rule_revision_id"])
    if moved:
        return (f"Changed since this run started: {', '.join(moved)}. The run would build it on the earlier state; a "
                "new run builds it on the present one.")
    return None


def offer(conn: sqlite3.Connection, task: sqlite3.Row) -> dict:
    """What the release shows of sending this pilot back: ``refused`` (why not, or None), whether it can go back
    without a note (``outdated``: entries it used have changed), what was asked of it before, and whether its worker
    still has that before it (``open``)."""
    why, asked = refusal(conn, task), of_plan(task["plan"])
    return {"refused": why, "outdated": why is None and bool(changed_entries(conn, task["binding_id"])),
            "open": bool(asked) and task["state"] in ("queued", "interrupted", *runs.ACTIVE),
            "revisions": [{"at": r["at"], "note": r["note"]} for r in asked]}


# -- sending it back -------------------------------------------------------------------------------------------------
def send_back(conn: sqlite3.Connection, run_id: str, family: str, pilots: list[dict], to: str) -> list[dict]:
    """Send the named pilots (``{task_id, note}``) of ``family`` back for revision, their tasks to the state ``to``.
    Raises when one cannot go back, or has neither a note nor entries that changed."""
    if not pilots:
        raise PrismError("Name the pilot to revise.", code="revise_invalid", status_code=400)
    out = []
    for p in pilots:
        task = conn.execute("SELECT * FROM task WHERE id = ? AND run_id = ? AND COALESCE(role, 'pilot') = 'pilot' AND "
                            "COALESCE(family_key, '') = ?", (p.get("task_id"), run_id, family)).fetchone()
        if task is None or any(o["task_id"] == p.get("task_id") for o in out):
            raise PrismError("Name each pilot of the family once.", code="revise_invalid", status_code=400)
        name = conn.execute("SELECT json_extract(normalized, '$.name') FROM product_revision WHERE id = ?",
                            (task["product_revision_id"],)).fetchone()
        called = f"“{name[0]}”" if name and name[0] else "This pilot"
        if why := refusal(conn, task):
            raise PrismError(f"{called} cannot be revised. {why} Nothing was changed.", code="revise_refused",
                             status_code=409)
        note = str(p.get("note") or "").strip()[:MAX_NOTE] or None
        entries = changed_entries(conn, task["binding_id"])
        if note is None and not entries:
            raise PrismError(f"Say what should change in the model of {called}. Nothing was changed.",
                             code="revise_note_missing", status_code=400)
        _begin(conn, task, note, entries, to)
        out.append({"task_id": task["id"], "note": note})
    return out


def _begin(conn: sqlite3.Connection, task: sqlite3.Row, note: str | None, entries: list[dict], to: str) -> None:
    now = now_iso()
    was = conn.execute("SELECT state, stale_reason FROM binding WHERE id = ?", (task["binding_id"],)).fetchone()
    plan = _load(task["plan"]) or {}
    revision = {"at": now, "note": note, "after": task["attempts"], "spent": task["cost_usd"], "entries": entries,
                "was": {"task": task["state"], "result": task["result"], "note": task["note"],
                        "binding": was["state"], "stale_reason": was["stale_reason"]}}
    plan["revisions"] = [*(plan.get("revisions") or []), revision]
    conn.execute("UPDATE task SET state = ?, result = NULL, note = NULL, plan = ?, lease = lease + 1, updated_at = ? "
                 "WHERE id = ?", (to, json.dumps(plan, ensure_ascii=False), now, task["id"]))
    if was["state"] in REVIEWED:
        conn.execute("UPDATE binding SET state = 'stale', stale_reason = ?, updated_at = ? WHERE id = ?",
                     (f"{SENT_BACK}: {note}"[:500] if note else f"{SENT_BACK}.", now, task["binding_id"]))
    runs.event(conn, task["run_id"], task["id"], "sent_back",
               {"note": note, "entries": [e["id"] for e in entries]})


def give_back(conn: sqlite3.Connection, run_id: str) -> None:
    """The run is cancelled: a pilot sent back whose revision has not begun stands as before, its model with it
    (``stale`` when something it was built from moved on meanwhile). One whose worker has begun is cancelled like any
    other product, and its model stays outdated with the note as the reason."""
    for t in conn.execute("SELECT * FROM task WHERE run_id = ? AND state IN ('queued','interrupted') AND "
                          "json_extract(plan, '$.revisions') IS NOT NULL", (run_id,)).fetchall():
        plan = _load(t["plan"])
        r = last(plan)
        if r is None or t["attempts"] > r["after"]:
            continue
        was, now = r["was"], now_iso()
        plan["revisions"] = plan["revisions"][:-1]
        conn.execute("UPDATE task SET state = ?, result = ?, note = ?, plan = ?, updated_at = ? WHERE id = ?",
                     (was["task"], was["result"], was["note"], json.dumps(plan, ensure_ascii=False), now, t["id"]))
        state, reason = bindings.back_to(conn, t["binding_id"], was["binding"], was["stale_reason"])
        conn.execute("UPDATE binding SET state = ?, stale_reason = ?, updated_at = ? WHERE id = ? AND state = 'stale'",
                     (state, reason, now, t["binding_id"]))


def not_begun(conn: sqlite3.Connection, models: list[str]) -> list[sqlite3.Row]:
    """The bindings among ``models`` that wait for a revision which has not begun and were in a person's review
    before: what an edit outside the run (bindings.py ``edited``) takes out of it for good."""
    rows = conn.execute(
        "SELECT b.id, b.database, b.fingerprint, b.fp_schema, t.id AS task_id, t.plan, t.attempts FROM binding b "
        f"JOIN task t ON t.id = b.task_id WHERE b.database IN ({','.join('?' * len(models))}) AND b.state = 'stale' "
        "AND t.state NOT IN ('finished','cancelled') AND json_extract(t.plan, '$.revisions') IS NOT NULL",
        tuple(models)).fetchall()
    return [b for b in rows if (r := last(b["plan"])) and b["attempts"] <= r["after"] and r["was"]["binding"] in REVIEWED]


def edited(conn: sqlite3.Connection, rows: list[sqlite3.Row], reason: str) -> None:
    """These models (:func:`not_begun`) were changed outside the run: should it be cancelled now, they come back
    outdated for ``reason``, not as the model that was reviewed (:func:`give_back`)."""
    for b in rows:
        plan = _load(b["plan"])
        plan["revisions"][-1]["was"].update(binding="stale", stale_reason=reason)
        conn.execute("UPDATE task SET plan = ?, updated_at = ? WHERE id = ?",
                     (json.dumps(plan, ensure_ascii=False), now_iso(), b["task_id"]))


# -- what its worker is told, and answers ----------------------------------------------------------------------------
def briefed(conn: sqlite3.Connection, task: sqlite3.Row) -> dict | None:
    """The revision as the worker's briefing carries it: the note, whether the model was complete, where its attempts
    and its cost begin, and each changed entry as it was used and as it stands. None for a task never sent back."""
    r = last(task["plan"])
    if r is None:
        return None
    return {"note": r["note"], "after": r["after"], "spent": r["spent"], "entries": as_they_stand(conn, r["entries"]),
            "complete": r["was"]["binding"] != "incomplete"}


def as_they_stand(conn: sqlite3.Connection, changed: list[dict]) -> list[dict]:
    """Changed entries (:func:`changed_entries`) as a worker reads them: as the model used each, and as it stands."""
    entries = []
    for e in changed:
        now = conn.execute("SELECT * FROM knowledge WHERE id = ?", (e["id"],)).fetchone()
        if now is None:
            continue
        old = conn.execute("SELECT body FROM knowledge_version WHERE knowledge_id = ? AND version = ?",
                           (e["id"], e["used"])).fetchone()
        body = _load(now["body"]) or {}
        # As it stands now: an entry corrected again since the click is answered at the version in force.
        entries.append({**knowledge.brief(now), "used": e["used"], "how": e["how"],
                        "was": (_load(old["body"]) if old else {}).get("statement"),
                        "withdrawn": (body.get("withdrawn") or {}).get("reason") or "no reason given"
                        if now["state"] != "active" else None})
    return entries


def _answers(raw: Any) -> dict[str, dict]:
    return {str(a.get("id") or "").upper(): a for a in raw or [] if isinstance(a, dict)}


def unanswered(conn: sqlite3.Connection, task_id: str, raw: Any) -> str | None:
    """Why the ``done`` of a revision's worker does not stand yet: a changed entry it was handed has no answer, or is
    said to hold for the model without an apply at its present version. None for any other task."""
    task = conn.execute("SELECT plan, binding_id FROM task WHERE id = ?", (task_id,)).fetchone()
    r = last(task["plan"]) if task else None
    if not r or not r["entries"]:
        return None
    given = _answers(raw)
    missing, unbacked = [], []
    for e in r["entries"]:
        a = given.get(e["id"])
        if a is None or a.get("result") not in ("applied", "satisfied", "not_applicable", "unclear"):
            missing.append(e["id"])
        elif a["result"] in ("applied", "satisfied") and e["id"] in {
                c["id"] for c in changed_entries(conn, task["binding_id"])}:
            unbacked.append(e["id"])
    parts = []
    if missing:
        parts.append("Send finish again, answering every entry of <changed_entries> in its knowledge list — applied, "
                     "satisfied, not_applicable or unclear, each with its reason. Not answered: "
                     f"{', '.join(missing[:20])}.")
    if unbacked:
        parts.append("\"applied\" and \"satisfied\" stand for an entry your model uses at its present version; not "
                     f"applied at it: {', '.join(unbacked[:20])}. Call apply with the version in force first (a "
                     "withdrawn entry cannot be applied: answer \"not_applicable\" once the model rests on something "
                     "else), or answer what holds instead.")
    return " ".join(parts) or None


def unclear(task: sqlite3.Row, raw: Any) -> list[str]:
    """The changed entries its worker left "unclear": the model stays outdated for them, also where an earlier attempt
    of the revision had already applied the present version."""
    r = last(task["plan"])
    given = _answers(raw)
    return [e["id"] for e in (r["entries"] if r else []) if (given.get(e["id"]) or {}).get("result") == "unclear"]


def settle_uses(conn: sqlite3.Connection, task: sqlite3.Row, raw: Any) -> list[str]:
    """At the publish of a revision, before what the model is built against is read: take back the uses of the changed
    entries its worker answered "not_applicable", unless the model used the entry anew since. The same for a work order's
    worker, which is handed the changed entries as they stand and may leave them unanswered: its answer counts at the
    version in force. The ids taken back."""
    given = _answers(raw)
    order = task["strategy"] == "agent"
    asked = {e["id"] for e in (last(task["plan"]) or {}).get("entries") or []}
    gone = [e["id"] for e in changed_entries(conn, task["binding_id"])
            if (a := given.get(e["id"])) and a.get("result") == "not_applicable"
            and (a.get("version") == e["version"] if order else e["id"] in asked)]
    for kid in gone:
        conn.execute("DELETE FROM knowledge_use WHERE binding_id = ? AND knowledge_id = ?", (task["binding_id"], kid))
    if gone:
        runs.event(conn, task["run_id"], task["id"], "uses_taken_back",
                   {kid: str(given[kid].get("reason") or "")[:1000] for kid in gone})
    return gone
