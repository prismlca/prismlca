"""What a model has seen of the knowledge base, entry by entry, and which entries are still open for it.

A model has seen an entry at a version when a run published it with that entry shown to its worker — the
briefing and the whole entries in the tool's answers, as the main process counted what reached the model
(``knowledgeShown.ts``) — or applied by it, or judged by the worker of a knowledge re-check (a work order of origin
``knowledge``: applied, already satisfied, not applicable). A re-check's worker changes the model only for the
entries it was handed, so what else it was shown closes nothing. The worker of any other work order changes what the
order asks for and may have been told to change nothing else: shown to it, an entry the model had not seen before
stays open, and only an apply closes it. A profile that does not let workers use the
knowledge base shows them none. An entry is **open** for a model while it holds for
the model's family (knowledge_families.py), at a version the model has not seen. Nothing else closes it: a
``knowledge_use`` row alone proves nothing, since ``apply`` writes one at once, also in an attempt that fails.

One kind of row stands on no worker: ``precheck``, for the entries of a model a person left out of a re-check because
the pre-check found nothing to change in it (knowledge_precheck.py). It is the word of one model that read the state
as it was, so it holds for that state only: any change to the model, or newer product data, opens the entry again. A
model index marked stale opens it too: it is no evidence until a refresh compares the model again.

A row holds for the product data and the family it was written under: new product data or another family opens
the entries again. A restored backup puts back what the model had seen when it was taken. A failed, deferred or cancelled attempt
writes nothing, so what it was shown stays open. Models published before this record existed got their rows
once, when the table was created (schema.py): every entry whose current version is older than the start of the
attempt that published them.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.orchestration import knowledge, knowledge_conflicts, knowledge_families

#: How a model came to have seen an entry; ``unclear`` is a re-check's answer that closes nothing.
HOW = ("shown", "applied", "satisfied", "not_applicable")
#: Not a worker's: the model was left out of a re-check on the pre-check's word.
PRECHECK = "precheck"
ANSWERS = ("applied", "satisfied", "not_applicable", "unclear")

#: The entries the model of binding ``b``, product ``p``, has not seen (a WHERE clause over ``knowledge k``), and that are
#: not kept back because the model reported a contradiction of it that is still open (knowledge_conflicts.py).
UNSEEN = (
    "k.portfolio_id = p.portfolio_id AND k.state = 'active' "
    "AND NOT EXISTS (SELECT 1 FROM knowledge_seen s WHERE s.binding_id = b.id AND s.knowledge_id = k.id "
    "AND s.version = k.version AND s.product_revision_id = b.product_revision_id AND s.family_key IS p.family_key "
    f"AND (s.how != '{PRECHECK}' OR (s.product_revision_id = p.current_revision_id AND s.fingerprint = "
    "(SELECT im.fingerprint FROM idx_model im WHERE im.model = b.database AND im.stale = 0)))) "
    f"AND NOT EXISTS ({knowledge_conflicts.HELD})"
)
#: Of those, the ones that may concern the product's family (knowledge_families.py): what is open for the model.
OPEN = f"{UNSEEN} AND {knowledge_families.concerns('p.family_key')}"


def source_allowed(profile_body: dict | None) -> bool:
    """Whether a profile lets workers use the knowledge base (no ``allowed_sources``: the default does)."""
    sources = (profile_body or {}).get("allowed_sources")
    return sources is None or "knowledge base" in sources


def open_entries(conn: sqlite3.Connection, binding_id: str) -> list[dict]:
    """The entries open for a published model, its family's before the others, oldest first; [] for a model
    that was never published (it has seen nothing yet, and nothing of it is built to check against)."""
    rows = conn.execute(
        f"SELECT k.* FROM binding b JOIN product p ON p.id = b.product_id JOIN knowledge k ON {OPEN} "
        "WHERE b.id = ? AND b.state != 'deleted' AND b.attempt_id IS NOT NULL "
        "ORDER BY k.family_key IS NOT p.family_key, k.created_at, k.id", (binding_id,)).fetchall()
    return [knowledge.brief(r) for r in rows]


def record(conn: sqlite3.Connection, binding_id: str, task_id: str, attempt_id: str, shown: dict[str, int],
           answers: list[dict] | None = None, frozen: dict[str, int] | None = None) -> None:
    """What a published attempt has seen, in the publishing transaction, after the binding took its new product
    revision. ``shown``: id → version as the main process counted it; ``frozen``: the entries a knowledge re-check
    handed this attempt (None for any other attempt), which count only by their ``answers`` (``unclear`` or none
    leaves one open) — in a re-check nothing counts as shown, in another work order only what the model had seen before
    (under other product data, say). What an ``unclear`` answer contradicts is marked
    (knowledge_conflicts.py). The entries this attempt applied are recorded as
    applied. Ids that are no entry of the model's portfolio, or versions it
    never had, are left out: the list comes from the main process."""
    ctx = conn.execute("SELECT b.product_revision_id, p.family_key, p.portfolio_id FROM binding b JOIN product p "
                       "ON p.id = b.product_id WHERE b.id = ?", (binding_id,)).fetchone()
    if ctx is None:
        return
    recheck = frozen is not None
    in_order = not recheck and _in_work_order(conn, task_id)
    before = {(r[0], r[1]) for r in conn.execute(
        "SELECT knowledge_id, version FROM knowledge_seen WHERE binding_id = ? AND how != ?", (binding_id, PRECHECK))
              } if in_order else set()
    frozen = frozen or {}
    known = {r["id"]: r["version"] for r in conn.execute(
        "SELECT id, version FROM knowledge WHERE portfolio_id = ?", (ctx["portfolio_id"],))}
    rows: dict[tuple[str, int], tuple[str, str | None]] = {}
    for kid, version in ({} if recheck else shown).items():
        if kid in known and 1 <= version <= known[kid] and (not in_order or (kid, version) in before):
            rows[(kid, version)] = ("shown", None)
    applied = {(u["knowledge_id"], u["version"]) for u in conn.execute(
        "SELECT knowledge_id, version FROM knowledge_use WHERE binding_id = ? AND attempt_id = ?",
        (binding_id, attempt_id))}
    for kid, version in applied:
        if frozen.get(kid) != version:
            rows[(kid, version)] = ("applied", None)
    for a in answers or []:
        kid, version, result = str(a.get("id") or "").upper(), a.get("version"), a.get("result")
        # "applied" stands only with this attempt's apply of that version behind it; the gate asks for one.
        if frozen.get(kid) == version and result in HOW and (result != "applied" or (kid, version) in applied):
            rows[(kid, version)] = (result, str(a.get("reason") or "")[:1000] or None)
    if recheck:
        # What it read of the base: the entries it was handed as they were frozen, any other as it was shown.
        knowledge_conflicts.record(conn, binding_id, task_id, attempt_id, [
            a for a in answers or [] if frozen.get(str(a.get("id") or "").upper()) == a.get("version")],
            {**shown, **frozen})
    at = now_iso()
    conn.executemany(
        "INSERT INTO knowledge_seen (binding_id, knowledge_id, version, how, reason, task_id, attempt_id, "
        "product_revision_id, family_key, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
        "ON CONFLICT (binding_id, knowledge_id, version) DO UPDATE SET how = excluded.how, reason = excluded.reason, "
        "task_id = excluded.task_id, attempt_id = excluded.attempt_id, "
        "product_revision_id = excluded.product_revision_id, family_key = excluded.family_key, at = excluded.at, "
        "fingerprint = excluded.fingerprint "
        # Seen again under the same product data and family adds nothing: the row keeps when, and by which task, it
        # was first seen. A judgment, or other product data or another family, takes the row; so does anything a
        # worker saw where only the pre-check's word stood.
        "WHERE excluded.how != 'shown' OR knowledge_seen.product_revision_id != excluded.product_revision_id "
        "OR knowledge_seen.family_key IS NOT excluded.family_key "
        f"OR knowledge_seen.how = '{PRECHECK}'",
        [(binding_id, kid, version, how, reason, task_id, attempt_id, ctx["product_revision_id"], ctx["family_key"], at)
         for (kid, version), (how, reason) in rows.items()])


def _in_work_order(conn: sqlite3.Connection, task_id: str) -> bool:
    return conn.execute("SELECT 1 FROM task t JOIN run r ON r.id = t.run_id WHERE t.id = ? AND "
                        "r.work_order_id IS NOT NULL", (task_id,)).fetchone() is not None


def in_recheck(conn: sqlite3.Connection, task_id: str) -> bool:
    """Whether the task belongs to a run of a knowledge re-check, whose workers only read the knowledge base."""
    return conn.execute("SELECT 1 FROM task t JOIN run r ON r.id = t.run_id JOIN work_order w ON w.id = r.work_order_id "
                        "WHERE t.id = ? AND w.origin = 'knowledge'", (task_id,)).fetchone() is not None


def target_entries(conn: sqlite3.Connection, task_id: str) -> list[dict] | None:
    """The entries a re-check task's target holds, as its start froze them; None for any other task."""
    row = conn.execute(
        "SELECT wt.entries FROM task t JOIN run r ON r.id = t.run_id JOIN work_order w ON w.id = r.work_order_id "
        "JOIN work_target wt ON wt.work_order_id = w.id AND wt.run_id = t.run_id AND wt.product_id = t.product_id "
        "WHERE t.id = ? AND w.origin = 'knowledge'", (task_id,)).fetchone()
    if row is None:
        return None
    try:
        out = json.loads(row["entries"]) if row["entries"] else []
    except ValueError:
        return []
    return out if isinstance(out, list) else []


def unanswered(conn: sqlite3.Connection, task_id: str, attempt_id: str, answers: Any) -> str | None:
    """Why a re-check worker's ``done`` does not stand yet: entries it was handed and has not answered, and an
    ``applied`` without an apply of that version in this attempt. None when every entry has its answer, and for a
    task of any other run."""
    entries = target_entries(conn, task_id)
    if entries is None:
        return None
    frozen = frozen_of(entries)
    pairs = [(str(a.get("id") or "").upper(), a.get("version"), a.get("result"))
             for a in answers or [] if isinstance(a, dict)]
    keys = [(kid, v) for kid, v, _ in pairs]
    # One answer per entry: the record would keep another than the one this gate read.
    twice = sorted({f"{kid} v{v}" for kid, v in keys if keys.count((kid, v)) > 1})
    given = {(kid, v): result for kid, v, result in pairs}
    applied = {(r["knowledge_id"], r["version"]) for r in conn.execute(
        "SELECT knowledge_id, version FROM knowledge_use WHERE attempt_id = ?", (attempt_id,))}
    missing = [f"{kid} v{v}" for kid, v in frozen.items() if (kid, v) not in given]
    unbacked = [f"{kid} v{v}" for (kid, v), result in given.items()
                if result == "applied" and frozen.get(kid) == v and (kid, v) not in applied]
    parts = [f"Answer each entry once; answered more than once: {', '.join(twice[:20])}."] if twice else []
    if missing:
        parts.append("Send finish again, answering every knowledge entry you were handed in its knowledge list — "
                     "applied, satisfied, not_applicable or unclear, each with its reason. Not answered: "
                     f"{', '.join(missing[:20])}.")
    if unbacked:
        parts.append(f"\"applied\" stands for an entry you applied with orchestration action \"apply\" in this "
                     f"attempt; not applied: {', '.join(unbacked[:20])}. Apply it first, or answer what holds instead.")
    return " ".join(parts) or None


def frozen_of(raw: Any) -> dict[str, int]:
    """The entries a re-check target holds (``work_target.entries``), id → version."""
    out: dict[str, int] = {}
    for e in raw or []:
        if isinstance(e, dict) and isinstance(e.get("id"), str) and isinstance(e.get("version"), int):
            out[e["id"]] = e["version"]
    return out
