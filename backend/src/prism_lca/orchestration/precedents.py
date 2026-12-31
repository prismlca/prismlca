"""Precedents: the earlier models a follower learns from, and the one it may start as a copy of.

**Which models.** Only good ones (K4): a model a person accepted, or a pilot of a family a person released
after seeing it, or, for a run that releases its families itself, one such a run released — never a follower that only passed the gates, so no copy is made of a copy nobody looked
at. Ranked for a product: its near-duplicate partner first, accepted before released, then the closest size
of the same kind, then the most shared words in the name.

**How a follower starts** is decided once, when it is first provisioned, and kept in ``task.plan`` (so a
retry briefs it with the same precedent): a copy of the best precedent (profile ``followers_start``: copy,
the default) or an empty model with the precedent as reading. The profile's ``share_precedents`` (on by
default) switches both off: then no other product's model goes to the provider with a product.

**Inheriting.** A copy holds its original's assumptions — the marked blocks in its comments — and its uses of
knowledge entries. :func:`inherit` records them for the follower: each assumption as the follower's own,
marked inherited and still to adapt, its target moved to the copy's codes (the copy map of the core's
duplicate), and each use as the copy's, inherited.

**Discarding the copy** (:func:`discard_copy`): a follower whose copy is no fitting start for its product may
discard it, with the reason. The main process asks first whether it may (``check``, which marks the model index
stale already), empties the model in place (core ``model/empty``, only while it is still the copy it was asked to
discard), and only then has it recorded: every assumption on the model dropped with the reason, the
knowledge uses its content carried removed, ``cloned_from`` cleared, the model index told the model changed, and
the start kept as *new* with the same precedent to read, so that a later attempt is briefed that way. A failure on
the way leaves the records as they were — a model still holding its copy is never recorded as discarded; at worst an
emptied model still lists what it inherited, which the assumption gate holds up until the worker asks again.
Recorded once, it answers ``already``. The reason counts on the review list (scoring.py, review.py).
"""
from __future__ import annotations

import hashlib
import json
import math
import sqlite3
import uuid
from collections.abc import Callable
from typing import Any

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import pilot_release, store
from prism_lca.orchestration.knowledge import norm
from prism_lca.orchestration.model_index import index
from prism_lca.orchestration.pilots import size_of
from prism_lca.orchestration.runs import event

MAX_PRECEDENTS = 3


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def candidates(conn: sqlite3.Connection, portfolio_id: str, family: str | None, product_id: str,
               query: str | None = None, *, automatic: bool) -> list[dict]:
    """Good models of ``family`` for this product, best first (see the module docstring). ``automatic``: whether the
    run that asks releases its families itself; only then does a release no person made count."""
    if not family:
        return []
    me = conn.execute("SELECT p.near_duplicate_of, pr.normalized FROM product p JOIN product_revision pr "
                      "ON pr.id = p.current_revision_id WHERE p.id = ?", (product_id,)).fetchone()
    mine = _load(me["normalized"]) if me else {}
    my_size = size_of(mine or {})
    my_words = set(norm((mine or {}).get("name")).split())
    query_words = set(norm(query).split()) if query else set()
    rows = conn.execute(
        "SELECT b.id, b.database, b.state, b.product_id, b.task_id, p.near_duplicate_of, pr.normalized, t.role "
        "FROM binding b JOIN product p ON p.id = b.product_id "
        "JOIN product_revision pr ON pr.id = b.product_revision_id LEFT JOIN task t ON t.id = b.task_id "
        "WHERE p.portfolio_id = ? AND p.family_key = ? AND b.product_id != ? AND (b.state = 'accepted' OR "
        "(b.state = 'needs_review' AND COALESCE(t.role, 'pilot') = 'pilot' AND EXISTS (SELECT 1 FROM pilot_release "
        "r WHERE r.portfolio_id = p.portfolio_id AND r.family_key = p.family_key AND r.run_id = t.run_id AND "
        "(? OR r.released_by != ?))))",
        (portfolio_id, family, product_id, automatic, pilot_release.AUTO),
    ).fetchall()
    ranked = []
    for r in rows:
        fields = _load(r["normalized"]) or {}
        size = size_of(fields)
        twin = (me and me["near_duplicate_of"] == r["product_id"]) or r["near_duplicate_of"] == product_id
        distance = (abs(math.log10(size[1] / my_size[1])) if size and my_size and size[0] == my_size[0] else 9.0)
        words = set(norm(fields.get("name")).split())
        shared = len(words & (query_words or my_words))
        if query_words and not shared:
            continue
        ranked.append(((0 if twin else 1, 0 if r["state"] == "accepted" else 1, distance, -shared), {
            "binding_id": r["id"], "database": r["database"], "state": r["state"], "product_id": r["product_id"],
            "product": fields.get("name"), "near_duplicate": bool(twin), "family": family,
        }))
    return [c for _, c in sorted(ranked, key=lambda t: t[0])][:MAX_PRECEDENTS]


def _task(conn: sqlite3.Connection, task_id: str) -> sqlite3.Row:
    row = conn.execute(
        "SELECT t.*, r.portfolio_id, pr.body AS profile FROM task t JOIN run r ON r.id = t.run_id "
        "JOIN profile_revision pr ON pr.id = r.profile_revision_id WHERE t.id = ?", (task_id,)
    ).fetchone()
    if row is None:
        raise PrismError("No such task.", code="orchestration_not_found", status_code=404)
    return row


def _automatic(task: sqlite3.Row) -> bool:
    """Whether the task's run releases its families itself (pilot_release.py)."""
    return (_load(task["profile"]) or {}).get("pilot_release") == "automatic"


def _built(conn: sqlite3.Connection, task_id: str, made: Callable[[str], bool] | None) -> bool:
    """Whether the task's model exists already: bound, or made by a provision step stopped before it was bound
    (``made`` tells whether a whole model carries a birth id)."""
    births = [(_load(r[0]) or {}).get("birth") for r in conn.execute(
        "SELECT target FROM operation WHERE task_id = ? AND kind = 'provision'", (task_id,))]
    return made is None or any(b and made(b) for b in births)


def start_of(task_id: str, made: Callable[[str], bool] | None = None) -> dict:
    """How the task's model starts: ``{strategy: new | copy, precedent?, reason}``, decided on the first call
    and kept. A pilot starts new; a follower from its best precedent, as the profile says. ``made``: whether a
    whole model carries a birth id; without it a start once decided is never decided again."""
    with store.writing() as conn:
        t = _task(conn, task_id)
        plan = _load(t["plan"]) or {}
        stored = (plan.get("start") or {}).get("precedent")
        if stored and not t["binding_id"] and not _built(conn, task_id, made) and stored["binding_id"] not in {
                c["binding_id"] for c in candidates(conn, t["portfolio_id"], t["family_key"], t["product_id"],
                                                       automatic=_automatic(t))}:
            # Nothing is built from it yet, and it is no longer a released model of the family (deleted,
            # outdated, or its name taken by another model while the run paused): decided again. A copy made
            # from it keeps its start, so that what it inherits is what it came from.
            plan.pop("start")
        if "start" in plan:
            start = plan["start"]
            # The precedent's name follows renames, and its product's name follows the product data (a column marked
            # private is taken out of them), kept in the plan so that the briefing and the copy read it
            # from there: the copy is made from the model the binding names now, never from a name a later
            # model may have taken. A precedent deleted since is still named as it was.
            p = start.get("precedent")
            if p:
                now = conn.execute(
                    "SELECT b.database, b.state, json_extract(r.normalized, '$.name') AS product FROM binding b "
                    "LEFT JOIN product_revision r ON r.id = b.product_revision_id WHERE b.id = ?",
                    (p["binding_id"],)).fetchone()
                kept = dict(p)
                if now is not None:
                    p["product"] = now["product"]
                    if now["state"] != "deleted":
                        p["database"] = now["database"]
                if p != kept:
                    conn.execute("UPDATE task SET plan = ? WHERE id = ?", (json.dumps({**plan, "start": start}),
                                                                         task_id))
            return start
        profile = _load(t["profile"]) or {}
        family = t["family_key"]
        if (t["role"] or "pilot") != "follower":
            start = {"strategy": "new", "reason": "A pilot is built from the product's data alone."}
        elif profile.get("share_precedents") is False:
            start = {"strategy": "new", "reason": "The profile shares no product's model with another."}
        else:
            found = candidates(conn, t["portfolio_id"], family, t["product_id"], automatic=_automatic(t))
            if not found:
                start = {"strategy": "new", "reason": "Its family has no released pilot or accepted model yet."}
            elif profile.get("followers_start", "copy") == "copy" and not t["binding_id"]:
                start = {"strategy": "copy", "precedent": found[0],
                         "reason": "A copy of the closest released model of its family, to adapt."}
            else:
                start = {"strategy": "new", "precedent": found[0],
                         "reason": "Built new, with the closest released model of its family to read."}
        conn.execute("UPDATE task SET plan = ? WHERE id = ?", (json.dumps({**plan, "start": start}), task_id))
        return start


def standing_assumptions(conn: sqlite3.Connection, binding_id: str) -> list[sqlite3.Row]:
    """The assumptions behind a model, as its blocks name them: its tasks' own that still stand (not replaced
    or dropped), and those it inherited and never adapted (their blocks still carry the marker they came
    with)."""
    return conn.execute(
        "SELECT a.* FROM assumption a JOIN task t ON t.id = a.task_id WHERE t.binding_id = ? AND "
        "(a.inherited_from IS NULL OR a.state = 'pending') AND json_extract(a.body, '$.adapted_as') IS NULL "
        "AND json_extract(a.body, '$.dropped') IS NULL ORDER BY a.created_at", (binding_id,)
    ).fetchall()


def _plain(body: dict | None) -> dict:
    """An assumption's value, unit, basis and knowledge — without how the original came about."""
    return {k: v for k, v in (body or {}).items() if k not in ("adapts", "adapted_as", "dropped")}


def _moved(target: dict, database: str, mapping: dict) -> dict:
    out = {**target, "database": database}
    if "code" in out:
        out["code"] = (mapping.get("processes") or {}).get(out["code"], out["code"])
    if "exchange" in out:
        out["exchange"] = (mapping.get("exchanges") or {}).get(out["exchange"], out["exchange"])
    return out


def inherit(task_id: str, lease: int, mapping: dict, markers: list[str] | None = None) -> dict:
    """Record what the task's copied model came with (see the module docstring); with ``markers``, only the
    assumptions whose blocks stand in the copy. Idempotent."""
    with store.writing() as conn:
        t = _task(conn, task_id)
        if t["lease"] != lease:
            raise PrismError("This task is no longer this worker's.", code="task_lost", status_code=409)
        start = (_load(t["plan"]) or {}).get("start") or {}
        precedent = start.get("precedent") or {}
        if start.get("strategy") != "copy" or not t["binding_id"]:
            raise PrismError("This task's model is not a copy.", code="inherit_invalid", status_code=409)
        binding = conn.execute("SELECT database FROM binding WHERE id = ?", (t["binding_id"],)).fetchone()
        taken = 0
        for a in standing_assumptions(conn, precedent["binding_id"]):
            marker = a["marker"] or a["id"]
            if markers is not None and marker not in markers:
                continue
            # Per model: a fresh copy, after the task's earlier one was deleted, inherits afresh.
            key = hashlib.sha256(json.dumps(["inherit", task_id, t["binding_id"], marker]).encode()).hexdigest()
            if conn.execute("SELECT 1 FROM assumption WHERE key = ?", (key,)).fetchone():
                continue
            aid = _fresh(conn)
            conn.execute(
                "INSERT INTO assumption (id, key, task_id, attempt_id, target, statement, body, state, created_at, "
                "inherited_from, marker) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?, ?, ?)",
                (aid, key, task_id, a["attempt_id"], json.dumps(_moved(json.loads(a["target"]), binding["database"],
                 mapping)), a["statement"], json.dumps(_plain(_load(a["body"])), ensure_ascii=False), now_iso(),
                 a["id"], marker),
            )
            taken += 1
        # The versions the copy holds: those the precedent used when it was copied. A precedent rebuilt since
        # (after an interruption between copy and this record) may use a later one; the copy then keeps the
        # version of its time, and publishing it later names it as changed.
        copied = conn.execute("SELECT MAX(created_at) FROM operation WHERE task_id = ? AND kind = 'provision'",
                              (task_id,)).fetchone()[0] or now_iso()
        uses = conn.execute(
            "INSERT OR IGNORE INTO knowledge_use (knowledge_id, version, binding_id, attempt_id, how, task_id, inherited, "
            "at) SELECT u.knowledge_id, MIN(u.version, v.at_copy), ?, u.attempt_id, 'came with the copied model', ?, 1, ? "
            "FROM knowledge_use u JOIN (SELECT knowledge_id, MAX(version) AS at_copy FROM knowledge_version "
            "WHERE created_at <= ? GROUP BY knowledge_id) v ON v.knowledge_id = u.knowledge_id WHERE u.binding_id = ?",
            (t["binding_id"], task_id, now_iso(), copied, precedent["binding_id"])
        ).rowcount
        # Recorded once: asked again later, the original may have been revised, the copy still holds what it came with.
        kept = {**precedent, "copied_at": copied, "concerns": _concerns_of(conn, precedent["binding_id"])}
        conn.execute("UPDATE binding SET cloned_from = COALESCE(cloned_from, ?) WHERE id = ?",
                     (json.dumps(kept, ensure_ascii=False), t["binding_id"]))
        event(conn, t["run_id"], task_id, "inherited", {"assumptions": taken, "knowledge": uses,
                                                        "from": precedent.get("database")})
    return {"assumptions": taken, "knowledge": uses}


#: The longest reason a discard keeps (a person reads it on the review list).
MAX_REASON = 1000


def discard_copy(task_id: str, attempt_id: str, reason: Any, check: bool = False) -> dict:
    """Record that the task's copied model is discarded, once the main process has emptied it (see the module
    docstring); with ``check``, only say whether it may, writing nothing but the model index's mark. Returns the model, the precedent it stays
    to read, how many assumptions were dropped and uses removed, and ``already`` when it was recorded before."""
    why = " ".join(str(reason or "").split())[:MAX_REASON]
    if not why:
        raise PrismError("discard_copy needs the reason: what about the copy does not fit this product.",
                         code="discard_invalid", status_code=400)
    with store.writing() as conn:
        attempt = conn.execute("SELECT task_id, state FROM attempt WHERE id = ?", (attempt_id,)).fetchone()
        if attempt is None or attempt["task_id"] != task_id:
            raise PrismError("No such attempt of this task.", code="orchestration_not_found", status_code=404)
        if attempt["state"] != "running":
            raise PrismError("This attempt has already ended.", code="attempt_ended", status_code=409)
        t = _task(conn, task_id)
        plan = _load(t["plan"]) or {}
        start = plan.get("start") or {}
        binding = conn.execute("SELECT id, database FROM binding WHERE id = ?", (t["binding_id"],)).fetchone() \
            if t["binding_id"] else None
        if start.get("discarded") and binding is not None:
            return {"database": binding["database"], "precedent": start.get("precedent"), "assumptions": 0,
                    "knowledge": 0, "already": True}
        if start.get("strategy") != "copy" or binding is None:
            raise PrismError("This task's model did not start as a copy: there is no copy to discard.",
                             code="discard_invalid", status_code=409)
        precedent = start.get("precedent") or {}
        if check:
            # Before the model is emptied, so that a record that fails afterwards leaves it stale, not fresh.
            index.mark_stale(conn, binding["database"])
            return {"database": binding["database"], "precedent": precedent, "assumptions": 0, "knowledge": 0,
                    "already": False}
        dropped = drop_on_model(conn, binding["id"], f"The copy was discarded: {why}")
        # Every use the model's content carried, inherited or applied since: the content is gone.
        removed = conn.execute("DELETE FROM knowledge_use WHERE binding_id = ?", (binding["id"],)).rowcount
        conn.execute("UPDATE binding SET cloned_from = NULL WHERE id = ?", (binding["id"],))
        index.mark_stale(conn, binding["database"])  # emptied before this call: filters read it again
        now = now_iso()
        start = {"strategy": "new", "precedent": precedent,
                 "reason": f"Built new: its copy of “{precedent.get('database')}” was discarded.",
                 "discarded": {"reason": why, "at": now, "attempt_id": attempt_id, "from": precedent.get("database")}}
        conn.execute("UPDATE task SET plan = ? WHERE id = ?", (json.dumps({**plan, "start": start}), task_id))
        event(conn, t["run_id"], task_id, "copy_discarded", {"from": precedent.get("database"), "reason": why,
                                                             "assumptions": dropped, "knowledge": removed})
    return {"database": binding["database"], "precedent": precedent, "assumptions": dropped, "knowledge": removed,
            "already": False}


def drop_on_model(conn: sqlite3.Connection, binding_id: str, why: str) -> int:
    """Settle every assumption recorded on the model like a drop (worker_notes.py), for a model whose content is gone
    (a discarded copy, a deleted model): an inherited one is no longer pending, an own one no longer stands."""
    dropped = 0
    for a in conn.execute("SELECT a.id, a.state, a.body, a.inherited_from FROM assumption a JOIN task t ON "
                          "t.id = a.task_id WHERE t.binding_id = ?", (binding_id,)).fetchall():
        body = _load(a["body"]) or {}
        if body.get("dropped") or body.get("adapted_as"):
            continue
        conn.execute("UPDATE assumption SET state = ?, body = ? WHERE id = ?",
                     ("rendered" if a["inherited_from"] else a["state"],
                      json.dumps({**body, "dropped": why}, ensure_ascii=False), a["id"]))
        dropped += 1
    return dropped


def _fresh(conn: sqlite3.Connection) -> str:
    while True:
        candidate = "A-" + uuid.uuid4().hex[:6]
        if conn.execute("SELECT 1 FROM assumption WHERE id = ? OR marker = ?", (candidate, candidate)).fetchone() is None:
            return candidate


def _concerns_of(conn: sqlite3.Connection, binding_id: str) -> list[str]:
    """What the worker that last handed the model in wanted the person deciding on it to know."""
    row = conn.execute("SELECT a.finish FROM binding b JOIN attempt a ON a.id = b.attempt_id WHERE b.id = ?",
                       (binding_id,)).fetchone()
    return ((_load(row["finish"]) if row else None) or {}).get("concerns") or []


def copied_concerns(conn: sqlite3.Connection, start: dict | None, binding_id: str | None) -> list[str]:
    """The concerns about the model the task's model is, or is about to be made, a copy of: its worker says of each
    whether it holds for the copy too. As they stood when the copy was made (:func:`inherit`), whatever its original
    became since, and by the binding, so that a later run that takes up an unfinished copy still asks. A discarded
    copy has neither that record nor a start that says copy."""
    row = conn.execute("SELECT cloned_from FROM binding WHERE id = ?", (binding_id,)).fetchone() if binding_id else None
    source = _load(row["cloned_from"]) if row else None
    if source is None and start and start.get("strategy") == "copy":  # no copy yet, or one not recorded yet
        source = start.get("precedent")
    if not source:
        return []
    return source["concerns"] if "concerns" in source else _concerns_of(conn, source["binding_id"])


def package_records(binding_id: str) -> dict:
    """What the orchestration knows of a precedent's model, for its package: assumptions, knowledge used and its
    worker's concerns. (The model's own structure and results are read from the core by the main process.)"""
    with store.reading() as conn:
        if conn is None:
            return {"assumptions": [], "knowledge": [], "concerns": []}
        assumptions = [
            {"marker": a["marker"] or a["id"], "statement": a["statement"], **_plain(_load(a["body"]))}
            for a in standing_assumptions(conn, binding_id)
        ]
        knowledge_used = [
            {"id": r["knowledge_id"], "version": r["version"], "topic": json.loads(r["body"]).get("topic"),
             "current": r["state"] == "active" and r["version"] == r["now"]}
            for r in conn.execute(
                "SELECT u.knowledge_id, u.version, k.body, k.state, k.version AS now FROM knowledge_use u JOIN "
                "knowledge k ON k.id = u.knowledge_id WHERE u.binding_id = ? ORDER BY u.knowledge_id", (binding_id,))
        ]
        concerns = _concerns_of(conn, binding_id)
    return {"assumptions": assumptions, "knowledge": knowledge_used, "concerns": concerns}


def for_tool(task_id: str, query: str | None) -> list[dict]:
    """The precedents the worker's ``precedents`` action may read, with their records."""
    with store.reading() as conn:
        if conn is None:
            return []
        t = _task(conn, task_id)
        if (_load(t["profile"]) or {}).get("share_precedents") is False:
            return []
        found = candidates(conn, t["portfolio_id"], t["family_key"], t["product_id"], query,
                           automatic=_automatic(t))
    return [{**c, **package_records(c["binding_id"])} for c in found]
