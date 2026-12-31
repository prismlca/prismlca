"""Which product families a knowledge entry concerns.

A worker writes an entry without saying whom it is for: it knows its own product, not the other families. The entry
belongs to the family it was written in (``knowledge.family_key``, its home) and is marked ``spread``: a language model
is asked, right after the write, which of the portfolio's other families it can concern (the request goes out from the
main process, orchestration/knowledgeSorting.ts). What it answers stands here, one row per entry, version and family:

- ``yes``, or one row for :data:`EVERY` family when the entry is a general rule;
- ``no``: the family's workers are not shown the entry, and its finished models are not checked against it;
- ``unsure``: also what a family is that the answer did not name.

**Only a ``no`` keeps an entry from a family** (:func:`concerns`). An entry nobody has sorted yet, one whose request
failed, a corrected one, and a family that is new are all undecided, and undecided means it may concern them. When a
family gets another product or other product data, the model's ``no`` for it goes (a trigger, schema.py): it was said
of the products the family had. A person's word stands above the model's, until the entry is corrected.

An entry of a person holds for the family the person named, or for every family; the model is not asked about it.
Entries that workers wrote for every family, before they stopped naming one, have no home and are sorted the same way.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import store

#: The family of a row that speaks for all of them, those still to come included.
EVERY = "*"
YES, NO, UNSURE = "yes", "no", "unsure"
#: Example products a family is described with.
EXAMPLES = 3
#: Entries one question about a new or changed family lists at most.
PER_QUESTION = 40


#: The family a worker's entry was written in: its home, and for one from before, written for every family, its author's.
_HOME = ("COALESCE(k.family_key, (SELECT COALESCE(t.family_key, p.family_key) FROM task t JOIN product p ON "
         "p.id = t.product_id WHERE t.id = k.author_task_id))")


def concerns(family: str) -> str:
    """SQL: whether entry ``k`` may concern the family that the expression ``family`` names. A product without a family
    (NULL) can be named by no answer: it gets the entries for every family, the general rules, and what nobody has
    sorted yet."""
    said = "SELECT 1 FROM knowledge_family kf WHERE kf.knowledge_id = k.id AND kf.version = k.version AND"
    return (f"(k.family_key IS {family} OR ((k.family_key IS NULL OR (k.spread = 1 AND ({family} IS NOT NULL "
            f"OR EXISTS ({said} kf.family_key = '{EVERY}') OR NOT EXISTS ({said} kf.said_by = 'ai')))) "
            f"AND NOT EXISTS ({said} kf.family_key IS {family} AND kf.concerns = '{NO}')))")


def concerning(conn: sqlite3.Connection, portfolio_id: str, family: str | None) -> dict[str, str]:
    """The active entries that may concern the family: id -> ``home`` (written in or for it), ``yes``, or ``open``
    (unsure, or not decided)."""
    rows = conn.execute(
        "SELECT k.id, k.family_key, k.spread, (SELECT MAX(kf.concerns = 'yes') FROM knowledge_family kf WHERE "
        "kf.knowledge_id = k.id AND kf.version = k.version AND kf.family_key IN (:family, :every)) AS said "
        f"FROM knowledge k WHERE k.portfolio_id = :portfolio AND k.state = 'active' AND {concerns(':family')}",
        {"family": family, "every": EVERY, "portfolio": portfolio_id})
    return {r["id"]: "home" if r["family_key"] is not None and r["family_key"] == family
            else YES if r["said"] or not r["spread"] else "open" for r in rows}


def holding(conn: sqlite3.Connection, portfolio_id: str, family: str | None) -> set[str]:
    """The active entries that hold for the family: what a worker has to have read before it writes for it. An entry
    of another family that is not decided for this one is shown, and holds no write up."""
    homeless = {r[0] for r in conn.execute("SELECT id FROM knowledge WHERE portfolio_id = ? AND family_key IS NULL",
                                           (portfolio_id,))}
    return {kid for kid, how in concerning(conn, portfolio_id, family).items() if how != "open" or kid in homeless}


def _families(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, dict]:
    """The portfolio's families by name: example products, and the state of their products an answer is given for."""
    out: dict[str, dict] = {}
    for r in conn.execute(
            "SELECT p.family_key AS family, p.id, p.current_revision_id AS revision, "
            "json_extract(pr.normalized, '$.name') AS name FROM product p "
            "LEFT JOIN product_revision pr ON pr.id = p.current_revision_id "
            "WHERE p.portfolio_id = ? AND p.family_key IS NOT NULL ORDER BY p.family_key, p.id", (portfolio_id,)):
        f = out.setdefault(r["family"], {"name": r["family"], "examples": [], "digest": hashlib.sha256()})
        if r["name"] and len(f["examples"]) < EXAMPLES and r["name"][:120] not in f["examples"]:
            f["examples"].append(r["name"][:120])
        f["digest"].update(f"{r['id']}:{r['revision']};".encode())
    return {name: {"name": name, "examples": f["examples"], "state": f["digest"].hexdigest()[:16]}
            for name, f in out.items()}


def _rows(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, dict[str, sqlite3.Row]]:
    """What is decided of each active entry's version in force: id -> family -> row."""
    out: dict[str, dict[str, sqlite3.Row]] = {}
    for r in conn.execute("SELECT kf.* FROM knowledge_family kf JOIN knowledge k ON k.id = kf.knowledge_id "
                          "AND k.version = kf.version WHERE k.portfolio_id = ? AND k.state = 'active'", (portfolio_id,)):
        out.setdefault(r["knowledge_id"], {})[r["family_key"]] = r
    return out


# -- what is to be asked ---------------------------------------------------------------------------------
def pending(portfolio_id: str) -> dict:
    """The questions that are open: ``entries`` no family is decided for (asked one by one, over every family), and
    ``families`` that are new or have changed, each with the entries undecided for it (asked family by family). The
    entries' texts stand once, in ``texts``."""
    with store.reading() as conn:
        if conn is None:
            return {"entries": [], "families": [], "questions": [], "texts": {}}
        families = _families(conn, portfolio_id)
        decided = _rows(conn, portfolio_id)
        entries: list[str] = []
        by_family: dict[str, list[str]] = {}
        texts: dict[str, dict] = {}
        for k in conn.execute(f"SELECT k.*, {_HOME} AS home FROM knowledge k WHERE k.portfolio_id = ? AND "
                              "k.state = 'active' AND k.spread = 1 ORDER BY k.created_at, k.id", (portfolio_id,)):
            rows = decided.get(k["id"], {})
            others = [f for f in families if f != k["home"]]
            if EVERY in rows or all(f in rows for f in others):
                continue
            if any(r["said_by"] == "ai" for r in rows.values()):
                for f in others:
                    if f not in rows:
                        by_family.setdefault(f, []).append(k["id"])
            else:
                entries.append(k["id"])
            body = json.loads(k["body"])
            texts[k["id"]] = {"id": k["id"], "version": k["version"], "home": k["home"],
                              "topic": body.get("topic"), "statement": body.get("statement"),
                              "scope": {p: v for p, v in (body.get("scope") or {}).items() if v and p != "family"}}
    questions = [{"family": f, "entries": ids[i:i + PER_QUESTION]}
                 for f, ids in by_family.items() for i in range(0, len(ids), PER_QUESTION)]
    return {"entries": entries, "families": list(families.values()), "questions": questions, "texts": texts}


# -- what was answered -----------------------------------------------------------------------------------
def record(portfolio_id: str, model: str, states: dict[str, str], answers: list[dict]) -> dict:
    """Store a model's answers: each ``{id, version, every, concerns, excluded, asked, reason}`` over the families it was
    ``asked`` about. Left out: an entry that has moved on since, a family that has (``states``: what each was when the
    question was put), and whatever a person has decided. A family the answer does not name, or names twice, is
    unsure. How many entries took an answer."""
    taken = 0
    with store.writing() as conn:
        families = _families(conn, portfolio_id)
        decided = _rows(conn, portfolio_id)
        for a in answers:
            k = conn.execute(f"SELECT k.*, {_HOME} AS home FROM knowledge k WHERE k.id = ? AND k.portfolio_id = ? AND "
                             "k.state = 'active' AND k.spread = 1 AND k.version = ?",
                             (a["id"], portfolio_id, a["version"])).fetchone()
            if k is None:
                continue
            taken += 1
            by_person = {f for f, r in decided.get(k["id"], {}).items() if r["said_by"] == "person"}
            if a.get("every"):
                said = {EVERY: YES}
            else:
                yes, no = set(a.get("concerns") or []), set(a.get("excluded") or [])
                said = {f: UNSURE if (f in yes) == (f in no) else YES if f in yes else NO
                        for f in a.get("asked") or []
                        if f in families and f != k["home"] and states.get(f) == families[f]["state"]}
                if k["family_key"] is None and k["home"] in families:
                    said[k["home"]] = YES
            conn.executemany(
                "INSERT OR REPLACE INTO knowledge_family (knowledge_id, version, family_key, concerns, said_by, "
                "reason, model, at) VALUES (?, ?, ?, ?, 'ai', ?, ?, ?)",
                [(k["id"], k["version"], f, c, str(a.get("reason") or "")[:500] or None, model[:200], now_iso())
                 for f, c in said.items() if f not in by_person])
    return {"taken": taken}


def decide(kid: str, version: int, names: list[str], concerned: bool) -> dict:
    """A person says whether an entry concerns these families: above the model's word, until the entry is corrected."""
    with store.writing() as conn:
        k = conn.execute("SELECT * FROM knowledge WHERE id = ?", (kid,)).fetchone()
        if k is None:
            raise PrismError("There is no such knowledge entry.", code="orchestration_not_found", status_code=404)
        if k["state"] != "active" or k["version"] != version:
            raise PrismError("The entry was changed meanwhile: read it again.", code="knowledge_moved_on",
                             status_code=409)
        families = _families(conn, k["portfolio_id"])
        for name in dict.fromkeys(names):
            if name not in families:
                raise PrismError(f"This portfolio has no family “{name}”.", code="invalid_value", status_code=422)
            if name == k["family_key"] or (k["family_key"] is not None and not k["spread"]):
                raise PrismError("The entry was written for this family alone." if name == k["family_key"] else
                                 "A person wrote the entry for one family.", code="invalid_value", status_code=409)
            conn.execute("INSERT OR REPLACE INTO knowledge_family (knowledge_id, version, family_key, concerns, "
                         "said_by, reason, model, at) VALUES (?, ?, ?, ?, 'person', NULL, NULL, ?)",
                         (kid, version, name, YES if concerned else NO, now_iso()))
        return of_entry(conn, k)


# -- what a person sees ----------------------------------------------------------------------------------
def of_entry(conn: sqlite3.Connection, k: sqlite3.Row) -> dict:
    """Where an entry stands with each family of the portfolio. ``fixed``: a person wrote it for one; ``by_worker``:
    whom it concerns is sorted."""
    rows = {r["family_key"]: r for r in conn.execute(
        "SELECT * FROM knowledge_family WHERE knowledge_id = ? AND version = ?", (k["id"], k["version"]))}
    fixed = k["family_key"] is not None and not k["spread"]
    every = rows.get(EVERY)
    out = []
    for name in _families(conn, k["portfolio_id"]):
        r = rows.get(name) or every
        if name == k["family_key"]:
            stands, by, why = "home", None, None
        elif fixed:
            stands, by, why = NO, None, None
        elif r is not None:
            stands, by, why = r["concerns"], r["said_by"], r["reason"]
        else:
            stands, by, why = "open" if k["spread"] else YES, None, None
        out.append({"family": name, "stands": stands, "by": by, "reason": why})
    return {"list": out, "fixed": fixed, "by_worker": bool(k["spread"])}


def reach(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, dict]:
    """Of each worker's entry, in how many of the portfolio's families it holds and for how many that is open."""
    families, decided = _families(conn, portfolio_id), _rows(conn, portfolio_id)
    out = {}
    for k in conn.execute("SELECT id, family_key FROM knowledge WHERE portfolio_id = ? AND state = 'active' "
                          "AND spread = 1", (portfolio_id,)):
        rows = decided.get(k["id"], {})
        said = [YES if f == k["family_key"] else (rows.get(f) or rows.get(EVERY) or {"concerns": "open"})["concerns"]
                for f in families]
        out[k["id"]] = {"concerned": said.count(YES), "open": said.count("open") + said.count(UNSURE), "of": len(said)}
    return out


def kept_back(portfolio_id: str) -> list[dict]:
    """The entries that finished models are not checked against because they were sorted out for their family: each
    with those families and how many models that is. Entries a model has seen anyway, or that a person fixed to one
    family, are none of them."""
    from prism_lca.orchestration.knowledge_seen import UNSEEN

    with store.reading() as conn:
        if conn is None:
            return []
        out: dict[str, dict] = {}
        for r in conn.execute(
                "SELECT k.id, k.version, k.body, p.family_key AS family, COUNT(*) AS models FROM knowledge k "
                "JOIN knowledge_family kf ON kf.knowledge_id = k.id AND kf.version = k.version AND kf.concerns = 'no' "
                "JOIN product p ON p.portfolio_id = k.portfolio_id AND p.family_key = kf.family_key "
                "JOIN binding b ON b.product_id = p.id AND b.state != 'deleted' AND b.attempt_id IS NOT NULL "
                f"WHERE k.portfolio_id = ? AND k.family_key IS NOT p.family_key AND {UNSEEN} "
                "GROUP BY k.id, p.family_key ORDER BY k.id, p.family_key", (portfolio_id,)):
            e = out.setdefault(r["id"], {"id": r["id"], "version": r["version"],
                                         "topic": json.loads(r["body"]).get("topic"), "families": [], "models": 0})
            e["families"].append(r["family"])
            e["models"] += r["models"]
        return list(out.values())


# -- what it costs ---------------------------------------------------------------------------------------
def book(portfolio_id: str, run_id: str | None, row: dict[str, Any]) -> dict:
    """Book one request that sorted entries, once per request id: with a run, into the run's spend at once."""
    cost = max(0.0, float(row.get("cost_usd") or 0))
    with store.writing() as conn:
        if conn.execute("SELECT 1 FROM portfolio WHERE id = ?", (portfolio_id,)).fetchone() is None:
            raise PrismError("No such portfolio.", code="orchestration_not_found", status_code=404)
        if run_id and conn.execute("SELECT 1 FROM run WHERE id = ? AND portfolio_id = ?",
                                   (run_id, portfolio_id)).fetchone() is None:
            raise PrismError("No such run.", code="orchestration_not_found", status_code=404)
        new = conn.execute(
            "INSERT OR IGNORE INTO sorting_ledger (request_id, run_id, portfolio_id, model, cost_usd, prompt, cached, "
            "completion, at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (str(row.get("request_id") or "")[:80] or f"local-{uuid.uuid4()}", run_id or None, portfolio_id,
             str(row.get("model") or "")[:200], cost, *(max(0, int(row.get(c) or 0))
                                                        for c in ("prompt", "cached", "completion")), now_iso())).rowcount
        if new and cost and run_id:
            conn.execute("UPDATE run SET spent_usd = spent_usd + ? WHERE id = ?", (cost, run_id))
        spent = conn.execute("SELECT spent_usd FROM run WHERE id = ?", (run_id,)).fetchone()[0] if run_id else None
    return {"booked": bool(new), "spent_usd": spent}


#: Run for a portfolio before its knowledge entries and runs go (portfolios.py).
DELETE_FIRST = (
    "DELETE FROM knowledge_family WHERE knowledge_id IN (SELECT id FROM knowledge WHERE portfolio_id = ?)",
    "DELETE FROM sorting_ledger WHERE portfolio_id = ?",
)
