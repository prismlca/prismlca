"""The column mapping of a source: which column feeds which product field, which fields make the key, and
what the proposal before the person confirms it looks like.

A mapping is keyed by column *label*, never by position, so a list whose columns moved maps the same:

    {"sheet": "Sheet1", "columns": {"Art.-Nr.": {"field": "article_no"},
                                    "Inhalt": {"field": "volume", "unit": "ml", "number_format": "decimal_comma"},
                                    "Warengruppe": {"field": "category", "level": 1, "path_order": "leaf_first"}},
     "key": ["article_no"]}

The proposal reads the data before the words. A column whose values carry GTIN check digits is a GTIN;
one whose values read as quantities with a unit is a mass or a volume, or the content as declared when the
kinds are mixed ("300 ml", "100 g", "20 Wl", "30 m"). A column of lengths or areas alone is not proposed: a
width or a sheet size reads the same as the length of a foil roll, so only a person or the model's proposal maps
it, or a header that names the content. A column whose every value is
filled and unique can carry the key; a category column whose paths make a tree only when read from the
right end writes them leaf first; a quantity or supplier value column whose cells show one decimal sign is read with it
(number_format.py). Header words are matched only against the fields' own English names
("Brand", "Net weight"), not against a list of synonyms in every language: lists in another language get
their proposal from a model on request (main/orchestration), and every proposal is confirmed by a person.
A list that keeps the unit in a column of its own gets that column named at the quantity (``"unit_column": "Einheit"``
instead of ``unit``) where the file leaves no choice (unit_column.py).
The address of a product's photo has a column of its own that is no product data (photos.py).
Sales figures and private columns are kept from every model (confidential.py): any number of columns can be private, and
none of them ever identifies a product.
A previous import's mapping is kept for every column whose label is still there.
"""
from __future__ import annotations

import re
from collections import Counter
from itertools import pairwise
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration import number_format, unit_column
from prism_lca.orchestration.connectors.base import SchemaSample, SourceRecord
from prism_lca.orchestration.normalize import (
    CONFIDENTIAL,
    CONTENT,
    CONTENT_TARGET,
    DECIMAL_POINT,
    EXTRA,
    FIELDS,
    IGNORE,
    LEAF_FIRST,
    MAX_CATEGORY_LEVELS,
    NUMBER_FORMATS,
    PHOTO,
    PRIVATE,
    QUANTITY_FIELDS,
    ROOT_FIRST,
    SALES,
    SUPPLIER,
    SUPPLIER_VALUE,
    UNITS,
    count_unit,
    field_kind,
    figure_text,
    parse_content,
    parse_quantity,
    split_path,
    unit_columns,
    unit_kind,
    unit_symbol,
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
    "count": ("count", "pieces", "number of pieces"),
    CONTENT: ("content", "contents", "net content", "size"),
    "packaging": ("packaging",),
    "origin_country": ("country of origin", "origin"),
    "manufacturer": ("manufacturer",),
    "url": ("url", "link"),
    PHOTO: ("photo", "photo url", "photo link", "image", "image url", "image link", "picture", "picture url"),
    "sales_revenue": ("sales revenue", "revenue"),
    "units_sold": ("units sold",),
}

_UPLOAD_ID = re.compile(r"^[0-9a-f]{64}$")
_UNIT_IN_HEADER = re.compile(r"[(\[]\s*([a-zA-Zµ²³]+[23]?)\s*[)\]]")
_PUNCT = re.compile(r"[\s._\-/#:]+")


def header_unit(label: str) -> str | None:
    """The measured unit a header names, as the mapping offers it: g for "Gewicht (Gramm)"."""
    match = _UNIT_IN_HEADER.search(label)
    return unit_symbol(match.group(1)) if match and unit_kind(match.group(1)) else None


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
        # Whether any cell reads as a measured kind by its own unit: a count column must not keep such cells.
        "measured": any(_cell_kind(v, None)[0] in UNITS for v in values),
        # Numbers without a unit, and a column of units: what a pair of the two is proposed from.
        "bare": unit_column.bare_numbers(values),
        "units": unit_column.holds_units(values),
        "path_order": path_order(values),
        "path_example": next((parts for parts in map(split_path, values) if len(parts) > 1), None),
        "numbers": number_format.column_numbers(values),
        # The same facts for the column as a supplier value, whose cells are read differently.
        "supplier_numbers": number_format.column_numbers(values, SUPPLIER_VALUE),
        "sales_numbers": number_format.column_numbers(values, next(iter(SALES))),
        # Mostly figures that are no measured quantity: what sales figures look like, whatever their header says.
        "figures": holds_figures(values),
    }


def holds_figures(values: list[Any]) -> bool:
    """Whether at least half of a column's cells are figures: a number alone or with a currency or a counted unit, none
    of a mass, volume, area or length. GTINs and codes with leading zeros are none."""
    def figure(value: Any) -> bool:
        if isinstance(value, int | float):
            return not isinstance(value, bool) and not gtin_valid(_as_code(value))
        written = figure_text(value)
        return bool(written) and not unit_kind(written[1]) and not gtin_valid(written[0]) \
            and not re.match(r"0\d", written[0])
    return bool(values) and sum(map(figure, values)) >= 0.5 * len(values)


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


def _cell_kind(value: Any, column_unit: str | None) -> tuple[str | None, str | None]:
    """What a cell reads as — one of the measured kinds or 'count' — and a count's unit; (None, None) when it does
    not read as a quantity. A bare number has the header's unit or says nothing about its kind. A number that reads
    with either decimal sign (``1.000 g``) is read with one of them here: the kind does not depend on it."""
    if isinstance(value, int | float) and not isinstance(value, bool):
        return unit_kind(column_unit), None
    for kind in UNITS:
        if parse_quantity(value, kind, column_unit, DECIMAL_POINT).value is not None:
            return kind, None
    counted = parse_quantity(value, "count", None, DECIMAL_POINT)
    return ("count", counted.unit) if counted.value is not None else (None, None)


def _quantity_kind(values: list[Any], unit: str | None) -> str | None:
    """A measured kind ('mass', 'volume', 'area', 'length') when nearly all values read as such a quantity — by
    their own unit, or by the header's when the cells are plain numbers; 'content' when nearly all read as
    quantities of mixed kinds, a measured one among them ("300 ml", "100 g", "20 Wl", "30 m"); 'count' when nearly
    all are counted ("20 Wl"). A counted unit takes part only when two cells or more write it: one alone is likelier
    a misspelt unit ("300 mll") than a content. A count is proposed only where the header says so (:func:`_fits`):
    prices ("2.99 EUR") read as counts too."""
    if not values:
        return None
    column_unit = unit if unit_kind(unit) else None
    cells = [_cell_kind(value, column_unit) for value in values]
    repeated = Counter((u or "").casefold() for k, u in cells if k == "count")
    kinds = Counter(k for k, u in cells if k in UNITS or (k and repeated[(u or "").casefold()] > 1))
    if sum(kinds.values()) < 0.8 * len(values):
        return None
    return next(iter(kinds)) if len(kinds) == 1 else CONTENT


def _fits(field: str, kind: str | None) -> bool:
    """Whether the field a header names fits what the values read as; where it does not, the data wins
    ("Weight" over volumes). A content needs values that carry their units and are not all masses or all
    volumes: mixed, counted, or lengths or areas the header calls the content. Plain masses or volumes go to their
    own field, which also keeps a unit only the header names ("Content (ml)" over 300, 500); "Size" over S, M, L
    fits nothing. A count takes counted values or bare numbers, whose unit the person names."""
    if field == CONTENT:
        return kind in (CONTENT, "count", "area", "length")
    expected = field_kind(field)
    return expected is None or kind is None or expected == kind


def _read_cells(spec: dict, values: list[Any]) -> set[int]:
    """Which of a column's cells (by position) a mapping reads as a quantity."""
    fmt = spec.get("number_format") if spec.get("number_format") in NUMBER_FORMATS else None
    if spec["field"] == CONTENT:
        return {i for i, v in enumerate(values) if parse_content(v, fmt)[1].value is not None}
    kind = field_kind(spec["field"]) or "count"
    return {i for i, v in enumerate(values) if parse_quantity(v, kind, spec.get("unit"), fmt).value is not None}


def _carried(spec: dict, fact: dict, values: list[Any], taken: set) -> tuple[dict, str | None]:
    """A previous import's column as this one maps it, and the field it moved from, for a count column whose unit or
    some of whose cells are of a measured kind (a length, an area, a "5 Liter": read as counts before those units
    were known, refused as a count now). A count column the person gave such a unit ("m", "Liter") is that unit's
    field now: a count in m is no longer a mapping, and the person said metres. A count column whose cells carry their own units moves to
    ``content``, which reads each cell by its unit, the counted ones as counts — but only where that keeps every cell
    the count read and reads more; a column unit for bare numbers ("Wl" for 20) is lost in a content, so such a
    column keeps its mapping, and the preview names the cells it cannot read. Any other column is carried as it
    was."""
    if spec.get("field") != "count" or spec.get("unit_column"):
        return spec, None
    kept = {k: v for k, v in spec.items() if k not in ("field", "unit")}
    unit_is = unit_kind(spec.get("unit"))
    if unit_is:
        field = CONTENT_TARGET[unit_is]
        moved = {"field": field, "unit": unit_symbol(spec["unit"])} | kept
        return (moved, "count") if field not in taken else (spec, None)
    if not fact["measured"] or CONTENT in taken:
        return spec, None
    content = {"field": CONTENT} | kept
    before, after = _read_cells(spec, values), _read_cells(content, values)
    return (content, "count") if before < after else (spec, None)


def _header_unit_for(field: str, label: str) -> str | None:
    """The unit the header names, when it is one of the field's kind ("Weight (g)")."""
    unit = header_unit(label)
    return unit if unit and field in QUANTITY_FIELDS and unit_kind(unit) == field_kind(field) else None


def _field_named(label: str, taken: set[str]) -> str | None:
    """The free field whose English name the header is."""
    plain = _plain_header(label)
    return next((f for f, names in LABELS.items() if plain in names and f not in taken), None)


def _carry_unit_columns(columns: dict[str, dict], labels: list[str], records: list[SourceRecord],
                        facts: dict[str, dict]) -> dict[str, str]:
    """Carried columns whose unit column this file does not have: each takes the one column that holds units now, where
    it fits, else none. Returns the unit column each of them had, for the mapping table to say."""
    lost = {label: spec["unit_column"] for label, spec in columns.items()
            if spec.get("unit_column") and spec["unit_column"] not in facts}
    holding = [label for label in labels if facts[label]["units"]
               and (columns.get(label) or {"field": EXTRA})["field"] in (EXTRA, IGNORE)]
    for label in lost:
        source = unit_column.replacement(records, label, columns[label]["field"],
                                         holding[0] if len(holding) == 1 else None)
        spec = {k: v for k, v in columns[label].items() if k != "unit_column"}
        columns[label] = spec | ({"unit_column": source} if source else {})
    return lost


def suggest(sample: SchemaSample, records: list[SourceRecord], previous: dict | None = None) -> dict:
    """A mapping to confirm, with the reason for each column (``why``: previous, kinds — a previous count column that
    now reads as a measured kind or a content, see :func:`_carried` —, data, header, none) and for the number
    format of each column of numbers (``number_why``: previous, data, changed — see :func:`number_format.propose`);
    ``lost_units`` names the unit column a carried quantity had and this file does not."""
    prev_columns = (previous or {}).get("columns") or {}
    columns: dict[str, dict] = {}
    why: dict[str, str] = {}
    taken: set[str] = set()
    facts = {c.key: column_facts(records, c.key) for c in sample.columns}

    def take(label: str, spec: dict, reason: str) -> None:
        columns[label] = spec
        why[label] = reason
        if spec["field"] not in (EXTRA, IGNORE, PRIVATE, "category"):
            taken.add(spec["field"])

    renamed: dict[str, str] = {}
    carried = {c.key for c in sample.columns if c.key in prev_columns}
    prev_fields = {prev_columns[label].get("field") for label in carried}
    for column in sample.columns:
        if column.key in prev_columns:
            values = [r.values[column.key] for r in records if column.key in r.values]
            if prev_columns[column.key].get("field") in SALES and prev_columns[column.key]["field"] in taken:
                # Two columns that held this figure in turn, delivered together: the person says which one does.
                take(column.key, {"field": PRIVATE}, "previous")
                continue
            spec, before = _carried(dict(prev_columns[column.key]), facts[column.key], values, prev_fields)
            if before:
                renamed[before] = spec["field"]
            take(column.key, spec, "kinds" if before else "previous")
    labels = [c.key for c in sample.columns]
    lost_units = _carry_unit_columns(columns, labels, records, facts)
    named = {label: _field_named(label, taken) for label in labels
             if label not in columns and not facts[label]["gtin"] and not header_unit(label)}
    sources = {label for label in labels
               if (columns[label]["field"] in (EXTRA, IGNORE) if label in columns else named.get(label, "") is None)}
    source, paired = unit_column.propose(records, labels, facts, named, sources, _fits)
    level = 1 + sum(1 for s in columns.values() if s["field"] == "category")
    for column in sample.columns:
        label = column.key
        if label in columns:
            continue
        fact = facts[label]
        if fact["gtin"] and "gtin" not in taken:
            take(label, {"field": "gtin"}, "data")
            continue
        by_header = _field_named(label, taken)
        kind = paired.get(label) or fact["kind"]
        beside = {"unit_column": source} if label in paired else {}
        unit = header_unit(label)
        if by_header == CONTENT and kind in ("area", "length") and kind not in taken and unit_kind(unit) == kind:
            # "Content (m)" over 30, 50: the header names the unit the numbers are in; a content takes none.
            take(label, {"field": kind, "unit": unit}, "header")
            continue
        if by_header and not _fits(by_header, kind):
            by_header = None
        if by_header == "category":
            if level <= MAX_CATEGORY_LEVELS:
                take(label, {"field": "category", "level": level}, "header")
                level += 1
                continue
            by_header = None
        if by_header:
            spec: dict[str, Any] = {"field": by_header} | beside
            if _header_unit_for(by_header, label):
                spec["unit"] = _header_unit_for(by_header, label)
            take(label, spec, "header")
            continue
        if kind:
            target = {"mass": "mass_net", "volume": "volume", CONTENT: CONTENT}.get(kind)
            if target and target not in taken:
                spec = {"field": target} | beside
                if _header_unit_for(target, label):
                    spec["unit"] = _header_unit_for(target, label)
                take(label, spec, "data")
                continue
        take(label, {"field": EXTRA}, "none")

    categories = [label for label, spec in columns.items() if spec["field"] == "category"]
    if len(categories) == 1 and why[categories[0]] != "previous" \
            and facts[categories[0]]["path_order"] == LEAF_FIRST:
        columns[categories[0]]["path_order"] = LEAF_FIRST  # a previous import's order is kept as it was confirmed
    # An answer counts for the sheet it was given on; the upload it was chosen for is never carried over.
    same_sheet = (previous or {}).get("sheet") == sample.sheet
    number_why: dict[str, str] = {}
    for label, spec in columns.items():
        last = spec.pop("number_format", None)
        spec.pop(number_format.UPLOAD_KEY, None)
        if not number_format.reads_numbers(spec["field"]):
            continue
        numbers = facts[label]["supplier_numbers" if spec["field"] == SUPPLIER_VALUE else
                               "sales_numbers" if spec["field"] in SALES else "numbers"]
        chosen, reason = number_format.propose(numbers, last if same_sheet else None)
        if chosen:
            spec["number_format"] = chosen
        if reason:
            number_why[label] = reason
    # A key part whose column moved to another field follows it, so the products keep their keys.
    key = [renamed.get(k, k) for k in (previous or {}).get("key") or []]
    if not key or not all(_key_part_mapped(k, columns) for k in key):
        key = _suggest_key(columns, facts)
    return {"sheet": sample.sheet, "columns": columns, "key": key, "why": why, "number_why": number_why,
            "lost_units": lost_units}


def _key_part_mapped(part: str, columns: dict[str, dict]) -> bool:
    if part.startswith("extra."):
        spec = columns.get(part[6:])
        return spec is not None and spec.get("field") == EXTRA and part[6:] not in unit_columns(columns)
    return any(spec.get("field") == part for spec in columns.values())


def _suggest_key(columns: dict[str, dict], facts: dict[str, dict]) -> list[str]:
    by_field = {spec["field"]: label for label, spec in columns.items()}
    for field in ("article_no", "gtin"):
        if field in by_field and facts.get(by_field[field], {}).get("unique"):
            return [field]
    holds_units = unit_columns(columns)
    for label, spec in columns.items():
        if spec["field"] == EXTRA and label not in holds_units and facts.get(label, {}).get("unique"):
            return [f"extra.{label}"]
    for field in ("article_no", "gtin"):
        if field in by_field:
            return [field]  # not unique: the preview names the duplicates
    composite = [f for f in ("name", "brand") if f in by_field]
    size = next((f for f in ("volume", "mass_net", "area", "length", CONTENT, "count") if f in by_field), None)
    return composite + ([size] if size and composite else [])


def _validate_key(key: Any, columns: dict[str, dict]) -> list[str]:
    """The fields that identify a product, each one the mapping fills, or a PrismError that says what to fix."""
    if not isinstance(key, list) or not key or not all(isinstance(k, str) for k in key):
        raise PrismError(
            "Choose the field or fields that identify a product.",
            code="mapping_invalid",
            hint="An article number or GTIN is best; without one, name, brand and size together.",
        )
    for part in key:
        if part in SUPPLIER:
            raise PrismError("A supplier column never identifies a product.", code="mapping_invalid",
                             hint="An article number or GTIN is best; without one, name, brand and size together.")
        if part == PHOTO:
            raise PrismError("A photo's address never identifies a product: it changes with every upload.",
                             code="mapping_invalid",
                             hint="An article number or GTIN is best; without one, name, brand and size together.")
        if part in CONFIDENTIAL:
            raise PrismError("A sales figure or a private column never identifies a product.", code="mapping_invalid",
                             hint="An article number or GTIN is best; without one, name, brand and size together.")
        if part.startswith("extra.") and part[6:] in unit_columns(columns):
            raise PrismError(f"'{part[6:]}' holds the units of another column and cannot identify a product.",
                             code="mapping_invalid", hint="Take it out of the key.")
        if not _key_part_mapped(part, columns):
            raise PrismError(f"The key field '{part}' is not mapped to a column.", code="mapping_invalid")
    return key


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
        if field not in FIELDS and field not in SUPPLIER and field not in (EXTRA, IGNORE, PHOTO, *CONFIDENTIAL):
            raise PrismError(f"'{field}' is not a product field.", code="mapping_invalid")
        clean: dict[str, Any] = {"field": field}
        if field_kind(field) == "count" and spec.get("unit"):
            unit, problem = count_unit(str(spec["unit"]))
            if unit is None:
                raise PrismError(
                    f"{problem[0].upper()}{problem[1:]} (column '{label}').",
                    code="mapping_invalid",
                    hint="A count's unit names what is counted: Wl, St, rolls. A mass, volume, area or length goes "
                         "to Net mass, Volume, Area or Length.",
                )
            clean["unit"] = unit
        elif field in QUANTITY_FIELDS and spec.get("unit"):
            unit = str(spec["unit"]).strip()
            if unit_kind(unit) != field_kind(field):
                raise PrismError(
                    f"'{unit}' is not a unit of {field_kind(field)} (column '{label}').",
                    code="mapping_invalid",
                    hint="Mass in mg, g, kg, t, lb or oz; volume in ml, cl, dl, l or m3; area in mm², cm² or "
                         "m²; length in mm, cm, m or km.",
                )
            clean["unit"] = unit
        source = unit_column.validate(mapping["columns"], label, spec) if unit_column.takes_units(field) else None
        if source:
            clean["unit_column"] = source
        fmt = spec.get("number_format")
        if fmt and number_format.reads_numbers(field):
            if fmt not in NUMBER_FORMATS:
                raise PrismError(f"'{fmt}' is not a number format (column '{label}').", code="mapping_invalid",
                                 hint="Use decimal_comma (1.000,5) or decimal_point (1,000.5).")
            clean["number_format"] = fmt
            upload = spec.get(number_format.UPLOAD_KEY)
            if isinstance(upload, str) and _UPLOAD_ID.match(upload):
                clean[number_format.UPLOAD_KEY] = upload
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
        elif field not in (EXTRA, IGNORE, PRIVATE):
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
    key = _validate_key(mapping.get("key"), columns)
    sheet = mapping.get("sheet")
    return {"sheet": sheet if isinstance(sheet, str) else None, "columns": columns, "key": key}
