"""Decision needs asked as one group, and a person's answer for the whole group.

**Grouping.** A worker asking a question that an open need of its family already asks (by the words they
share, as knowledge topics are compared) is refused with that need, until it says ``same_as`` (the same
choice: it joins that need's group) or ``distinct_from`` (a different one). The group is named by the need
it was asked first as (``group_id``). Twenty products waiting for "Pump dispenser: PP or HDPE?" are one
line in the review queue, answered once.

**Answering.** The answer goes to every open need of the group, and may become a knowledge entry of the
family (a person's entry, valid at once). Answers belong to the product, not to the task that asked: the
next attempt on the product reads every answer given for it (runs.py ``previous_attempt``). Then each task
that asked:

- has another need still open → it waits on;
- a newer task of a later run took the product over → the old task is closed (``cancelled``, with why). The
  newer one reads the answer at its next attempt; if it has published its model already, that model is
  ``stale``: it was built without the answer;
- otherwise it waits no more: ``queued`` in a run that works, ``interrupted`` in a paused run, and a run that
  had ended is paused again (rule ``decisions``) — Resume is a click, so nothing goes on the network without one.

**Family reports** (family_report.py) are needs of their own kind: grouped by the family they come from and the one
they name, never by their words, and answered by moving the products or keeping them, never by a text.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import knowledge, product_doubts, store
from prism_lca.orchestration.portfolios import check_portfolio
from prism_lca.orchestration.runs import FINAL, event

#: Share of the shorter question's words another question must have for the two to be "similar".
SIMILAR = 0.6
#: Task states of a task that has not ended.
NOT_OVER = ("queued", "interrupted", "provisioning", "running", "gating", "publishing", "waiting_for_decision")
DECISIONS_NOTE = "Products got the answer to their decision. Resume the run to build them on."
MAX_ANSWER = 2000
#: The ``kind`` in the body of a need that reports a product in the wrong family (family_report.py).
FAMILY_REPORT = "family"


def _words(text: str) -> set[str]:
    return {w for w in knowledge.norm(text).split() if len(w) >= knowledge.MIN_WORD}


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def is_family_report(row: sqlite3.Row | dict) -> bool:
    return (_load(row["body"]) or {}).get("kind") == FAMILY_REPORT


def _context(conn: sqlite3.Connection, attempt_id: str) -> sqlite3.Row:
    return conn.execute(
        "SELECT a.task_id, t.run_id, t.family_key, r.portfolio_id FROM attempt a JOIN task t ON t.id = a.task_id "
        "JOIN run r ON r.id = t.run_id WHERE a.id = ?", (attempt_id,)).fetchone()


def open_needs(conn: sqlite3.Connection, portfolio_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT d.*, t.family_key, t.product_id, t.run_id FROM decision_need d JOIN task t ON t.id = d.task_id "
        "JOIN run r ON r.id = t.run_id WHERE r.portfolio_id = ? AND d.state = 'open' ORDER BY d.created_at",
        (portfolio_id,)).fetchall()


def group_for(conn: sqlite3.Connection, attempt_id: str, question: str, same_as: str | None,
              distinct_from: list[str]) -> str | None:
    """The group a new need joins (None: it starts its own). Raises a refusal naming the similar open needs
    of the family when the worker has not said whether its question is one of them."""
    ctx = _context(conn, attempt_id)
    rows = [r for r in open_needs(conn, ctx["portfolio_id"])
            if r["task_id"] != ctx["task_id"] and not is_family_report(r)]
    if same_as:
        want = same_as.strip().upper()
        hit = next((r for r in rows if r["id"].upper() == want), None)
        if hit is None:
            raise PrismError(f"{same_as} is no open decision need of another product in this portfolio. Leave "
                             "same_as out to ask your own.", code="decision_invalid", status_code=400)
        return hit["group_id"] or hit["id"]
    skip = {d.strip().upper() for d in distinct_from}
    mine = _words(question)
    similar = []
    for r in rows:
        if (r["family_key"] or "") != (ctx["family_key"] or "") or r["id"].upper() in skip:
            continue
        if (r["group_id"] or r["id"]).upper() in skip:
            continue
        theirs = _words(r["question"])
        shared = len(mine & theirs) / max(1, min(len(mine), len(theirs)))
        if mine and theirs and shared >= SIMILAR:
            similar.append(r)
    if similar:
        seen: dict[str, sqlite3.Row] = {}
        for r in similar:
            seen.setdefault(r["group_id"] or r["id"], r)
        listed = "; ".join(f'{gid}: “{r["question"]}”' for gid, r in list(seen.items())[:5])
        ids = ", ".join(list(seen)[:5])
        raise PrismError(
            f"Another product of this family already waits for a similar decision — {listed}. If yours is the same "
            f"choice, call need_decision again with same_as: \"{next(iter(seen))}\", and one answer will settle "
            f"both. If it is a different choice, call it again with distinct_from: [{ids}].",
            code="decision_similar", status_code=409)
    return None


# -- the queue's view ------------------------------------------------------------------------------------
def open_groups(conn: sqlite3.Connection, portfolio_id: str) -> list[dict]:
    groups: dict[str, dict] = {}
    members: dict[str, list[str]] = {}
    for r in open_needs(conn, portfolio_id):
        gid = r["group_id"] or r["id"]
        body = _load(r["body"]) or {}
        g = groups.get(gid)
        if g is None:
            g = groups[gid] = {"group_id": gid, "question": r["question"], "family": r["family_key"],
                               "affects": [], "consequences": [], "options": [], "info_needed": [],
                               "products": [], "needs": [], "runs": set()}
            if body.get("kind") == FAMILY_REPORT:
                g["report"] = {"from": body.get("from"), "to": body.get("to"), "reasons": []}
            members[gid] = []
        if "report" in g:
            g["report"]["reasons"].append({"product_id": r["product_id"], "reason": body.get("reason") or ""})
        g["needs"].append(r["id"])
        g["runs"].add(r["run_id"])
        for field, key in (("affects", "affects"), ("consequences", "consequence"), ("info_needed", "info_needed")):
            text = str(body.get(key) or "").strip()
            if text and text not in g[field]:
                g[field].append(text)
        for opt in body.get("options") or []:
            if str(opt).strip() and str(opt) not in g["options"]:
                g["options"].append(str(opt))
        if r["product_id"] not in members[gid]:
            members[gid].append(r["product_id"])
    # Every waiting product is named, read in bulk: an answer applies to all of them, so the person sees whom
    # it reaches before giving it.
    products: dict[str, dict] = {}
    ids = list({pid for ids in members.values() for pid in ids})
    for i in range(0, len(ids), 500):
        part = ids[i:i + 500]
        for p in conn.execute(
                "SELECT p.id, p.external_key, json_extract(rv.normalized, '$.name') AS name FROM product p "
                f"LEFT JOIN product_revision rv ON rv.id = p.current_revision_id WHERE p.id IN ({','.join('?' * len(part))})",
                part):
            products[p["id"]] = {"id": p["id"], "key": p["external_key"], "name": p["name"]}
    # The delivered values the waiting workers doubt: whoever answers can judge them along with it.
    doubts = [d for d in product_doubts.listing(conn, portfolio_id) if d["state"] == product_doubts.SUSPECTED] \
        if groups else []
    out = []
    for gid, g in groups.items():
        g["runs"] = len(g["runs"])
        g["options"] = g["options"][:10]
        g["product_count"] = len(members[gid])
        g["products"] = [products[pid] for pid in members[gid] if pid in products]
        g["doubts"] = [] if "report" in g else [d for d in doubts if d["product_id"] in members[gid]]
        out.append(g)
    out.sort(key=lambda g: -g["product_count"])
    return out


# -- answering -----------------------------------------------------------------------------------------
def answer(portfolio_id: str, group_id: str, text: Any, by: str, save_as_knowledge: bool,
           verdicts: list[dict] | None = None) -> dict:
    """Answer every open need of the group; each asking task goes on as the module says. ``verdicts`` (``id``,
    ``verdict``, ``right_value``) judge delivered values its workers doubt, with the answer or not at all."""
    answer_text = str(text or "").strip()[:MAX_ANSWER]
    if not answer_text:
        raise PrismError("Write the answer.", code="decision_invalid")
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        needs = [r for r in open_needs(conn, portfolio_id) if (r["group_id"] or r["id"]) == group_id]
        if not needs:
            raise PrismError("This decision is no longer open: it was answered or withdrawn meanwhile.",
                             code="decision_answered", status_code=409)
        if is_family_report(needs[0]):
            raise PrismError("This report is answered by moving its products to a family or keeping them, not by "
                             "a text.", code="decision_family_report", status_code=409)
        for v in verdicts or []:
            product_doubts.judge(conn, portfolio_id, v["id"], v["verdict"], v["right_value"], by)
        became = "once"
        entry = None
        if save_as_knowledge:
            family = needs[0]["family_key"]
            try:
                entry = knowledge.write(
                    conn, portfolio_id,
                    {"topic": needs[0]["question"][:200], "statement": answer_text, "estimated": False,
                     "basis": "A person's answer to the decision the workers asked for.",
                     "scope": {"family": family or ""}},
                    {"kind": "person", "role": "person", "label": by or "person"}, default_family=family)
            except knowledge.Refusal as r:
                raise PrismError(
                    r.message + " Answer without saving it as knowledge, or correct that entry on the Knowledge tab.",
                    code=r.code, status_code=409) from None
            became = f"knowledge:{entry['id']}"
        now = now_iso()
        for n in needs:
            conn.execute("UPDATE decision_need SET state = 'answered', answer = ?, answered_at = ?, answered_by = ?, "
                         "became = ? WHERE id = ? AND state = 'open'", (answer_text, now, by or "person", became, n["id"]))
        moved = [go_on(conn, task_id, needs[0]["question"], answer_text)
                 for task_id in dict.fromkeys(n["task_id"] for n in needs)]
    return {"answered": [n["id"] for n in needs], "became": became, "knowledge": entry, "tasks": moved}


def go_on(conn: sqlite3.Connection, task_id: str, question: str, answer_text: str) -> dict:
    task = conn.execute("SELECT t.*, r.state AS run_state, r.created_at AS run_created FROM task t JOIN run r "
                        "ON r.id = t.run_id WHERE t.id = ?", (task_id,)).fetchone()
    if conn.execute("SELECT 1 FROM decision_need WHERE task_id = ? AND state = 'open'", (task_id,)).fetchone():
        return {"task_id": task_id, "to": task["state"], "why": "another decision of it is still open"}
    newer = conn.execute(
        "SELECT t.id, t.state, t.binding_id, r.title FROM task t JOIN run r ON r.id = t.run_id WHERE t.product_id = ? "
        "AND t.id != ? AND r.created_at > ? ORDER BY r.created_at DESC LIMIT 1",
        (task["product_id"], task_id, task["run_created"])).fetchone()
    if newer is not None:
        if task["state"] not in FINAL:
            conn.execute("UPDATE task SET state = 'cancelled', note = ?, updated_at = ? WHERE id = ?",
                         (f"Continued by the run “{newer['title']}”; the answer goes to it.", now_iso(), task_id))
            event(conn, task["run_id"], task_id, "cancelled", {"continued_by": newer["id"]})
        if newer["state"] == "waiting_for_decision":
            return go_on(conn, newer["id"], question, answer_text) | {"closed": task_id}
        if newer["state"] == "finished" and newer["binding_id"]:
            reason = f"A decision was answered after it was built: “{question[:120]}” — {answer_text[:200]}"
            conn.execute("UPDATE binding SET state = 'stale', stale_reason = ?, updated_at = ? WHERE id = ? AND state IN "
                         "('needs_review','accepted')", (reason, now_iso(), newer["binding_id"]))
            return {"task_id": task_id, "to": "cancelled", "stale": newer["binding_id"]}
        return {"task_id": task_id, "to": "cancelled", "continued_by": newer["id"]}
    if task["state"] != "waiting_for_decision":
        return {"task_id": task_id, "to": task["state"], "why": "it was not waiting"}
    run_state = task["run_state"]
    if run_state == "running":
        to = "queued"
    elif run_state == "interrupted":
        to = "interrupted"
    elif run_state == "done":
        to = "interrupted"
        conn.execute("UPDATE run SET state = 'interrupted', pause_rule = 'decisions', note = ?, updated_at = ? "
                     "WHERE id = ? AND state = 'done'", (DECISIONS_NOTE, now_iso(), task["run_id"]))
        event(conn, task["run_id"], None, "interrupted", {"note": DECISIONS_NOTE, "rule": "decisions"})
    else:
        return {"task_id": task_id, "to": task["state"], "why": f"its run is {run_state}"}
    conn.execute("UPDATE task SET state = ?, note = NULL, updated_at = ? WHERE id = ? AND state = 'waiting_for_decision'",
                 (to, now_iso(), task_id))
    event(conn, task["run_id"], task_id, to, {"answered": True})
    return {"task_id": task_id, "to": to}
