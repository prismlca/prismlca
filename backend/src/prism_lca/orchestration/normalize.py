"""From a source record to a product's fields: the normalised record, where each field came from, and the
hash that says whether a product changed.

The hash is the reason this module is strict about form. A second import of the same list must find every
product unchanged, so nothing that is only *spelling* may reach it: surrounding and repeated whitespace,
Unicode composition, ``250`` against ``250.0``, the order of the columns or of the rows. What the list
*says* reaches it: a new value, a value removed, a column mapped differently.

Quantities are normalised into one unit per kind — mass in kg, volume in l — with the conversion kept in
the provenance. A missing quantity is absent, never zero; one that cannot be read unambiguously (``1.000 g``
is a thousand grams in Germany and one gram elsewhere; ``6 x 250 ml`` is a pack, not a volume) is absent
too, with the problem said where the import preview shows it.
"""
from __future__ import annotations

import hashlib
import json
import re
import unicodedata
from dataclasses import dataclass
from typing import Any

#: The fields a product can have, by kind. ``category`` columns become the levels of ``category_hints``.
TEXT_FIELDS = (
    "name",
    "brand",
    "article_no",
    "gtin",
    "description",
    "ingredients",
    "materials",
    "dimensions",
    "packaging",
    "origin_country",
    "manufacturer",
    "url",
)
MASS_FIELDS = ("mass_net", "mass_gross")
VOLUME_FIELDS = ("volume",)
QUANTITY_FIELDS = MASS_FIELDS + VOLUME_FIELDS
FIELDS = TEXT_FIELDS + QUANTITY_FIELDS + ("category",)
#: What a column may be mapped to besides a field: kept as a free extra field, or left out.
EXTRA, IGNORE = "extra", "ignore"
MAX_CATEGORY_LEVELS = 6
#: Which end of a category path written into one cell is the top level. Root first ("Hair care > Shampoo")
#: is what a mapping means when it says nothing; leaf first ("Shampoo > Hair care") is said in the mapping.
ROOT_FIRST, LEAF_FIRST = "root_first", "leaf_first"

#: Unit → factor to the kind's base unit.
MASS_UNITS = {"mg": 1e-6, "g": 1e-3, "gr": 1e-3, "kg": 1.0, "t": 1000.0, "lb": 0.45359237, "oz": 0.028349523125}
VOLUME_UNITS = {"ml": 1e-3, "cl": 1e-2, "dl": 0.1, "l": 1.0, "ltr": 1.0, "m3": 1000.0, "m³": 1000.0}
BASE = {"mass": "kg", "volume": "l"}

_SPACE = re.compile(r"\s+")
_QUANTITY = re.compile(r"^\s*([0-9][0-9.,'   ]*)\s*([a-zA-Zµ³]+)?\.?\s*$")
_THOUSANDS_DOT = re.compile(r"^[1-9]\d{0,2}(\.\d{3})+$")
_THOUSANDS_COMMA = re.compile(r"^[1-9]\d{0,2}(,\d{3})+$")
#: Separators of a category path written into one cell ("Personal care > Hair care"). A slash only with
#: space around it: "Wasch-/Reinigungsmittel" is one category.
_PATH_SPLIT = re.compile(r"\s*(?:>|»|\|)\s*|\s+[/\\]\s+")


def unit_kind(unit: str | None) -> str | None:
    u = (unit or "").strip().lower()
    if u in MASS_UNITS:
        return "mass"
    if u in VOLUME_UNITS:
        return "volume"
    return None


def field_kind(field: str) -> str | None:
    if field in MASS_FIELDS:
        return "mass"
    if field in VOLUME_FIELDS:
        return "volume"
    return None


def canonical_number(value: float | int) -> int | float:
    """One spelling per number: whole numbers as int, the rest rounded to 12 significant digits (what a
    spreadsheet's float noise never reaches)."""
    number = float(value)
    if number.is_integer() and abs(number) < 1e15:
        return int(number)
    return float(f"{number:.12g}")


def clean_text(value: Any) -> str | None:
    """Text as the hash sees it: NFC, whitespace runs to one space, stripped; a whole number read from a
    numeric cell loses its ``.0`` (an article number typed as 1234 arrives as 1234.0)."""
    if value is None:
        return None
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return str(canonical_number(value))
    text = _SPACE.sub(" ", unicodedata.normalize("NFC", str(value))).strip()
    return text or None


def parse_number(text: str) -> tuple[float | None, str | None]:
    """A number written by a person, in either decimal convention; (None, why) when it cannot be read or
    could mean two things."""
    raw = text.replace(" ", "").replace(" ", "").replace(" ", "").replace("'", "")
    if not raw:
        return None, "empty"
    if "," in raw and "." in raw:
        decimal = "," if raw.rfind(",") > raw.rfind(".") else "."
        thousands = "." if decimal == "," else ","
        raw = raw.replace(thousands, "").replace(decimal, ".")
    elif "," in raw:
        if _THOUSANDS_COMMA.match(raw):
            return None, f"'{text}' could be read with a thousands separator or a decimal comma"
        raw = raw.replace(",", ".")
    elif _THOUSANDS_DOT.match(raw):
        return None, f"'{text}' could be read with a thousands separator or a decimal point"
    try:
        return float(raw), None
    except ValueError:
        return None, f"'{text}' is not a number"


@dataclass(frozen=True)
class Quantity:
    value: float | None
    problem: str | None = None
    converted: str | None = None


def parse_quantity(value: Any, kind: str, column_unit: str | None) -> Quantity:
    """A mass or volume from a cell: a number in the column's unit, or text with its own unit."""
    base = BASE[kind]
    units = MASS_UNITS if kind == "mass" else VOLUME_UNITS
    if isinstance(value, bool):
        return Quantity(None, f"'{value}' is not a quantity")
    if isinstance(value, int | float):
        number, unit = float(value), column_unit
    else:
        text = str(value).strip()
        match = _QUANTITY.match(text)
        if not match:
            return Quantity(None, f"could not read '{text}' as one quantity")
        number, why = parse_number(match.group(1))
        if number is None:
            return Quantity(None, why)
        unit = match.group(2) or column_unit
    if not unit:
        return Quantity(None, "no unit: name it in the column mapping or in the cell")
    unit_key = unit.strip().lower()
    if unit_key not in units:
        other = unit_kind(unit_key)
        if other and other != kind:
            return Quantity(None, f"'{unit}' is a unit of {other}, not of {kind}")
        return Quantity(None, f"'{unit}' is not a unit PrismLCA knows for {kind}")
    if number < 0:
        return Quantity(None, f"a negative {kind} ({number:g} {unit})")
    result = canonical_number(number * units[unit_key])
    note = None if unit_key == base else f"{canonical_number(number)} {unit} → {result} {base}"
    return Quantity(float(result), None, note)


def split_path(value: Any) -> list[str]:
    """The segments of a category path in one cell, in the order they are written."""
    text = clean_text(value)
    return [p for p in _PATH_SPLIT.split(text) if p] if text else []


def category_levels(cells: list[tuple[int, Any, bool]], *, split: bool) -> list[str]:
    """Category levels from the mapped category columns, ordered by level, top level first. With one category
    column (``split``), a cell holding a whole path ("Personal care > Hair care") is split into its levels, and
    turned round when the column writes it leaf first (the cell's flag)."""
    levels: list[str] = []
    for _, value, leaf_first in sorted(cells, key=lambda c: c[0]):
        text = clean_text(value)
        if not text:
            continue
        parts = split_path(text) if split else [text]
        levels.extend(reversed(parts) if leaf_first else parts)
    return levels[:MAX_CATEGORY_LEVELS]


@dataclass(frozen=True)
class Normalized:
    fields: dict
    provenance: dict
    #: Problems worth a line in the preview: (field, message). The product is imported regardless.
    warnings: list[tuple[str, str]]


def normalize(values: dict[str, Any], unevaluated: frozenset[str], columns: dict[str, dict]) -> Normalized:
    """One record through the mapping. ``columns`` is the mapping's column part: label → {field, unit?,
    level?, path_order?}; a column the mapping does not name is kept as an extra field."""
    fields: dict[str, Any] = {}
    provenance: dict[str, Any] = {}
    warnings: list[tuple[str, str]] = []
    categories: list[tuple[int, Any]] = []
    category_columns: list[str] = []
    extra: dict[str, Any] = {}

    for label in sorted(set(values) | set(unevaluated) | set(columns)):
        spec = columns.get(label) or {"field": EXTRA}
        field = spec.get("field", EXTRA)
        if field == IGNORE:
            continue
        value = values.get(label)
        if label in unevaluated:
            key = f"extra.{label}" if field == EXTRA else field
            provenance[key] = {"column": label, "missing": True, "problem": "formula without a stored value"}
            warnings.append(
                (key, f"'{label}' holds a formula no spreadsheet application has calculated; open the file "
                      "in one, save it, and import again")
            )
            continue
        if field == EXTRA:
            # Always text: a number from a numeric cell and the same number from a CSV file or a text
            # cell hash alike (2.99 and "2.99"). A number is not parsed out of text — "00123" stays.
            cleaned = clean_text(value)
            if cleaned is not None:
                extra[label] = cleaned
            continue
        if field == "category":
            category_columns.append(label)
            if value is not None:
                categories.append((int(spec.get("level") or 1), value, spec.get("path_order") == LEAF_FIRST))
            continue
        if value is None:
            provenance[field] = {"column": label, "missing": True}
            continue
        kind = field_kind(field)
        if kind:
            quantity = parse_quantity(value, kind, spec.get("unit"))
            entry: dict[str, Any] = {"column": label, "from": clean_text(value)}
            if quantity.value is None:
                entry.update(missing=True, problem=quantity.problem)
                warnings.append((field, f"{label}: {quantity.problem}"))
            else:
                fields[field] = {"value": quantity.value, "unit": BASE[kind]}
                if quantity.converted:
                    entry["converted"] = quantity.converted
            provenance[field] = entry
            continue
        text = clean_text(value)
        if text is not None:
            fields[field] = text
            provenance[field] = {"column": label}

    if category_columns:
        levels = category_levels(categories, split=len(category_columns) == 1)
        if levels:
            fields["category_hints"] = levels
            provenance["category_hints"] = {"columns": sorted(category_columns)}
        else:
            provenance["category_hints"] = {"columns": sorted(category_columns), "missing": True}
    if extra:
        fields["extra"] = extra
    return Normalized(fields, provenance, warnings)


def content_hash(fields: dict) -> str:
    """sha256 over the normalised fields, keys sorted: the product's identity of *content*."""
    blob = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def external_key(fields: dict, key_fields: list[str]) -> str | None:
    """The product's key from its fields (``extra.<label>`` names an extra field); None when a part is
    missing — a product without its key cannot be recognised again and is not imported.

    One part is the value as it is (the article number a person searches for). Several are joined with
    " | ", a bar or backslash inside a part escaped, so that no two different sets of parts make the same
    key; a quantity takes its normalised value exactly as stored, not rounded for display."""
    parts = []
    for name in key_fields:
        if name.startswith("extra."):
            value = (fields.get("extra") or {}).get(name[6:])
        else:
            value = fields.get(name)
        if isinstance(value, dict):  # a quantity: its normalised value
            value = f"{canonical_number(value['value'])} {value['unit']}"
        if value is None or value == "":
            return None
        parts.append(str(value))
    if len(parts) == 1:
        return parts[0]
    return " | ".join(p.replace("\\", "\\\\").replace("|", "\\|") for p in parts) if parts else None


def diff(before: dict, after: dict) -> list[dict]:
    """Field by field what changed between two normalised records — extra fields one by one."""
    def flat(record: dict) -> dict:
        out = {k: v for k, v in record.items() if k != "extra"}
        for label, value in (record.get("extra") or {}).items():
            out[f"extra.{label}"] = value
        return out

    a, b = flat(before), flat(after)
    return [
        {"field": key, "before": a.get(key), "after": b.get(key)}
        for key in sorted(set(a) | set(b))
        if a.get(key) != b.get(key)
    ]
