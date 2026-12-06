"""The material a worker's attempt is briefed with, read in one go: the run, the product revision the task
was queued with, the profile and the fixed rules the run started under (skills with their frozen text),
the product's place in the tree, the previous attempt, and the knowledge base's entries for its family.

Data only. The words the worker reads are written in the main process, next to the rest of the batch
policy; this module decides nothing about them. Searching the knowledge base is here as well: it is the
same read, narrowed by the worker's query.
"""
from __future__ import annotations

import json
import sqlite3
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration import store
from prism_lca.orchestration.profile import indicators
from prism_lca.orchestration.runs import previous_attempt

MAX_HITS = 12


def _family_path(conn: sqlite3.Connection, node_id: str | None) -> list[str]:
    names: list[str] = []
    seen: set[str] = set()
    while node_id and node_id not in seen:
        seen.add(node_id)
        row = conn.execute("SELECT name, parent_id FROM tree_node WHERE id = ?", (node_id,)).fetchone()
        if row is None:
            break
        names.append(row["name"])
        node_id = row["parent_id"]
    return names[::-1]


def _knowledge(conn: sqlite3.Connection, portfolio_id: str, family: str | None, query: str | None) -> list[dict]:
    """Active entries, the family's own first, then the portfolio's general ones; ``query`` narrows by words."""
    rows = conn.execute(
        "SELECT id, family_key, version, body FROM knowledge WHERE portfolio_id = ? AND state = 'active' "
        "AND (family_key IS NULL OR family_key = ?) ORDER BY family_key IS NULL, created_at",
        (portfolio_id, family),
    ).fetchall()
    words = [w for w in (query or "").lower().split() if len(w) > 2]
    out = []
    for r in rows:
        body = json.loads(r["body"])
        text = json.dumps(body, ensure_ascii=False).lower()
        if words and not any(w in text for w in words):
            continue
        out.append({"id": r["id"], "version": r["version"], "family": r["family_key"], **body})
    return out[:MAX_HITS]


def for_task(task_id: str) -> dict:
    with store.reading() as conn:
        if conn is None:
            raise PrismError("No orchestration data in this workspace.", code="orchestration_not_found", status_code=404)
        task = conn.execute(
            "SELECT t.*, r.title, r.portfolio_id, r.profile_revision_id, r.rule_revision_id, r.settings "
            "FROM task t JOIN run r ON r.id = t.run_id WHERE t.id = ?", (task_id,)
        ).fetchone()
        if task is None:
            raise PrismError("No such task.", code="orchestration_not_found", status_code=404)
        product = conn.execute("SELECT external_key, node_id, family_key FROM product WHERE id = ?",
                               (task["product_id"],)).fetchone()
        revision = conn.execute("SELECT id, normalized, provenance FROM product_revision WHERE id = ?",
                                (task["product_revision_id"],)).fetchone()
        profile = conn.execute("SELECT rev, body FROM profile_revision WHERE id = ?",
                               (task["profile_revision_id"],)).fetchone()
        rules = conn.execute("SELECT rev, skills, rules FROM rule_revision WHERE id = ?",
                             (task["rule_revision_id"],)).fetchone() if task["rule_revision_id"] else None
        family = product["family_key"] if product else None
        out: dict[str, Any] = {
            "run": {"id": task["run_id"], "title": task["title"], "settings": json.loads(task["settings"])},
            "task": {"id": task_id, "attempts": task["attempts"], "chat_id": task["chat_id"]},
            "product": {
                "id": task["product_id"], "key": product["external_key"] if product else None,
                "revision": revision["id"] if revision else None,
                "fields": json.loads(revision["normalized"]) if revision else {},
                "provenance": json.loads(revision["provenance"]) if revision else {},
            },
            "profile": {"rev": profile["rev"], "body": json.loads(profile["body"])},
            "rules": {
                "rev": rules["rev"] if rules else 0,
                "rules": json.loads(rules["rules"]) if rules else [],
                # The frozen text, as the agent's skill list expects it (`content`).
                "skills": [
                    {"id": s["id"], "name": s["name"], "content": s.get("body") or ""}
                    for s in (json.loads(rules["skills"]) if rules else [])
                ],
            },
            "family": {"key": family, "path": _family_path(conn, product["node_id"] if product else None)},
            "knowledge": _knowledge(conn, task["portfolio_id"], family, None),
        }
    out["previous_attempt"] = previous_attempt(task_id)
    # The run, its gates and the published fingerprint work on the indicators themselves, not on "all of
    # the family".
    out["profile"]["body"]["methods"] = indicators(out["profile"]["body"])
    return out


def search_knowledge(task_id: str, query: str | None, family: str | None = None) -> list[dict]:
    with store.reading() as conn:
        if conn is None:
            return []
        row = conn.execute(
            "SELECT r.portfolio_id, p.family_key FROM task t JOIN run r ON r.id = t.run_id "
            "JOIN product p ON p.id = t.product_id WHERE t.id = ?", (task_id,)
        ).fetchone()
        if row is None:
            raise PrismError("No such task.", code="orchestration_not_found", status_code=404)
        return _knowledge(conn, row["portfolio_id"], family or row["family_key"], query)
