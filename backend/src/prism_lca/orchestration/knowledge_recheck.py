"""A knowledge re-check: the work order that checks published models against the knowledge entries still open for
them (knowledge_seen.py), and brings each in line with those that hold for it.

It is an ordinary work order of origin ``knowledge`` — selection ``unchecked_knowledge``, no plan, every target to an
AI worker — with three things of its own:

- **The start freezes the entries.** In the start's own transaction each target gets the entries open for its model
  then (``work_target.entries``), at most :data:`PER_TARGET` of them; its worker is handed exactly those and answers
  each in its finish (applied, already satisfied, not applicable, unclear). An entry a model answered as
  contradicting something else is not handed to it again until that is resolved (knowledge_conflicts.py), unlike one
  answered unclear for another reason. What is written after the start, and
  what did not fit, stays open for the next re-check. A target with nothing open any more ends at once as unchanged.
- **The knowledge base is read only** for its workers (worker_knowledge.py): the run checks against the entries as
  they stood when it started, and none of its workers moves them while it is under way.
- **A draft is proposed when a run that builds models ends**, like "Product data updated" after an import; it never
  starts itself.

A portfolio whose profile does not let workers use the knowledge base gets no re-check: its workers would be handed
entries they may not use.
"""
from __future__ import annotations

import json
import sqlite3

from prism_lca.errors import PrismError
from prism_lca.orchestration import knowledge_conflicts, knowledge_seen, store

TITLE = "Newer knowledge"
SELECTION = "unchecked_knowledge"
INTENT = ("Check each model against the knowledge entries it has not seen yet, and bring it in line with the ones "
          "that hold for it.")
#: What the dry run says of a target with entries open: there is no plan, the AI worker checks the model against them.
QUESTION = {"inputs": [], "why": "Knowledge entries hold for this model that it has not seen; the AI worker checks "
                                 "it against each.", "options": []}
NOTHING_OPEN = "no knowledge entry is open for this model"
#: The most entries one worker is handed: its family's first, oldest first; the rest wait for the next re-check.
PER_TARGET = 50


def allowed(conn: sqlite3.Connection, portfolio_id: str) -> bool:
    """Whether the portfolio's profile lets workers use the knowledge base (no profile yet: the default does)."""
    row = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                       (portfolio_id,)).fetchone()
    return knowledge_seen.source_allowed(json.loads(row["body"]) if row else None)


def _refuse() -> PrismError:
    return PrismError("This portfolio's profile does not let workers use the knowledge base, so its models are not "
                      "checked against it.", code="recheck_no_knowledge", status_code=409,
                      hint="Allow the knowledge base as a source on the Profile tab first.")


def _handed_before(conn: sqlite3.Connection, product_id: str) -> set[tuple[str, int]]:
    """The entries an earlier re-check's start handed this product's worker: still open, they were answered unclear
    or not at all."""
    out: set[tuple[str, int]] = set()
    for r in conn.execute("SELECT wt.entries FROM work_target wt JOIN work_order w ON w.id = wt.work_order_id "
                          "WHERE w.origin = 'knowledge' AND wt.product_id = ? AND wt.run_id IS NOT NULL "
                          "AND wt.entries IS NOT NULL", (product_id,)):
        try:
            out |= set(knowledge_seen.frozen_of(json.loads(r["entries"])).items())
        except ValueError:
            continue
    return out


def _chosen(conn: sqlite3.Connection, binding_id: str, product_id: str) -> tuple[list[dict], int]:
    """The entries a worker would be handed now, and how many open ones wait for a later check. Those an earlier
    re-check handed already come last, so that entries answered unclear never keep the others from their turn. Each
    carries what a person said on a contradiction of it (``notes``)."""
    entries = knowledge_seen.open_entries(conn, binding_id)
    handed = _handed_before(conn, product_id)
    entries.sort(key=lambda e: (e.get("id"), e.get("version")) in handed)  # stable: family first, oldest first
    if entries:
        portfolio = conn.execute("SELECT portfolio_id FROM product WHERE id = ?", (product_id,)).fetchone()[0]
        said = knowledge_conflicts.notes(conn, portfolio)
        entries = [{**e, "notes": said[e["id"]]} if e["id"] in said else e for e in entries]
    return entries[:PER_TARGET], max(0, len(entries) - PER_TARGET)


def dry(conn: sqlite3.Connection, binding: sqlite3.Row, fingerprint: str | None) -> tuple[str | None, dict]:
    """A target's dry run: the entries open for its model, for the person to see before the start."""
    if fingerprint is None:
        return None, {"verdict": "not_ready", "ops": [], "question": None, "entries": None,
                      "detail": [{"note": "the model could not be read, so nothing is known about it"}]}
    if not binding["attempt_id"]:
        return fingerprint, {"verdict": "not_ready", "ops": [], "question": None, "entries": None,
                             "detail": [{"note": "the model was never published, so it has seen no knowledge yet"}]}
    entries, more = _chosen(conn, binding["id"], binding["product_id"])
    if not entries:
        return fingerprint, {"verdict": "no_match", "ops": [], "question": None, "entries": [],
                             "detail": [{"note": NOTHING_OPEN}]}
    rest = [{"note": f"{more} more {'entry waits' if more == 1 else 'entries wait'} for the next check"}] if (
        more) else []
    return fingerprint, {"verdict": "ambiguous", "ops": [], "question": QUESTION, "entries": entries, "detail": rest}


def freeze(conn: sqlite3.Connection, order: sqlite3.Row, targets: list[sqlite3.Row]) -> dict[str, list[dict]]:
    """At the start, in its transaction: each target's entries as they are open now, written to the target; product id
    → its entries ([] for a target with nothing open any more). Refuses when the profile no longer allows the
    knowledge base, and when a target the dry run found nothing open for has entries open now: no worker was
    counted for it. A target the dry run could not read gets no worker, and is handed nothing."""
    if not allowed(conn, order["portfolio_id"]):
        raise _refuse()
    out: dict[str, list[dict]] = {}
    for t in targets:
        entries = _chosen(conn, t["binding_id"], t["product_id"])[0] if t["binding_id"] else []
        if entries and t["verdict"] == "no_match":
            raise PrismError("Since the dry run, knowledge entries have become open for a model it found nothing open "
                             "for.", code="dry_run_outdated", status_code=409, hint="Dry run again, then start.")
        if t["verdict"] != "ambiguous":
            entries = []  # no worker takes it (a model the dry run could not read): nothing is handed
        out[t["product_id"]] = entries
        conn.execute("UPDATE work_target SET entries = ? WHERE work_order_id = ? AND product_id = ?",
                     (json.dumps(entries, ensure_ascii=False), order["id"], t["product_id"]))
    return out


def _waiting(conn: sqlite3.Connection, portfolio_id: str) -> str | None:
    row = conn.execute("SELECT id FROM work_order WHERE portfolio_id = ? AND origin = 'knowledge' AND state = 'draft' "
                       "ORDER BY created_at DESC LIMIT 1", (portfolio_id,)).fetchone()
    return row["id"] if row else None


def _open_models(conn: sqlite3.Connection, portfolio_id: str) -> int:
    return conn.execute(
        "SELECT COUNT(*) FROM product p JOIN binding b ON b.product_id = p.id AND b.state != 'deleted' "
        f"WHERE p.portfolio_id = ? AND b.attempt_id IS NOT NULL AND EXISTS (SELECT 1 FROM knowledge k WHERE "
        f"{knowledge_seen.OPEN})", (portfolio_id,)).fetchone()[0]


def _insert(conn: sqlite3.Connection, portfolio_id: str) -> str:
    from prism_lca.orchestration.work_orders import insert

    return insert(conn, portfolio_id, TITLE, selection_text=SELECTION, intent=INTENT, plan=None, origin="knowledge",
                  detail=None, ambiguous="agent")


def propose(conn: sqlite3.Connection, portfolio_id: str) -> str | None:
    """When a run that builds models has ended: a draft re-check if a published model of the portfolio has an entry
    open and none waits already (its filter finds the new ones too). Never started from here. The id of the new
    draft, if one was written."""
    if _waiting(conn, portfolio_id) or not allowed(conn, portfolio_id) or not _open_models(conn, portfolio_id):
        return None
    return _insert(conn, portfolio_id)


def draft(portfolio_id: str) -> str:
    """A person asked for a re-check: the draft that waits, or a new one."""
    with store.writing() as conn:
        if not allowed(conn, portfolio_id):
            raise _refuse()
        return _waiting(conn, portfolio_id) or _insert(conn, portfolio_id)
