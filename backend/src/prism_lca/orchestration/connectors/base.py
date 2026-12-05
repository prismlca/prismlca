"""The connector contract: what any source of product records delivers, whatever it is.

A file delivers the whole list every time; a shop or PIM interface, later, delivers pages and changes. The
contract covers both, so the import above it (``importer.py``) never learns which one it is reading:

- an **identity** of what was read (file name and hash, or a cursor), kept with every import;
- a **schema sample** — the columns with example values — from which the mapping is proposed;
- **paged reading** of records, each keyed by its column labels, never by position;
- whether a delivery is a **full snapshot** (a record absent from it is no longer delivered) or a stream
  of changes, and for the latter the external keys it reports **removed**.

Column labels are the record's keys, so a list whose columns were reordered maps the same way.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Protocol


@dataclass(frozen=True)
class Column:
    #: The label records use for this column: the header text, made unique within the sheet.
    key: str
    #: Where it stands in the sheet ("C"), for messages a person can find again.
    position: str
    examples: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class SchemaSample:
    columns: list[Column]
    #: Sheets a workbook holds, for the choice; empty for a source that has no sheets.
    sheets: list[str]
    sheet: str | None
    records: int


@dataclass(frozen=True)
class SourceRecord:
    #: Where the record stands in the source (the row number of a sheet), for messages.
    position: int
    #: Column label → the value as stored (text, number, ISO date). Empty cells are absent.
    values: dict[str, Any]
    #: Labels of cells that hold a formula no application evaluated: their stored value is empty, and
    #: reading it as "not delivered" would be wrong.
    unevaluated: frozenset[str] = frozenset()


@dataclass(frozen=True)
class Page:
    records: list[SourceRecord]
    #: Where the next page starts; None after the last one.
    next_cursor: str | None


class Connector(Protocol):
    adapter: str
    #: True when every delivery is the whole list: a key missing from it is "no longer delivered" (never
    #: "delete the model").
    full_snapshot: bool

    def identity(self) -> dict: ...

    def detect_schema(self, examples: int = 5) -> SchemaSample: ...

    def read(self, cursor: str | None = None, page_size: int = 1000) -> Page: ...

    def removed_keys(self) -> list[str]:
        """External keys the source reported removed since the last read; a full snapshot reports none."""
        ...
