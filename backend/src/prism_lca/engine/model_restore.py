"""Restoring a model in place from a restore point (restore_point.py): same name, same birth, the content it had.

Responsible for replacing what a foreground model holds with what a restore point holds, so that afterwards the
model's content digest is the point's. The registry entry stays — the name and the birth id are the model's
identity, and everything keyed by them (chats, reports, the view, folders, the logs, the audit, an orchestration
binding) keeps belonging to it. A deleted model is not brought back here; that is the undo of its deletion.

**Preconditions, checked before anything is written** (each a 409 that changes nothing):

* the model exists under the point's name and has the point's birth id — a namesake is another model, and a
  renamed model is restored after it is renamed back (its own links carry its name, so its content could not
  match the point under another one);
* unless forced, its content digest is the one the caller expects — the state it saw, not one somebody changed
  since — or already the point's: a restore whose answer was lost is asked for again, and finds its work done;
* every dataset outside the model the point links to still exists (background, library, biosphere, other
  models): a missing one would be dropped silently, so it is refused;
* no other database draws on a process the point does not have: putting the model back must not break a
  model or the library that links into it.

**How.** The inventory rows are deleted and written again with the point's data in one transaction of the
inventory file — straight on the tables: ``Activity.delete`` would also delete the exchanges other databases
draw from the model and the calculation setups that name it. Then, in one transaction of the parameter file,
the model's parameters, its groups, their dependencies and the registrations of its exchange formulas (to the
new exchange rows); amounts come back as stored, so nothing is recalculated. Then the content stores. Last, the
digest is compared with the point's; any failure on the way puts the state from before back the same way and
reports the first error.

**Emptying** (:func:`empty`) is the same replacement with nothing: the processes, exchanges and parameters go and the
model's share of every content store is removed, while name, birth and everything keyed by them stay — a batch's copy
that is discarded to be built anew keeps its binding. Only the last precondition applies: nothing outside may draw on
the model; and with ``expect_model`` (the model hash of engine/model_fingerprint.py) it is emptied only while it is
still that state — a retry whose answer was lost never empties what was built since.

**Not an undo step.** A restore is a model's lifecycle operation, like a rename or a deletion: the route records
it in the audit and drops the model's undo steps, which describe a state that is gone.

Locks are the caller's: ``lca._LCA_LOCK``, then ``commands.project_guard()``.
"""
from __future__ import annotations

import datetime
from collections.abc import Iterable
from typing import Any

from peewee import chunked

from prism_lca import _log
from prism_lca.engine import lca, model_fingerprint, restore_point
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.model_fingerprint import content_digest
from prism_lca.errors import PrismError

_CHUNK = 400


def _conflict(message: str, code: str, hint: str | None = None) -> PrismError:
    return PrismError(message, code=code, status_code=409, hint=hint)


def existing(keys: Iterable[tuple[str, str]]) -> set[tuple[str, str]]:
    """Those of ``keys`` (database, code) that are datasets of the workspace now."""
    from bw2data.backends import ActivityDataset as AD

    by_db: dict[str, set[str]] = {}
    for db, code in keys:
        by_db.setdefault(db, set()).add(code)
    found: set[tuple[str, str]] = set()
    for db, codes in by_db.items():
        for chunk in chunked(sorted(codes), _CHUNK):
            found |= {(db, c) for (c,) in AD.select(AD.code).where((AD.database == db) & (AD.code << chunk)).tuples()}
    return found


def check(database: str, point: dict, *, expect_content: str | None, force: bool) -> None:
    """The preconditions of the module docstring; raises the first that fails."""
    bd = get_bd()
    from bw2data.backends import ExchangeDataset as ED

    if point["model"] != database:
        raise _conflict(f"This backup is of the model '{point['model']}', not of '{database}'.", "restore_renamed",
                        f"Rename the model back to '{point['model']}' to restore it.")
    if database not in bd.databases:
        raise _conflict(f"The model '{database}' no longer exists.", "restore_no_model",
                        "A deleted model comes back with the undo of its deletion, not from a backup.")
    birth = bd.databases[database].get(restore_point.BIRTH_KEY)
    if not point.get("birth") or birth != point["birth"]:
        raise _conflict(f"'{database}' is another model than the one this backup was taken of.", "restore_other_model")
    if not force and content_digest(database) not in (expect_content, point["content"]):
        raise _conflict(f"'{database}' changed since this restore was planned.", "restore_precondition",
                        "Look at the model again and restore once more if it is still wanted.")
    outside = {(e["input_database"], e["input_code"]) for e in point["exchanges"] if e["input_database"] != database}
    missing = sorted(outside - existing(outside))
    if missing:
        shown = ", ".join(f"{db}/{code}" for db, code in missing[:3])
        raise _conflict(f"The backup links to {len(missing)} dataset(s) that no longer exist ({shown}).",
                        "restore_missing_links", "Bring them back first (import the background or library again).")
    codes = {a["code"] for a in point["activities"]}
    drawn = {code for (code,) in ED.select(ED.input_code).where(
        (ED.input_database == database) & (ED.output_database != database)).tuples()}
    lost = sorted(drawn - codes)
    if lost:
        raise _conflict(f"Other databases draw on {len(lost)} process(es) of '{database}' the backup does not have "
                        f"({', '.join(lost[:3])}).", "restore_breaks_links",
                        "Remove those links in the other models first, or keep the model as it is.")


# --- writing --------------------------------------------------------------------------------------------
def _replace_inventory(database: str, point: dict) -> list[int]:
    """The model's processes and exchanges become the point's; returns the new exchange row ids in point order.

    A process that is in the model now keeps its row id: other models' processed arrays address it by that id,
    and only this model is processed again afterwards. A process the model no longer has gets a new one."""
    from bw2data.backends import ActivityDataset as AD
    from bw2data.backends import ExchangeDataset as ED
    from bw2data.backends import sqlite3_lci_db

    with sqlite3_lci_db.db.atomic():
        ids_now = dict(AD.select(AD.code, AD.id).where(AD.database == database).tuples())
        kept = [{**a, "id": ids_now[a["code"]]} for a in point["activities"] if a["code"] in ids_now]
        fresh = [a for a in point["activities"] if a["code"] not in ids_now]
        ED.delete().where(ED.output_database == database).execute()
        AD.delete().where(AD.database == database).execute()
        for rows in (kept, fresh):
            for batch in chunked(rows, _CHUNK):
                AD.insert_many(batch).execute()
        for batch in chunked(point["exchanges"], _CHUNK):
            ED.insert_many(batch).execute()
        ids = [i for (i,) in ED.select(ED.id).where(ED.output_database == database).order_by(ED.id).tuples()]
    if len(ids) != len(point["exchanges"]):
        raise RuntimeError("the exchanges written do not match the backup")
    return ids


def _replace_parameters(database: str, point: dict, exchange_ids: list[int]) -> None:
    from bw2data.parameters import (
        ActivityParameter,
        DatabaseParameter,
        Group,
        GroupDependency,
        ParameterizedExchange,
        parameters,
    )

    pp = point["parameters"]
    groups = sorted(set(restore_point.model_groups(database)) | {g["name"] for g in pp["groups"]})
    with parameters.db.atomic():
        ParameterizedExchange.delete().where(ParameterizedExchange.group << groups).execute()
        GroupDependency.delete().where(GroupDependency.group << groups).execute()
        ActivityParameter.delete().where(ActivityParameter.database == database).execute()
        DatabaseParameter.delete().where(DatabaseParameter.database == database).execute()
        Group.delete().where(Group.name << groups).execute()
        for model, rows in ((DatabaseParameter, pp["database"]), (ActivityParameter, pp["activity"]),
                            (Group, pp["groups"]), (GroupDependency, pp["dependencies"])):
            for batch in chunked(rows, 100):
                model.insert_many(batch).execute()
        registered = [{"group": r["group"], "exchange": exchange_ids[r["exchange"]], "formula": r["formula"]}
                      for r in pp["registered"]]
        for batch in chunked(registered, 100):
            ParameterizedExchange.insert_many(batch).execute()


def _replace_stores(database: str, point: dict) -> None:
    from prism_lca.engine._store import per_model_stores

    for s in per_model_stores():
        if s.name in restore_point.CONTENT_STORES:
            s.restore(database, point["stores"].get(s.name))


def _after(database: str) -> None:
    """What every inventory change is followed by: the processed arrays are out of date, and so is every cached
    calculation of the model."""
    bd = get_bd()
    meta = bd.databases[database]
    meta["dirty"] = True
    meta["modified"] = datetime.datetime.now().isoformat()
    bd.databases.flush()
    # The rows were replaced without bw2data's signals, so its code -> id cache may name rows that are gone.
    from bw2data.backends import schema

    for key in [k for k in schema._get_id_cache if k[0] == database]:
        del schema._get_id_cache[key]
    try:
        bd.Database(database).process()
    except Exception as exc:  # noqa: BLE001 - the next calculation reports it where it can be acted on
        _log.swallowed(exc, "model_restore._after")
    lca.invalidate_lca_cache(model_change=True, databases=[database])


def write_content(database: str, point: dict) -> None:
    """Everything ``database`` holds becomes what ``point`` (decoded) holds, amounts as stored. No checks: they are the
    caller's (:func:`check`, or model_from_archive.py for a new model)."""
    ids = _replace_inventory(database, point)
    _replace_parameters(database, point, ids)
    _replace_stores(database, point)
    _after(database)


def _put_or_back(database: str, put: Any, before: dict, expected: str | None, doing: str = "Restoring",
                 again_hint: str = "Restore it again from the same backup; the backup is unchanged.") -> str:
    """``put()`` the model's new state and return its digest — ``expected`` when given; on any failure the state
    ``before`` is put back and the first error reported (``doing`` names the operation in it)."""
    try:
        put()
        now = content_digest(database)
        if expected is not None and now != expected:
            raise RuntimeError("the model read back does not match the backup")
        return now
    except Exception as exc:
        try:
            write_content(database, before)
        except Exception as again:  # noqa: BLE001 - the first failure is the one reported
            _log.swallowed(again, "model_restore: putting the state before back")
            raise PrismError(
                f"{doing} '{database}' failed, and so did putting it back as it was: {exc}",
                code="restore_broken", status_code=500, hint=again_hint,
            ) from exc
        raise PrismError(f"{doing} '{database}' failed: {exc}. The model is as it was.", code="restore_failed",
                         status_code=500) from exc


def empty(database: str, expect_model: str | None = None) -> dict:
    """Empty model ``database`` in place (module docstring, Emptying). Returns ``{"model", "content", "before",
    "changed"}``; a model that holds nothing any more is left as it is."""
    from bw2data.backends import ExchangeDataset as ED

    from prism_lca.engine._store import per_model_stores

    before = restore_point.read(restore_point.capture(database))
    drawn = ED.select().where((ED.input_database == database) & (ED.output_database != database)).count()
    if drawn:
        raise _conflict(f"Other databases draw on processes of '{database}': emptying it would break {drawn} link(s).",
                        "empty_breaks_links", "Remove those links in the other models first.")
    if not (before["activities"] or before["exchanges"] or any(before["parameters"].values())
            or any(before["stores"].values())):
        return {"model": database, "content": before["content"], "before": before["content"], "changed": False}
    if expect_model is not None and model_fingerprint.compute(database)["model"] != expect_model:
        raise _conflict(f"'{database}' changed since it was asked to be emptied.", "empty_precondition",
                        "Nothing was emptied: build on the model as it is.")
    nothing = {**before, "activities": [], "exchanges": [], "parameters": {k: [] for k in before["parameters"]}}

    def put() -> None:
        ids = _replace_inventory(database, nothing)
        _replace_parameters(database, nothing, ids)
        for s in per_model_stores():
            if s.name in restore_point.CONTENT_STORES:
                s.remove(database)
        _after(database)

    now = _put_or_back(database, put, before, None, "Emptying", "Empty it again.")
    return {"model": database, "content": now, "before": before["content"], "changed": True}


def restore(database: str, data: Any, *, expect_content: str | None, force: bool = False) -> dict:
    """Put model ``database`` back to the restore point ``data`` (as :func:`restore_point.capture` wrote it).

    Returns ``{"model", "content", "before"}``: the content digest now (the point's) and before."""
    point = restore_point.read(data)
    check(database, point, expect_content=expect_content, force=force)
    before = restore_point.read(restore_point.capture(database))
    # The stores are compared besides the digest: they hold content no process names (a tag group's settings, an
    # empty parameter group), which the digest leaves out.
    if before["content"] == point["content"] and before["stores"] == point["stores"]:
        return {"model": database, "content": point["content"], "before": before["content"], "changed": False}
    now = _put_or_back(database, lambda: write_content(database, point), before, point["content"])
    return {"model": database, "content": now, "before": before["content"], "changed": True}
