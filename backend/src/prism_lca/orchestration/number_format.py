"""Which sign is the decimal one in a column of numbers (a quantity, or the supplier value): what its cells show, what the mapping proposes, and the
refusal of a mapping that leaves it open.

``1.000 g`` is a thousand grams in one list and one gram in another, and nothing about the computer or the
person importing tells which: the way of writing belongs to the file, often to one column of it (a German
retailer's list can write its pack volumes with a decimal point). So each such column is read from its own
cells. A cell that shows its decimal sign (``0,5``, ``1.000,5``, ``1.234.567``) settles the column when no cell
shows the other one; then ``1.000`` is read accordingly. When the cells cannot tell — none shows a sign, both
signs appear, or the column contradicts the answer its last delivery was read with — the person answers in the
column mapping before anything is imported, and :func:`settle` refuses a mapping without that answer, so no path
into the importer reads such a column by guessing.
"""
from __future__ import annotations

from collections.abc import Iterable
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration.connectors.base import SourceRecord
from prism_lca.orchestration.normalize import (
    AMBIGUOUS,
    CONTENT,
    DECIMAL_COMMA,
    DECIMAL_POINT,
    QUANTITY_FIELDS,
    SALES,
    SUPPLIER_VALUE,
    canonical_number,
    decimal_shown,
    figure_text,
    number_text,
    parse_number,
    quantity_text,
)

#: How many cells the facts quote for each sign shown, and how many ambiguous ones with both readings.
SHOWN_EXAMPLES, AMBIGUOUS_EXAMPLES = 3, 5
_WORDS = {DECIMAL_COMMA: "a decimal comma", DECIMAL_POINT: "a decimal point"}
#: The mapping key that says which upload a column's number format was chosen for: the file's hash.
UPLOAD_KEY = "number_format_upload"


def reads_numbers(field: str | None) -> bool:
    """Whether a column mapped to this field is read as numbers: the quantities, the declared content, the
    supplier value and the sales figures."""
    return field in QUANTITY_FIELDS or field in (CONTENT, SUPPLIER_VALUE, *SALES)


def column_numbers(values: Iterable[Any], field: str | None = None) -> dict:
    """What a column's text cells show about their decimal sign, over all of them: ``shows`` (the signs shown,
    in a fixed order: one settles the column, two contradict each other), ``examples`` (cells as written, per
    sign), ``ambiguous`` (how many cells read either way) and ``readings`` (some of those, with the number each
    sign makes of them and the cell's unit). A number from a workbook's numeric cell shows nothing.
    ``field`` is what the column is mapped to: only cells that field can read count, for the supplier value a number
    alone (negative ones too), for a sales figure one with or without a currency, for any other field a number with or without its unit."""
    read = number_text if field == SUPPLIER_VALUE else figure_text if field in SALES else quantity_text
    examples: dict[str, list[str]] = {DECIMAL_COMMA: [], DECIMAL_POINT: []}
    readings: list[dict] = []
    ambiguous = 0
    for value in values:
        written = read(value)
        if written is None:
            continue
        number, unit = written
        shown = decimal_shown(number)
        if shown == AMBIGUOUS:
            ambiguous += 1
            if len(readings) < AMBIGUOUS_EXAMPLES:
                readings.append({
                    "text": value.strip(),
                    "unit": unit,
                    **{fmt: canonical_number(parse_number(number, fmt)[0]) for fmt in _WORDS},
                })
        elif shown in examples:
            if len(examples[shown]) < SHOWN_EXAMPLES:
                examples[shown].append(value.strip())
    shows = [fmt for fmt in (DECIMAL_COMMA, DECIMAL_POINT) if examples[fmt]]
    return {"shows": shows, "examples": examples, "ambiguous": ambiguous, "readings": readings}


def propose(numbers: dict, previous: str | None) -> tuple[str | None, str | None]:
    """The number format to propose for a column of numbers, and why: the previous delivery's answer while the
    cells do not contradict it (``previous``); none when they do (``changed``: asked again); the one sign the
    cells show, where some cell reads either way and so needs it (``data``); else none. Other columns are never
    evidence for this one: they often come from other systems."""
    shows = numbers["shows"]
    if previous:
        return (previous, "previous") if shows in ([], [previous]) else (None, "changed")
    return (shows[0], "data") if len(shows) == 1 and numbers["ambiguous"] else (None, None)


def _decide(shows: list[str], last: str | None, answer: str | None, fresh: bool) -> str | None:
    """How a column's ambiguous cells are read, or None while that is open.

    An answer given for this very file counts whatever the cells show. One the cells contradict — or that a
    client sends unchanged from the last delivery while this file writes the other way — does not: it could be
    the stored mapping sent again without anyone looking. Where no cell shows a sign, an answer stands, given
    now or confirmed for an earlier delivery. Where the cells show one sign, they settle it, unless the last
    delivery was read the other way."""
    if fresh or (answer and not shows):
        return answer
    if len(shows) == 1 and last in (None, shows[0]) and answer in (None, shows[0]):
        return shows[0]
    return None


def _example(numbers: dict) -> str:
    reading = numbers["readings"][0]
    unit = f" {reading['unit']}" if reading["unit"] else ""
    return (f"'{reading['text']}' is {reading[DECIMAL_COMMA]}{unit} with a decimal comma and "
            f"{reading[DECIMAL_POINT]}{unit} with a decimal point")


def _why_open(label: str, numbers: dict, last: str | None, answer: str | None) -> str:
    shows = numbers["shows"]
    if len(shows) == 2:
        comma, point = numbers["examples"][DECIMAL_COMMA][0], numbers["examples"][DECIMAL_POINT][0]
        return f"'{label}' writes numbers both ways ('{comma}' and '{point}'), so {_example(numbers)}"
    if shows:
        written = numbers["examples"][shows[0]][0]
        said = last if last and last != shows[0] else answer
        if said == last:
            return (f"'{label}' was read with {_WORDS[said]} last time, but this file writes '{written}', "
                    f"so {_example(numbers)}")
        return f"the mapping reads '{label}' with {_WORDS[said]}, but the file writes '{written}', so {_example(numbers)}"
    return f"in '{label}', {_example(numbers)}"


def settle(records: Iterable[SourceRecord], mapping: dict, previous: dict | None, upload_id: str) -> dict:
    """The mapping as the importer reads with it: every column of numbers that has ambiguous cells gets the number
    format they are read by (:func:`_decide`). ``previous`` is the mapping the source's last delivery was read
    with, counted only for the same sheet; an answer is *fresh* when the mapping says it was given for this upload
    (``number_format_upload``), which only the column mapping in the window does when the person chooses. A
    column left open is refused (``mapping_invalid``), all of them in one message, before anything is written.
    Columns without an ambiguous cell need nothing: none of their cells reads differently."""
    columns = mapping["columns"]
    labels = [label for label, spec in columns.items() if reads_numbers(spec["field"])]
    if not labels:
        return mapping
    cells: dict[str, list] = {label: [] for label in labels}
    for record in records:
        for label in labels:
            if label in record.values:
                cells[label].append(record.values[label])
    same_sheet = previous is not None and previous.get("sheet") == mapping.get("sheet")
    before = (previous.get("columns") or {}) if same_sheet else {}
    applied: dict[str, str] = {}
    unclear: dict[str, str] = {}
    for label in labels:
        numbers = column_numbers(cells[label], columns[label]["field"])
        if not numbers["ambiguous"]:
            continue
        spec = columns[label]
        answer = spec.get("number_format")
        last = (before.get(label) or {}).get("number_format")
        fmt = _decide(numbers["shows"], last, answer, answer is not None and spec.get(UPLOAD_KEY) == upload_id)
        if fmt is None:
            unclear[label] = _why_open(label, numbers, last, answer)
        else:
            applied[label] = fmt
    if unclear:
        names = ", ".join(f"'{label}'" for label in unclear)
        raise PrismError(
            "The number format is not clear: " + "; ".join(unclear.values()) + ".",
            code="mapping_invalid",
            hint=f"Choose the number format for {names} in the column mapping: 1.000,5 (decimal comma) or "
                 "1,000.5 (decimal point).",
        )
    return {**mapping, "columns": {
        label: {**spec, "number_format": applied[label]} if label in applied else
        {k: v for k, v in spec.items() if k != "number_format"}
        for label, spec in columns.items()
    }}
