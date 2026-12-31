"""How much of a product its data say there is: the quantities read from its fields, and the one its results are put
per. The figures themselves are the import's (normalize.py); what a person confirmed as wrong is left out by
product_doubts.py."""
from __future__ import annotations

import math
from typing import Any

from prism_lca.orchestration.normalize import (
    CONTENT_TARGET,
    MEASURED_BASES,
    UNITS,
    unit_key,
    unit_kind,
)


def _num(value: Any) -> float | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return float(value) if math.isfinite(value) else None


def quantities_in(data: dict | None) -> dict[str, Any]:
    """The product's net mass (kg), volume (l), area (m²) and length (m), as far as its data gave them, keyed by
    their base unit, its gross mass (``gross_kg``) and its declared count (``count``: value and unit). Results
    are put per the first of the measured ones (normalize.py ``MEASURED_BASES``), else per counted unit, never
    per gross mass: that holds the packaging too.

    A count kept in a unit that is a measured one by now ("5 Liter", imported before the word was read) is that
    quantity here too, so the product compares the same before its next import as after it."""
    out: dict[str, Any] = {}
    for field, base in (*MEASURED_BASES, ("mass_gross", "kg")):
        q = (data or {}).get(field)
        if isinstance(q, dict) and _num(q.get("value")) and q.get("unit") == base:
            out["gross_kg" if field == "mass_gross" else base] = float(q["value"])
    count = (data or {}).get("count")
    if isinstance(count, dict) and _num(count.get("value")) and isinstance(count.get("unit"), str) \
            and count["unit"]:
        kind = unit_kind(count["unit"])
        if kind:
            base = dict(MEASURED_BASES)[CONTENT_TARGET[kind]]
            out.setdefault(base, float(count["value"]) * UNITS[kind][unit_key(count["unit"])])
            return out
        out["count"] = {"value": float(count["value"]), "unit": count["unit"]}
    return out


def quantity_of(quantities: dict[str, Any]) -> dict | None:
    """The quantity a result is put per: the mass, without one the volume, then the area, then the length, without
    any of them the declared count."""
    for _, unit in MEASURED_BASES:
        if unit in quantities:
            return {"value": quantities[unit], "unit": unit}
    count = quantities.get("count")
    return {"value": count["value"], "unit": count["unit"], "kind": "count"} if count else None


def measured_only(quantities: dict[str, Any]) -> dict | None:
    """The area or length the product data give, for M's reason, when they give neither mass nor volume."""
    unit = next((u for u in ("m²", "m") if u in quantities), None)
    return {"value": quantities[unit], "unit": unit} if unit else None
