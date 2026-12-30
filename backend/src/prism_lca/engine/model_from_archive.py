"""An archived model (model_archive.py) opened again: a new, ordinary model with the content of then.

Responsible for giving that content a new identity and writing it. The model it was archived from, changed or
deleted since, is not touched and not needed.

**As it was, not calculated again.** The stored rows are written directly, with the amounts of then. Copying a model
(``duplicate_foreground_database``) evaluates its formulas again on the way, which could show other amounts before
anybody asked for a calculation. The parameter groups are written as up to date for the same reason: they are next
evaluated when somebody changes a parameter of the copy.

**What is new** (:func:`renamed`): the codes of the processes, the uids of the exchanges, the names of the parameter
groups, the ids of the parameter folders and scenarios, and with them every place that names one: links inside the
model, tags, formula registrations. Each process and exchange records what it was copied from, as in any copy
(copy_map.py), so it can be set against its original. The comparison links of the study stay behind: the other model
does not know the copy.

**What is refused, before anything is written:** a name that is taken, by a model or by a parameter group of
another one, and a dataset the model draws on that is no
longer in the workspace; it is named as the archive knows it. Links to datasets outside the model stay as they were:
the copy draws on the background, the methods and "My processes" as they are now.

**Whole or not there.** The model is registered with the caller's birth id and marked unfinished; the mark goes with
the last step. A failure on the way deletes it. After a crash the next start does (hygiene.py), and so does the next
copy. Asked again with the same birth id, after an answer that was lost, the finished copy is returned.

Locks are the caller's: ``lca._LCA_LOCK``, then ``commands.project_guard()``.
"""
from __future__ import annotations

import datetime

from prism_lca import _log
from prism_lca.engine import model_archive, model_restore
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.brightway_repository import (
    BIRTH_KEY,
    COPY_PENDING_KEY,
    BrightwayRepository,
    _name_taken,
)
from prism_lca.engine.difference_pairing import COPIED_FROM
from prism_lca.engine.guardrails import READ_ONLY_KEY
from prism_lca.engine.locations import safe_location
from prism_lca.engine.model import new_uid
from prism_lca.engine.model_rename import clear_leftovers
from prism_lca.engine.params import _group_name
from prism_lca.engine.reference_rank import follow_codes
from prism_lca.engine.study import COMPARED_WITH
from prism_lca.engine.tags import TagStore
from prism_lca.errors import PrismError

#: The value of the unfinished mark: a batch run marks its own copies too, and takes care of them itself.
FROM_ARCHIVE = "archive"
_NAMED = 3


class _Ids:
    """What the parts of a stored model are called in its copy ``name``."""

    def __init__(self, point: dict, name: str) -> None:
        self.old, self.name = point["model"], name
        self.codes = {a["code"]: new_uid() for a in point["activities"]}
        self.uids = {uid: new_uid() for e in point["exchanges"] if (uid := e["data"].get("prism_uid"))}
        self.folders = {g["id"]: new_uid() for g in point["stores"].get("parameter_groups") or []}
        self.scenarios = {s["id"]: new_uid() for s in point["stores"].get("scenarios") or []}
        self._groups = {self.old: name, **{_group_name(self.old, was): _group_name(name, now)
                                           for was, now in self.codes.items()}}
        self._own = {g["name"] for g in point["parameters"]["groups"]} | {
            a["group"] for a in point["parameters"]["activity"]}

    def group(self, was: str) -> str:
        """A parameter group's name; one that is not the model's ("project") keeps it."""
        if was not in self._groups and was in self._own:
            self._groups[was] = _group_name(self.name, new_uid())
        return self._groups.get(was, was)

    def link(self, database: str, code: str) -> tuple[str, str]:
        return (self.name, self.codes[code]) if database == self.old else (database, code)

    def tagged(self, key: str) -> str | None:
        """The code part of a tag's key; None for a tag of something the model no longer had."""
        code, uid = TagStore.split_code(key)
        if code not in self.codes or (uid and uid not in self.uids):
            return None
        return TagStore.exchange_code(self.codes[code], self.uids[uid]) if uid else self.codes[code]


def _activity(row: dict, ids: _Ids) -> dict:
    code = ids.codes[row["code"]]
    data = {k: v for k, v in row["data"].items() if k != "id"}
    data.update({"database": ids.name, "code": code, COPIED_FROM: row["code"]})
    follow_codes(data, ids.codes)
    # Before anything is processed: Brightway evaluates a location in round brackets (locations.py).
    if data.get("location") is not None:
        data["location"] = safe_location(data["location"])
    return {**row, "database": ids.name, "code": code, "location": safe_location(row["location"]), "data": data}


def _exchange(row: dict, ids: _Ids) -> dict:
    source = ids.link(row["input_database"], row["input_code"])
    target = ids.link(row["output_database"], row["output_code"])
    # An older copy's record names another model's exchange.
    data = {k: v for k, v in row["data"].items() if k != COPIED_FROM}
    data.update({"input": source, "output": target})
    if uid := data.get("prism_uid"):
        data.update({"prism_uid": ids.uids[uid], COPIED_FROM: uid})
    return {**row, "input_database": source[0], "input_code": source[1], "output_database": target[0],
            "output_code": target[1], "data": data}


def _parameters(pp: dict, ids: _Ids) -> dict:
    def filed(row: dict) -> dict:
        data = dict(row["data"] or {})
        if data.get("group_id") in ids.folders:
            data["group_id"] = ids.folders[data["group_id"]]
        return {**row, "database": ids.name, "data": data}

    now = datetime.datetime.now()
    return {
        "database": [filed(r) for r in pp["database"]],
        "activity": [{**r, "database": ids.name, "code": ids.codes[r["code"]], "group": ids.group(r["group"])}
                     for r in pp["activity"]],
        "groups": [{**r, "name": ids.group(r["name"]), "order": [ids.group(g) for g in r["order"] or []],
                    "fresh": True, "updated": now} for r in pp["groups"]],
        "dependencies": [{**r, "group": ids.group(r["group"]), "depends": ids.group(r["depends"])}
                         for r in pp["dependencies"]],
        "registered": [{**r, "group": ids.group(r["group"])} for r in pp["registered"]],
    }


def _stores(stores: dict, ids: _Ids) -> dict:
    return {
        "tags": {now: tags for was, tags in (stores.get("tags") or {}).items() if (now := ids.tagged(was))},
        "tag_groups": stores.get("tag_groups"),
        "parameter_groups": [{**g, "id": ids.folders[g["id"]], "database": ids.name}
                             for g in stores.get("parameter_groups") or []],
        "scenarios": [{**s, "id": ids.scenarios[s["id"]], "database": ids.name}
                      for s in stores.get("scenarios") or []],
        "study": {k: v for k, v in (stores.get("study") or {}).items() if k != COMPARED_WITH},
    }


def renamed(point: dict, name: str) -> dict:
    """The stored content (an archive's ``point``) as that of a new model ``name``."""
    ids = _Ids(point, name)
    return {
        "model": name,
        "activities": [_activity(a, ids) for a in point["activities"]],
        "exchanges": [_exchange(e, ids) for e in point["exchanges"]],
        "parameters": _parameters(point["parameters"], ids),
        "stores": _stores(point["stores"], ids),
    }


def _refuse_missing(archive: dict) -> None:
    """Every dataset the model draws on has to be there: a link into nothing would break the copy."""
    point = archive["point"]
    own = {(point["model"], a["code"]) for a in point["activities"]}
    drawn = {(e["input_database"], e["input_code"]) for e in point["exchanges"]} - own
    # A link inside the model to a process it did not have is broken, whatever the model of today holds.
    missing = sorted(drawn - model_restore.existing(k for k in drawn if k[0] != point["model"]))
    if not missing:
        return

    def said(key: tuple[str, str]) -> str:
        name, _product, _unit, location, categories = (archive["names"].get(key[0]) or {}).get(key[1]) or (
            key[1], None, None, None, ())
        where = location or ", ".join(str(c) for c in categories or ())
        return f"“{name}”{f' ({where})' if where else ''} in “{key[0]}”"

    more = f" and {len(missing) - _NAMED} more" if len(missing) > _NAMED else ""
    raise PrismError(
        f"This model draws on {', '.join(said(k) for k in missing[:_NAMED])}{more}, which this workspace no longer "
        "has. No model was created.",
        code="archive_missing_links", status_code=409,
        hint="Import the background or bring the process back, then open the copy again. "
        "The stored model can still be looked at as tables.",
    )


def unfinished() -> list[str]:
    return [name for name, meta in get_bd().databases.items() if meta.get(COPY_PENDING_KEY) == FROM_ARCHIVE]


def drop_unfinished() -> list[str]:
    """Delete the copies a crash left half written, and name them. Under the locks a copy is written under, nobody
    can be at work on what is marked unfinished."""
    left = unfinished()
    for name in left:
        BrightwayRepository().delete_foreground_database(name)
    return left


def _file_beside_original(point: dict, name: str) -> None:
    """In the folder of the model it was archived from, where a person looks for it — while that model is there."""
    from prism_lca.engine import model_folders

    source = get_bd().databases.data.get(point["model"])
    if source and point.get("birth") and source.get(BIRTH_KEY) == point["birth"]:
        model_folders.copy(point["model"], name)


def create(packed: bytes, name: str, birth: str) -> dict:
    """Write the archive ``packed`` as the new model ``name``. Returns ``{"database", "source", "created"}``:
    ``source`` the name of the model it was archived from, ``created`` False when ``birth`` already has its copy."""
    from prism_lca.engine.research_log import ResearchLogStore

    bd = get_bd()
    archive = model_archive.unpack(packed)
    point = archive["point"]
    name = (name or "").strip()
    drop_unfinished()
    if there := BrightwayRepository().database_born(birth):
        return {"database": there, "source": point["model"], "created": False}
    if not name:
        raise PrismError("New model name must not be empty.", code="invalid_name")
    if name in bd.databases:
        raise _name_taken(name)
    _refuse_missing(archive)
    content = renamed(point, name)
    clear_leftovers(name, {g["name"] for g in content["parameters"]["groups"]} | {name})
    try:
        # In one step: marked but not yet writable, a crash would leave what the sweep may not delete.
        bd.Database(name).register(
            searchable=False, **{BIRTH_KEY: birth, COPY_PENDING_KEY: FROM_ARCHIVE, READ_ONLY_KEY: False})
        model_restore.write_content(name, content)
        ResearchLogStore().restore_database(name, archive["research"])
        _file_beside_original(point, name)
        bd.databases[name].pop(COPY_PENDING_KEY)
        bd.databases.flush()
    except BaseException:
        _take_back(name)
        raise
    return {"database": name, "source": point["model"], "created": True}


def _take_back(name: str) -> None:
    try:
        if name in get_bd().databases:
            BrightwayRepository().delete_foreground_database(name)
    except Exception as exc:  # noqa: BLE001 - the first failure is the one reported; the mark has it removed later
        _log.swallowed(exc, "model_from_archive._take_back")


