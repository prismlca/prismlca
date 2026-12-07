"""The model fingerprint as it was read before the reader: one model at a time, every part from the app's own
functions — ``model.reference_candidates``, ``TagStore.model_items``, ``params.list_params``, a count per background.

Kept frozen here as the reference ``model_fingerprint.Reader`` is held against (test_model_fingerprint_reader.py):
the reader may read differently, never hash differently — a moved hash would index every model again and part
each stored result from the model hash it was computed on. Only the canonical form and the constants are shared
with the module under test.
"""
from __future__ import annotations

from prism_lca.engine import model, params
from prism_lca.engine.backgrounds.common import (
    BIOSPHERE_DB,
    COMPLETE_KEY,
    REGISTRY_KEY,
    infer_from_name,
)
from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.guardrails import is_read_only
from prism_lca.engine.model_fingerprint import (
    _ACTIVITY_SKIP,
    _BACKGROUND_FIELDS,
    _DUMMY_PARAMETER,
    _EXCHANGE_SKIP,
    SCHEMA,
    _canon,
    _chunks,
    _digest,
    _sorted,
)
from prism_lca.engine.scenarios import ScenarioStore
from prism_lca.engine.study import StudyMetaStore
from prism_lca.engine.tags import TagStore


def _read_processes(database: str, codes: set[str] | None = None):
    from bw2data.backends import ActivityDataset as AD
    from bw2data.backends import ExchangeDataset as ED

    if codes is not None and not codes:
        return [], []
    acts, exs = [], []
    act_query = AD.select(AD.code, AD.data).where(AD.database == database)
    ex_query = ED.select(ED.output_code, ED.input_database, ED.input_code, ED.type, ED.data).where(
        ED.output_database == database
    )
    if codes is None:
        acts.extend(act_query.tuples())
        exs.extend(ex_query.tuples())
    else:
        for chunk in _chunks(codes):
            acts.extend(act_query.where(AD.code.in_(chunk)).tuples())
            exs.extend(ex_query.where(ED.output_code.in_(chunk)).tuples())
    by_code: dict[str, list[dict]] = {}
    links = []
    for out_code, in_db, in_code, ex_type, data in exs:
        fields = {k: v for k, v in (data or {}).items() if k not in _EXCHANGE_SKIP}
        kind = str(fields.get("type") or ex_type or "")
        by_code.setdefault(out_code, []).append({**fields, "type": kind, "input": [in_db, in_code]})
        links.append((kind, in_db, in_code))
    rows = []
    for code, data in acts:
        fields = {k: v for k, v in (data or {}).items() if k not in _ACTIVITY_SKIP}
        rows.append({**fields, "code": code, "exchanges": _sorted(by_code.get(code, []))})
    rows.sort(key=lambda r: r["code"])
    return [_canon(r) for r in rows], links


def _parameters(database: str, *, project: bool) -> dict:
    from bw2data.parameters import ActivityParameter, ProjectParameter

    own = [
        {k: p.get(k) for k in ("name", "amount", "formula", "group", "unit", "description", "rule")}
        for p in params.list_params(database)
    ]
    per_activity = [
        {"group": a.group, "code": a.code, "name": a.name, "amount": a.amount, "formula": a.formula or None}
        for a in ActivityParameter.select().where(ActivityParameter.database == database)
        if not _DUMMY_PARAMETER.match(a.name or "")
    ]
    out: dict = {"database": _sorted(own), "activity": _sorted(per_activity)}
    if project:
        out["project"] = _sorted(
            {"name": p.name, "amount": p.amount, "formula": p.formula or None} for p in ProjectParameter.select()
        )
    return out


def _scenarios(database: str) -> list:
    return _sorted({k: v for k, v in e.items() if k != "database"} for e in ScenarioStore().list_all(database))


def _reference(database: str) -> dict:
    candidates = model.reference_candidates(database)
    return {
        "process": candidates[0]["code"] if candidates else None,
        "quantity": model.find_reference_quantity(database),
    }


def _tags(database: str) -> list:
    return _sorted([key, _sorted(tags)] for key, tags in TagStore().model_items(database).items())


def _background_identity(bd, name: str) -> dict:
    meta = dict(bd.databases.get(name) or {})
    registry = meta.get(REGISTRY_KEY)
    if not registry:
        inferred = infer_from_name(name)
        registry = inferred.as_dict() if inferred else {}
    return {
        **{k: registry.get(k) for k in _BACKGROUND_FIELDS if k in registry},
        "complete": bool(meta.get(COMPLETE_KEY)),
        "activities": len(bd.Database(name)),
    }


def _biosphere_identity(bd, name: str) -> dict:
    from prism_lca.engine.ecoinvent import BIO_FLOW_COUNT_KEY, BIO_REVISION_KEY, SYNC_PENDING_KEY

    meta = dict(bd.databases.get(name) or {})
    return {
        **{k: meta[k] for k in (BIO_REVISION_KEY, BIO_FLOW_COUNT_KEY, SYNC_PENDING_KEY) if k in meta},
        "activities": len(bd.Database(name)),
    }


def _upstream(bd, database: str, links) -> dict:
    biosphere = {BIOSPHERE_DB} if BIOSPHERE_DB in bd.databases else set()
    backgrounds: set[str] = set()
    missing: set[tuple[str, str]] = set()
    reached: dict[str, list[dict]] = {}
    seen: set[tuple[str, str]] = set()
    frontier: dict[str, set[str]] = {}

    def follow(found) -> None:
        for kind, db, code in found:
            if db == database:
                continue
            if db not in bd.databases:
                missing.add((db, code))
            elif not is_read_only(db):
                if (db, code) not in seen:
                    seen.add((db, code))
                    frontier.setdefault(db, set()).add(code)
            elif kind == "biosphere":
                biosphere.add(db)
            else:
                backgrounds.add(db)

    follow(links)
    while frontier:
        db = min(frontier)
        codes = frontier.pop(db)
        rows, more = _read_processes(db, codes)
        reached.setdefault(db, []).extend(rows)
        missing.update((db, code) for code in codes - {r["code"] for r in rows})
        follow(more)
    return {
        "biosphere": {name: _biosphere_identity(bd, name) for name in sorted(biosphere)},
        "backgrounds": {name: _background_identity(bd, name) for name in sorted(backgrounds)},
        "linked": {
            name: {
                "processes": _digest(sorted(rows, key=lambda r: r["code"])),
                "parameters": _digest(_parameters(name, project=False)),
            }
            for name, rows in sorted(reached.items())
        },
        "missing": sorted([db, code] for db, code in missing),
    }


def model_hash_and_reads(database: str) -> tuple[str, list[str]]:
    bd = get_bd()
    rows, links = _read_processes(database)
    upstream = _upstream(bd, database, links)
    parts = {
        "processes": _digest(rows),
        "parameters": _digest(_parameters(database, project=True)),
        "scenarios": _digest(_scenarios(database)),
        "reference": _digest(_reference(database)),
        "study": _digest(StudyMetaStore().get(database)),
        "tags": _digest(_tags(database)),
        "upstream": _digest(upstream),
    }
    reads = {BIOSPHERE_DB, *upstream["biosphere"], *upstream["backgrounds"], *upstream["linked"]}
    reads.update(db for db, _code in upstream["missing"])
    return _digest(parts), sorted(reads)


def content_digest(database: str) -> str:
    rows, _links = _read_processes(database)
    return _digest({
        "schema": SCHEMA,
        "processes": _digest(rows),
        "parameters": _digest(_parameters(database, project=False)),
        "scenarios": _digest(_scenarios(database)),
        "reference": _digest(_reference(database)),
        "study": _digest(StudyMetaStore().get(database)),
        "tags": _digest(_tags(database)),
    })
