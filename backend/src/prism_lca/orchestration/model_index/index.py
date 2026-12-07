"""Building the model index: what a foreground model contains, in rows a filter can query.

Per model: one ``idx_model`` row (the model hash it was indexed at, its reference process), its processes
(``idx_process``), every technosphere input of every process (``idx_input``, with the input dataset's name,
location, CPC code and material class), and the tags of its processes (``idx_tag``). Results are not built here:
``idx_result`` is written where a model's results are computed (the gates, review.py), with the model hash they
were computed on.

**Fresh or not.** A filter treats a model as indexed only while ``idx_model.stale = 0``. :func:`refresh` decides
that by the model hash (engine/model_fingerprint.py): the same hash as at indexing → fresh; another → the model
is indexed again; unreadable → its rows are removed, so every list condition on it is unknown rather than an
answer from an old state. The hash and the rows are read under ``reservation.still()`` — one consistent state.

Only reads the models; the reference process is found the way the model view finds it (the one process no other
process of the model consumes, the one with a stated reference quantity first), so a filter's ``reference``
scope and the view agree.
"""
from __future__ import annotations

import sqlite3
import time
from collections.abc import Iterable
from typing import Any

from prism_lca import _log
from prism_lca.engine import model_fingerprint, reservation
from prism_lca.engine._store import now_iso
from prism_lca.engine.activity_classes import classify_activity
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.tags import TagStore
from prism_lca.orchestration import store
from prism_lca.orchestration.model_index.materials import material_of

#: The process field that marks the model's stated reference quantity (engine/model.py ``REF_QUANTITY_KEY``).
_REF_QUANTITY = "prism_ref_quantity"
_CHUNK = 400


def _activities(database: str, keys: Iterable[tuple[str, str]] | None = None) -> dict[tuple[str, str], dict]:
    """Activity data by key: all of ``database``, or the given keys (any database)."""
    get_bd()
    from bw2data.backends import ActivityDataset as AD

    out: dict[tuple[str, str], dict] = {}
    if keys is None:
        for code, data in AD.select(AD.code, AD.data).where(AD.database == database).tuples():
            out[(database, code)] = data or {}
        return out
    by_db: dict[str, list[str]] = {}
    for db, code in keys:
        by_db.setdefault(db, []).append(code)
    for db, codes in by_db.items():
        codes = sorted(set(codes))
        for start in range(0, len(codes), _CHUNK):
            chunk = codes[start:start + _CHUNK]
            for code, data in AD.select(AD.code, AD.data).where((AD.database == db) & (AD.code.in_(chunk))).tuples():
                out[(db, code)] = data or {}
    return out


def _exchanges(database: str) -> list[tuple[str, str, str, str, dict]]:
    get_bd()
    from bw2data.backends import ExchangeDataset as ED

    return list(
        ED.select(ED.output_code, ED.input_database, ED.input_code, ED.type, ED.data)
        .where(ED.output_database == database).tuples()
    )


def _reference(database: str, acts: dict[tuple[str, str], dict], exchanges: list) -> str | None:
    consumed: set[str] = set()
    upstream: dict[str, int] = {}
    for out_code, in_db, in_code, kind, _data in exchanges:
        if kind != "technosphere":
            continue
        upstream[out_code] = upstream.get(out_code, 0) + 1
        if in_db == database and in_code != out_code:
            consumed.add(in_code)
    codes = [code for (_db, code) in acts]
    roots = [c for c in codes if c not in consumed] or codes
    if not roots:
        return None

    def rank(code: str) -> tuple:
        data = acts[(database, code)]
        return (not data.get(_REF_QUANTITY), -upstream.get(code, 0), str(data.get("name") or "").lower())

    return sorted(roots, key=rank)[0]


def read_rows(database: str) -> dict[str, Any]:
    """The index rows of one model, read from the workspace (nothing written)."""
    acts = _activities(database)
    exchanges = _exchanges(database)
    reference = _reference(database, acts, exchanges)
    outside = {(db, code) for _o, db, code, kind, _d in exchanges if kind == "technosphere" and db != database}
    inputs_data = {**_activities(database, outside), **acts}
    processes = []
    for (_db, code), data in sorted(acts.items()):
        _isic, cpc, _name = classify_activity(data)
        processes.append({
            "code": code, "name": data.get("name"), "location": data.get("location"), "unit": data.get("unit"),
            "is_reference": int(code == reference), "cpc": cpc or None, "isic": _isic or None,
        })
    inputs = []
    for out_code, in_db, in_code, kind, data in exchanges:
        if kind != "technosphere":
            continue
        data = data or {}
        target = inputs_data.get((in_db, in_code)) or {}
        _isic, cpc, _name = classify_activity(target)
        amount = data.get("amount")
        inputs.append({
            "process_code": out_code, "uid": data.get("prism_uid"), "is_reference": int(out_code == reference),
            "boundary": int(in_db != database), "input_db": in_db, "input_code": in_code,
            "input_name": target.get("name"), "input_product": target.get("reference product"),
            "input_location": target.get("location"), "cpc": cpc or None, "material": material_of(cpc),
            "amount": float(amount) if isinstance(amount, (int, float)) else None,
            "formula": data.get("formula"), "unit": data.get("unit") or target.get("unit"),
        })
    tags = []
    store_ = TagStore()
    prefix = f"{database}/"
    for key, items in store_.model_items(database).items():
        code, uid = store_.split_code(key[len(prefix):])
        if uid is not None:
            continue  # a tag on one exchange, not on a process
        for t in items:
            tags.append({"process_code": code, "dimension": t.get("dimension"), "value": t.get("value")})
    ref = acts.get((database, reference)) if reference else None
    return {
        "reference_code": reference, "reference_unit": (ref or {}).get("unit"),
        "processes": processes, "inputs": inputs, "tags": tags,
    }


def write_rows(conn: sqlite3.Connection, model: str, fingerprint: str, rows: dict[str, Any]) -> None:
    forget(conn, model)
    conn.execute(
        "INSERT INTO idx_model (model, fingerprint, stale, reference_code, reference_unit, processes, indexed_at, "
        "checked_at) VALUES (?, ?, 0, ?, ?, ?, ?, ?)",
        (model, fingerprint, rows["reference_code"], rows["reference_unit"], len(rows["processes"]), now_iso(),
         now_iso()),
    )
    conn.executemany(
        "INSERT OR REPLACE INTO idx_process (model, code, name, location, unit, is_reference, cpc, isic) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(model, p["code"], p["name"], p["location"], p["unit"], p["is_reference"], p["cpc"], p["isic"])
         for p in rows["processes"]],
    )
    conn.executemany(
        "INSERT INTO idx_input (model, process_code, uid, is_reference, boundary, input_db, input_code, input_name, "
        "input_product, input_location, cpc, material, amount, formula, unit) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        [(model, i["process_code"], i["uid"], i["is_reference"], i["boundary"], i["input_db"], i["input_code"],
          i["input_name"], i["input_product"], i["input_location"], i["cpc"], i["material"], i["amount"],
          i["formula"], i["unit"]) for i in rows["inputs"]],
    )
    conn.executemany(
        "INSERT INTO idx_tag (model, process_code, dimension, value) VALUES (?, ?, ?, ?)",
        [(model, t["process_code"], t["dimension"], t["value"]) for t in rows["tags"]],
    )


def forget(conn: sqlite3.Connection, model: str) -> None:
    for table in ("idx_model", "idx_process", "idx_input", "idx_tag"):
        conn.execute(f"DELETE FROM {table} WHERE model = ?", (model,))


def rename(conn: sqlite3.Connection, old: str, new: str) -> None:
    """A renamed model keeps its rows; its hash changes with the name (the model's own links carry it), so the
    next refresh indexes it again."""
    for table in ("idx_model", "idx_process", "idx_input", "idx_tag"):
        conn.execute(f"UPDATE {table} SET model = ? WHERE model = ?", (new, old))
    conn.execute("UPDATE idx_model SET stale = 1 WHERE model = ?", (new,))
    conn.execute("UPDATE idx_input SET input_db = ? WHERE model = ? AND input_db = ?", (new, new, old))


def mark_stale(conn: sqlite3.Connection, model: str) -> None:
    conn.execute("UPDATE idx_model SET stale = 1 WHERE model = ?", (model,))


def refresh(models: Iterable[str], *, budget_s: float | None = None, checked_since: str | None = None) -> dict[str, Any]:
    """Bring the index of these models up to date: index again what changed, mark fresh what did not.

    Each model in its own short write; the store's lock is never held while a model is read. Models never indexed
    or marked as changed come first, then the ones compared longest ago. ``checked_since``: a model compared at or after this
    time is taken as it is — a dry run whose selection just compared them does not read them twice. ``budget_s``:
    stop starting new models once this much time has passed — what a preview does while a person types, so the
    index catches up over a few previews instead of reading a thousand models at every keystroke; the models
    left are counted under ``unchecked`` (the dry run reads them all). Returns how many were already fresh,
    indexed again, not compared, and could not be read (with the reason, for the person)."""
    fresh = reindexed = 0
    failed: list[dict] = []
    bd = get_bd()
    wanted = list(dict.fromkeys(m for m in models if m))
    with store.reading() as conn:
        known = {r["model"]: (r["stale"], r["checked_at"] or "") for r in _many(
            conn, "SELECT model, stale, checked_at FROM idx_model WHERE model IN ({})", wanted)} if conn else {}
    if checked_since:
        wanted = [m for m in wanted if not (m in known and not known[m][0] and known[m][1] >= checked_since)]
    wanted.sort(key=lambda m: (1, known[m][1]) if m in known and not known[m][0] else (0, ""))
    started = time.monotonic()
    unchecked = 0
    for n, model in enumerate(wanted):
        if budget_s is not None and time.monotonic() - started > budget_s:
            unchecked = len(wanted) - n
            break
        if model not in bd.databases:
            with store.writing() as conn:
                forget(conn, model)
            failed.append({"model": model, "reason": "the model does not exist"})
            continue
        try:
            with reservation.still():
                fingerprint = model_fingerprint.compute(model)["model"]
                with store.reading() as conn:
                    row = conn.execute("SELECT fingerprint, stale FROM idx_model WHERE model = ?",
                                       (model,)).fetchone() if conn else None
                rows = None if row is not None and row["fingerprint"] == fingerprint else read_rows(model)
        except Exception as exc:  # noqa: BLE001 - one unreadable model must not stop the others
            _log.swallowed(exc, "model_index.refresh")
            with store.writing() as conn:
                forget(conn, model)
            failed.append({"model": model, "reason": str(exc)[:200]})
            continue
        with store.writing() as conn:
            if rows is None:
                conn.execute("UPDATE idx_model SET stale = 0, checked_at = ? WHERE model = ?", (now_iso(), model))
                fresh += 1
            else:
                write_rows(conn, model, fingerprint, rows)
                reindexed += 1
    return {"fresh": fresh, "reindexed": reindexed, "unchecked": unchecked, "failed": failed}


def _many(conn: sqlite3.Connection, sql: str, keys: list[str]) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = []
    for i in range(0, len(keys), 500):
        part = keys[i:i + 500]
        rows.extend(conn.execute(sql.format(",".join("?" * len(part))), part).fetchall())
    return rows
