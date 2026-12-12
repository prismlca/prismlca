"""The column mapping of a source: which column feeds which product field, which fields make the key, and
what the proposal before the person confirms it looks like.

A mapping is keyed by column *label*, never by position, so a list whose columns moved maps the same:

    {"sheet": "Sheet1", "columns": {"Art.-Nr.": {"field": "article_no"},
                                    "Inhalt": {"field": "volume", "unit": "ml"},
                                    "Warengruppe": {"field": "category", "level": 1, "path_order": "leaf_first"}},
     "key": ["article_no"]}

The proposal reads the data before the words. A column whose values carry GTIN check digits is a GTIN;
one whose values read as quantities with a unit is a mass or a volume; a column whose every value is
filled and unique can carry the key; a category column whose paths make a tree only when read from the
right end writes them leaf first. Header words are matched only against the fields' own English names
("Brand", "Net weight"), not against a list of synonyms in every language: lists in another language get
their proposal from a model on request (main/orchestration), and every proposal is confirmed by a person.
A previous import's mapping is kept for every column whose label is still there.
"""
from __future__ import annotations

import re
from collections import Counter
from itertools import pairwise
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration.connectors.base import SchemaSample, SourceRecord
from prism_lca.orchestration.normalize import (
    EXTRA,
    FIELDS,
    IGNORE,
    LEAF_FIRST,
    MASS_UNITS,
    MAX_CATEGORY_LEVELS,
    QUANTITY_FIELDS,
    ROOT_FIRST,
    VOLUME_UNITS,
    field_kind,
    parse_quantity,
    split_path,
    unit_kind,
)

#: Each field's own name(s) in English, as a header would write them.
LABELS: dict[str, tuple[str, ...]] = {
    "name": ("name", "product name", "product"),
    "brand": ("brand",),
    "article_no": ("article number", "article no", "sku", "item number", "item no"),
    "gtin": ("gtin", "ean", "barcode"),
    "category": ("category", "subcategory"),
    "description": ("description",),
    "ingredients": ("ingredients", "inci"),
    "materials": ("materials", "material"),
    "dimensions": ("dimensions",),
    "mass_net": ("net weight", "weight", "net mass", "mass"),
    "mass_gross": ("gross weight", "gross mass"),
    "volume": ("volume",),
    "packaging": ("packaging",),
    "origin_country": ("country of origin", "origin"),
    "manufacturer": ("manufacturer",),
    "url": ("url", "link"),
}

_UNIT_IN_HEADER = re.compile(r"[(\[]\s*([a-zA-Zµ³]+)\s*[)\]]")
_PUNCT = re.compile(r"[\s._\-/#:]+")


def header_unit(label: str) -> str | None:
    match = _UNIT_IN_HEADER.search(label)
    return match.group(1) if match and unit_kind(match.group(1)) else None


def _plain_header(label: str) -> str:
    return _PUNCT.sub(" ", _UNIT_IN_HEADER.sub(" ", label)).strip().lower()


def gtin_valid(text: str) -> bool:
    """GS1 check digit over 8, 12, 13 or 14 digits."""
    if not text.isdigit() or len(text) not in (8, 12, 13, 14):
        return False
    digits = [int(c) for c in text]
    body, check = digits[:-1], digits[-1]
    total = sum(d * (3 if i % 2 == 0 else 1) for i, d in enumerate(reversed(body)))
    return (10 - total % 10) % 10 == check


def _as_code(value: Any) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value).strip()


def column_facts(records: list[SourceRecord], label: str) -> dict:
    """What the proposal and the person need to know about a column's values."""
    values = [r.values[label] for r in records if label in r.values]
    codes = [_as_code(v) for v in values]
    return {
        "filled": len(values),
        "unique": len(set(codes)) == len(codes) and len(values) == len(records) and bool(values),
        "gtin": bool(codes) and sum(gtin_valid(c) for c in codes) >= 0.9 * len(codes),
        "kind": _quantity_kind(values, header_unit(label)),
        "path_order": path_order(values),
        "path_example": next((parts for parts in map(split_path, values) if len(parts) > 1), None),
    }


def path_order(values: list[Any]) -> str | None:
    """Which end of the paths in a column's cells is the top level; None when no cell holds a path.

    A category tree gives every category one parent. Read the right way, the paths come close to that; read the
    wrong way, every category above the bottom gets as many parents as it has children. So for both readings we
    count the parents a category has beyond its first, over the distinct neighbouring pairs (a repeated row
    counts once), and take leaf first only when that reading clearly has fewer, at most half as many, and the
    evidence comes from at least two categories. One name under several parents reads either way: it can be one
    leaf name under several departments ("Men > Socks", "Women > Socks", "Kids > Socks"). A list that cannot
    tell stays root first, the way paths are usually written; the mapping table shows how it reads."""
    pairs = {pair for value in values for pair in pairwise(split_path(value))}
    if not pairs:
        return None
    parents_if_root_first = Counter(right for _, right in pairs)
    parents_if_leaf_first = Counter(left for left, _ in pairs)
    extra_if_root_first = sum(n - 1 for n in parents_if_root_first.values())
    extra_if_leaf_first = sum(n - 1 for n in parents_if_leaf_first.values())
    clashing = sum(1 for n in parents_if_root_first.values() if n > 1)
    if clashing >= 2 and 2 * extra_if_leaf_first <= extra_if_root_first:
        return LEAF_FIRST
    return ROOT_FIRST


def _quantity_kind(values: list[Any], unit: str | None) -> str | None:
    """'mass' or 'volume' when nearly all values read as such a quantity — by their own unit, or by the
    header's when the cells are plain numbers."""
    if not values:
        return None
    for kind in ("mass", "volume"):
        units = MASS_UNITS if kind == "mass" else VOLUME_UNITS
        column_unit = unit if unit and unit.lower() in units else None
        good = 0
        for value in values:
            if not column_unit and isinstance(value, int | float):
                continue  # a bare number says nothing about its kind
            if parse_quantity(value, kind, column_unit).value is not None:
                good += 1
        if good >= 0.8 * len(values):
            return kind
    return None


def suggest(sample: SchemaSample, records: list[SourceRecord], previous: dict | None = None) -> dict:
    """A mapping to confirm, with the reason for each column (``why``: previous, data, header, none)."""
    prev_columns = (previous or {}).get("columns") or {}
    columns: dict[str, dict] = {}
    why: dict[str, str] = {}
    taken: set[str] = set()
    facts = {c.key: column_facts(records, c.key) for c in sample.columns}

    def take(label: str, spec: dict, reason: str) -> None:
        columns[label] = spec
        why[label] = reason
        if spec["field"] not in (EXTRA, IGNORE, "category"):
            taken.add(spec["field"])

    for column in sample.columns:
        if column.key in prev_columns:
            take(column.key, dict(prev_columns[column.key]), "previous")
    level = 1 + sum(1 for s in columns.values() if s["field"] == "category")
    for column in sample.columns:
        label = column.key
        if label in columns:
            continue
        fact = facts[label]
        if fact["gtin"] and "gtin" not in taken:
            take(label, {"field": "gtin"}, "data")
            continue
        plain = _plain_header(label)
        by_header = next((f for f, names in LABELS.items() if plain in names and f not in taken), None)
        kind = fact["kind"]
        if by_header and field_kind(by_header) and kind and field_kind(by_header) != kind:
            by_header = None  # "Weight" over volumes: the data wins
        if by_header == "category":
            if level <= MAX_CATEGORY_LEVELS:
                take(label, {"field": "category", "level": level}, "header")
                level += 1
                continue
            by_header = None
        if by_header:
            spec: dict[str, Any] = {"field": by_header}
            if by_header in QUANTITY_FIELDS and header_unit(label):
                spec["unit"] = header_unit(label)
            take(label, spec, "header")
            continue
        if kind:
            target = "mass_net" if kind == "mass" else "volume"
            if target not in taken:
                spec = {"field": target}
                if header_unit(label):
                    spec["unit"] = header_unit(label)
                take(label, spec, "data")
                continue
        take(label, {"field": EXTRA}, "none")

    categories = [label for label, spec in columns.items() if spec["field"] == "category"]
    if len(categories) == 1 and why[categories[0]] != "previous" \
            and facts[categories[0]]["path_order"] == LEAF_FIRST:
        columns[categories[0]]["path_order"] = LEAF_FIRST  # a previous import's order is kept as it was confirmed
    key = list((previous or {}).get("key") or [])
    if not key or not all(_key_part_mapped(k, columns) for k in key):
        key = _suggest_key(columns, facts)
    return {"sheet": sample.sheet, "columns": columns, "key": key, "why": why}


def _key_part_mapped(part: str, columns: dict[str, dict]) -> bool:
    if part.startswith("extra."):
        spec = columns.get(part[6:])
        return spec is not None and spec.get("field") == EXTRA
    return any(spec.get("field") == part for spec in columns.values())


def _suggest_key(columns: dict[str, dict], facts: dict[str, dict]) -> list[str]:
    by_field = {spec["field"]: label for label, spec in columns.items()}
    for field in ("article_no", "gtin"):
        if field in by_field and facts.get(by_field[field], {}).get("unique"):
            return [field]
    for label, spec in columns.items():
        if spec["field"] == EXTRA and facts.get(label, {}).get("unique"):
            return [f"extra.{label}"]
    for field in ("article_no", "gtin"):
        if field in by_field:
            return [field]  # not unique: the preview names the duplicates
    composite = [f for f in ("name", "brand") if f in by_field]
    size = next((f for f in ("volume", "mass_net") if f in by_field), None)
    return composite + ([size] if size and composite else [])


def validate(mapping: Any) -> dict:
    """A mapping as the importer may use it, or a PrismError that says what to fix."""
    if not isinstance(mapping, dict) or not isinstance(mapping.get("columns"), dict):
        raise PrismError("The column mapping is missing.", code="mapping_invalid")
    columns: dict[str, dict] = {}
    by_field: dict[str, str] = {}
    for label, spec in mapping["columns"].items():
        if not isinstance(label, str) or not isinstance(spec, dict):
            raise PrismError("The column mapping is malformed.", code="mapping_invalid")
        field = spec.get("field")
        if field not in FIELDS and field not in (EXTRA, IGNORE):
            raise PrismError(f"'{field}' is not a product field.", code="mapping_invalid")
        clean: dict[str, Any] = {"field": field}
        if field in QUANTITY_FIELDS and spec.get("unit"):
            unit = str(spec["unit"]).strip()
            if unit_kind(unit) != field_kind(field):
                raise PrismError(
                    f"'{unit}' is not a unit of {field_kind(field)} (column '{label}').",
                    code="mapping_invalid",
                    hint="Mass in mg, g, kg, t, lb or oz; volume in ml, cl, dl, l or m3.",
                )
            clean["unit"] = unit
        if field == "category":
            level = spec.get("level") or 1
            if not isinstance(level, int) or not 1 <= level <= MAX_CATEGORY_LEVELS:
                raise PrismError(f"Category levels run from 1 to {MAX_CATEGORY_LEVELS}.", code="mapping_invalid")
            clean["level"] = level
            order = spec.get("path_order") or ROOT_FIRST
            if order not in (ROOT_FIRST, LEAF_FIRST):
                raise PrismError(f"'{order}' is not a path order (column '{label}').", code="mapping_invalid",
                                 hint=f"Use {ROOT_FIRST} or {LEAF_FIRST}.")
            if order == LEAF_FIRST:
                clean["path_order"] = order
        elif field not in (EXTRA, IGNORE):
            if field in by_field:
                raise PrismError(
                    f"Two columns are mapped to {field}: '{by_field[field]}' and '{label}'.",
                    code="mapping_invalid",
                    hint="Map one of them to another field, keep it as an extra field, or leave it out.",
                )
            by_field[field] = label
        columns[label] = clean
    categories = [spec for spec in columns.values() if spec["field"] == "category"]
    if len(categories) > 1:  # each column one level, nothing split: no path to turn round
        for spec in categories:
            spec.pop("path_order", None)
    if "name" not in by_field:
        raise PrismError(
            "No column is mapped to the product name.",
            code="mapping_invalid",
            hint="Every product needs a name: choose the column that holds it.",
        )
    key = mapping.get("key")
    if not isinstance(key, list) or not key or not all(isinstance(k, str) for k in key):
        raise PrismError(
            "Choose the field or fields that identify a product.",
            code="mapping_invalid",
            hint="An article number or GTIN is best; without one, name, brand and size together.",
        )
    for part in key:
        if not _key_part_mapped(part, columns):
            raise PrismError(f"The key field '{part}' is not mapped to a column.", code="mapping_invalid")
    sheet = mapping.get("sheet")
    return {"sheet": sheet if isinstance(sheet, str) else None, "columns": columns, "key": key}
