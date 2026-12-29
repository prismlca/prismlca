"""Versions of a portfolio: its whole state under a name ("v1_2026"), saved by a person and never changed.

After the next delivery of the product list the models are brought up to date in place. A version keeps what stood
before: every product with its data, results, assumptions and the knowledge its model used, and each model's content
(engine/model_archive.py), so the old models can still be looked at and compared. Sales figures and private columns
are no part of it; nothing here reads them.

**Saved by hand only.** The page may remind a person before an import or a work order; nothing saves by itself.

**One state.** While a version is saved the workspace is reserved, as for a batch run (engine/reservation.py), so
nobody changes a model between the first and the last; reading goes on. version_state.py says how the models and their
records are kept together. The rows are written in one transaction: a version is there whole or not at all.

**In the database, not in files.** A packed model is some eight kilobytes, and one content is kept once, whichever
versions hold it. No file can be left over, and what frees expired backups (storage.py) never meets a version.

**Product data are referred to, not copied.** The revisions of a product stay as long as its portfolio. When a person
marks a column private later, its values leave every stored revision (confidential.py ``withdraw``) and with them every
version; version_rows.py ``withdrawn`` notes in the versions which column went, and clears the copied place in the tree
that came from it. Confidentiality goes before completeness here.
"""
from __future__ import annotations

import json
import sqlite3
import threading
import uuid
from collections import Counter
from typing import Any

from prism_lca import __version__
from prism_lca.engine import model_archive, reservation
from prism_lca.engine._store import now_iso
from prism_lca.engine.model_archive import Archivist
from prism_lca.errors import PrismError
from prism_lca.orchestration import store, version_rows, version_state
from prism_lca.orchestration.portfolios import check_portfolio

MAX_NAME = 80
MAX_NOTE = 1_000
_JSON = ("place", "background", "reference", "results", "assumptions", "knowledge")
_COLUMNS = ("product_id", "revision_id", "delivery", "family", "place", "state", "stale_reason", "why_empty", "model",
            "model_key", "content", "calculated", "built_revision_id", "profile_revision_id", "rule_revision_id",
            "background", "accepted_at", "reference", "results", "assumptions", "knowledge")

_progress: dict[str, int] | None = None
_saving = threading.Lock()


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False)


# -- names --------------------------------------------------------------------------------------------------
def _name(conn: sqlite3.Connection, portfolio_id: str, name: str, own_id: str | None = None) -> str:
    text = " ".join(str(name or "").split())[:MAX_NAME]
    if not text:
        raise PrismError("A version needs a name.", code="version_name_empty")
    if conn.execute("SELECT 1 FROM portfolio_version WHERE portfolio_id = ? AND lower(name) = lower(?) AND id IS NOT ?",
                    (portfolio_id, text, own_id)).fetchone():
        raise PrismError(f"This portfolio already has a version named “{text}”.", code="version_name_taken",
                         status_code=409, hint="Choose another name.")
    return text


def check_version(conn: sqlite3.Connection | None, version_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM portfolio_version WHERE id = ?", (version_id,)).fetchone() if conn else None
    if row is None:
        raise PrismError("That version no longer exists.", code="version_missing", status_code=404)
    return row


# -- saving -------------------------------------------------------------------------------------------------
def progress() -> dict:
    """How far a version being saved has come, or that none is."""
    now = _progress
    return {"saving": now is not None, **(now or {"done": 0, "total": 0})}


def _step(done: int, total: int) -> None:
    global _progress
    _progress = {"done": done, "total": total}


def save(portfolio_id: str, name: str, note: str = "") -> dict:
    """Save the portfolio as it is now. Refused while a batch run holds the workspace."""
    global _progress
    with store.reading() as conn:  # before the long part: a name that is taken is said at once
        check_portfolio(conn, portfolio_id)
        _name(conn, portfolio_id, name)
    if not _saving.acquire(blocking=False):
        raise PrismError("A version is being saved already.", code="version_busy", status_code=409)
    try:
        _step(0, 0)
        token = reservation.acquire("Saving a version", "PrismLCA is saving a version of a portfolio")["token"]
        try:
            return _save(portfolio_id, name, note)
        finally:
            reservation.release(token)
    finally:
        _progress = None
        _saving.release()


def _save(portfolio_id: str, name: str, note: str) -> dict:
    packed: dict[str, bytes] = {}

    def take(archivist: Archivist, database: str) -> dict:
        archive = archivist.capture(database)
        key = model_archive.key(archive)
        if key not in packed:
            packed[key] = model_archive.pack(archive)
        return {"key": key}

    read = version_state.models(portfolio_id, take, _step)
    version_id = str(uuid.uuid4())
    with store.writing() as conn:
        check_portfolio(conn, portfolio_id)
        name = _name(conn, portfolio_id, name)
        try:
            now = version_state.collect(conn, portfolio_id, read)
        except version_state.Changed as exc:
            raise PrismError("The portfolio changed while the version was being saved. Nothing was saved.",
                             code="version_changed", status_code=409, hint="Save it again.") from exc
        if not any(i.get("model") for i in now["items"]):
            raise PrismError("This portfolio has no finished model yet, so there is nothing to keep.",
                             code="version_empty", status_code=409, hint="Build models first.")
        conn.execute(
            "INSERT INTO portfolio_version (id, portfolio_id, name, note, created_at, program, profile_revision_id, "
            "rule_revision_id, methods, lead, counts) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (version_id, portfolio_id, name, str(note or "").strip()[:MAX_NOTE], now_iso(), __version__, now["profile"],
             now["rules"], _dump(now["methods"]), now["lead"], _dump(Counter(i["state"] for i in now["items"]))))
        conn.executemany("INSERT OR IGNORE INTO portfolio_version_model (key, data) VALUES (?, ?)", packed.items())
        conn.executemany(
            f"INSERT INTO portfolio_version_item (version_id, {', '.join(_COLUMNS)}) VALUES "
            f"({', '.join('?' * (len(_COLUMNS) + 1))})",
            [(version_id, *(_dump(i[c]) if c in _JSON and i.get(c) is not None else i.get(c) for c in _COLUMNS))
             for i in now["items"]])
        out = _heads(conn, portfolio_id, version_id)[0]
    unreadable = sorted(r["mark"][1] for r in read.values() if r.get("unreadable"))
    return {**out, "unreadable": unreadable}


# -- the list -----------------------------------------------------------------------------------------------
def _heads(conn: sqlite3.Connection, portfolio_id: str, version_id: str | None = None) -> list[dict]:
    """The versions, newest first. ``bytes``: the models only this version holds, what deleting it gives back."""
    only, args = (" AND v.id = ?", [portfolio_id, version_id]) if version_id else ("", [portfolio_id])
    out = []
    for v in conn.execute(f"SELECT v.* FROM portfolio_version v WHERE v.portfolio_id = ?{only} "
                          "ORDER BY v.created_at DESC, v.rowid DESC", args).fetchall():
        counts = json.loads(v["counts"])
        own = conn.execute(
            "SELECT COALESCE(SUM(length(m.data)), 0) FROM portfolio_version_model m WHERE m.key IN (SELECT i.model_key "
            "FROM portfolio_version_item i WHERE i.version_id = ?) AND NOT EXISTS (SELECT 1 FROM portfolio_version_item o "
            "WHERE o.model_key = m.key AND o.version_id != ?)", (v["id"], v["id"])).fetchone()[0]
        models = conn.execute("SELECT COUNT(model) FROM portfolio_version_item WHERE version_id = ?",
                              (v["id"],)).fetchone()[0]
        out.append({"id": v["id"], "name": v["name"], "note": v["note"], "created_at": v["created_at"],
                    "program": v["program"], "products": sum(counts.values()), "counts": counts, "models": models,
                    "bytes": own})
    return out


def listing(portfolio_id: str) -> dict:
    """The portfolio's versions, and what a reminder goes by: how many whole models there are now, and whether any of
    them changed since the last version was saved."""
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        heads = _heads(conn, portfolio_id)
        n, last = conn.execute(
            "SELECT COUNT(*), MAX(b.updated_at) FROM binding b JOIN product p ON p.id = b.product_id WHERE "
            f"p.portfolio_id = ? AND b.state IN ({','.join('?' * len(version_state.WHOLE))})",
            (portfolio_id, *version_state.WHOLE)).fetchone()
    return {"versions": heads, "models": n, "changed": bool(n) and (not heads or last > heads[0]["created_at"])}


def edit(version_id: str, name: str, note: str) -> dict:
    """Another name or note; what the version holds stays."""
    with store.writing() as conn:
        v = check_version(conn, version_id)
        conn.execute("UPDATE portfolio_version SET name = ?, note = ? WHERE id = ?",
                     (_name(conn, v["portfolio_id"], name, version_id), str(note or "").strip()[:MAX_NOTE], version_id))
        return _heads(conn, v["portfolio_id"], version_id)[0]


def delete(version_id: str) -> dict:
    with store.writing() as conn:
        check_version(conn, version_id)
        conn.execute("DELETE FROM portfolio_version_item WHERE version_id = ?", (version_id,))
        conn.execute("DELETE FROM portfolio_version WHERE id = ?", (version_id,))
        version_rows.sweep(conn)
    return {"deleted": True}
