"""What a product list delivers that no language model may see: a product's sales figures and the columns a person
marked private.

These values are business secrets, and a request to a provider hands on whatever it holds. So they are no product data:
they stand in a table of their own (``confidential_value``), never in a product's fields, raw cells, provenance, key or
hash. A briefing, a filter or a pre-check that reads the product cannot come across them, and new figures change no
product and make no model outdated. Whoever wants them asks this module, and only code that shows them to a person or
decides by them itself may: the import, the choice of pilots, the review sample, the product panel and the
assortment's footprint
(tests/test_orchestration_confidential.py holds the list).

**The latest value counts.** A delivery replaces what it has a column for. An empty or unreadable cell makes the value
unknown, never zero; a delivery without the column leaves the last values as they are.

**A column marked later.** Its values already stand in the product data of earlier deliveries, which a waiting task or
an update still reads. The import takes them out of every stored revision (:func:`withdraw`). A column that was an extra
field told the models nothing they were built on, so its product counts as unchanged (:func:`without`); one that fed a
real field did, and its product counts as changed. A task that waits starts its next attempt in a new chat, since the old one holds its
briefing. What a worker wrote down from the column before stays where it is.
"""
from __future__ import annotations

import json
import re
import sqlite3
import unicodedata
from collections.abc import Iterable
from typing import Any

from prism_lca.errors import PrismError
from prism_lca.orchestration import product_doubts, version_rows
from prism_lca.orchestration.normalize import (
    CONFIDENTIAL,
    CONTENT,
    PHOTO,
    PRIVATE,
    SALES,
    UNREAD,
    clean_text,
    content_hash,
    diff,
    external_key,
    figure_text,
    normalize,
    parse_number,
)

_COLUMN = "column:"
#: A currency as a header names it: "Umsatz (EUR)", "Revenue [€]".
_IN_HEADER = re.compile(r"[(\[]\s*([A-Z]{3}|\S)\s*[)\]]")


def labels(columns: dict[str, dict]) -> set[str]:
    """The columns a mapping keeps from every model."""
    return {label for label, spec in columns.items() if (spec or {}).get("field") in CONFIDENTIAL}


def items(columns: dict[str, dict], present: Iterable[str]) -> dict[str, str]:
    """What a delivery has a column for: item → the column's label. ``present`` is the file's columns: one the
    mapping names but the file lacks says nothing about its values."""
    here = set(present)
    return {SALES.get(columns[label]["field"]) or _COLUMN + label: label for label in labels(columns) if label in here}


def _currency(label: str) -> str | None:
    found = _IN_HEADER.search(label)
    text = found.group(1) if found else ""
    return text if len(text) == 3 or (text and unicodedata.category(text) == "Sc") else None


def read(columns: dict[str, dict], present: dict[str, str], values: dict[str, Any],
         unevaluated: frozenset[str]) -> tuple[dict[str, tuple[float | None, str | None]], list[tuple[str, str]]]:
    """A row's confidential cells: item → (number, text), None for an unknown one; with a problem per sales cell that
    could not be read. A sales figure's text is its currency or unit, a private cell's the cell itself."""
    out: dict[str, tuple[float | None, str | None]] = {}
    problems: list[tuple[str, str]] = []
    for item, label in present.items():
        spec, value = columns[label], values.get(label)
        out[item] = (None, None)
        if spec["field"] == PRIVATE:
            out[item] = (None, clean_text(value))
            continue
        if label in unevaluated:
            problems.append((spec["field"], f"'{label}' holds a formula no spreadsheet application has calculated"))
            continue
        if isinstance(value, int | float) and not isinstance(value, bool):
            out[item] = (float(value), _currency(label))
            continue
        text = clean_text(value)
        if text is None:
            continue
        written = figure_text(text)
        number, why = parse_number(written[0], spec.get("number_format")) if written else (None, f"'{text}' is not a number")
        if number is None:
            problems.append((spec["field"], f"{label}: {why}"))
        else:
            out[item] = (number, written[1] or _currency(label))
    return out, problems


# -- the table ----------------------------------------------------------------------------------------------
def stored(conn: sqlite3.Connection | None, source_id: str | None) -> dict[str, dict[str, tuple]]:
    """Every product of a source with its values: product id → item → (number, text)."""
    out: dict[str, dict[str, tuple]] = {}
    if conn is None or source_id is None:
        return out
    for r in conn.execute("SELECT c.* FROM confidential_value c JOIN product p ON p.id = c.product_id "
                          "WHERE p.source_id = ?", (source_id,)):
        out.setdefault(r["product_id"], {})[r["item"]] = (r["number"], r["text"])
    return out


def changes(before: dict[str, tuple], cells: dict[str, tuple]) -> bool:
    """Whether a row's sales figures differ from the ones kept."""
    return any(before.get(i, (None, None)) != cells[i] for i in SALES.values() if i in cells)


def write(conn: sqlite3.Connection, product_id: str, cells: dict[str, tuple], snapshot_id: str) -> None:
    for item, (number, text) in cells.items():
        if number is None and text is None:
            conn.execute("DELETE FROM confidential_value WHERE product_id = ? AND item = ?", (product_id, item))
        else:
            conn.execute("INSERT OR REPLACE INTO confidential_value (product_id, item, number, text, snapshot_id) "
                         "VALUES (?, ?, ?, ?, ?)", (product_id, item, number, text, snapshot_id))


def released(conn: sqlite3.Connection, source_id: str, columns: dict[str, dict], previous: dict | None) -> None:
    """Drop the values of columns the mapping no longer keeps as what they were: product data now, or left out."""
    now = {spec["field"] for spec in columns.values()}
    for label, was in ((previous or {}).get("columns") or {}).items():
        field = (was or {}).get("field")
        if label not in columns or field not in CONFIDENTIAL or columns[label]["field"] == field:
            continue
        if field in SALES and field in now:  # another column gives the figure
            continue
        conn.execute("DELETE FROM confidential_value WHERE item = ? AND product_id IN "
                     "(SELECT id FROM product WHERE source_id = ?)", (SALES.get(field) or _COLUMN + label, source_id))


def sales(conn: sqlite3.Connection, portfolio_id: str) -> dict[str, dict[str, dict]]:
    """The sales figures of a portfolio's products: product id → ``revenue`` / ``units`` → value and its currency or
    unit, and the ``snapshot`` it came with. A figure nobody delivered is absent. For code that decides by them, never
    for a text a model reads."""
    out: dict[str, dict[str, dict]] = {}
    for r in conn.execute(
            f"SELECT c.* FROM confidential_value c JOIN product p ON p.id = c.product_id WHERE p.portfolio_id = ? "
            f"AND c.number IS NOT NULL AND c.item IN ({','.join('?' * len(SALES))})", (portfolio_id, *SALES.values())):
        out.setdefault(r["product_id"], {})[r["item"]] = {"value": r["number"], "unit": r["text"],
                                                               "snapshot": r["snapshot_id"]}
    return out


def deliveries(conn: sqlite3.Connection, portfolio_id: str) -> list[dict]:
    """Each product list with the last delivery that had a column for the units sold and the last with one for the
    revenue: ``{source_id, label, units, revenue, unread}``, a delivery as ``{snapshot, file, column, at}`` or None.
    ``unread``: the rows the list's latest delivery could not import. A value that came with another delivery is an
    older one: its product was missing from the last, or its row was refused.

    A delivery imported before its columns were recorded is told by the values that came with it, and named by the
    column the list's mapping gives the figure."""
    found: dict[str, dict] = {}
    came: dict[str, set[str]] = {}
    for r in conn.execute("SELECT DISTINCT c.snapshot_id, c.item FROM confidential_value c JOIN product p ON "
                          "p.id = c.product_id WHERE p.portfolio_id = ? AND c.number IS NOT NULL", (portfolio_id,)):
        came.setdefault(r["snapshot_id"], set()).add(r["item"])
    for r in conn.execute(
            "SELECT s.id AS source_id, s.label, s.mapping, n.id, n.taken_at, n.origin, n.stats FROM source s JOIN source_snapshot n "
            "ON n.source_id = s.id WHERE s.portfolio_id = ? ORDER BY s.created_at, s.id, n.taken_at DESC, n.rowid DESC",
            (portfolio_id,)):
        stats = json.loads(r["stats"])
        d = found.setdefault(r["source_id"], {"source_id": r["source_id"], "label": r["label"], "units": None,
                                              "revenue": None, "unread": stats.get("invalid") or 0})
        columns = stats.get("sales_columns")
        if columns is None:
            named = {SALES.get((spec or {}).get("field")): label
                     for label, spec in (json.loads(r["mapping"]).get("columns") or {}).items()}
            columns = {item: named.get(item) or item for item in came.get(r["id"], ())}
        for item in SALES.values():
            if d[item] is None and (column := columns.get(item)):
                d[item] = {"snapshot": r["id"], "file": json.loads(r["origin"]).get("file") or "", "column": column,
                           "at": r["taken_at"]}
    return list(found.values())


def of_product(conn: sqlite3.Connection, product_id: str) -> dict:
    """One product's confidential values, for the product panel."""
    out: dict[str, Any] = {"columns": {}}
    for r in conn.execute("SELECT item, number, text FROM confidential_value WHERE product_id = ? ORDER BY item",
                          (product_id,)):
        if r["item"].startswith(_COLUMN):
            out["columns"][r["item"][len(_COLUMN):]] = r["text"]
        else:
            out[r["item"]] = {"value": r["number"], "unit": r["text"]}
    return out


#: Deleting a portfolio: before its products (portfolios.py).
DELETE_FIRST = ("DELETE FROM confidential_value WHERE product_id IN (SELECT id FROM product WHERE portfolio_id = ?)",)


# -- a column marked after it was product data ---------------------------------------------------------------
def newly(columns: dict[str, dict], previous: dict | None) -> set[str]:
    """The columns kept from every model now that the last delivery did not keep so."""
    return labels(columns) - labels((previous or {}).get("columns") or {}) if previous else set()


def carried(kept: dict, previous: dict | None, present: Iterable[str]) -> dict:
    """The mapping to store, with the columns the last one protected and this file lacks: when such a column is
    delivered again, it is still protected. So is the photo column: protecting it later has to reach its photos."""
    before = (previous or {}).get("columns") or {}
    photos = {label for label, spec in before.items() if spec.get("field") == PHOTO}
    gone = {label: before[label] for label in (labels(before) | photos) - set(present) - set(kept["columns"])}
    return {**kept, "columns": {**kept["columns"], **gone}}


def check_key(columns: dict[str, dict], previous: dict | None) -> None:
    """Refuses to protect a column that has identified the products: its values are their keys, which a worker is told
    and by which the next delivery finds them."""
    before = previous or {}
    for part in before.get("key") or []:
        for label in newly(columns, previous):
            was = (before.get("columns") or {}).get(label) or {}
            if part == f"extra.{label}" or part == was.get("field"):
                raise PrismError(
                    f"'{label}' identifies the products of this list, so it cannot be kept from the AI: a product's "
                    "key is part of what a worker is told.", code="mapping_invalid",
                    hint="Map it as before, or import the file as a new list with another key.")


def without(fields: dict, hidden: set[str]) -> dict:
    """The fields without the extra fields of these columns."""
    extra = {k: v for k, v in (fields.get("extra") or {}).items() if k not in hidden}
    out = {k: v for k, v in fields.items() if k != "extra"}
    return {**out, "extra": extra} if extra else out


def _cleared(fields: dict, provenance: dict, hidden: set[str], key: str) -> tuple[dict, dict]:
    """A stored revision's fields and provenance without anything read from these columns. A name read from one gives
    way to the product's ``key``: a product is listed by its name."""
    fields, kept = without(fields, hidden), {}
    unread = dict(fields.get(UNREAD) or {})
    for item, entry in provenance.items():
        entry = entry or {}
        sources = {entry.get("column"), entry.get("unit_column"), *(entry.get("columns") or [])}
        # An unread quantity of an older import quotes a unit cell without naming its column: it could be any of these.
        unnamed = entry.get("missing") and entry.get("unit") and not entry.get("unit_column")
        if not sources & hidden and not unnamed:
            kept[item] = entry
            continue
        field = item.removeprefix(f"{UNREAD}.")
        if item != field or entry.get("missing"):
            unread.pop(field, None)
        if item == field and fields.pop(field, None) is not None and field == "name":
            fields["name"] = key
    fields.pop(UNREAD, None)
    return {**fields, UNREAD: unread} if unread else fields, kept


def _parts(key: str) -> list[str]:
    """The parts of a stored product key, as :func:`external_key` joined and escaped them."""
    return [re.sub(r"\\(.)", r"\1", p) for p in key.split(" | ")]


def _identifies(row: sqlite3.Row, previous: dict) -> bool:
    """Whether the last delivery's mapping makes this product's stored key. The quantity a content cell declared is
    not kept with the product (another column may have given the field), so it is read from the raw cells again."""
    key = previous.get("key") or []
    content = normalize(json.loads(row["raw"]), frozenset(), previous["columns"]).content if CONTENT in key else None
    return external_key(json.loads(row["normalized"]), key, content) == row["external_key"]


def _old_keys(conn: sqlite3.Connection, rows: list[sqlite3.Row], hidden: set[str], previous: dict) -> dict[str, str]:
    """Give products whose key was made of one of these columns, before the list got its present key, a neutral
    one: no delivery finds them by the old key any more, and a worker is told a product's key. So does an old key with
    a part that nothing still visible explains: it may come from such a cell. Every product's key."""
    keys = {r["product_id"]: r["external_key"] for r in rows}
    present = {r["product_id"] for r in rows if r["id"] == r["current_revision_id"]
               and _identifies(r, previous)}
    for r in rows:
        pid = r["product_id"]
        if pid in present:
            continue
        fields = json.loads(r["normalized"])
        read = [f"extra.{label}" for label in hidden]
        read += [k for k, e in json.loads(r["provenance"]).items() if (e or {}).get("column") in hidden]
        values = {external_key(fields, [name]) for name in read} - {None}
        parts = {*_parts(r["external_key"]), r["external_key"]}
        shown = {external_key(fields, [name]) for name in
                 (*(k for k in fields if k not in ("extra", UNREAD)), *(f"extra.{e}" for e in fields.get("extra") or {}))
                 if name not in read}
        delivered = any(v not in (None, "") for k, v in json.loads(r["raw"]).items() if k in hidden)
        unexplained = r["external_key"] not in shown and not set(_parts(r["external_key"])) <= shown
        if values & parts or (delivered and unexplained):
            keys[pid] = f"product {pid[:8]}"
            conn.execute("UPDATE product SET external_key = ? WHERE id = ?", (keys[pid], pid))
            present.add(pid)
    return keys


def withdraw(conn: sqlite3.Connection, source_id: str, hidden: set[str],
             previous: dict | None) -> tuple[set[str], dict[str, list[str]]]:
    """Take the columns' values out of every stored revision of the source's products, and so out of the portfolio's
    versions, which refer to them (version_rows.py). Returns the products that had
    any, and of them those whose current data lost a real field, with the fields: their models rest on it. ``previous``
    is the mapping of the last delivery."""
    touched: set[str] = set()
    lost: dict[str, list[str]] = {}
    if not hidden:
        return touched, lost
    rows = conn.execute(
        "SELECT r.id, r.raw, r.normalized, r.provenance, p.id AS product_id, p.external_key, p.current_revision_id "
        "FROM product_revision r JOIN product p ON p.id = r.product_id WHERE p.source_id = ?", (source_id,)).fetchall()
    keys = _old_keys(conn, rows, hidden, previous or {})
    for r in rows:
        before, provenance = json.loads(r["normalized"]), json.loads(r["provenance"])
        fields, provenance = _cleared(before, provenance, hidden, keys[r["product_id"]])
        cells = json.loads(r["raw"])
        raw = {k: v for k, v in cells.items() if k not in hidden}
        if held := sorted(k for k in hidden if cells.get(k) not in (None, "")):
            version_rows.withdrawn(conn, r["id"], held, before.get("category_hints") != fields.get("category_hints"))
        if fields != before:
            product_doubts.forget(conn, r["product_id"], [c["field"] for c in diff(before, fields)])
        if fields != before or keys[r["product_id"]] != r["external_key"]:
            touched.add(r["product_id"])
            gone = sorted(k for k in before if k not in ("extra", UNREAD) and before[k] != fields.get(k))
            if gone and r["id"] == r["current_revision_id"]:
                lost[r["product_id"]] = gone
        conn.execute("UPDATE product_revision SET raw = ?, normalized = ?, provenance = ?, content_hash = ? WHERE id = ?",
                     (json.dumps(raw, ensure_ascii=False), json.dumps(fields, ensure_ascii=False),
                      json.dumps(provenance, ensure_ascii=False), content_hash(fields), r["id"]))
    return touched, lost


def fresh_chats(conn: sqlite3.Connection, portfolio_id: str) -> None:
    """Let the portfolio's waiting tasks go on in a new chat: continuing the old one would send its briefing, with the
    columns' values, once more. All of them, because a briefing also names the other products of a family. The old chat
    stays with its model, for a person to read."""
    conn.execute("UPDATE task SET chat_id = NULL WHERE state IN "
                 "('queued', 'interrupted', 'waiting_for_decision', 'needs_attention') AND "
                 "run_id IN (SELECT id FROM run WHERE portfolio_id = ?)", (portfolio_id,))
