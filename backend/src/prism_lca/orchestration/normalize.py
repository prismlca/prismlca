"""From a source record to a product's fields: the normalised record, where each field came from, and the
hash that says whether a product changed.

The hash is the reason this module is strict about form. A second import of the same list must find every
product unchanged, so nothing that is only *spelling* may reach it: surrounding and repeated whitespace,
Unicode composition, ``250`` against ``250.0``, the order of the columns or of the rows. What the list
*says* reaches it: a new value, a value removed, a column mapped differently.

Quantities are normalised into one unit per kind — mass in kg, volume in l, area in m², length in m — with the
conversion kept in the provenance. A missing quantity is absent, never zero; one that cannot be read unambiguously (``6 x 250 ml``
is a pack, not a volume) is absent too, with the problem said where the import preview shows it. A number with
one separator before exactly three digits (``1.000 g`` is a thousand grams in Germany and one gram elsewhere) is
read by the column's number format (``number_format`` in the mapping, number_format.py); a cell that shows its
own decimal sign (``0,5``, ``1.000,5``) is read by it whatever the column says.

Some products declare their content as a count, not as a mass or volume: laundry detergent in wash loads,
toilet paper in rolls, tablets in pieces. Such a content is a ``count`` with its unit as written (``20 Wl``):
any unit that is none of the measured kinds' units counts, so no list of words decides it, and units are compared
without regard to case. Goods sold by the metre or the square metre (foil "30 m", dental floss "50 m", flooring
"2,5 m²") declare a length or an area. A column that mixes the kinds, as a label declares them ("300 ml", "100 g",
"20 Wl", "30 m"), is mapped to ``content``: each cell then feeds the field of its own unit's kind.

A list may keep the unit in a column of its own ("Inhalt" 250, "Einheit" ml). The quantity's column then names it
(``unit_column`` in the mapping) and every row is read with the unit of that row: 250 beside ``ml`` is the same
content, with the same hash, as ``250 ml`` in one cell. The unit's column is no field and no extra field while a
quantity is read with it, so its spelling (``ML``, ``MLT``) never reaches the hash.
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
AREA_FIELDS = ("area",)
LENGTH_FIELDS = ("length",)
COUNT_FIELDS = ("count",)
QUANTITY_FIELDS = MASS_FIELDS + VOLUME_FIELDS + AREA_FIELDS + LENGTH_FIELDS + COUNT_FIELDS
#: A mapping target, not a field of the product: the content as declared, of any kind, cell by cell.
CONTENT = "content"
#: The field a declared content feeds, by the kind of its unit: a declared mass is the net mass.
CONTENT_TARGET = {"mass": "mass_net", "volume": "volume", "area": "area", "length": "length", "count": "count"}
FIELDS = TEXT_FIELDS + QUANTITY_FIELDS + ("category", CONTENT)
#: What a column may be mapped to besides a field: kept as a free extra field, or left out.
EXTRA, IGNORE = "extra", "ignore"
#: Mapping targets that are no field of the product either: a value the customer delivered for the product, kept
#: apart (references.py). They never reach the product's data, its raw cells or its hash, so no briefing shows them
#: and no model goes stale for them. Target → the part of the supplier value it feeds.
SUPPLIER = {"supplier_value": "value", "supplier_unit": "unit", "supplier_per": "per",
            "supplier_source": "source", "supplier_boundary": "boundary"}
#: The one of them read as a number.
SUPPLIER_VALUE = "supplier_value"
#: The mapping target for the address of a product's photo, kept apart too (photos.py): it changes while the product
#: stays the same.
PHOTO = "photo_url"
#: Mapping targets for what no language model may see, kept apart as well (confidential.py): the sales figures, each
#: with the name it is stored under, and any column a person marks private.
SALES = {"sales_revenue": "revenue", "units_sold": "units"}
PRIVATE = "private"
CONFIDENTIAL = (*SALES, PRIVATE)
#: Not a mapping target: the text of every delivered cell the import could not read, by field, with the unit the
#: mapping gives its column. It stands among the fields so that it counts for the hash — a model built while the
#: cell said "6 x 1,5 l" is out of date when it says "6 x 2 l", though neither was read. Never a value of the field
#: it is named after. Its provenance, when a ``content`` cell filled that field all the same, is kept under
#: ``unread.<field>``.
UNREAD = "unread"
MAX_CATEGORY_LEVELS = 6
#: Which end of a category path written into one cell is the top level. Root first ("Hair care > Shampoo")
#: is what a mapping means when it says nothing; leaf first ("Shampoo > Hair care") is said in the mapping.
ROOT_FIRST, LEAF_FIRST = "root_first", "leaf_first"

#: Unit as a product list writes it → factor to the kind's base unit. Units a model reference or a filter writes
#: are their own tables (scoring.py, model_index/filter/parser.py), with the same base units.
MASS_UNITS = {"mg": 1e-6, "g": 1e-3, "gr": 1e-3, "kg": 1.0, "t": 1000.0, "lb": 0.45359237, "oz": 0.028349523125}
VOLUME_UNITS = {"ml": 1e-3, "cl": 1e-2, "dl": 0.1, "l": 1.0, "ltr": 1.0, "m3": 1000.0, "m³": 1000.0}
AREA_UNITS = {"mm²": 1e-6, "mm2": 1e-6, "cm²": 1e-4, "cm2": 1e-4, "m²": 1.0, "m2": 1.0, "qm": 1.0}
LENGTH_UNITS = {"mm": 1e-3, "cm": 1e-2, "m": 1.0, "km": 1000.0}
#: The usual German and English words for those units, singular and plural → the symbol each stands for. Left out is
#: a word that names two amounts or something else: "ton" (metric, short or long; the German for clay), "Pfund"
#: (500 g, or the English pound). Such a word stays what any unknown unit is, a count's unit.
SPELLED_UNITS = {
    "mg": ("milligramm", "milligram", "milligrams"),
    "g": ("gramm", "gram", "grams", "gramme", "grammes"),
    "kg": ("kilogramm", "kilogram", "kilograms", "kilogramme", "kilogrammes", "kilo", "kilos"),
    "t": ("tonne", "tonnen", "tonnes"),
    "lb": ("pound", "pounds", "lbs"),
    "oz": ("ounce", "ounces"),
    "ml": ("milliliter", "milliliters", "millilitre", "millilitres"),
    "cl": ("zentiliter", "centiliter", "centiliters", "centilitre", "centilitres"),
    "dl": ("deziliter", "deciliter", "deciliters", "decilitre", "decilitres"),
    "l": ("liter", "liters", "litre", "litres"),
    "m3": ("kubikmeter",),
    "cm²": ("quadratzentimeter",),
    "m²": ("quadratmeter",),
    "mm": ("millimeter", "millimeters", "millimetre", "millimetres"),
    "cm": ("zentimeter", "centimeter", "centimeters", "centimetre", "centimetres"),
    "m": ("meter", "meters", "metre", "metres"),
    "km": ("kilometer", "kilometers", "kilometre", "kilometres"),
}
for _units in (MASS_UNITS, VOLUME_UNITS, AREA_UNITS, LENGTH_UNITS):
    _units.update({word: _units[symbol] for symbol, words in SPELLED_UNITS.items() if symbol in _units for word in words})
#: The measured kinds: their units and base unit. A count is none of them.
UNITS = {"mass": MASS_UNITS, "volume": VOLUME_UNITS, "area": AREA_UNITS, "length": LENGTH_UNITS}
BASE = {"mass": "kg", "volume": "l", "area": "m²", "length": "m"}
#: The measured fields a result is put per, in this order, with their base units: a product whose data give
#: several is compared by the first (scoring.py, review.py, references.py). The gross mass is none: it holds the
#: packaging too.
MEASURED_BASES = (("mass_net", "kg"), ("volume", "l"), ("area", "m²"), ("length", "m"))
#: The trade's codes for those units (UN/ECE Recommendation 20), upper case → the symbol each stands for. Read only in
#: a column that holds units: in a cell with its number they stay what any unknown unit is, a count's.
TRADE_CODES = {"MGM": "mg", "GRM": "g", "KGM": "kg", "TNE": "t", "LBR": "lb", "ONZ": "oz",
               "MLT": "ml", "CLT": "cl", "DLT": "dl", "LTR": "l", "MTQ": "m3",
               "MMK": "mm²", "CMK": "cm²", "MTK": "m²", "MMT": "mm", "CMT": "cm", "MTR": "m", "KMT": "km"}
#: Longer than this, a count's unit is a description rather than a unit.
MAX_COUNT_UNIT = 24
#: Which sign a column's numbers use as the decimal one: what the mapping says (``number_format``) and what a
#: cell shows. AMBIGUOUS is a number that reads either way (``1.000``).
DECIMAL_COMMA, DECIMAL_POINT, AMBIGUOUS = "decimal_comma", "decimal_point", "ambiguous"
NUMBER_FORMATS = (DECIMAL_COMMA, DECIMAL_POINT)
_DECIMAL_SIGN = {DECIMAL_COMMA: ",", DECIMAL_POINT: "."}

_SPACE = re.compile(r"\s+")
#: A number and, optionally, a unit of one word in any script ("250 ml", "20 Wl", "3 Stück", "20 Stk.", "2 m3",
#: "2 m2"). A unit ends in a 2 only as one of the measured kinds' units (:func:`_quantity_match`).
_QUANTITY = re.compile(r"^\s*([0-9][0-9.,'   ]*)\s*([^\W\d_]+[23]?)?\.?\s*$")
#: A cell that holds a unit alone, in the same form.
_UNIT = re.compile(r"^([^\W\d_]+[23]?)\.?$")
#: Whole numbers grouped in thousands by one sign: one to three digits, then groups of exactly three.
_GROUPED = {sign: re.compile(rf"^[1-9]\d{{0,2}}(?:{re.escape(sign)}\d{{3}})+$") for sign in ",."}
#: Separators of a category path written into one cell ("Personal care > Hair care"). A slash only with
#: space around it: "Wasch-/Reinigungsmittel" is one category.
_PATH_SPLIT = re.compile(r"\s*(?:>|»|\|)\s*|\s+[/\\]\s+")


#: Units read and compared without case, except these: a capital M alone is no metre (the symbol is lower case)
#: and stands as often for months ("12 M" after opening) or a size; it stays what it was before lengths were read,
#: a count, and a count in M is never put beside a length in m.
CASED_UNITS = frozenset({"M"})


def unit_key(unit: str) -> str:
    """A unit as the unit tables are looked up: without case, except where case tells units apart."""
    u = unit.strip()
    return u if u in CASED_UNITS else u.lower()


def unit_kind(unit: str | None) -> str | None:
    """The measured kind a unit belongs to, or None (a count's unit, or no unit)."""
    u = unit_key(unit or "")
    return next((kind for kind, units in UNITS.items() if u in units), None)


#: Every other way to write a unit → the symbol the column mapping offers for it ("Gramm" → g, "m2" → m²).
_SYMBOL = {word: symbol for symbol, words in SPELLED_UNITS.items() for word in words} | {
    "gr": "g", "ltr": "l", "m³": "m3", "mm2": "mm²", "cm2": "cm²", "m2": "m²", "qm": "m²"}


def unit_symbol(unit: str) -> str:
    """A measured unit in the one spelling the column mapping offers; any other text as it is."""
    key = unit_key(unit)
    return _SYMBOL.get(key, key) if unit_kind(unit) else unit


def field_kind(field: str) -> str | None:
    for kind, fields in (("mass", MASS_FIELDS), ("volume", VOLUME_FIELDS), ("area", AREA_FIELDS),
                         ("length", LENGTH_FIELDS), ("count", COUNT_FIELDS)):
        if field in fields:
            return kind
    return None


def _quantity_match(text: str) -> re.Match | None:
    """A cell's text as a number and a unit: a unit that ends in a 2 is one of the measured kinds' ("m2", "cm2");
    "20 Wl2" stays unreadable, as before area units were read."""
    match = _QUANTITY.match(text)
    unit = match.group(2) if match else None
    if unit and unit.endswith("2") and not unit_kind(unit):
        return None
    return match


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


#: The sign of a negative number, or a plus: it says nothing about the separators ("-2.500" reads two ways like "2.500").
_SIGN = re.compile(r"^[+-]")
#: Marks that group thousands and nothing else ("1 000", "1'000"): spaces of three widths and the apostrophe.
_GROUP_MARKS = re.compile("[\xa0\u202f ']")
#: A whole part grouped by such marks, then optionally one decimal sign and its digits.
_MARK_GROUPED = re.compile(r"^([1-9]\d{0,2}(?:_\d{3})+)(?:([.,])(\d+))?$")


def _shape(raw: str) -> tuple[str, str | None]:
    """What the separators of a number say, and by which sign: ``plain`` (none), ``decimal``, ``thousands`` (a
    whole number grouped by the sign), ``either`` (one sign before exactly three digits: ``1.000``), ``bad``.

    Spaces and apostrophes only group thousands: they must stand between groups of three (``1 000``,
    ``1'000,5``), and then a comma or point after them is the decimal sign (``1 5`` is not a number). With both
    signs the last is the decimal one, and the part before it must be grouped in thousands by the other
    (``1.000,5``; ``1.0,5`` is not a number). One sign twice or more, grouped, can only group thousands
    (``1.234.567``). One sign once is a decimal one unless it stands before exactly three digits after one to
    three that do not start with 0: ``0,500`` and ``12,50`` are decimals, ``1.000`` and ``1,012`` read
    either way. A sign before the number changes none of this."""
    raw = _SIGN.sub("", raw)
    if _GROUP_MARKS.search(raw):
        match = _MARK_GROUPED.match(_GROUP_MARKS.sub("_", raw))
        if not match:
            return "bad", None
        return ("decimal", match.group(2)) if match.group(2) else ("plain", None)
    if "," in raw and "." in raw:
        sign = "," if raw.rfind(",") > raw.rfind(".") else "."
        whole, _, fraction = raw.rpartition(sign)
        grouped = _GROUPED["." if sign == "," else ","].match(whole)
        return ("decimal", sign) if grouped and fraction.isdigit() else ("bad", None)
    sign = "," if "," in raw else "." if "." in raw else None
    if sign is None:
        return "plain", None
    if _GROUPED[sign].match(raw):
        return ("either" if raw.count(sign) == 1 else "thousands"), sign
    return ("decimal", sign) if raw.count(sign) == 1 else ("bad", None)


def decimal_shown(number: str) -> str | None:
    """Which decimal sign a written number shows: DECIMAL_COMMA (``0,5``, ``1.000,5``, ``1.234.567``),
    DECIMAL_POINT, AMBIGUOUS (``1.000``), or None (no separator, or not a number)."""
    shape, sign = _shape(number.strip())
    if shape == "either":
        return AMBIGUOUS
    if shape in ("decimal", "thousands"):
        comma_is_decimal = (sign == ",") == (shape == "decimal")
        return DECIMAL_COMMA if comma_is_decimal else DECIMAL_POINT
    return None


def parse_number(text: str, number_format: str | None = None) -> tuple[float | None, str | None]:
    """A number written by a person, in either decimal convention; (None, why) when it cannot be read, or when it
    could mean two things and ``number_format`` (the column's, from the mapping) does not say which."""
    text = text.strip()  # quoted in the messages without the space that stood before its unit ("1.000 g")
    if not text:
        return None, "empty"
    shape, sign = _shape(text)
    raw = _GROUP_MARKS.sub("", text)
    if shape == "bad":
        return None, f"'{text}' is not a number"
    if shape == "either":
        if number_format not in _DECIMAL_SIGN:
            word = "comma" if sign == "," else "point"
            return None, f"'{text}' could be read with a thousands separator or a decimal {word}"
        shape = "decimal" if _DECIMAL_SIGN[number_format] == sign else "thousands"
    if shape == "thousands":
        raw = raw.replace(sign, "")
    elif shape == "decimal":
        raw = raw.replace("." if sign == "," else ",", "").replace(sign, ".")
    try:
        return float(raw), None
    except ValueError:
        return None, f"'{text}' is not a number"


def quantity_text(value: Any) -> tuple[str, str | None] | None:
    """The number and the unit as a text cell writes them ("1.000", "g"); None for anything else."""
    if not isinstance(value, str):
        return None
    match = _quantity_match(value)
    return (match.group(1).strip(), match.group(2)) if match else None


def number_text(value: Any) -> tuple[str, None] | None:
    """The number a text cell of a supplier value's column writes ("-2.500"), in the form of :func:`quantity_text`:
    such a cell is one number, its unit stands in a column of its own. None for anything else."""
    text = clean_text(value) if isinstance(value, str) else None
    return (text, None) if text and parse_number(text, DECIMAL_COMMA)[0] is not None else None


#: A figure with a currency before it, or a currency or unit after it: "€ 1.234,50", "-12 EUR", "500 Stück".
_FIGURE = re.compile(r"^((?:[A-Z]{3}|[^\w\s+-])\s?)?([+-]?\d[\d.,'\s]*)([^\d\s][^\d]{0,15})?$")


def figure_text(value: Any) -> tuple[str, str | None] | None:
    """The number and the currency or unit a cell of a sales column writes, in the form of :func:`quantity_text`;
    None for anything else."""
    text = clean_text(value) if isinstance(value, str) else None
    match = _FIGURE.match(text) if text else None
    if not match or parse_number(match.group(2), DECIMAL_COMMA)[0] is None:
        return None
    return match.group(2).strip(), (match.group(1) or match.group(3) or "").strip() or None


@dataclass(frozen=True)
class Quantity:
    value: float | None
    problem: str | None = None
    converted: str | None = None
    #: The unit the value is in: the kind's base unit, or a count's own unit.
    unit: str | None = None


def _read(value: Any, column_unit: str | None, number_format: str | None = None
          ) -> tuple[float | None, str | None, str | None]:
    """A cell's number and unit, or the problem: a number in the column's unit, or text with its own unit."""
    if isinstance(value, bool):
        return None, None, f"'{value}' is not a quantity"
    if isinstance(value, int | float):
        return float(value), column_unit, None
    text = str(value).strip()
    match = _quantity_match(text)
    if not match:
        return None, None, f"could not read '{text}' as one quantity"
    number, why = parse_number(match.group(1), number_format)
    if number is None:
        return None, None, why
    return number, match.group(2) or column_unit, None


def count_unit(unit: str) -> tuple[str | None, str | None]:
    """A count's unit as it is kept (whitespace and Unicode composition made plain, case as written), or the
    problem with it."""
    name = _SPACE.sub(" ", unicodedata.normalize("NFC", unit)).strip()
    other = unit_kind(name)
    if other:
        return None, f"'{name}' is a unit of {other}, not a count"
    if not name:
        return None, "no unit: name what is counted in the column mapping or in the cell"
    if len(name) > MAX_COUNT_UNIT:
        return None, f"'{name[:MAX_COUNT_UNIT]}…' is too long for a unit"
    return name, None


def parse_quantity(value: Any, kind: str, column_unit: str | None, number_format: str | None = None) -> Quantity:
    """A mass, volume, area, length or count from a cell: a number in the column's unit, or text with its own
    unit."""
    number, unit, problem = _read(value, column_unit, number_format)
    if number is None:
        return Quantity(None, problem)
    if not unit:
        return Quantity(None, "no unit: name it in the column mapping or in the cell")
    if kind == "count":
        name, problem = count_unit(unit)
        if name is None:
            return Quantity(None, problem)
        if number < 0:
            return Quantity(None, f"a negative count ({number:g} {name})")
        return Quantity(float(canonical_number(number)), None, None, name)
    base = BASE[kind]
    units = UNITS[kind]
    key = unit_key(unit)
    if key not in units:
        other = unit_kind(key)
        if other and other != kind:
            return Quantity(None, f"'{unit}' is a unit of {other}, not of {kind}")
        return Quantity(None, f"'{unit}' is not a unit PrismLCA knows for {kind}")
    if number < 0:
        return Quantity(None, f"a negative {kind} ({number:g} {unit})")
    result = canonical_number(number * units[key])
    note = None if key == base else f"{canonical_number(number)} {unit} → {result} {base}"
    return Quantity(float(result), None, note, base)


def parse_content(value: Any, number_format: str | None = None, row_unit: str | None = None
                  ) -> tuple[str | None, Quantity]:
    """A content as a label declares it, and the field it feeds: a mass the net mass, a volume the volume, an area
    or a length its own field, anything else counted (``20 Wl``, ``10 St``) the count. Each cell names its unit, or
    its row does in a column of its own (``row_unit``); a bare number alone says nothing about its kind."""
    if not row_unit and isinstance(value, int | float) and not isinstance(value, bool):
        return None, Quantity(None, f"'{canonical_number(value)}' has no unit: a content names its unit in each cell")
    number, unit, problem = _read(value, row_unit, number_format)
    if number is None:
        return None, Quantity(None, problem)
    if not unit:
        return None, Quantity(None, "no unit: a content names its unit in each cell")
    kind = unit_kind(unit) or "count"
    return CONTENT_TARGET[kind], parse_quantity(value, kind, row_unit, number_format)


@dataclass(frozen=True)
class UnitCell:
    """One row's cell in a column that holds the units."""
    #: The unit it names, a measured one in the spelling the mapping offers; None when it names none.
    unit: str | None
    #: The cell's text; None when it is empty.
    text: str | None = None
    #: Why it names no unit.
    problem: str | None = None


def unit_cell(value: Any, label: str, unevaluated: bool = False) -> UnitCell:
    """A cell of the unit column ``label``: one word, as after a number in one cell, or a trade code."""
    if unevaluated:
        return UnitCell(None, None, f"the unit in '{label}' is a formula without a stored result")
    text = clean_text(value)
    if text is None:
        return UnitCell(None, None, f"no unit in '{label}'")
    match = _UNIT.match(text)
    word = match.group(1) if match else None
    if word is None or (word.endswith("2") and not unit_kind(word)):
        return UnitCell(None, text, f"'{text}' in '{label}' is not a unit")
    return UnitCell(TRADE_CODES.get(word.upper()) or unit_symbol(word), text)


def _same_unit(a: str, b: str) -> bool:
    return unit_kind(a) == unit_kind(b) and unit_symbol(a).casefold() == unit_symbol(b).casefold()


def _unit_problem(value: Any, cell: UnitCell) -> str | None:
    """Why a quantity cell cannot be read beside its row's unit cell: a bare number without a unit there, or a cell
    whose own unit is another one — which of the two is right is not ours to guess. A cell with its own unit needs
    none beside it."""
    written = quantity_text(value)
    own = written[1] if written else None
    if own:
        if cell.text is None or (cell.unit and _same_unit(own, cell.unit)):
            return None
        return f"'{clean_text(value)}' names another unit than its unit column, '{cell.text}'"
    bare = written is not None or (isinstance(value, int | float) and not isinstance(value, bool))
    return cell.problem if bare else None


def unit_columns(columns: dict[str, dict]) -> set[str]:
    """The columns of a mapping that hold the units of a quantity column, and so are no field themselves."""
    return {spec["unit_column"] for spec in columns.values() if spec.get("unit_column")}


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
    #: The quantity a ``content`` cell declared, whether or not a column of its own kind won over it: the
    #: ``content`` part of the key.
    content: dict | None = None
    #: The supplier columns' cells (value, unit, per, source, boundary), None when the mapping maps none.
    supplier: dict | None = None
    #: The photo column's cell, None when it is empty or the mapping maps none.
    photo: str | None = None


def normalize(values: dict[str, Any], unevaluated: frozenset[str], columns: dict[str, dict]) -> Normalized:
    """One record through the mapping. ``columns`` is the mapping's column part: label → {field, unit? or
    unit_column?, level?, path_order?, number_format?}; a column the mapping does not name is kept as an extra field.

    A ``content`` cell fills the field of its kind only where no column mapped to that field gave a value:
    a column that names the net mass says more than one that mixes kinds. A cell that delivered text the import
    could not read keeps that text under :data:`UNREAD`, never as the field's value."""
    fields: dict[str, Any] = {}
    provenance: dict[str, Any] = {}
    warnings: list[tuple[str, str]] = []
    categories: list[tuple[int, Any]] = []
    category_columns: list[str] = []
    extra: dict[str, Any] = {}
    declared: dict[str, tuple[dict, dict]] = {}
    supplier: dict[str, Any] | None = None
    holds_units = unit_columns(columns)

    for label in sorted((set(values) | set(unevaluated) | set(columns)) - holds_units):
        spec = columns.get(label) or {"field": EXTRA}
        field = spec.get("field", EXTRA)
        if field in (IGNORE, PHOTO):
            continue
        if field in CONFIDENTIAL:  # read by confidential.py, so that nothing here can pass it on
            continue
        value = values.get(label)
        source = spec.get("unit_column")
        beside = unit_cell(values.get(source), source, source in unevaluated) if source else None
        if field in SUPPLIER:
            supplier = supplier if supplier is not None else {}
            if label not in unevaluated:
                supplier[SUPPLIER[field]] = _supplier_cell(field, value, spec.get("number_format"))
            continue
        if label in unevaluated:
            key = f"extra.{label}" if field == EXTRA else field
            provenance[key] = {"column": label, "missing": True, "problem": "formula without a stored result"}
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
        if field == CONTENT:
            _declared_content(label, value, spec.get("number_format"), beside, source, declared, provenance,
                              warnings)
            continue
        if value is None:
            provenance[field] = {"column": label, "missing": True}
            continue
        kind = field_kind(field)
        if kind:
            problem = _unit_problem(value, beside) if beside else None
            unit = beside.unit if beside else spec.get("unit")
            quantity = Quantity(None, problem) if problem else parse_quantity(value, kind, unit, spec.get("number_format"))
            entry = _cell_entry(label, value, spec.get("number_format"), quantity, beside, source)
            if quantity.value is None:
                if spec.get("unit"):  # what a bare number in the cell would have meant
                    entry["unit"] = spec["unit"]
                warnings.append((field, f"{label}: {quantity.problem}"))
            else:
                fields[field] = {"value": quantity.value, "unit": quantity.unit}
            provenance[field] = entry
            continue
        text = clean_text(value)
        if text is not None:
            fields[field] = text
            provenance[field] = {"column": label}

    for target, (quantity, entry) in declared.items():
        if target not in fields:
            fields[target] = quantity
            rejected = provenance.get(target) or {}
            if rejected.get("missing") and (rejected.get("from") or rejected.get("problem")):
                provenance[f"{UNREAD}.{target}"] = rejected
            provenance[target] = entry
        elif fields[target] != quantity:
            other = provenance[target]
            warnings.append((target, f"{entry['column']} says {entry['from']}, {other['column']} says "
                                     f"{other['from']}: the value of {other['column']} is used"))
    content = next((quantity for quantity, _ in declared.values()), None)
    if category_columns:
        levels = category_levels(categories, split=len(category_columns) == 1)
        if levels:
            fields["category_hints"] = levels
            provenance["category_hints"] = {"columns": sorted(category_columns)}
        else:
            provenance["category_hints"] = {"columns": sorted(category_columns), "missing": True}
    if extra:
        fields["extra"] = extra
    unread = _unread(provenance)
    if unread:
        fields[UNREAD] = unread
    return Normalized(fields, provenance, warnings, content, supplier, _photo(values, unevaluated, columns))


def _photo(values: dict[str, Any], unevaluated: frozenset[str], columns: dict[str, dict]) -> str | None:
    """The cell of the photo column, as text; None when it is empty, a formula without a result, or not mapped."""
    label = next((label for label, spec in columns.items() if spec.get("field") == PHOTO), None)
    return None if label is None or label in unevaluated else clean_text(values.get(label))


def _supplier_cell(field: str, value: Any, number_format: str | None) -> Any:
    """A supplier cell as references.py takes it: the value a number (None when the cell is empty, its text when it
    cannot be read), the rest text."""
    if field != SUPPLIER_VALUE:
        return clean_text(value)
    if isinstance(value, bool):
        return None
    if isinstance(value, int | float):
        return float(value)
    text = clean_text(value)
    if text is None:
        return None
    number, _why = parse_number(text, number_format)
    return number if number is not None else text


def _unread(provenance: dict) -> dict[str, str]:
    """The text of each delivered cell the import could not read, by field, with the unit the mapping gives its
    column or its row's unit cell names: a new unit makes the same text mean something else."""
    out = {}
    for key, entry in provenance.items():
        if entry.get("missing") and entry.get("from"):
            unit = f" (column unit {entry['unit']})" if entry.get("unit") else ""
            out[key.removeprefix(f"{UNREAD}.")] = entry["from"] + unit
    return out


def _cell_entry(label: str, value: Any, number_format: str | None, quantity: Quantity, beside: UnitCell | None,
                source: str | None) -> dict[str, Any]:
    """The provenance of one quantity cell. A number read with the unit beside it is quoted with that unit
    ("250 ml"); one that could not be read keeps both cells apart. Either way the unit column is named."""
    entry: dict[str, Any] = {"column": label, "from": clean_text(value)} | _read_with(value, number_format)
    if quantity.value is None:
        entry.update(missing=True, problem=quantity.problem)
        if beside and beside.text:
            entry.update(unit=beside.unit or beside.text, unit_column=source)
        return entry
    written = quantity_text(value)
    if beside and beside.unit and not (written and written[1]):
        entry.update({"from": f"{entry['from']} {beside.unit}", "unit_column": source})
    if quantity.converted:
        entry["converted"] = quantity.converted
    return entry


def _declared_content(label: str, value: Any, number_format: str | None, beside: UnitCell | None, source: str | None,
                      declared: dict, provenance: dict, warnings: list) -> None:
    """One cell of a ``content`` column: the quantity it declares, kept for the field of its kind."""
    if value is None:
        provenance[CONTENT] = {"column": label, "missing": True}
        return
    problem = _unit_problem(value, beside) if beside else None
    target, quantity = (None, Quantity(None, problem)) if problem else \
        parse_content(value, number_format, beside.unit if beside else None)
    entry = _cell_entry(label, value, number_format, quantity, beside, source)
    if target is None or quantity.value is None:
        provenance[CONTENT] = entry
        warnings.append((CONTENT, f"{label}: {quantity.problem}"))
        return
    declared[target] = ({"value": quantity.value, "unit": quantity.unit}, entry)


def _read_with(value: Any, number_format: str | None) -> dict:
    """For the provenance of a cell that reads two ways (``1.000 g``): the number format it was read with."""
    written = quantity_text(value)
    ambiguous = number_format and written and decimal_shown(written[0]) == AMBIGUOUS
    return {"number_format": number_format} if ambiguous else {}


def content_hash(fields: dict) -> str:
    """sha256 over the normalised fields, keys sorted: the product's identity of *content*."""
    blob = json.dumps(fields, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def external_key(fields: dict, key_fields: list[str], content: dict | None = None) -> str | None:
    """The product's key from its fields (``extra.<label>`` names an extra field); None when a part is
    missing — a product without its key cannot be recognised again and is not imported.

    One part is the value as it is (the article number a person searches for). Several are joined with
    " | ", a bar or backslash inside a part escaped, so that no two different sets of parts make the same
    key; a quantity takes its normalised value exactly as stored, not rounded for display. ``content`` is the
    quantity the content cell declared (:attr:`Normalized.content`), not one another column gave."""
    parts = []
    for name in key_fields:
        if name.startswith("extra."):
            value = (fields.get("extra") or {}).get(name[6:])
        elif name == CONTENT:
            value = content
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
    """Field by field what changed between two normalised records — extra fields and unread cells one by one."""
    def flat(record: dict) -> dict:
        out = {k: v for k, v in record.items() if k not in (EXTRA, UNREAD)}
        for group in (EXTRA, UNREAD):
            for label, value in (record.get(group) or {}).items():
                out[f"{group}.{label}"] = value
        return out

    a, b = flat(before), flat(after)
    return [
        {"field": key, "before": a.get(key), "after": b.get(key)}
        for key in sorted(set(a) | set(b))
        if a.get(key) != b.get(key)
    ]
