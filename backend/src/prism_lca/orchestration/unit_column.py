"""The unit in a column of its own ("Inhalt" 250, "Einheit" ml): which column of a list holds units, which quantity
column they belong to, and the refusal of a mapping whose unit column cannot be used.

A quantity column names its unit column in the mapping (``unit_column``); one unit column can serve several (net and
gross). Reading a row with it is normalize.py's part. Here is what comes before: a proposal, made only where the file
leaves no choice. A price or a stock figure is a bare number too, and "Einheit: Stück" is as often how the product is
sold as what it holds, so a pair is proposed only when exactly one column holds units, most of them measured ones,
and the number column is one its header names as a quantity, or the only column of numbers in the whole list and right
beside the units. Everything else is the person's to say.
"""
from __future__ import annotations

from collections import Counter
from collections.abc import Callable, Iterable
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration.connectors.base import SourceRecord
from prism_lca.orchestration.normalize import (
    CONTENT,
    EXTRA,
    IGNORE,
    QUANTITY_FIELDS,
    UNITS,
    field_kind,
    quantity_text,
    unit_cell,
    unit_kind,
)


def takes_units(field: str | None) -> bool:
    """Whether a column mapped to this field can take its unit from another column."""
    return field in QUANTITY_FIELDS or field == CONTENT


def bare_numbers(values: list[Any]) -> bool:
    """Whether nearly all of a column's cells are numbers without a unit. A code with leading zeros is none."""
    bare = 0
    for value in values:
        if isinstance(value, bool):
            continue
        if isinstance(value, int | float):
            bare += 1
            continue
        written = quantity_text(value)
        if written and not written[1]:
            if len(written[0]) > 1 and written[0].isdigit() and written[0].startswith("0"):
                return False
            bare += 1
    return bool(values) and bare >= 0.9 * len(values)


def _mostly_numbers(values: list[Any]) -> bool:
    """Whether at least half of a column's cells are numbers, with a unit or without."""
    found = sum(quantity_text(v) is not None or (isinstance(v, int | float) and not isinstance(v, bool)) for v in values)
    return bool(values) and found >= 0.5 * len(values)


def _kinds(values: Iterable[Any]) -> Counter:
    """How many cells name a unit of each measured kind, or a counted one. A counted unit takes part only when two
    cells or more write it, as in a column of contents: one alone is likelier a misspelt unit."""
    units = [unit for unit in (unit_cell(value, "").unit for value in values) if unit]
    repeated = Counter(unit.casefold() for unit in units if not unit_kind(unit))
    return Counter(kind or "count" for unit, kind in ((u, unit_kind(u)) for u in units)
                   if kind or repeated[unit.casefold()] > 1)


def holds_units(values: list[Any]) -> bool:
    """Whether nearly all of a column's cells are units, at least half of them of a measured kind."""
    kinds = _kinds(values)
    measured = sum(n for kind, n in kinds.items() if kind in UNITS)
    return bool(values) and sum(kinds.values()) >= 0.8 * len(values) and measured >= 0.5 * len(values)


def _kind(records: list[SourceRecord], label: str, source: str) -> str | None:
    """What a number column reads as with the units of ``source``: a measured kind, or a content of mixed kinds; None
    when too many of its numbers have no unit beside them."""
    beside = [record.values.get(source) for record in records if label in record.values]
    if sum(value is not None for value in beside) < 0.8 * len(beside):
        return None
    kinds = _kinds(value for value in beside if value is not None)
    return None if not kinds else next(iter(kinds)) if len(kinds) == 1 else CONTENT


def propose(records: list[SourceRecord], labels: list[str], facts: dict[str, dict], named: dict[str, str | None],
            sources: set[str], fits: Callable[[str, str | None], bool]) -> tuple[str | None, dict[str, str]]:
    """The one column that holds units, and the number columns to read with it, each with the kind it then reads as.
    ``labels`` is the file's columns in order; ``named`` the ones open for a proposal with the field their header names
    (None: no field); ``sources`` the columns that may hold units."""
    holding = [label for label in labels if label in sources and facts[label]["units"]]
    if len(holding) != 1:
        return None, {}
    source = holding[0]
    kinds = {label: _kind(records, label, source) for label, field in named.items()
             if label != source and facts[label]["bare"] and (field is None or takes_units(field))}
    by_header = {label: kind for label, kind in kinds.items()
                 if kind and named[label] not in (None, "count") and fits(named[label], kind)}
    if by_header:
        return source, by_header
    # A column its header names as a quantity, though of another kind than the units ("Content" over millilitres
    # alone, "Volume" over ml and g): the data decide its field. Beside it no other number is the product's size.
    by_name = [label for label, field in named.items()
               if field != "count" and takes_units(field) and facts[label]["bare"]]
    if by_name:
        return source, {label: kinds[label] for label in by_name if len(by_name) == 1 and kinds.get(label)}
    # Without a header that says it, only the one column of numbers in the whole list will do: with a second one, the
    # price is as likely as the size. A GTIN and a column its header names as another field are known to be neither.
    numbers = [label for label in labels if not facts[label]["gtin"]
               and (named.get(label) is None or takes_units(named[label]))
               and _mostly_numbers([r.values[label] for r in records if label in r.values])]
    if len(numbers) == 1 and abs(labels.index(numbers[0]) - labels.index(source)) == 1 and kinds.get(numbers[0]):
        if named[numbers[0]] != "count":
            return source, {numbers[0]: kinds[numbers[0]]}
    return source, {}


def replacement(records: list[SourceRecord], label: str, field: str, source: str | None) -> str | None:
    """The unit column for a quantity whose last one this file does not have: the one column that holds units, where
    they are of the field's kind."""
    kind = _kind(records, label, source) if source else None
    return source if kind and (field == CONTENT or kind == field_kind(field)) else None


def validate(columns: dict[str, dict], label: str, spec: dict) -> str | None:
    """The unit column a mapping gives the quantity column ``label``, or a PrismError that says what to fix."""
    source = spec.get("unit_column")
    if not source:
        return None
    if not isinstance(source, str):
        raise PrismError("The column mapping is malformed.", code="mapping_invalid")
    if spec.get("unit"):
        raise PrismError(
            f"'{label}' has a unit of its own and a unit column.", code="mapping_invalid",
            hint="Give it either one unit for all rows or the column that holds each row's unit.")
    target = columns.get(source)
    field = target.get("field") if isinstance(target, dict) else EXTRA
    if source == label or field not in (EXTRA, IGNORE):
        raise PrismError(
            f"'{source}' cannot hold the units of '{label}': it is mapped to {field}.", code="mapping_invalid",
            hint="A column that holds units feeds no field of its own: keep it as an extra field or leave it out.")
    return source


def check(labels: Iterable[str], columns: dict[str, dict]) -> None:
    """Refuses a mapping whose unit column this file does not have, before any row is read without its unit."""
    have = set(labels)
    lost = {label: spec["unit_column"] for label, spec in columns.items()
            if spec.get("unit_column") and spec["unit_column"] not in have}
    if lost:
        raise PrismError(
            "This file has no column " + "; ".join(f"'{source}', which holds the units of '{label}'"
                                                   for label, source in lost.items()) + ".",
            code="mapping_invalid",
            hint="Choose the column that holds the units now, or one unit for all rows, in the column mapping.")

