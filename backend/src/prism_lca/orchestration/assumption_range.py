"""The plausible range of an assumed value: what a worker's ``assume`` may state as ``low`` and ``high``, and which
range an assumption ends up with.

A range is optional. One that is stated belongs to a number, holds it, spans something and says where its bounds come
from; anything else is refused with what to change, so a slip never becomes a range nobody meant.

Two records may already know a range for the same value. The knowledge entry the assumption rests on: the wider bounds
of the two count, as an assumption cannot be surer than what it rests on. And the assumption it replaces: recorded
again with the same value it keeps that one's range, so a model that started as a copy keeps the ranges too.
"""
from __future__ import annotations

import json
import math
import sqlite3
from typing import Any

from prism_lca.orchestration.normalize import UNITS, unit_key
from prism_lca.orchestration.worker_knowledge import KNOWLEDGE_ID

FIELDS = ("low", "high", "range_basis")


def _number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


#: What a stated unit can measure besides the kinds a product list knows. Without mWh and MWh: read without case,
#: they are one word for two sizes.
_SCALES = {**UNITS,
           "energy": {"wh": 1e-3, "kwh": 1.0, "kj": 1 / 3600, "mj": 1 / 3.6, "gj": 1000 / 3.6},
           "share": {"": 1.0, "-": 1.0, "1": 1.0, "share": 1.0, "fraction": 1.0, "dimensionless": 1.0, "%": 0.01}}


def _single(unit: str) -> tuple[str, float] | None:
    key = unit_key(unit)
    return next(((kind, units[key]) for kind, units in _SCALES.items() if key in units), None)


def _scale(unit: Any) -> tuple[str, float]:
    """What a unit measures and how large it is: g/l is a thousandth of kg/l. A unit nobody knows measures itself;
    what is counted ("kg/piece") says per what, not how much. The desktop app reads units the same way
    (frontend/src/main/orchestration/unitScale.ts)."""
    text = str(unit or "").strip()
    parts = [p.strip() for p in text.split("/")]
    if len(parts) != 2 or not parts[0]:
        return _single(text) or (text.casefold(), 1.0)
    over, under = _single(parts[0]) or (parts[0].casefold(), 1.0), _single(parts[1])
    if under is None:
        return over
    return ("share" if over[0] == under[0] else f"{over[0]}/{under[0]}"), over[1] / under[1]


def _factor(unit: Any, to: Any) -> float | None:
    """What a figure in ``unit`` is multiplied by to stand in ``to``: 500 g are 0.5 kg. None when they do not convert."""
    (one, size), (other, target) = _scale(unit), _scale(to)
    return size / target if one == other else None


def problem(body: dict) -> str | None:
    """Why the range in ``body`` cannot be recorded, in words the worker can act on; None when it can, or has none."""
    low, high = body.get("low"), body.get("high")
    if low is None and high is None:
        return None
    if low is None or high is None:
        return "low and high go together: give both, or neither when there is no reason for one of them."
    value = body.get("value")
    if not _number(value):
        return "low and high are the range of value: give the value too, or leave them out where there is no number."
    if not low < high:
        return "low must be below high. Leave both out when there is no range you can give a reason for."
    if not low <= value <= high:
        return f"value {value:g} lies outside low {low:g} to high {high:g}: all three are in the same unit."
    if not str(body.get("range_basis") or "").strip():
        return "low and high need range_basis: where the two bounds come from. Without a reason, leave them out."
    return None


def _entry_range(conn: sqlite3.Connection, ref: Any, body: dict) -> tuple[float, float] | None:
    """The range of the knowledge entry an assumption rests on, at the version it names or the one in force, in the
    assumption's unit; None when the entry has none, or one that does not hold the value."""
    named = KNOWLEDGE_ID.search(str(ref or ""))
    row = conn.execute(
        "SELECT v.body FROM knowledge k JOIN knowledge_version v ON v.knowledge_id = k.id "
        "AND v.version = COALESCE(?, k.version) WHERE k.id = ?",
        (int(named.group(2)) if named.group(2) else None, named.group(1).upper())).fetchone() if named else None
    entry = json.loads(row["body"]) if row else {}
    low, high, f = entry.get("low"), entry.get("high"), _factor(entry.get("unit"), body.get("unit"))
    if f is None or not (_number(low) and _number(high) and low < high):
        return None
    return (low * f, high * f) if low * f <= body["value"] <= high * f else None


def _kept(old: dict, body: dict) -> dict:
    """The range of the assumption that is replaced, in the new one's unit, when both state the same value."""
    f = _factor(old.get("unit"), body.get("unit"))
    if f is None or not all(_number(old.get(k)) for k in ("value", "low", "high")) \
            or not math.isclose(old["value"] * f, body["value"], rel_tol=1e-9):
        return {}
    return {"low": old["low"] * f, "high": old["high"] * f, "range_basis": old.get("range_basis")}


def settled(conn: sqlite3.Connection, body: dict, replaces: dict | None) -> dict:
    """``body`` with the range it ends up with; ``replaces``: the body of the assumption it takes the place of, or of
    the same one as it was recorded before."""
    if not _number(body.get("value")):
        return body
    out = dict(body) if body.get("low") is not None else {**body, **_kept(replaces or {}, body)}
    entry = _entry_range(conn, out.get("knowledge_id"), out)
    if entry is None:
        return out
    if out.get("low") is None:
        return {**out, "low": entry[0], "high": entry[1], "range_basis": f"the range of {out['knowledge_id']}"}
    return {**out, "low": min(out["low"], entry[0]), "high": max(out["high"], entry[1])}
