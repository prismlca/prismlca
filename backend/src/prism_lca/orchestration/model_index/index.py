"""Building the model index: what a foreground model contains, in rows a filter can query.

Per model: one ``idx_model`` row (the model hash it was indexed at, its reference process), its processes
(``idx_process``), every technosphere input of every process (``idx_input``, with the input dataset's name,
location, CPC code and material class), and the tags of its processes (``idx_tag``). Results are not built here:
``idx_result`` is written where a model's results are computed (the gates, review.py), with the model hash they
were computed on.

**Fresh or not.** A filter treats a model as indexed only while ``idx_model.stale = 0``. :func:`refresh` decides
that by the model hash (engine/model_fingerprint.py): the same hash as at indexing → fresh; another → the model
is indexed again; unreadable → its rows are removed, so every list condition on it is unknown rather than an
answer from an old state. The hash and the rows are read under ``reservation.still()`` — one consistent state —
and recorded inside the same hold. Beside the hash the row keeps the stamp of what it was read from
(engine/fingerprint_witness.py): while the stamp holds, so does the hash, and the model is not read at all.

Only reads the models; the reference process is found the way the model view finds it (the one process no other
process of the model consumes, the one with a stated reference quantity first), so a filter's ``reference``
scope and the view agree.
"""
from __future__ import annotations

import json
import sqlite3
import time
from collections.abc import Iterable
from typing import Any

from prism_lca import _log
from prism_lca.engine import fingerprint_witness, model_fingerprint, reservation
from prism_lca.engine._store import now_iso
from prism_lca.engine.activity_classes import classify_activity
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.store_files import StoreFiles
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


def read_rows(database: str, tags: dict[str, list[dict]] | None = None) -> dict[str, Any]:
    """The index rows of one model, read from the workspace (nothing written). ``tags``: the model's
    ``TagStore.model_items``, when the caller has them already (``model_fingerprint.Reader.model_tags``)."""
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
    process_tags = []
    store_ = TagStore()
    prefix = f"{database}/"
    for key, items in (store_.model_items(database) if tags is None else tags).items():
        code, uid = store_.split_code(key[len(prefix):])
        if uid is not None:
            continue  # a tag on one exchange, not on a process
        for t in items:
            process_tags.append({"process_code": code, "dimension": t.get("dimension"), "value": t.get("value")})
    ref = acts.get((database, reference)) if reference else None
    return {
        "reference_code": reference, "reference_unit": (ref or {}).get("unit"),
        "processes": processes, "inputs": inputs, "tags": process_tags,
    }


def write_rows(conn: sqlite3.Connection, model: str, fingerprint: str, rows: dict[str, Any], *,
               stamp: str | None, reads: list[str]) -> None:
    forget(conn, model)
    conn.execute(
        "INSERT INTO idx_model (model, fingerprint, stale, reference_code, reference_unit, processes, indexed_at, "
        "checked_at, stamp, reads) VALUES (?, ?, 0, ?, ?, ?, ?, ?, ?, ?)",
        (model, fingerprint, rows["reference_code"], rows["reference_unit"], len(rows["processes"]), now_iso(),
         now_iso(), stamp, json.dumps(reads)),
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


#: Models compared by their stamp under one hold of the workspace and written in one transaction.
_STAMP_BATCH = 500
#: How long one hold of the workspace may go on comparing models by their hash. Their rows are written in one
#: transaction at its end, inside the hold; a calculation or a publish waits no longer than this for the lock.
_HOLD_S = 0.25


def refresh(models: Iterable[str], *, budget_s: float | None = None, checked_since: str | None = None) -> dict[str, Any]:
    """Bring the index of these models up to date: index again what changed, mark fresh what did not.

    First by the stamp (engine/fingerprint_witness.py): a model whose stamp is the one stored with its hash has
    the same hash, and is fresh without being read — a fraction of a millisecond, so ten thousand unchanged models
    take a few seconds rather than minutes. The rest is compared by the hash itself, models never indexed or marked
    as changed first, then the ones compared longest ago — with one ``model_fingerprint.Reader`` per hold, so what
    the models share is read once, and their stamps taken in one pass; the tag, scenario and parameter-group files
    are parsed once for the whole refresh while they stay unchanged (engine/store_files.py). Both under ``reservation.still()``, in
    batches written in one transaction each, so nothing the app writes changes between a comparison and its record (a
    background import writes without the hold: a hold that begins while one runs records no stamps). ``checked_since``: a model
    compared at or after this time is taken as it is — a dry run whose selection just compared them does not read
    them twice. ``budget_s``: stop starting new models once this much time has passed — what a preview does while a
    person types, so the index catches up over a few previews; the models left are counted under ``unchecked`` (the
    dry run compares them all). Returns how many were already fresh, indexed again, not compared, and could not be
    read (with the reason, for the person)."""
    failed: list[dict] = []
    wanted = list(dict.fromkeys(m for m in models if m))
    with store.reading() as conn:
        known = {r["model"]: r for r in _many(
            conn, "SELECT model, fingerprint, stale, checked_at, stamp, reads FROM idx_model WHERE model IN ({})",
            wanted)} if conn else {}
    if checked_since:
        wanted = [m for m in wanted
                  if not (m in known and not known[m]["stale"] and (known[m]["checked_at"] or "") >= checked_since)]
    started = time.monotonic()

    def over() -> bool:
        """Whether the budget is spent, at one look at the clock before each batch of stamps (and before each model
        compared by its hash, below)."""
        return budget_s is not None and time.monotonic() - started >= budget_s

    files = StoreFiles()  # the tag, scenario and parameter-group files: parsed once for every batch and hold
    stamped = [m for m in wanted if m in known and not known[m]["stale"] and known[m]["stamp"]]
    fresh, moved, left = _confirm_by_stamp(stamped, known, over, files)
    unchecked = len(left)
    settled = set(stamped).difference(moved)  # still the same by their stamp, or left for the next refresh
    todo = [m for m in wanted if m not in settled]
    todo.sort(key=lambda m: (1, known[m]["checked_at"] or "") if m in known and not known[m]["stale"] else (0, ""))
    reindexed = done = 0
    spent = False
    while done < len(todo) and not spent:
        outcomes = []
        with reservation.still():
            importing = _importing()  # an import writes without the hold (_stamp)
            reader = model_fingerprint.Reader(files)  # what the models share, read once per hold
            hold = None
            while done < len(todo):
                now = time.monotonic()  # one look per model, for the budget and the hold alike
                spent = budget_s is not None and now - started >= budget_s
                if spent or (hold is not None and now - hold > _HOLD_S):
                    break
                hold = now if hold is None else hold
                indexed = known[todo[done]]["fingerprint"] if todo[done] in known else None
                outcomes.append(_compare(todo[done], reader, indexed))
                done += 1
            _stamp(outcomes, files, importing)
            if outcomes:
                with store.writing() as conn:
                    for outcome in outcomes:
                        result = _record(conn, outcome)
                        if result == "fresh":
                            fresh += 1
                        elif result == "reindexed":
                            reindexed += 1
                        else:
                            failed.append({"model": outcome["model"], "reason": result})
    unchecked += len(todo) - done
    return {"fresh": fresh, "reindexed": reindexed, "unchecked": unchecked, "failed": failed}


def _confirm_by_stamp(models: list[str], known: dict[str, sqlite3.Row], over: Any,
                      files: StoreFiles) -> tuple[int, list[str], list[str]]:
    """Of ``models`` (each with a stored stamp), how many still have it — recorded as compared now —, which have
    another (compared by the hash next), and which were not looked at before the budget ran out.

    A stamp that no longer holds is forgotten in the same transaction: the next refresh takes the model straight to
    the hash instead of finding the same difference again. Otherwise a preview whose budget the stamps alone spend
    — after a change every model reads, with more models than a budget compares — would never reach the hash."""
    confirmed = 0
    moved: list[str] = []
    for start in range(0, len(models), _STAMP_BATCH):
        if over():
            return confirmed, moved, models[start:]
        chunk = models[start:start + _STAMP_BATCH]
        with reservation.still():
            try:
                now = fingerprint_witness.stamps(chunk, {m: json.loads(known[m]["reads"] or "[]") for m in chunk},
                                                 files)
            except Exception as exc:  # noqa: BLE001 - the hash is the answer then, a stamp only spares reading it
                _log.swallowed(exc, "model_index.refresh")
                now = {}
            same = [m for m in chunk if now.get(m) is not None and now[m] == known[m]["stamp"]]
            other = [m for m in chunk if now.get(m) is None or now[m] != known[m]["stamp"]]
            moved.extend(other)
            checked = now_iso()
            with store.writing() as conn:
                for m in same:
                    hit = conn.execute("UPDATE idx_model SET checked_at = ? WHERE model = ? AND stale = 0 AND stamp = ?",
                                       (checked, m, now[m])).rowcount
                    if hit:
                        confirmed += 1
                    else:
                        moved.append(m)  # changed in the index meanwhile: the hash decides
                conn.executemany("UPDATE idx_model SET stamp = NULL WHERE model = ? AND stamp = ?",
                                 [(m, known[m]["stamp"]) for m in other])
    return confirmed, moved, []


def _compare(model: str, reader: model_fingerprint.Reader, indexed: str | None) -> dict[str, Any]:
    """One model read under the caller's hold, with the hold's reader: its hash, the databases the hash read, and its
    rows when the hash is not ``indexed`` — the one its row had when the refresh began; :func:`_record` compares with
    the row as it is when it writes."""
    if model not in get_bd().databases:
        return {"model": model, "error": "the model does not exist"}
    try:
        fingerprint, reads = reader.model_hash_and_reads(model)
        rows = None if indexed == fingerprint else read_rows(model, reader.model_tags(model))
    except Exception as exc:  # noqa: BLE001 - one unreadable model must not stop the others
        _log.swallowed(exc, "model_index.refresh")
        return {"model": model, "error": str(exc)[:200]}
    return {"model": model, "fingerprint": fingerprint, "reads": reads, "rows": rows}


def _importing() -> bool:
    """Whether a background import runs. It is the one writer of Brightway that does not wait for
    ``reservation.still()`` (engine/registry_writes.py: the other long writers hold ``lca._LCA_LOCK``), and none
    starts while a hold lasts: an import is claimed under the project lock the hold keeps."""
    from prism_lca.engine import ecoinvent

    return ecoinvent.status().state == ecoinvent.JobState.running


def _stamp(outcomes: list[dict[str, Any]], files: StoreFiles, importing: bool) -> None:
    """Give every model read in this hold its stamp, taken in the same hold as its hash — one pass for all of them,
    as the stamps of the unchanged models are taken. None for all of them while a background import runs
    (``importing``, looked at when the hold began): it writes without the hold, so a stamp taken now could be newer
    than a hash read before its write and would confirm that hash until the database changes again. The next refresh
    compares them by the hash."""
    read = {o["model"]: o["reads"] for o in outcomes if "error" not in o}
    try:
        now = fingerprint_witness.stamps(list(read), read, files) if read and not importing else {}
    except Exception as exc:  # noqa: BLE001 - without a stamp the next refresh compares by the hash again
        _log.swallowed(exc, "model_index.refresh")
        now = {}
    for outcome in outcomes:
        if "error" not in outcome:
            outcome["stamp"] = now.get(outcome["model"])


def _record(conn: sqlite3.Connection, outcome: dict[str, Any]) -> str:
    """Write what :func:`_compare` found; ``fresh``, ``reindexed`` or the reason it could not be read. Still under
    the hold the model was read in: a row another refresh wrote meanwhile is compared again here."""
    model = outcome["model"]
    if "error" in outcome:
        forget(conn, model)
        return outcome["error"]
    row = conn.execute("SELECT fingerprint FROM idx_model WHERE model = ?", (model,)).fetchone()
    if row is not None and row["fingerprint"] == outcome["fingerprint"]:
        conn.execute("UPDATE idx_model SET stale = 0, checked_at = ?, stamp = ?, reads = ? WHERE model = ?",
                     (now_iso(), outcome["stamp"], json.dumps(outcome["reads"]), model))
        return "fresh"
    write_rows(conn, model, outcome["fingerprint"], outcome["rows"] or read_rows(model),
               stamp=outcome["stamp"], reads=outcome["reads"])
    return "reindexed"


def _many(conn: sqlite3.Connection, sql: str, keys: list[str]) -> list[sqlite3.Row]:
    rows: list[sqlite3.Row] = []
    for i in range(0, len(keys), 500):
        part = keys[i:i + 500]
        rows.extend(conn.execute(sql.format(",".join("?" * len(part))), part).fetchall())
    return rows
