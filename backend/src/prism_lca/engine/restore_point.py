"""A restore point: everything a model holds, read losslessly into versioned JSON. Reads only.

Responsible for reading a foreground model's content as Brightway and PrismLCA store it — every process and
exchange row with its whole data, the model's parameters with their groups and the registrations that tie
exchange formulas to them, and the model's share of the content stores (tags, tag groups, parameter groups,
scenarios, study) — and for writing and reading that as JSON without losing anything. ``model_restore.py`` puts a
model back from it, in place.

**Why not a bundle.** A ``.prism`` bundle is an exchange format: it carries an allowlist of fields, regenerates
exchange uids and resolves links by name. A restore must give back the model exactly — the same content digest
(``model_fingerprint.content_digest``), which hashes nearly every field of every row.

**Lossless JSON.** Brightway keeps row data pickled, with tuples (links, categories, classifications), and a
parameter group keeps a date. JSON knows neither, so such values are tagged: ``{"$t": [...]}`` a tuple,
``{"$s": [...]}`` a set, ``{"$dt": "…"}`` a date and time, ``{"$f": "nan"}`` a float JSON cannot write, ``{"$d":
[[key, value], …]}`` a dict whose keys are not all text or that could be mistaken for a tag. A value of any other
type is refused rather than written in a form it would not come back from.

**What is not in it.** History and conversation — chats, reports, the view, folders, research and review logs,
the audit — and the registry entry (name, birth). They describe the model's life, not its content, and a restore
leaves them as they are.
"""
from __future__ import annotations

import datetime
import json
import math
import numbers
from typing import Any

from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.guardrails import is_read_only
from prism_lca.engine.model_fingerprint import Reader, content_digest
from prism_lca.errors import PrismError

FORMAT = "prismlca-restore-point"
SCHEMA = 1
#: The per-model stores that hold content, as named in ``_store.per_model_stores``. The others hold history.
CONTENT_STORES = ("tags", "tag_groups", "parameter_groups", "scenarios", "study")
BIRTH_KEY = "prism_birth"


# --- lossless JSON --------------------------------------------------------------------------------------
def encode(value: Any) -> Any:
    """``value`` as plain JSON, every type JSON lacks tagged (see the module docstring)."""
    if value is None or isinstance(value, (str, bool)):
        return value
    if isinstance(value, numbers.Integral):
        return int(value)
    if isinstance(value, numbers.Real):
        f = float(value)
        return f if math.isfinite(f) else {"$f": repr(f)}
    if isinstance(value, tuple):
        return {"$t": [encode(v) for v in value]}
    if isinstance(value, (set, frozenset)):
        return {"$s": sorted((encode(v) for v in value), key=lambda v: json.dumps(v, sort_keys=True))}
    if isinstance(value, list):
        return [encode(v) for v in value]
    if isinstance(value, datetime.datetime):
        return {"$dt": value.isoformat()}
    if isinstance(value, dict):
        if all(isinstance(k, str) for k in value) and not any(k.startswith("$") for k in value):
            return {k: encode(v) for k, v in value.items()}
        return {"$d": [[encode(k), encode(v)] for k, v in value.items()]}
    raise PrismError(
        f"The model holds a value of type {type(value).__name__} that a restore point cannot keep.",
        code="restore_point_unsupported", status_code=409,
        hint="This model cannot be backed up; nothing was changed.",
    )


def _hashable(value: Any) -> Any:
    return tuple(_hashable(v) for v in value) if isinstance(value, list) else value


def decode(value: Any) -> Any:
    """The inverse of :func:`encode`."""
    if isinstance(value, list):
        return [decode(v) for v in value]
    if not isinstance(value, dict):
        return value
    if len(value) == 1:
        (tag, inner), = value.items()
        if tag == "$t":
            return tuple(decode(v) for v in inner)
        if tag == "$s":
            return {_hashable(decode(v)) for v in inner}
        if tag == "$dt":
            return datetime.datetime.fromisoformat(inner)
        if tag == "$f":
            return float(inner)
        if tag == "$d":
            return {_hashable(decode(k)): decode(v) for k, v in inner}
    return {k: decode(v) for k, v in value.items()}


# --- reading a model ------------------------------------------------------------------------------------
def _rows(model: Any, where: Any, *, keep_id: bool = False) -> list[dict]:
    fields = [f for f in model._meta.sorted_field_names if keep_id or f != "id"]
    return [dict(zip(fields, row, strict=True)) for row in
            model.select(*[getattr(model, f) for f in fields]).where(where).order_by(model.id).tuples()]


def model_groups(database: str) -> list[str]:
    """The parameter groups that belong to the model: its own (named after it) and its processes'."""
    get_bd()
    from bw2data.parameters import ActivityParameter

    groups = {g for (g,) in ActivityParameter.select(ActivityParameter.group)
              .where(ActivityParameter.database == database).tuples()}
    return sorted(groups | {database})


def _parameters(database: str, exchange_ids: dict[int, int]) -> dict:
    from bw2data.parameters import (
        ActivityParameter,
        DatabaseParameter,
        Group,
        GroupDependency,
        ParameterizedExchange,
    )

    groups = model_groups(database)
    registered = []
    for row in _rows(ParameterizedExchange, ParameterizedExchange.group << groups):
        position = exchange_ids.get(row["exchange"])
        if position is None:
            continue  # a registration of an exchange that is gone: bw2data would skip it too
        registered.append({"group": row["group"], "exchange": position, "formula": row["formula"]})
    return {
        "database": _rows(DatabaseParameter, DatabaseParameter.database == database),
        "activity": _rows(ActivityParameter, ActivityParameter.database == database),
        "groups": _rows(Group, Group.name << groups),
        "dependencies": _rows(GroupDependency, GroupDependency.group << groups),
        "registered": registered,
    }


def _stores(database: str, reader: Reader | None) -> dict:
    from prism_lca.engine._store import per_model_stores

    shared = reader.store_shares(database) if reader else {}
    return {s.name: shared[s.name] if s.name in shared else s.snapshot(database)
            for s in per_model_stores() if s.name in CONTENT_STORES}


def capture(database: str, reader: Reader | None = None) -> dict:
    """The restore point of model ``database`` as it is now, as JSON-ready data.

    Reads only and takes no lock: a caller that needs one consistent state holds ``lca._LCA_LOCK`` and then
    ``commands.PROJECT_LOCK`` (or the workspace reservation's ``still()``), as for a fingerprint. ``reader``: of a
    pass over many models, so the files they share are parsed once."""
    bd = get_bd()
    from bw2data.backends import ActivityDataset as AD
    from bw2data.backends import ExchangeDataset as ED

    if database not in bd.databases or is_read_only(database):
        raise PrismError(f"'{database}' is not a model that can be backed up.", code="not_a_model", status_code=409)
    activities = _rows(AD, AD.database == database)
    exchanges = _rows(ED, ED.output_database == database, keep_id=True)
    positions = {row.pop("id"): i for i, row in enumerate(exchanges)}
    point = {
        "format": FORMAT,
        "schema": SCHEMA,
        "model": database,
        "birth": bd.databases[database].get(BIRTH_KEY),
        "content": reader.content_digest(database) if reader else content_digest(database),
        "activities": activities,
        "exchanges": exchanges,
        "parameters": _parameters(database, positions),
        "stores": _stores(database, reader),
    }
    return encode(point)


def read(data: Any) -> dict:
    """A restore point as :func:`capture` wrote it, checked for its format, decoded."""
    if not isinstance(data, dict) or data.get("format") != FORMAT:
        raise PrismError("This is not a PrismLCA restore point.", code="restore_point_invalid", status_code=400)
    if data.get("schema") != SCHEMA:
        raise PrismError("This restore point was written by another version of PrismLCA.",
                         code="restore_point_invalid", status_code=400,
                         hint="Restore it with the version that wrote it.")
    for key in ("model", "content", "activities", "exchanges", "parameters", "stores"):
        if key not in data:
            raise PrismError(f"The restore point lacks its {key}.", code="restore_point_invalid", status_code=400)
    return decode(data)
