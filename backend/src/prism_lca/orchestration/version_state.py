"""The state of a portfolio at one moment, product by product: what a version stores, and what "today" is when a
version is compared with it.

One reading for both. A comparison that read today's portfolio by another way than a version was read would show
differences between the two ways.

**Two steps.** :func:`models` reads the models, each under ``reservation.still()``, which keeps out a scenario's
temporary parameter values; over a thousand models that takes seconds, so other requests get their turn in between.
:func:`collect` then reads everything the orchestration file says in one connection, and checks for each model read
that its binding is still the row it was (``Changed`` otherwise).

**A result keeps its own basis.** Results of one portfolio can come from different profile revisions, backgrounds and
states of a method. What a product's results were calculated against comes from their dependency vector, never from the
portfolio's settings now. Two things are recorded only where they are certain: a method's hash, from the calculation
the result came from, and the background's release, while the model still is what was calculated.
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Callable
from typing import Any

from prism_lca import _log
from prism_lca.engine import reservation
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.model_archive import Archivist
from prism_lca.orchestration import knowledge, results, store
from prism_lca.orchestration.portfolios import check_portfolio
from prism_lca.orchestration.precedents import standing_assumptions
from prism_lca.orchestration.review import published_model_hash

#: Binding states whose model is whole; one still being built is not kept.
WHOLE = ("needs_review", "accepted", "stale")

#: What only a product with a whole model has; without one they stand empty.
_OF_A_MODEL = ("model", "model_key", "content", "calculated", "built_revision_id", "profile_revision_id",
               "rule_revision_id", "background", "accepted_at", "reference")


class Changed(Exception):
    """A model's record moved between reading the model and reading the portfolio."""


def _load(text: str | None) -> Any:
    return json.loads(text) if text else None


def _mark(binding: sqlite3.Row) -> tuple:
    return tuple(binding[k] for k in ("id", "database", "state", "fingerprint", "updated_at"))


def _bindings(conn: sqlite3.Connection, portfolio_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT b.* FROM binding b JOIN product p ON p.id = b.product_id WHERE p.portfolio_id = ? AND b.state IN "
        f"({','.join('?' * len(WHOLE))}) ORDER BY b.id", (portfolio_id, *WHOLE)).fetchall()


def models(portfolio_id: str, take: Callable[[Archivist, str], dict],
           step: Callable[[int, int], None] = lambda done, total: None) -> dict[str, dict]:
    """Every whole model of the portfolio by binding id: a digest of what was modelled, its model hash, its background's release,
    the mark of its binding, and what ``take`` makes of it. A model that cannot be read has only its mark and
    ``unreadable``."""
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        rows = _bindings(conn, portfolio_id)
        backgrounds = _backgrounds(conn, rows)
    existing = set(get_bd().databases)
    archivist = Archivist()
    out: dict[str, dict] = {}
    for n, b in enumerate(rows):
        step(n, len(rows))
        found: dict[str, Any] = {"mark": _mark(b)}
        try:
            if b["database"] not in existing:
                raise LookupError(b["database"])
            with reservation.still():
                found["hash"], found["content"] = archivist.reader.model_state(b["database"])
                name = backgrounds.get(b["id"])
                if name in existing:
                    found["release"] = archivist.reader.background_release(name)
                found.update(take(archivist, b["database"]))
        except Exception as exc:  # noqa: BLE001 - one broken model does not keep a thousand from being saved; it is named
            _log.swallowed(exc, "version_state.models")
            found = {"mark": found["mark"], "unreadable": True}
        out[b["id"]] = found
    step(len(rows), len(rows))
    return out


def _backgrounds(conn: sqlite3.Connection, bindings: list[sqlite3.Row]) -> dict[str, str]:
    """The background database each model's results were calculated against, by binding."""
    known: dict[str, tuple[str, int | None]] = {}
    return {b["id"]: results._profile_of(conn, _load(b["dependency"]) or {}, known)[0] for b in bindings}


def _places(conn: sqlite3.Connection, portfolio_id: str) -> Callable[[str | None], list[str]]:
    nodes = {r["id"]: (r["parent_id"], r["name"]) for r in conn.execute(
        "SELECT id, parent_id, name FROM tree_node WHERE portfolio_id = ?", (portfolio_id,))}

    def path(node: str | None) -> list[str]:
        out: list[str] = []
        while node in nodes:
            node, name = nodes[node]
            out.append(name)
        return out[::-1]

    return path


def _published(conn: sqlite3.Connection, portfolio_id: str) -> dict[tuple[str, str], list[dict]]:
    """The stored calculations of the portfolio's models, by model and fingerprint."""
    out: dict[tuple[str, str], list[dict]] = {}
    for r in conn.execute("SELECT * FROM idx_result WHERE scenario = '' AND model IN (SELECT b.database FROM binding b "
                          "JOIN product p ON p.id = b.product_id WHERE p.portfolio_id = ?)", (portfolio_id,)):
        out.setdefault((r["model"], r["fingerprint"]), []).append(dict(r))
    return out


def _calculated(read: dict | None, rows: list[dict], fingerprint: str | None) -> str:
    """Whether the results are the model's as it is: ``current``, ``earlier`` or ``unknown``."""
    then = published_model_hash(rows, fingerprint)
    if not read or read.get("unreadable") or not then:
        return "unknown"
    return "current" if read["hash"] == then else "earlier"


def _results(values: dict[str, dict], rows: list[dict]) -> dict[str, dict]:
    """The results by indicator, each with its method's hash where the calculation it came from is on record."""
    hashes = {(r["method"], r["score"]): r["method_hash"] for r in rows}
    return {key: {"score": v.get("score"), "unit": v.get("unit"), "origin": v["origin"],
                  "method_hash": hashes.get((key, v.get("score")))} for key, v in values.items()}


def _assumptions(conn: sqlite3.Connection, binding_id: str) -> list[dict]:
    out = []
    for a in standing_assumptions(conn, binding_id):
        body = _load(a["body"]) or {}
        out.append({"id": a["marker"] or a["id"], "statement": a["statement"],
                    **{k: body[k] for k in ("value", "unit", "basis", "knowledge_id") if body.get(k) is not None}})
    return out


def collect(conn: sqlite3.Connection, portfolio_id: str, read: dict[str, dict]) -> dict:
    """The portfolio as the orchestration file has it, with the models ``read`` before: ``{"methods", "lead", "profile",
    "rules", "items"}``, an item per product with the columns of ``portfolio_version_item``."""
    bindings = {b["id"]: b for b in _bindings(conn, portfolio_id)}
    if {i: _mark(b) for i, b in bindings.items()} != {i: r["mark"] for i, r in read.items()}:
        raise Changed
    gathered = results.gather(conn, portfolio_id)
    products = {p["id"]: p for p in conn.execute("SELECT * FROM product WHERE portfolio_id = ?", (portfolio_id,))}
    place, published = _places(conn, portfolio_id), _published(conn, portfolio_id)
    items = []
    for e in gathered["entries"]:
        p, b = products[e["product_id"]], bindings.get(e.get("binding_id"))
        item: dict[str, Any] = {
            **dict.fromkeys(_OF_A_MODEL), "product_id": p["id"], "revision_id": p["current_revision_id"], "delivery": p["delivery"],
            "family": p["family_key"], "place": place(p["node_id"]), "state": results.state(e),
            "stale_reason": e.get("stale_reason") if b else None,
            "why_empty": None if e["values"] else results.why_empty(e), "results": {}, "assumptions": [], "knowledge": []}
        if b is not None:
            r = read[b["id"]]
            accepted = next((v["dependency"] for v in e["values"].values() if v.get("dependency")), None)
            dependency = accepted or _load(b["dependency"]) or {}
            fingerprint = dependency.get("fingerprint") or b["fingerprint"]
            rows = published.get((b["database"], fingerprint), [])
            calculated = _calculated(r, rows, fingerprint)
            item.update(
                model=b["database"], model_key=r.get("key"), content=r.get("content"), calculated=calculated,
                built_revision_id=b["product_revision_id"], profile_revision_id=dependency.get("profile_revision"),
                rule_revision_id=dependency.get("rule_revision"),
                background={"database": e.get("background") or "",
                            "release": r.get("release") if calculated == "current" else None},
                accepted_at=e.get("accepted_at") if b["state"] == "accepted" else None,
                reference=e.get("reference_parts") or {}, results=_results(e["values"], rows),
                assumptions=_assumptions(conn, b["id"]),
                knowledge=[{"id": u["id"], "version": u["version"]} for u in knowledge.uses_of_binding(conn, b["id"])])
        items.append(item)

    def latest(table: str) -> str | None:
        row = conn.execute(f"SELECT id FROM {table} WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                           (portfolio_id,)).fetchone()
        return row["id"] if row else None

    return {"methods": gathered["methods"], "lead": results.review.method_key(gathered["lead"]) if gathered["lead"] else None,
            "profile": latest("profile_revision"), "rules": latest("rule_revision"), "items": items}
