"""A cheap stand-in for a model's fingerprint: one stamp per model that moves whenever its model hash can.

Responsible for telling, for many models at once and without reading their inventories, whether
``model_fingerprint.compute`` could now give another model hash than when the stamp was taken. Equal stamps
mean an equal model hash. A different stamp only means "compute it": the stamp moves on more than the hash
does — a process saved with the same values, a library process the model never reaches, a model processed
for the first time.

**What the hash reads, and what stands in for it** (:data:`WITNESSES`, which a test holds against the parts
of the fingerprint):

- *processes*, *reference*, and the processes and identities *upstream*: Brightway's registry entry of the
  model and of every database the fingerprint read besides it (``reads``, from
  ``model_fingerprint.model_hash_and_reads``). Brightway stamps ``modified`` on every save and deletion of a
  row, on every ``Database.write`` and on every recalculation of parameters, and the app's own bulk writers
  (restoring a backup, renaming a model) stamp it too. ``processed`` and ``dirty`` are left out: processing
  changes no content.
- *parameters*: the rows of Brightway's parameter tables of the model and of every database it reads, the
  project's parameters, and the model's parameter groups — one query per table for all models.
- *scenarios* and *tags*: the model's entries in their store file, read once for all models.
- *study*: the model's study file (and a legacy one not yet migrated) by inode, size and modification time.

**As reliable as Brightway's own record of what needs processing.** A row written by a hand that stamps
``modified`` only afterwards (deleting an exchange, recalculating parameters) and cut off in between by a
hard kill leaves the stamp behind until the next write to that database — and leaves Brightway's processed
arrays behind in the same way, because ``dirty`` is set in the same call.

Reads only and takes no lock; the caller holds ``reservation.still()`` for one consistent state.
"""
from __future__ import annotations

import hashlib
import json
import os
from collections.abc import Iterable, Mapping
from typing import Any

from prism_lca.engine import model_fingerprint, parameter_groups
from prism_lca.engine._store import prism_meta_dir
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.guardrails import is_read_only
from prism_lca.engine.scenarios import ScenarioStore
from prism_lca.engine.study import legacy_file_name, study_file_name
from prism_lca.engine.tags import TagStore

#: Bumped whenever what goes into a stamp changes, so a stamp of the old kind never matches by accident.
SCHEMA = 1

#: Each part of the fingerprint and what stands in for it here (see the module docstring).
WITNESSES = {
    "processes": "registry entry of the model",
    "reference": "registry entry of the model",
    "upstream": "registry entries of the databases the fingerprint read",
    "parameters": "parameter rows of the model and what it reads, project parameters, parameter groups",
    "scenarios": "the model's entries in scenarios.json",
    "tags": "the entries under the model's name in tags.json",
    "study": "the model's study file, by inode, size and time",
}

#: Registry fields that move without the content moving: Brightway's own processing marks.
_PROCESSING = frozenset({"processed", "dirty"})
#: How many names go into one ``IN (…)`` query, well under SQLite's variable limit.
_CHUNK = 500


def _dumps(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _hash(value: Any) -> str:
    return hashlib.sha256(_dumps(value).encode("utf-8")).hexdigest()


def _chunks(values: Iterable[str]) -> Iterable[list[str]]:
    items = sorted(values)
    for start in range(0, len(items), _CHUNK):
        yield items[start:start + _CHUNK]


def _parameter_rows(databases: set[str]) -> dict[str, list]:
    """Per database, its rows of the database and activity parameter tables, in one order."""
    from bw2data.parameters import ActivityParameter as AP
    from bw2data.parameters import DatabaseParameter as DP

    out: dict[str, list] = {}
    for chunk in _chunks(databases):
        for db, name, formula, amount, data in (
            DP.select(DP.database, DP.name, DP.formula, DP.amount, DP.data).where(DP.database.in_(chunk)).tuples()
        ):
            out.setdefault(db, []).append(["database", name, formula, amount, data])
        for db, group, code, name, formula, amount, data in (
            AP.select(AP.database, AP.group, AP.code, AP.name, AP.formula, AP.amount, AP.data)
            .where(AP.database.in_(chunk)).tuples()
        ):
            out.setdefault(db, []).append(["activity", group, code, name, formula, amount, data])
    return {db: sorted(rows, key=_dumps) for db, rows in out.items()}


def _project_parameters() -> str:
    from bw2data.parameters import ProjectParameter as PP

    rows = PP.select(PP.name, PP.formula, PP.amount, PP.data).tuples()
    return _hash(sorted((list(r) for r in rows), key=_dumps))


def _by_prefix(keys: Iterable[str], names: set[str]) -> dict[str, list[str]]:
    """The tag keys (``database/code``) under each of ``names``. A key goes under every name it starts with
    followed by a slash — model names may hold a slash themselves, and one key too many only moves a stamp."""
    out: dict[str, list[str]] = {}
    for key in keys:
        at = key.find("/")
        while at != -1:
            if key[:at] in names:
                out.setdefault(key[:at], []).append(key)
            at = key.find("/", at + 1)
    return out


def _file_mark(path: os.PathLike | str) -> list | None:
    try:
        st = os.stat(path)
    except OSError:
        return None
    return [st.st_ino, st.st_size, st.st_mtime_ns]


def stamps(models: Iterable[str], reads: Mapping[str, Iterable[str]]) -> dict[str, str | None]:
    """The stamp of each of ``models``, given the databases its fingerprint read besides it (``reads``, as
    stored with its last hash; a model missing there is taken to read nothing). None for a name that is not a
    model of the workspace now: there is nothing to compare, and the caller computes the hash, which says
    why."""
    bd = get_bd()
    registry = bd.databases.data
    names = list(dict.fromkeys(models))
    read_by = {m: sorted(set(reads.get(m) or ())) for m in names}
    involved = set(names).union(*read_by.values()) if names else set()

    params = _parameter_rows(involved & set(registry))
    groups: dict[str, list] = {}
    for g in parameter_groups.list_all():
        if g.get("database") in involved:
            groups.setdefault(g["database"], []).append(g)

    witnesses: dict[str, str] = {}

    def database(name: str) -> str:
        if name not in witnesses:
            entry = registry.get(name)
            witnesses[name] = _hash(None if entry is None else [
                {k: v for k, v in entry.items() if k not in _PROCESSING},
                params.get(name, []),
                sorted(groups.get(name, []), key=_dumps),
            ])
        return witnesses[name]

    # One read of each store for every model: `ScenarioStore.list_all` and `TagStore.model_items` read the
    # whole file per model.
    scenarios: dict[str, list] = {}
    for entry in ScenarioStore()._load().values():
        if entry.get("database") in involved:
            scenarios.setdefault(entry["database"], []).append(entry)
    tag_data = TagStore().load_map()
    tag_keys = _by_prefix(tag_data, set(names))
    studies = prism_meta_dir() / "studies"
    project = _project_parameters()

    out: dict[str, str | None] = {}
    for name in names:
        entry = registry.get(name)
        if entry is None or is_read_only(name):
            out[name] = None
            continue
        out[name] = _hash({
            "schema": [SCHEMA, model_fingerprint.SCHEMA],
            "model": [name, database(name)],
            "reads": [[r, database(r)] for r in read_by[name]],
            "project_parameters": project,
            "scenarios": sorted(scenarios.get(name, []), key=_dumps),
            "tags": [[k, tag_data[k]] for k in sorted(tag_keys.get(name, []))],
            "study": [
                _file_mark(studies / study_file_name(name)),
                _file_mark(studies / legacy_file_name(name)),
            ],
        })
    return out
