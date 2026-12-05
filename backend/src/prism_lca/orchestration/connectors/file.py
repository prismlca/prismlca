"""The file adapter: an Excel workbook or a CSV file, read as one full snapshot of the product list.

Workbooks go through the hardened reader (``engine/workbooks.py``): stored cell values, no formula is ever
calculated. A formula that no application evaluated has no stored value, so the workbook is read a second
time for its formulas, in step with the first, and such a cell is reported instead of read as empty.

CSV files arrive in whatever a spreadsheet application wrote: UTF-8 with or without a byte-order mark, or
Windows-1252 from an older Excel; separated by semicolons (a German Excel), commas, tabs or bars.

The first row names the columns. A record's keys are those names, made unique: an empty header becomes
"Column C", a repeated one carries its column letter.
"""
from __future__ import annotations

import csv
import hashlib
import io
import zipfile
from datetime import date, datetime, time
from typing import Any

from openpyxl.utils import get_column_letter
from openpyxl.utils.exceptions import InvalidFileException

from prism_lca.engine import workbooks
from prism_lca.errors import PrismError
from prism_lca.orchestration.connectors.base import Column, Page, SchemaSample, SourceRecord

#: What one list may hold. Far above the thousand products the mode is built for, far below what would
#: make a single import a memory problem.
MAX_FILE_BYTES = 64 * 2**20
MAX_RECORDS = 20_000
MAX_COLUMNS = 200
MAX_CELL_CHARS = 20_000

_EXCEL = (".xlsx", ".xlsm")
_TEXT = (".csv", ".tsv", ".txt")


def _unreadable(hint: str) -> PrismError:
    return PrismError("This file is not a product list PrismLCA can read.", code="list_unreadable", hint=hint)


def _plain(value: Any) -> Any:
    """A cell value as JSON can hold it: text stripped of surrounding space, dates as ISO text."""
    if value is None:
        return None
    if isinstance(value, str):
        text = value.strip()
        if len(text) > MAX_CELL_CHARS:
            text = text[:MAX_CELL_CHARS]
        return text or None
    if isinstance(value, bool | int | float):
        return value
    if isinstance(value, datetime | date | time):
        return value.isoformat()
    return str(value).strip() or None


def _keys(header: tuple) -> list[str]:
    """Unique column labels from a header row (see the module docstring)."""
    texts = [str(h).strip() if h is not None else "" for h in header]
    seen: dict[str, int] = {}
    for text in texts:
        if text:
            seen[text.casefold()] = seen.get(text.casefold(), 0) + 1
    keys = []
    for index, text in enumerate(texts):
        letter = get_column_letter(index + 1)
        if not text:
            keys.append(f"Column {letter}")
        elif seen[text.casefold()] > 1:
            keys.append(f"{text} ({letter})")
        else:
            keys.append(text)
    return keys


def _width(header: tuple) -> int:
    width = 0
    for index, cell in enumerate(header):
        if cell is not None and str(cell).strip():
            width = index + 1
    return width


def _decode(content: bytes) -> str:
    try:
        return content.decode("utf-8-sig")
    except UnicodeDecodeError:
        return content.decode("cp1252", errors="replace")


def _delimiter(sample: str) -> str:
    try:
        return csv.Sniffer().sniff(sample, delimiters=";,\t|").delimiter
    except csv.Error:
        first = sample.splitlines()[0] if sample else ""
        return max(";,\t|", key=first.count)


class FileConnector:
    adapter = "file"
    full_snapshot = True

    def __init__(self, filename: str, content: bytes, sheet: str | None = None) -> None:
        if len(content) > MAX_FILE_BYTES:
            raise workbooks.too_large(
                f"This file is larger than {MAX_FILE_BYTES // 2**20} MB.",
                hint=f"PrismLCA reads up to {MAX_RECORDS:,} products from one list; split larger lists.",
            )
        if not content:
            raise _unreadable("The file is empty.")
        self.filename = filename
        self.sha256 = hashlib.sha256(content).hexdigest()
        lower = filename.lower()
        is_zip = content[:2] == b"PK"
        if lower.endswith(_EXCEL) or (is_zip and not lower.endswith(_TEXT)):
            self.kind = "xlsx"
            self.sheets, self.sheet, self.columns, self.records = self._read_workbook(content, sheet)
        elif lower.endswith(_TEXT) or not is_zip:
            self.kind = "csv"
            self.sheets, self.sheet = [], None
            self.columns, self.records = self._read_text(content)
        else:  # pragma: no cover — the two branches above cover every case
            raise _unreadable("Choose an .xlsx or .csv file.")

    # -- the contract ------------------------------------------------------------------------------
    def identity(self) -> dict:
        return {"file": self.filename, "sha256": self.sha256, "kind": self.kind, "sheet": self.sheet}

    def detect_schema(self, examples: int = 5) -> SchemaSample:
        out = []
        for key, position in self.columns:
            seen: list[str] = []
            for record in self.records:
                value = record.values.get(key)
                if value is None:
                    continue
                text = str(value)
                seen.append(text if len(text) <= 80 else text[:79] + "…")
                if len(seen) >= examples:
                    break
            out.append(Column(key=key, position=position, examples=seen))
        return SchemaSample(columns=out, sheets=self.sheets, sheet=self.sheet, records=len(self.records))

    def read(self, cursor: str | None = None, page_size: int = 1000) -> Page:
        start = int(cursor or 0)
        end = start + max(1, page_size)
        return Page(self.records[start:end], str(end) if end < len(self.records) else None)

    def removed_keys(self) -> list[str]:
        return []

    # -- readers -----------------------------------------------------------------------------------
    @staticmethod
    def _check_size(width: int, rows: int) -> None:
        if width > MAX_COLUMNS:
            raise workbooks.too_large(
                f"The first row names more than {MAX_COLUMNS} columns.",
                hint="Remove the columns the products do not need, or split the list.",
            )
        if rows > MAX_RECORDS:
            raise workbooks.too_large(
                f"This list holds more than {MAX_RECORDS:,} products.",
                hint="Split it into several lists, for example one per category.",
            )

    def _read_workbook(self, content: bytes, sheet: str | None):
        try:
            values_wb = workbooks.open_untrusted(content)
            formulas_wb = workbooks.open_untrusted(content, formulas=True)
        except PrismError:
            raise
        except (zipfile.BadZipFile, InvalidFileException, KeyError, OSError, ValueError) as exc:
            raise _unreadable("Choose an .xlsx file saved by a spreadsheet application, or a .csv file.") from exc
        try:
            names = list(values_wb.sheetnames)
            if not names:
                raise _unreadable("The workbook has no sheets.")
            if sheet is not None and sheet not in names:
                raise PrismError(
                    f"The workbook has no sheet named '{sheet}'.",
                    code="list_sheet_missing",
                    hint=f"Choose one of: {', '.join(names)}.",
                )
            chosen = sheet or names[0]
            ws, fws = values_wb[chosen], formulas_wb[chosen]
            header = workbooks.header(ws)
            if header is None or not _width(header):
                raise _unreadable(f"The sheet '{chosen}' has no column names in its first row.")
            width = _width(header)
            self._check_size(width, 0)
            keys = _keys(header[:width])
            columns = [(k, get_column_letter(i + 1)) for i, k in enumerate(keys)]
            records: list[SourceRecord] = []
            for number, (row, frow) in enumerate(
                zip(workbooks.rows(ws, width), workbooks.rows(fws, width), strict=False), start=2
            ):
                values: dict[str, Any] = {}
                unevaluated = set()
                for index, key in enumerate(keys):
                    value = _plain(row[index] if index < len(row) else None)
                    if value is not None:
                        values[key] = value
                        continue
                    formula = frow[index] if index < len(frow) else None
                    if isinstance(formula, str) and formula.startswith("="):
                        unevaluated.add(key)
                if not values and not unevaluated:
                    continue
                records.append(SourceRecord(number, values, frozenset(unevaluated)))
                self._check_size(width, len(records))
            return names, chosen, columns, records
        finally:
            values_wb.close()
            formulas_wb.close()

    def _read_text(self, content: bytes):
        text = _decode(content)
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=_delimiter(text[:65536]))
        try:
            header = next(reader, None)
            if header is None or not _width(tuple(header)):
                raise _unreadable("The first line of the file names no columns.")
            width = _width(tuple(header))
            self._check_size(width, 0)
            keys = _keys(tuple(header[:width]))
            columns = [(k, get_column_letter(i + 1)) for i, k in enumerate(keys)]
            records: list[SourceRecord] = []
            for number, row in enumerate(reader, start=2):
                values = {}
                for index, key in enumerate(keys):
                    value = _plain(row[index] if index < len(row) else None)
                    if value is not None:
                        values[key] = value
                if values:
                    records.append(SourceRecord(number, values))
                    self._check_size(width, len(records))
        except csv.Error as exc:
            raise _unreadable(f"The file could not be read as CSV ({exc}).") from exc
        return columns, records
