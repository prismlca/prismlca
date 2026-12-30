"""What a model's ``.prism`` bundle carries of the orchestration mode: for the model bound to a product, the
assumptions that stand in it and the knowledge entries applied to it.

The core registers this section (``engine/bundle_extra.py``) and keeps it verbatim on import; it never reads it,
and nothing here imports the bundle code. The assumptions' wording travels in the model anyway — each stands as a
marked block ``[A-…]`` in a comment — so this is the structured record beside it: which block is which assumption,
what it says and rests on, which task of which run recorded it and when, and each knowledge entry the model used,
with its text at the version it used.

What stays out: the portfolio beyond the one product's key and name (no other product, no profile, no run settings
or costs), who wrote a knowledge entry, and every connector and its credentials — this module reads none of those.
No licensed dataset content can come in: an assumption's target names the model's own process, exchange or
parameter.

No section (``None``) for a model that is not bound, in a workspace without orchestration data, or when the bound
model has no standing assumption and no applied entry.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca.orchestration import store
from prism_lca.orchestration.precedents import standing_assumptions

NAME = "orchestration_assumptions"
SCHEMA = 1

#: What an assumption's record carries of its body: how it settled an earlier one stays behind.
_ASSUMPTION_FIELDS = ("value", "unit", "low", "high", "range_basis", "basis", "knowledge_id")
#: What a knowledge entry carries at the version the model used: its content, not who wrote it.
_KNOWLEDGE_FIELDS = ("topic", "statement", "basis", "scope", "key", "value", "unit", "low", "high", "estimated")


def _present(fields: dict) -> dict:
    return {k: v for k, v in fields.items() if v is not None}


def write(database: str) -> dict | None:
    """The section for the model ``database``, or ``None`` when there is nothing to carry. Reading never creates
    the orchestration file."""
    with store.reading() as conn:
        if conn is None:
            return None
        binding = conn.execute(
            "SELECT b.id, p.external_key, COALESCE(json_extract(rv.normalized, '$.name'), "
            "json_extract(cur.normalized, '$.name')) AS name FROM binding b JOIN product p ON p.id = b.product_id "
            "LEFT JOIN product_revision rv ON rv.id = b.product_revision_id "
            "LEFT JOIN product_revision cur ON cur.id = p.current_revision_id "
            "WHERE b.database = ? AND b.state != 'deleted' ORDER BY b.id LIMIT 1", (database,)
        ).fetchone()
        if binding is None:
            return None
        assumptions = _assumptions(conn, binding["id"])
        knowledge = _knowledge(conn, binding["id"])
    if not assumptions and not knowledge:
        return None
    return {
        # The product under the name the model was built for (the revision it was built against).
        "product": _present({"key": binding["external_key"], "name": binding["name"]}),
        "assumptions": assumptions,
        "knowledge": knowledge,
    }


def _assumptions(conn: sqlite3.Connection, binding_id: str) -> list[dict]:
    """The assumptions that stand in the model (precedents.py ``standing_assumptions``), oldest first."""
    runs = {r["id"]: r["run_id"] for r in conn.execute("SELECT id, run_id FROM task WHERE binding_id = ?",
                                                       (binding_id,))}
    out = []
    for a in sorted(standing_assumptions(conn, binding_id), key=lambda a: (a["created_at"], a["id"])):
        body: dict[str, Any] = json.loads(a["body"]) if a["body"] else {}
        out.append(_present({
            "id": a["id"],
            # The marker its block carries: the original's while an inherited assumption is not adapted yet.
            "marker": a["marker"] or a["id"],
            "statement": a["statement"],
            "target": json.loads(a["target"]),
            **{k: body.get(k) for k in _ASSUMPTION_FIELDS},
            # "pending" until its block is confirmed in the model.
            "state": a["state"],
            "inherited_from": a["inherited_from"],
            "recorded": _present({"task": a["task_id"], "run": runs.get(a["task_id"]), "attempt": a["attempt_id"],
                                  "at": a["created_at"]}),
        }))
    return out


def _knowledge(conn: sqlite3.Connection, binding_id: str) -> list[dict]:
    """The entries the model used, each with its content at the version it used."""
    rows = conn.execute(
        "SELECT u.knowledge_id, u.version, u.how, u.inherited, u.at, "
        "COALESCE(v.body, CASE WHEN k.version = u.version THEN k.body END) AS body FROM knowledge_use u "
        "LEFT JOIN knowledge k ON k.id = u.knowledge_id "
        "LEFT JOIN knowledge_version v ON v.knowledge_id = u.knowledge_id AND v.version = u.version "
        "WHERE u.binding_id = ? ORDER BY u.knowledge_id", (binding_id,)
    ).fetchall()
    out = []
    for r in rows:
        body: dict[str, Any] = json.loads(r["body"]) if r["body"] else {}
        out.append(_present({
            "id": r["knowledge_id"],
            "version": r["version"],
            **{k: body.get(k) for k in _KNOWLEDGE_FIELDS},
            "how": r["how"],
            "inherited": bool(r["inherited"]),
            "applied_at": r["at"],
        }))
    return out
