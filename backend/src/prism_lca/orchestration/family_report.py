"""A worker's report that its product belongs to another family, and a person's answer to it.

**The report.** A worker that finds its product is not of its family's kind — the family was cut wrong, or the
product put in the wrong one — says so before it builds anything: a model built from the wrong family's template,
and what its worker learns written into that family, helps nobody. The main process deletes the task's model
first (its copy, or the worker's own start, never a published model); then :func:`report` records a decision need
of the kind ``family`` (the family it names, or none, and the reason), lets go of the deleted binding, of the
step that made it and of the task's start, and ends the attempt as waiting, so the task waits for a person. :func:`report` with ``check`` says
before the deletion whether the report may be made at all, so that a refusal never costs the model. The deleted
model's assumptions are settled as dropped, as a discarded copy's are (precedents.py), so a fresh model of the
product inherits its own. Reports from the same family naming the same family are one group: one answer moves them
all; reports that name no family stay single, since two products that fit none need not fit the same one.
Until it is answered nothing is built for the product: a later run does not take it (runs.py), and a task that finds
the report open when it comes back to the queue waits instead of being handed out (runs.take_next).

**The answer** (:func:`answer`) is an action, not a text: move the products to a family (one of the portfolio's,
or a new one), or keep them where they are. Moving sets the family as a person's choice (classify.py) and gives
each waiting task the new family: a follower of it when its pilots were released before, a follower that waits
for their release while they are built in this run and not released yet, and otherwise the task ends — the next run
builds the product as the new family's pilot (also when a person left the family out at its release). Keeping confirms the family; the task starts afresh there, and is not offered the
report again. Either way the asking tasks go on as any answered decision does (decisions.py).

**A pilot that reports** leaves its family without one. When no other pilot of the family is left in the run (one
that has reported itself does not count), the family's next product by the pilot choice takes its place at once, so
the wave does not stop for the answer.
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    best_seller,
    classify,
    decisions,
    pilot_release,
    pilots,
    precedents,
    store,
)
from prism_lca.orchestration.decisions import FAMILY_REPORT as KIND
from prism_lca.orchestration.decisions import is_family_report
from prism_lca.orchestration.portfolios import check_portfolio
from prism_lca.orchestration.runs import FINAL, event
from prism_lca.orchestration.worker_notes import fresh_id

MAX_REASON = 1000
#: The word a worker uses when no family of the portfolio fits.
NONE = "none"
#: Families a refusal lists when the worker named one the portfolio does not have.
LISTED = 60
#: Binding states of a model that was never published: the only ones a report may delete.
UNPUBLISHED = ("incomplete", "deleted")
#: How many of the family's other products the worker is shown by name.
MEMBERS = 8


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def kept_in(conn: sqlite3.Connection, product_id: str) -> str | None:
    """The family a person kept the product in after a report, if one did."""
    row = conn.execute(
        "SELECT d.body FROM decision_need d JOIN task t ON t.id = d.task_id WHERE t.product_id = ? "
        "AND d.state = 'answered' AND d.became = 'kept' ORDER BY d.answered_at DESC LIMIT 1", (product_id,)).fetchone()
    return (_load(row["body"]) or {}).get("from") if row else None


def waits_for_move(conn: sqlite3.Connection, product_id: str) -> bool:
    """Whether a report that the product belongs to another family is still open."""
    return conn.execute(
        "SELECT 1 FROM decision_need d JOIN task t ON t.id = d.task_id WHERE t.product_id = ? AND d.state = 'open' "
        "AND json_extract(d.body, '$.kind') = ?", (product_id, KIND)).fetchone() is not None


def _pilot_left(conn: sqlite3.Connection, run_id: str, family: str, but: str) -> bool:
    """Whether the run has a pilot of the family besides ``but`` that is built or still to build: not ended unbuilt,
    and not itself reported to belong to another family."""
    return conn.execute(
        "SELECT 1 FROM task t WHERE t.run_id = ? AND t.id != ? AND COALESCE(t.role, 'pilot') = 'pilot' "
        "AND t.family_key = ? AND t.state NOT IN ('cancelled', 'failed') AND NOT EXISTS (SELECT 1 FROM decision_need d "
        "WHERE d.task_id = t.id AND d.state = 'open' AND json_extract(d.body, '$.kind') = ?)",
        (run_id, but, family, KIND)).fetchone() is not None


def offered(conn: sqlite3.Connection, task: sqlite3.Row) -> bool:
    """Whether the task's worker may report: a build (no work order, no maintenance) of a product with a family,
    whose model was never published, and that no person has kept in its family after an earlier report."""
    if task["strategy"] or not task["family_key"]:
        return False
    if task["binding_id"]:
        state = conn.execute("SELECT state FROM binding WHERE id = ?", (task["binding_id"],)).fetchone()
        if state is not None and state["state"] not in UNPUBLISHED:
            return False
    return kept_in(conn, task["product_id"]) is None


def check_of(conn: sqlite3.Connection, task: sqlite3.Row) -> dict | None:
    """What the worker compares its product with, when it may report it (:func:`offered`): the family's other
    products, those with a model a person released or accepted first, and the portfolio's other families, those filed
    under the product's own category first. The family's path in the briefing cannot tell: the product hangs in the
    tree below its own category, with its family as the leaf, whichever family that is."""
    if not offered(conn, task):
        return None
    portfolio_id, family = task["portfolio_id"], task["family_key"]
    members = [r["name"] for r in conn.execute(
        "SELECT COALESCE(json_extract(rv.normalized, '$.name'), p.external_key) AS name FROM product p "
        "LEFT JOIN product_revision rv ON rv.id = p.current_revision_id "
        "WHERE p.portfolio_id = ? AND lower(p.family_key) = lower(?) AND p.id != ? "
        "ORDER BY EXISTS (SELECT 1 FROM binding b WHERE b.product_id = p.id AND b.state IN ('accepted', 'needs_review')) "
        "DESC, lower(name) LIMIT ?", (portfolio_id, family, task["product_id"], MEMBERS))]
    count = conn.execute("SELECT COUNT(*) FROM product WHERE portfolio_id = ? AND lower(family_key) = lower(?) "
                         "AND id != ?", (portfolio_id, family, task["product_id"])).fetchone()[0]
    # Siblings of the product's own leaf: the families other products of its category were filed in.
    near = [r["family_key"] for r in conn.execute(
        "SELECT DISTINCT s.family_key FROM product p JOIN tree_node n ON n.id = p.node_id "
        "JOIN tree_node s ON s.portfolio_id = n.portfolio_id AND s.parent_id IS n.parent_id "
        "WHERE p.id = ? AND s.family_key IS NOT NULL AND lower(s.family_key) != lower(?) ORDER BY lower(s.family_key)",
        (task["product_id"], family))]
    taken = {f.lower() for f in near} | {family.lower()}
    rest = [f["name"] for f in classify.families(conn, portfolio_id) if f["name"].lower() not in taken]
    room = max(LISTED - len(near), 0)
    return {"family": family, "members": members, "member_count": count, "near": near[:LISTED],
            "families": rest[:room], "more": max(len(near) - LISTED, 0) + max(len(rest) - room, 0)}


def _target(conn: sqlite3.Connection, portfolio_id: str, named: str, current: str) -> str | None:
    """The family the worker named, in the portfolio's spelling; None for "none" or nothing named."""
    text = " ".join(str(named or "").split())
    if not text or text.lower() == NONE:
        return None
    row = None
    # A worker may name the family by its path ("Oral care > Toothpaste"): its last part is the family.
    for name in dict.fromkeys((text, re.split(r"\s*[>›]\s*", text)[-1])):
        row = row or conn.execute("SELECT family_key FROM product WHERE portfolio_id = ? AND lower(family_key) = "
                                  "lower(?) LIMIT 1", (portfolio_id, name)).fetchone()
    if row is None:
        names = [f["name"] for f in classify.families(conn, portfolio_id) if f["name"].lower() != current.lower()]
        listed = "; ".join(names[:LISTED]) + (f" (and {len(names) - LISTED} more)" if len(names) > LISTED else "")
        raise PrismError(f"This portfolio has no family “{text}”. Its families: {listed}. Name one of them, or "
                         f'"{NONE}" when none fits.', code="family_report_invalid", status_code=400)
    if row["family_key"].lower() == current.lower():
        raise PrismError(f"“{current}” is the product's family already: build it there.",
                         code="family_report_invalid", status_code=400)
    return row["family_key"]


def report(task_id: str, attempt_id: str, family: Any, reason: Any, check: bool = False) -> dict:
    """Record the report once the main process has deleted the task's model (see the module docstring); with
    ``check``, only say whether it may be made, writing nothing. Returns the model to delete (``database``, None
    when there is none any more), the family named (None for none), and ``already`` when it was recorded before."""
    why = " ".join(str(reason or "").split())[:MAX_REASON]
    if not why:
        raise PrismError("wrong_family needs the reason: what the product is, and why it does not belong to its family.",
                         code="family_report_invalid", status_code=400)
    with store.writing() as conn:
        t = conn.execute(
            "SELECT t.*, r.portfolio_id FROM task t JOIN run r ON r.id = t.run_id WHERE t.id = ?", (task_id,)
        ).fetchone()
        attempt = conn.execute("SELECT task_id, state FROM attempt WHERE id = ?", (attempt_id,)).fetchone()
        if t is None or attempt is None or attempt["task_id"] != task_id:
            raise PrismError("No such attempt of this task.", code="orchestration_not_found", status_code=404)
        mine = conn.execute("SELECT id, body FROM decision_need WHERE attempt_id = ? AND json_extract(body, '$.kind') = ?",
                            (attempt_id, KIND)).fetchone()
        if mine is not None:
            return {"database": None, "family": (_load(mine["body"]) or {}).get("to"), "already": True, "id": mine["id"]}
        if attempt["state"] != "running":
            raise PrismError("This attempt has already ended.", code="attempt_ended", status_code=409)
        kept = kept_in(conn, t["product_id"])
        if kept is not None:
            raise PrismError(f"A person decided after an earlier report that it belongs to “{kept}”: build it there.",
                             code="family_report_kept", status_code=409)
        if not offered(conn, t):
            raise PrismError("This task cannot report its family: it does not build a new model of a product with "
                             "a family.", code="family_report_invalid", status_code=409)
        to = _target(conn, t["portfolio_id"], family, t["family_key"])
        binding = conn.execute("SELECT id, database, state FROM binding WHERE id = ?", (t["binding_id"],)).fetchone() \
            if t["binding_id"] else None
        live = binding["database"] if binding is not None and binding["state"] != "deleted" else None
        if check:
            return {"database": live, "family": to, "already": False}
        if live is not None:
            raise PrismError(f"The model “{live}” still stands: nothing is recorded. Call wrong_family again; it "
                             "deletes the model first.", code="family_report_model_stands", status_code=409)
        need = _record(conn, t, attempt_id, to, why)
    return {"database": None, "family": to, "already": False, "id": need}


def _record(conn: sqlite3.Connection, t: sqlite3.Row, attempt_id: str, to: str | None, why: str) -> str:
    """The need, the task let go of its binding and start, its place as pilot taken, and the attempt ended."""
    src = t["family_key"]
    question = (f"Does it belong to “{to}” rather than to “{src}”?" if to
                else f"It belongs to none of the portfolio's families, not to “{src}”: which family is it?")
    group = None if to is None else conn.execute(
        "SELECT COALESCE(d.group_id, d.id) AS gid FROM decision_need d JOIN task o ON o.id = d.task_id JOIN run r "
        "ON r.id = o.run_id WHERE r.portfolio_id = ? AND d.state = 'open' AND json_extract(d.body, '$.kind') = ? "
        "AND json_extract(d.body, '$.from') = ? AND COALESCE(json_extract(d.body, '$.to'), '') = ? "
        "ORDER BY d.created_at LIMIT 1", (t["portfolio_id"], KIND, src, to or "")).fetchone()
    need = fresh_id(conn, "decision_need", "D-")
    body = {"kind": KIND, "from": src, "to": to, "reason": why}
    now = now_iso()
    conn.execute("INSERT INTO decision_need (id, task_id, attempt_id, question, body, state, created_at, group_id) "
                 "VALUES (?, ?, ?, ?, ?, 'open', ?, ?)",
                 (need, t["id"], attempt_id, question, json.dumps(body, ensure_ascii=False), now,
                  group["gid"] if group else None))
    if t["binding_id"]:
        precedents.drop_on_model(conn, t["binding_id"], "The model was deleted: the product was reported to belong "
                                 f"to another family. {why}")
    # The step that made the deleted model was carried out; left open, the next model would take its birth id.
    conn.execute("UPDATE operation SET state = 'done', note = ?, updated_at = ? WHERE task_id = ? AND kind = "
                 "'provision' AND state = 'planned'", ("Its model was deleted by a family report.", now, t["id"]))
    plan = _load(t["plan"]) or {}
    plan.pop("start", None)
    conn.execute("UPDATE task SET binding_id = NULL, plan = ? WHERE id = ?", (json.dumps(plan), t["id"]))
    summary = (f"Reported that the product belongs to “{to}”" if to else
               "Reported that the product belongs to none of the portfolio's families") + f", not to “{src}”: {why}"
    conn.execute("UPDATE attempt SET finish_status = 'waiting', finish = ? WHERE id = ?",
                 (json.dumps({"status": "waiting", "summary": summary, "wrong_family": body}, ensure_ascii=False),
                  attempt_id))
    event(conn, t["run_id"], t["id"], "wrong_family", {"id": need, "from": src, "to": to, "reason": why})
    _stand_in(conn, t)
    return need


def _stand_in(conn: sqlite3.Connection, t: sqlite3.Row) -> None:
    """A reporting pilot's place goes to the family's next product by the pilot choice, unless another pilot of
    the family is left in the run."""
    if (t["role"] or "pilot") != "pilot" or not t["family_key"]:
        return
    if _pilot_left(conn, t["run_id"], t["family_key"], t["id"]):
        return
    waiting = conn.execute(
        "SELECT id, product_id, plan FROM task WHERE run_id = ? AND role = 'follower' AND family_key = ? "
        "AND state IN ('queued', 'interrupted') AND json_extract(plan, '$.start') IS NULL ORDER BY sort",
        (t["run_id"], t["family_key"])).fetchall()
    if not waiting:
        return
    rows = pilots.products_of(conn, t["portfolio_id"], [w["product_id"] for w in waiting])
    # Planned as if the family had never been released and built one pilot: the choice of pilots.py.
    profile = conn.execute("SELECT p.body FROM run r JOIN profile_revision p ON p.id = r.profile_revision_id "
                           "WHERE r.id = ?", (t["run_id"],)).fetchone()
    roles = pilots.plan_roles(conn, t["portfolio_id"], rows,
                              {"pilots_per_family": 1, "best_seller_by": best_seller.figure_of(
                                  _load(profile["body"]) if profile else None)})
    pick = next((w for w in waiting if roles.get(w["product_id"], {}).get("role") == "pilot"), None)
    if pick is None:
        return
    rank = (_load(t["plan"]) or {}).get("rank", 1)
    plan = {**(_load(pick["plan"]) or {}), "why": "It takes the place of its family's pilot, which was reported to "
            "belong to another family.", "rank": rank}
    plan.pop("wave", None)
    plan.pop("after", None)
    conn.execute("UPDATE task SET role = 'pilot', plan = ? WHERE id = ?", (json.dumps(plan), pick["id"]))
    event(conn, t["run_id"], pick["id"], "pilot_stand_in", {"for": t["id"]})


# -- the answer ----------------------------------------------------------------------------------------
def answer(portfolio_id: str, group_id: str, action: str, family: Any, by: str) -> dict:
    """Move the group's products to ``family``, or keep them in their family (``action`` "move" or "keep")."""
    if action not in ("move", "keep"):
        raise PrismError(f"'{action}' is no answer to a family report: move or keep.", code="decision_invalid")
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        needs = [r for r in decisions.open_needs(conn, portfolio_id)
                 if (r["group_id"] or r["id"]) == group_id and is_family_report(r)]
        if not needs:
            raise PrismError("This report is no longer open: it was answered meanwhile.", code="decision_answered",
                             status_code=409)
        src = (_load(needs[0]["body"]) or {}).get("from")
        if action == "keep":
            to, text = src, f"A person kept it in “{src}”: it belongs there. Build it as one of that family's products."
        else:
            if not str(family or "").strip():
                raise PrismError("Name the family to move the products to.", code="family_empty")
            to = classify.family_name(conn, portfolio_id, family)
            if to.lower() == str(src or "").lower():
                raise PrismError(f"“{src}” is their family already: keep them there instead.",
                                 code="decision_invalid")
            text = f"A person moved it to “{to}”."
        products = list(dict.fromkeys(n["product_id"] for n in needs))
        classify.set_family(conn, portfolio_id, products, to, "confirmed")
        now = now_iso()
        for n in needs:
            conn.execute("UPDATE decision_need SET state = 'answered', answer = ?, answered_at = ?, answered_by = ?, "
                         "became = ? WHERE id = ? AND state = 'open'",
                         (text, now, by or "person", "kept" if action == "keep" else "moved", n["id"]))
        moved = []
        for task_id in dict.fromkeys(n["task_id"] for n in needs):
            if action == "move":
                ended = _into(conn, portfolio_id, task_id, to)
                if ended:
                    moved.append(ended)
                    continue
            moved.append(decisions.go_on(conn, task_id, needs[0]["question"], text))
    return {"answered": [n["id"] for n in needs], "family": to, "tasks": moved}


def _into(conn: sqlite3.Connection, portfolio_id: str, task_id: str, family: str) -> dict | None:
    """The waiting task in its new family: a follower that goes on (None), or ended when the family has no
    pilot released before nor one in this run that waits for its release."""
    t = conn.execute("SELECT t.*, r.phase FROM task t JOIN run r ON r.id = t.run_id WHERE t.id = ?",
                     (task_id,)).fetchone()
    if t["state"] in FINAL:
        return {"task_id": task_id, "to": t["state"], "why": "it had ended"}
    plan = {k: v for k, v in (_load(t["plan"]) or {}).items() if k not in ("start", "rank", "after", "wave", "why")}
    # A family a person left out of this run does not build in it, whoever released it before.
    out = family in pilot_release.left_out(conn, t["run_id"])
    if not out and family in pilots.released_families(conn, portfolio_id, pilot_release.automatic(conn, t["run_id"])):
        plan.update(why=f"A person moved it to “{family}”, whose pilots were released before.", wave=True)
    # Nor does one that is not released once the pilot wave is over.
    elif not out and t["phase"] == "pilots" and _pilot_left(conn, t["run_id"], family, task_id):
        plan.update(why=f"A person moved it to “{family}”; it follows that family's pilots.", wave=False)
    else:
        note = (f"Moved to “{family}”, which has no released pilot yet: the next run builds it as that family's "
                "pilot.")
        conn.execute("UPDATE task SET state = 'cancelled', family_key = ?, note = ?, updated_at = ? WHERE id = ?",
                     (family, note, now_iso(), task_id))
        event(conn, t["run_id"], task_id, "cancelled", {"moved_to": family})
        return {"task_id": task_id, "to": "cancelled", "why": note}
    conn.execute("UPDATE task SET role = 'follower', family_key = ?, plan = ? WHERE id = ?",
                 (family, json.dumps(plan), task_id))
    event(conn, t["run_id"], task_id, "moved", {"family": family})
    return None
