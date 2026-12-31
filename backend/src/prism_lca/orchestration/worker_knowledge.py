"""The worker's door to the knowledge base: write, replace and apply entries, and claim a question — each for
exactly one running attempt, which names the product, its family, its model and the run.

What the knowledge base refuses comes back as an answer (``refused`` with the entries to read), not as an
error: the worker acts on it. A person's writes go through :mod:`knowledge` directly (knowledge_routes.py).
"""
from __future__ import annotations

import json
import re
import sqlite3
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    claims,
    knowledge,
    knowledge_seen,
    order_knowledge,
    range_sources,
    store,
)
from prism_lca.orchestration.knowledge_reach import with_reach
from prism_lca.orchestration.runs import event

#: An entry's id, and the version read where it is named ("K-0003 v2", "K-0003@2").
KNOWLEDGE_ID = re.compile(r"\b(K-\d{4,})\b(?:\s*(?:v|@)\s*(\d+))?", re.IGNORECASE)


def _context(conn: sqlite3.Connection, attempt_id: str) -> dict:
    row = conn.execute(
        "SELECT a.id AS attempt_id, a.state, t.id AS task_id, t.run_id, t.role, t.binding_id, t.product_id, "
        "COALESCE(t.family_key, p.family_key) AS family, r.portfolio_id, p.external_key, pr.normalized "
        "FROM attempt a JOIN task t ON t.id = a.task_id JOIN run r ON r.id = t.run_id "
        "JOIN product p ON p.id = t.product_id JOIN product_revision pr ON pr.id = t.product_revision_id "
        "WHERE a.id = ?", (attempt_id,)
    ).fetchone()
    if row is None:
        raise PrismError("No such attempt.", code="orchestration_not_found", status_code=404)
    if row["state"] != "running":
        raise PrismError("This attempt has already ended.", code="attempt_ended", status_code=409)
    fields = json.loads(row["normalized"] or "{}")
    ctx = dict(row)
    ctx["product"] = {"name": fields.get("name"), "article_no": fields.get("article_no"),
                      "gtin": fields.get("gtin"), "key": row["external_key"]}
    return ctx


def _author(ctx: dict) -> dict:
    role = ctx["role"] or "pilot"
    return {"kind": "agent", "role": role, "label": f"{role} · {ctx['product']['name'] or 'a product'}",
            "task_id": ctx["task_id"], "attempt_id": ctx["attempt_id"], "run_id": ctx["run_id"]}


def _without_family(raw: dict) -> dict:
    """An entry as a worker gives it, without a family: it belongs to the worker's, and which others it concerns is
    sorted afterwards (knowledge_families.py)."""
    scope = raw.get("scope")
    if not isinstance(scope, dict):
        return raw
    return {**raw, "scope": {part: v for part, v in scope.items() if part != "family"}}


def _reach(conn: sqlite3.Connection, ctx: dict, entries: list[dict]) -> list[dict]:
    return with_reach(conn, ctx["portfolio_id"], entries, ctx["product_id"])


#: Added for a worker where a refusal offers to correct the entry it names: the case that is no correction. A person,
#: who gets the same refusals, writes for no one product.
NOT_WRONG = ("An entry that only does not fit this product is not wrong: leave it, and record what holds here with assume "
             "(or, when other products need it too, write it as an entry of its own with distinct_from).")


def _refused(conn: sqlite3.Connection, ctx: dict, r: knowledge.Refusal) -> dict:
    said = f"{r.message} {NOT_WRONG}" if r.code in ("knowledge_exists", "knowledge_similar") else r.message
    return {"refused": said, "code": r.code, "entries": _reach(conn, ctx, r.entries)}


def _use(conn: sqlite3.Connection, ctx: dict, kid: str, version: int, how: str) -> None:
    if ctx["binding_id"]:
        knowledge.apply(conn, kid, version, ctx["binding_id"], ctx["task_id"], ctx["attempt_id"], how,
                        portfolio_id=ctx["portfolio_id"])


def note_use(conn: sqlite3.Connection, attempt_id: str, ref: str) -> None:
    """An assumption that rests on a knowledge entry uses it, as ``apply`` would: at the version the reference
    names (refused when the entry has moved on since), else at the version in force — so that a correction
    names the model. Raises :class:`knowledge.Refusal` when there is no such entry in the portfolio, or it was
    withdrawn."""
    found = KNOWLEDGE_ID.search(ref)
    if not found:
        raise knowledge.Refusal(f'knowledge_id names an entry of the knowledge base, like "K-0003"; "{ref}" is none.',
                                code="knowledge_not_found")
    ctx = _context(conn, attempt_id)
    if not ctx["binding_id"]:
        # Nothing stored, so that the call made once the model is bound records the use.
        raise knowledge.Refusal("No model is bound to this product yet: record the assumption once it is.",
                                code="binding_missing")
    kid = found.group(1).upper()
    row = conn.execute("SELECT version FROM knowledge WHERE id = ? AND portfolio_id = ?",
                       (kid, ctx["portfolio_id"])).fetchone()
    read = int(found.group(2)) if found.group(2) else (row["version"] if row else None)
    _use(conn, ctx, kid, read, "an assumption rests on it")


def _cites_range(conn: sqlite3.Connection, ctx: dict, raw: dict) -> dict | None:
    """The refusal of an entry that cites a study of the family's literature range (range_sources.py)."""
    why = range_sources.cited(conn, ctx["portfolio_id"], ctx["family"], [json.dumps(raw, ensure_ascii=False)])
    return {"refused": why, "code": "cites_literature_range", "entries": []} if why else None


#: What a worker of a knowledge re-check is told when it tries to write: the run checks models against the knowledge
#: base as it stood when the run started, so nothing in it moves while the run is under way.
READ_ONLY = ("This run checks models against the knowledge base and changes nothing in it. If an entry you were "
             "handed looks wrong, or contradicts another, answer it as \"unclear\" in finish with the reason, and name "
             "in conflicts_with what it contradicts: a person reads it there.")


def _read_only(conn: sqlite3.Connection, ctx: dict) -> dict | None:
    if knowledge_seen.in_recheck(conn, ctx["task_id"]):
        return {"refused": READ_ONLY, "code": "knowledge_read_only", "entries": []}
    return None


def write(attempt_id: str, raw: dict, distinct_from: list[str], shown: dict[str, int],
          room: int = knowledge.UNREAD_CHARS) -> dict:
    """``shown``: the entries the attempt has read, as its tool counted what reached the model (id -> version);
    the backend trusts that count. ``room``: the characters of entries one answer can bring the model whole."""
    with store.writing() as conn:
        ctx = _context(conn, attempt_id)
        if refused := _read_only(conn, ctx) or _cites_range(conn, ctx, raw):
            return refused
        try:
            entry = knowledge.write(conn, ctx["portfolio_id"], _without_family(raw), _author(ctx), default_family=ctx["family"],
                                    product=ctx["product"], distinct_from=distinct_from, shown=shown, room=room)
        except knowledge.Refusal as r:
            return _refused(conn, ctx, r)
        row = conn.execute("SELECT topic_sig FROM knowledge WHERE id = ?", (entry["id"],)).fetchone()
        claims.resolve(conn, ctx["portfolio_id"], row["topic_sig"], entry["id"])
        _use(conn, ctx, entry["id"], entry["version"], "written by this model's worker")
        event(conn, ctx["run_id"], ctx["task_id"], "knowledge", {"id": entry["id"], "version": 1})
        return {"entry": _reach(conn, ctx, [entry])[0]}


def replace(attempt_id: str, kid: str, version: Any, raw: dict, reason: Any, shown: dict[str, int],
            room: int = knowledge.UNREAD_CHARS, beyond_order: str = "") -> dict:
    """``beyond_order``: what shows the entry wrong for products the worker's work order does not cover
    (order_knowledge.py)."""
    with store.writing() as conn:
        ctx = _context(conn, attempt_id)
        if refused := _read_only(conn, ctx) or _cites_range(conn, ctx, raw):
            return refused
        # Asked before the worker is made to read what its correction would stand beside: it may leave it.
        if question := order_knowledge.asked(conn, ctx, kid, beyond_order):
            return _refused(conn, ctx, question)
        try:
            out = knowledge.replace(conn, kid, version, _without_family(raw),
                                    order_knowledge.with_grounds(str(reason or ""), beyond_order), _author(ctx),
                                    portfolio_id=ctx["portfolio_id"], shown=shown, room=room)
        except knowledge.Refusal as r:
            return _refused(conn, ctx, r)
        _use(conn, ctx, kid, out["entry"]["version"], "replaced by this model's worker")
        # The writer's own model uses the new version from the line above: listed among the models on an older
        # one, it read as a model the worker had to see to. Its binding is being built, so nothing made it stale.
        out["affected"] = [m for m in out["affected"] if m["binding_id"] != ctx["binding_id"]]
        event(conn, ctx["run_id"], ctx["task_id"], "knowledge_replaced",
              {"id": kid, "version": out["entry"]["version"], "affected": len(out["affected"]),
               "outside": len(order_knowledge.outside(conn, ctx["run_id"], out["affected"]))})
        out["entry"] = _reach(conn, ctx, [out["entry"]])[0]
    return out


def apply(attempt_id: str, kid: str, version: Any, how: str) -> dict:
    with store.writing() as conn:
        ctx = _context(conn, attempt_id)
        if not ctx["binding_id"]:
            return {"refused": "This product has no model yet to apply an entry to.", "code": "no_model", "entries": []}
        try:
            knowledge.apply(conn, kid, version, ctx["binding_id"], ctx["task_id"], attempt_id, how,
                            portfolio_id=ctx["portfolio_id"])
        except knowledge.Refusal as r:
            return _refused(conn, ctx, r)
    return {"applied": {"id": kid, "version": version}}


def claim(attempt_id: str, topic: str, scope: object) -> dict:
    with store.writing() as conn:
        ctx = _context(conn, attempt_id)
        if refused := _read_only(conn, ctx):
            return refused
        out = claims.claim(conn, ctx, topic, _without_family({"scope": scope})["scope"])
        if "entry" in out:
            out["entry"] = _reach(conn, ctx, [out["entry"]])[0]
        return out
