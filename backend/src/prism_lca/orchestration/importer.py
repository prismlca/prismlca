"""Importing a product list: the upload, the preview of what would change, and taking it over.

Identity is the point. Every product gets its own UUID the first time its key appears, and every later
import finds it again by (source, key) — never by row number, never by name. What the preview calls a
change is a change of the normalised fields (``normalize.content_hash``); a list that was only re-saved,
re-sorted or had its columns moved shows every product unchanged.

A product absent from a full snapshot is marked "no longer delivered", never deleted: its model, once it
has one, is the user's. A product whose data changed leaves its model behind: one waiting for review or accepted
is ``stale`` from this import on (bindings.py ``outdate``), and the work order "Product data updated" proposes
bringing it up to the new data. A product with a new name or category keeps its family: the preview counts them, and
the page shows them until someone settles it (family_behind.py). A row whose key is missing or repeated is not imported and is listed with its row
number, so the person can fix the file — a repeated key never overwrites the product it names. A quantity or
supplier value column whose numbers read two ways (``1.000 g``) is read by the number format its cells show or the mapping answers;
preview and import refuse a mapping that leaves it open (number_format.py), before anything is written.

Sales figures and private columns go to a table of their own (confidential.py): new ones update the figures and change no
product.

Uploads land in ``sources/pending/`` under their hash; the import moves the file to ``sources/``, where it
stays as the original of that snapshot while it is one of its source's newest (storage.py). Uploads nobody
imported are swept after a day — at the next upload, and wherever storage.py frees space.
"""
from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import (
    bindings,
    confidential,
    family_behind,
    number_format,
    photos,
    references,
    runs,
    store,
    tree,
    unit_column,
)
from prism_lca.orchestration import mapping as mapping_mod
from prism_lca.orchestration.connectors.base import SourceRecord
from prism_lca.orchestration.connectors.file import FileConnector
from prism_lca.orchestration.normalize import (
    CONFIDENTIAL,
    IGNORE,
    PHOTO,
    PRIVATE,
    SALES,
    SUPPLIER,
    Normalized,
    content_hash,
    diff,
    external_key,
    field_kind,
    normalize,
    quantity_text,
)
from prism_lca.orchestration.portfolios import check_portfolio

#: How many entries of each list a preview or a snapshot's stats carry; the counts are always complete.
LIST_LIMIT = 200
PENDING_TTL_S = 24 * 3600
_UPLOAD_ID = re.compile(r"^[0-9a-f]{64}$")


def sources_dir(folder: Path | None = None) -> Path:
    return (folder or store.data_dir()) / "sources"


# -- uploads ----------------------------------------------------------------------------------------
def stale_uploads(base: Path | None = None) -> list[Path]:
    """The uploads nobody imported within a day: what the next sweep removes."""
    cutoff = time.time() - PENDING_TTL_S
    out = []
    try:
        entries = list(os.scandir(sources_dir(base) / "pending"))
    except FileNotFoundError:
        return []
    for entry in entries:
        try:
            if entry.is_file() and entry.stat().st_mtime < cutoff:
                out.append(Path(entry.path))
        except OSError:
            continue
    return out


def save_upload(filename: str, content: bytes) -> dict:
    """Read the file once (so a broken one is refused here), keep it under its hash, describe it."""
    connector = FileConnector(filename, content)
    pending = sources_dir() / "pending"
    pending.mkdir(parents=True, exist_ok=True)
    for old in stale_uploads():
        try:
            old.unlink()
        except OSError:
            continue
    ext =".xlsx" if connector.kind == "xlsx" else ".csv"
    target = pending / f"{connector.sha256}{ext}"
    if not target.exists():
        target.write_bytes(content)
    else:  # chosen again: its day starts now, or a sweep could take it in the middle of this import
        os.utime(target)
    (pending / f"{connector.sha256}.json").write_text(json.dumps({"file": filename}), encoding="utf-8")
    return {"upload_id": connector.sha256, "file": filename, "kind": connector.kind}


def open_upload(upload_id: str, sheet: str | None = None, base: Path | None = None) -> FileConnector:
    if not _UPLOAD_ID.match(upload_id or ""):
        raise PrismError("That upload is not known.", code="upload_missing", status_code=404)
    for folder in (sources_dir(base) / "pending", sources_dir(base)):
        for ext in (".xlsx", ".csv"):
            path = folder / f"{upload_id}{ext}"
            if path.exists():
                meta = folder / f"{upload_id}.json"
                name = path.name
                if meta.exists():
                    name = json.loads(meta.read_text(encoding="utf-8")).get("file") or name
                return FileConnector(name, path.read_bytes(), sheet)
    raise PrismError(
        "That upload is no longer here.",
        code="upload_missing",
        status_code=404,
        hint="Choose the file again: uploads nobody imported are removed after a day.",
    )


def _keep_original(connector: FileConnector, base: Path) -> None:
    ext = ".xlsx" if connector.kind == "xlsx" else ".csv"
    pending, kept = sources_dir(base) / "pending", sources_dir(base)
    target = kept / f"{connector.sha256}{ext}"
    for suffix in (ext, ".json"):
        src = pending / f"{connector.sha256}{suffix}"
        dst = kept / f"{connector.sha256}{suffix}"
        if src.exists() and not dst.exists():
            src.replace(dst)
    if not target.exists():  # pragma: no cover — the upload was read from somewhere, and kept there
        raise PrismError("The uploaded file vanished before it was imported.", code="upload_missing")


# -- the plan both preview and import compute ---------------------------------------------------------
@dataclass
class Row:
    position: int
    key: str
    fields: dict
    provenance: dict
    raw: dict
    hash: str
    #: The supplier columns' cells (normalize.SUPPLIER), None when the mapping maps none: kept apart, never raw.
    supplier: dict | None = None
    #: What no model may see (confidential.py), by item: only what this delivery has a column for.
    confidential: dict[str, tuple] = field(default_factory=dict)
    #: The address of its photo (photos.py), kept apart as well.
    photo: str | None = None


@dataclass
class Plan:
    rows: int = 0
    new: list[Row] = field(default_factory=list)
    changed: list[tuple[str, Row, list[dict]]] = field(default_factory=list)
    unchanged: list[tuple[str, Row]] = field(default_factory=list)
    reappeared: set[str] = field(default_factory=set)
    missing: list[tuple[str, str, str | None]] = field(default_factory=list)
    invalid: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    #: Contents not read as a mass or volume — counts, areas and lengths — by kind and by unit as the cells write it,
    #: without case: [kind, the unit as first written, rows, up to three examples (row, cell)]. The preview names
    #: them, so that a misspelt mass or volume unit read as something else ("300 mll", "75 m" for 75 ml) is seen
    #: before the import.
    counted: dict[tuple[str, str], list] = field(default_factory=dict)
    #: The family of every changed product whose name or category changes: the import keeps it (family_behind.py).
    kept_family: dict[str, str] = field(default_factory=dict)
    #: Rows whose supplier columns hold a value.
    supplier: int = 0
    #: Rows with the address of a photo; None when this delivery has no column for one.
    photos: int | None = None
    #: Products whose sales figures this delivery sets or changes.
    sales: int = 0
    #: The columns this delivery gives sales figures in: ``units`` / ``revenue`` → the column's label.
    sales_columns: dict[str, str] = field(default_factory=dict)
    #: Columns that were product data and are kept from every model from this import on.
    withdrawn: set[str] = field(default_factory=set)
    #: The columns the last delivery fed into the product data: of the withdrawn ones, those the preview names.
    read_before: set[str] = field(default_factory=set)


def _existing(conn: sqlite3.Connection | None, source_id: str | None) -> dict[str, sqlite3.Row]:
    if conn is None or source_id is None:
        return {}
    return {
        r["external_key"]: r
        for r in conn.execute(
            "SELECT p.id, p.external_key, p.delivery, p.family_key, r.content_hash, r.normalized FROM product p "
            "LEFT JOIN product_revision r ON r.id = p.current_revision_id WHERE p.source_id = ?",
            (source_id,),
        )
    }


def _records(connector: FileConnector) -> Iterator[SourceRecord]:
    cursor: str | None = None
    while True:
        page = connector.read(cursor)
        yield from page.records
        if page.next_cursor is None:
            return
        cursor = page.next_cursor


def plan(conn: sqlite3.Connection | None, source_id: str | None, connector: FileConnector, mapping: dict,
         previous: dict | None = None) -> Plan:
    """What importing the upload with ``mapping`` would do. The mapping is the one :func:`number_format.settle`
    returned: every quantity column with numbers that read two ways says how they are read. ``previous`` is the
    mapping of the source's last delivery."""
    out = Plan()
    columns, key_fields = mapping["columns"], mapping["key"]
    confidential.check_key(columns, previous)
    out.withdrawn = confidential.newly(columns, previous)
    out.read_before = {label for label, spec in ((previous or {}).get("columns") or {}).items()
                       if spec.get("field") != IGNORE}
    present = confidential.items(columns, (c.key for c in connector.detect_schema().columns))
    out.sales_columns = {item: label for item, label in present.items() if item in SALES.values()}
    delivered = {c.key for c in connector.detect_schema().columns}
    photo_columns = {label for label, spec in columns.items() if spec["field"] == PHOTO}
    out.photos = 0 if photo_columns & delivered else None
    by_key: dict[str, list[Row]] = {}
    for record in _records(connector):
        out.rows += 1
        norm = normalize(record.values, record.unevaluated, columns)
        key = external_key(norm.fields, key_fields, norm.content)
        reasons = []
        if key is None:
            reasons.append("the key (" + ", ".join(key_fields) + ") is empty")
        if not norm.fields.get("name"):
            reasons.append("no product name")
        if reasons:
            out.invalid.append({"row": record.position, "key": key, "reasons": reasons})
            continue
        cells, problems = confidential.read(columns, present, record.values, record.unevaluated)
        # The raw cells leave the supplier and the confidential columns out: what a customer delivered as a
        # reference or in confidence is no data of the product, and those are what workers are briefed with.
        kept = {k: v for k, v in record.values.items()
                if (columns.get(k) or {}).get("field") not in (*SUPPLIER, PHOTO, *CONFIDENTIAL)}
        row = Row(record.position, key, norm.fields, norm.provenance, kept, content_hash(norm.fields),
                  norm.supplier, cells, norm.photo)
        by_key.setdefault(key, []).append(row)
        if norm.supplier and norm.supplier.get("value") not in (None, ""):
            out.supplier += 1
        if norm.photo:
            out.photos = (out.photos or 0) + 1
        for fname in ("area", "length", "count"):
            if norm.fields.get(fname):
                _note_other_kind(out.counted, fname, norm, record.position)
        for fname, message in (*norm.warnings, *problems):
            out.warnings.append({"row": record.position, "key": key, "field": fname, "message": message})

    existing = _existing(conn, source_id)
    figures = confidential.stored(conn, source_id)
    for key, rows in by_key.items():
        if len(rows) > 1:
            where = ", ".join(str(r.position) for r in rows)
            for r in rows:
                out.invalid.append({"row": r.position, "key": key, "reasons": [f"the key '{key}' is in rows {where}"]})
            continue
        row = rows[0]
        old = existing.get(key)
        out.sales += confidential.changes(figures.get(old["id"], {}) if old else {}, row.confidential)
        if old is None:
            out.new.append(row)
            continue
        if old["delivery"] == "missing":
            out.reappeared.add(old["id"])
        before = json.loads(old["normalized"]) if old["normalized"] else {}
        # An extra field kept from the models from now on, or read as a photo's address, is no change of the product.
        apart = out.withdrawn | photo_columns
        if apart:
            before = confidential.without(before, apart)
        if row.hash == (content_hash(before) if apart else old["content_hash"]):
            out.unchanged.append((old["id"], row))
        else:
            changes = diff(before, row.fields)
            out.changed.append((old["id"], row, changes))
            if old["family_key"] and family_behind.changed([c["field"] for c in changes]):
                out.kept_family[old["id"]] = old["family_key"]
    if connector.full_snapshot:
        for key, old in existing.items():
            if key not in by_key and old["delivery"] == "present":
                name = json.loads(old["normalized"]).get("name") if old["normalized"] else None
                out.missing.append((old["id"], key, name))
    out.invalid.sort(key=lambda i: i["row"])
    return out


def stats(p: Plan) -> dict:
    return {
        "rows": p.rows,
        "new": len(p.new),
        "changed": len(p.changed),
        "unchanged": len(p.unchanged),
        "reappeared": len(p.reappeared),
        "missing": len(p.missing),
        "invalid": len(p.invalid),
        "warnings": len(p.warnings),
        "supplier": p.supplier,
        "sales": p.sales,
        "photos": p.photos,
    }


def describe(p: Plan, mapping: dict) -> dict:
    """What the preview shows: complete counts, and the first entries of every list."""
    return {
        "stats": stats(p),
        "kept_families": len(p.kept_family),
        "key": mapping["key"],
        "private": sorted(label for label, spec in mapping["columns"].items() if spec["field"] == PRIVATE),
        "withdrawn": sorted(p.withdrawn & p.read_before),
        "new": [{"row": r.position, "key": r.key, "name": r.fields.get("name")} for r in p.new[:LIST_LIMIT]],
        "changed": [
            {"product_id": pid, "row": r.position, "key": r.key, "name": r.fields.get("name"), "changes": changes,
             "reappeared": pid in p.reappeared, "kept_family": p.kept_family.get(pid)}
            for pid, r, changes in p.changed[:LIST_LIMIT]
        ],
        "reappeared": [
            {"product_id": pid, "key": r.key, "name": r.fields.get("name")}
            for pid, r in p.unchanged
            if pid in p.reappeared
        ][:LIST_LIMIT],
        "missing": [{"product_id": pid, "key": k, "name": n} for pid, k, n in p.missing[:LIST_LIMIT]],
        "invalid": p.invalid[:LIST_LIMIT],
        "warnings": p.warnings[:LIST_LIMIT],
        "counted": [{"kind": kind, "unit": unit, "rows": rows, "examples": [{"row": r, "text": t} for r, t in examples]}
                    for kind, unit, rows, examples in sorted(p.counted.values(),
                                                             key=lambda c: (-c[2], c[0], c[1].casefold()))],
    }


# -- preview and import ------------------------------------------------------------------------------
def _source(conn: sqlite3.Connection | None, portfolio_id: str, source_id: str | None) -> sqlite3.Row | None:
    if source_id is None:
        return None
    row = None if conn is None else conn.execute(
        "SELECT * FROM source WHERE id = ? AND portfolio_id = ?", (source_id, portfolio_id)
    ).fetchone()
    if row is None:
        raise PrismError("That source is not part of this portfolio.", code="source_missing", status_code=404)
    return row


def inspect(portfolio_id: str, upload_id: str, sheet: str | None, source_id: str | None) -> dict:
    """The columns of an upload with examples and facts, and the proposed mapping — from the source's
    previous mapping where there is one."""
    connector = open_upload(upload_id, sheet)
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        source = _source(conn, portfolio_id, source_id)
    previous = _mapping_of(source)
    sample = connector.detect_schema()
    records = connector.read(page_size=10**9).records
    suggestion = mapping_mod.suggest(sample, records, previous)
    return {
        "upload_id": upload_id,
        "file": connector.filename,
        "kind": connector.kind,
        "sheets": sample.sheets,
        "sheet": sample.sheet,
        "records": sample.records,
        "columns": [
            {"key": c.key, "position": c.position, "examples": c.examples,
             **mapping_mod.column_facts(records, c.key)}
            for c in sample.columns
        ],
        "suggestion": suggestion,
    }


def _note_other_kind(counted: dict, fname: str, norm: Normalized, row: int) -> None:
    """One row's content read as a count, an area or a length, under its unit as the cell writes it ("75 m", not the
    base it was put in), for the preview."""
    entry = norm.provenance.get(fname) or {}
    written = quantity_text(entry.get("from") or "")
    unit = (written[1] if written and written[1] else None) or norm.fields[fname]["unit"]
    kind = field_kind(fname)
    item = counted.setdefault((kind, unit.casefold()), [kind, unit, 0, []])
    item[2] += 1
    if len(item[3]) < 3 and entry.get("from"):
        item[3].append((row, entry["from"]))


def _mapping_of(source: sqlite3.Row | None) -> dict | None:
    return json.loads(source["mapping"]) if source is not None else None


def _settled(connector: FileConnector, clean: dict, source: sqlite3.Row | None) -> dict:
    """The mapping with every unclear number format answered, or the refusal that names the columns: those, or a unit
    column this file does not have."""
    unit_column.check((c.key for c in connector.detect_schema().columns), clean["columns"])
    return number_format.settle(_records(connector), clean, _mapping_of(source), connector.sha256)


def _with_applied_formats(clean: dict, settled: dict) -> dict:
    """The mapping as confirmed, with the number format every column with ambiguous cells was read by."""
    applied = {label: spec["number_format"] for label, spec in settled["columns"].items() if spec.get("number_format")}
    return {**clean, "columns": {label: {**spec, "number_format": applied[label]} if label in applied else spec
                                 for label, spec in clean["columns"].items()}}


def preview(portfolio_id: str, upload_id: str, source_id: str | None, raw_mapping: dict) -> dict:
    clean = mapping_mod.validate(raw_mapping)
    connector = open_upload(upload_id, clean["sheet"])
    with store.reading() as conn:
        check_portfolio(conn, portfolio_id)
        source = _source(conn, portfolio_id, source_id)
        result = plan(conn, source_id, connector, _settled(connector, clean, source), _mapping_of(source))
    return describe(result, clean)


def _check_no_worker(conn: sqlite3.Connection, portfolio_id: str, hidden: set[str]) -> None:
    """Refuses to take columns out of the product data while a worker of the portfolio builds: its chat already holds
    their values and would send them with every further request. Nothing of the import is kept then."""
    if conn.execute(
            f"SELECT 1 FROM task t JOIN run r ON r.id = t.run_id WHERE r.portfolio_id = ? AND t.state IN "
            f"({','.join('?' * len(runs.ACTIVE))}) LIMIT 1", (portfolio_id, *runs.ACTIVE)).fetchone():
        names = ", ".join(sorted(hidden))
        raise PrismError(
            f"An AI worker of this portfolio is building with the data of {names}, which this import keeps from the AI.",
            code="orchestration_busy", status_code=409,
            hint="Pause the batch run, wait until no product is being built, then import again.")


def commit(portfolio_id: str, upload_id: str, source_id: str | None, label: str | None, raw_mapping: dict) -> dict:
    """Take the upload over: one snapshot, new products, new revisions, delivery marks, tree places."""
    clean = mapping_mod.validate(raw_mapping)
    now = now_iso()
    # One workspace for the upload, the rows and the original; a portfolio's deletion sweeps originals
    # under the same lock, so it never takes this one's file between the commit and the move.
    with store.pinned() as base, store.writing(base) as conn:
        connector = open_upload(upload_id, clean["sheet"], base)
        check_portfolio(conn, portfolio_id)
        source = _source(conn, portfolio_id, source_id)
        settled = _settled(connector, clean, source)  # refuses before anything is written
        # The next delivery starts from the formats this one was read with, also those the cells settled.
        previous = _mapping_of(source)
        kept = json.dumps(confidential.carried(_with_applied_formats(clean, settled), previous,
                                               (c.key for c in connector.detect_schema().columns)), ensure_ascii=False)
        if source is None:
            source_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO source (id, portfolio_id, adapter, label, mapping, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (source_id, portfolio_id, connector.adapter, (label or connector.filename).strip()[:200], kept, now),
            )
        else:
            conn.execute("UPDATE source SET mapping = ? WHERE id = ?", (kept, source_id))
        result = plan(conn, source_id, connector, settled, previous)
        touched, lost = confidential.withdraw(conn, source_id, result.withdrawn, previous)
        now_private = photos.made_private(settled["columns"], previous)
        # A worker's chat holds the photo as it holds the values of a column.
        if touched or (now_private and photos.any_saved(conn, source_id)):
            _check_no_worker(conn, portfolio_id, result.withdrawn)
            confidential.fresh_chats(conn, portfolio_id)
        confidential.released(conn, source_id, settled["columns"], previous)
        if now_private:
            photos.withdraw(conn, source_id)
        photos.leave_product_data(conn, source_id, photos.newly_addresses(settled["columns"], previous))
        snapshot_id = str(uuid.uuid4())
        summary = {**stats(result), "invalid_rows": result.invalid[:LIST_LIMIT], "warning_rows": result.warnings[:LIST_LIMIT],
                   "number_formats": {label: spec["number_format"] for label, spec in settled["columns"].items()
                                      if spec.get("number_format")},
                   "sales_columns": result.sales_columns}
        conn.execute(
            "INSERT INTO source_snapshot (id, source_id, taken_at, origin, stats) VALUES (?, ?, ?, ?, ?)",
            (snapshot_id, source_id, now, json.dumps(connector.identity(), ensure_ascii=False),
             json.dumps(summary, ensure_ascii=False)),
        )

        def revise(product_id: str, row: Row) -> None:
            revision_id = str(uuid.uuid4())
            conn.execute(
                "INSERT INTO product_revision (id, product_id, snapshot_id, content_hash, raw, normalized, provenance, "
                "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (revision_id, product_id, snapshot_id, row.hash, json.dumps(row.raw, ensure_ascii=False),
                 json.dumps(row.fields, ensure_ascii=False), json.dumps(row.provenance, ensure_ascii=False), now),
            )
            conn.execute(
                "UPDATE product SET current_revision_id = ?, delivery = 'present' WHERE id = ?", (revision_id, product_id)
            )

        created: dict[int, str] = {}
        for row in result.new:
            product_id = str(uuid.uuid4())
            created[row.position] = product_id
            node = tree.path(conn, portfolio_id, row.fields.get("category_hints") or [])
            conn.execute(
                "INSERT INTO product (id, portfolio_id, source_id, external_key, node_id, node_origin) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (product_id, portfolio_id, source_id, row.key, node, "import" if node else None),
            )
            revise(product_id, row)
        fields = {pid: [c["field"] for c in changes] for pid, _row, changes in result.changed}
        for product_id, row, changes in result.changed:
            revise(product_id, row)
            if any(c["field"] == "category_hints" for c in changes):
                _replace(conn, portfolio_id, product_id, row.fields.get("category_hints") or [])
        # A product this file does not name lost a field all the same: its data changed too, wherever it stands.
        for product_id in lost.keys() - {pid for pid, _row in _delivered(result, created)}:
            _revise_absent(conn, product_id, snapshot_id, now)
            if "category_hints" in lost[product_id]:
                _replace(conn, portfolio_id, product_id, [])
            fields[product_id] = lost[product_id]
        supplier = _supplier_values(conn, portfolio_id, snapshot_id, result, created)
        for product_id, row in _delivered(result, created):
            confidential.write(conn, product_id, row.confidential, snapshot_id)
            if result.photos is not None:
                photos.write_delivered(conn, product_id, row.photo)
        for product_id in result.reappeared:
            conn.execute("UPDATE product SET delivery = 'present' WHERE id = ?", (product_id,))
        for product_id, _key, _name in result.missing:
            conn.execute("UPDATE product SET delivery = 'missing' WHERE id = ?", (product_id,))
        tree.prune_empty(conn, portfolio_id)
        resync = outdated = None
        if fields:
            from prism_lca.orchestration.work_orders import propose_resync

            outdated = bindings.outdate(conn, fields)
            resync = propose_resync(conn, portfolio_id)
        _keep_original(connector, base)
    if now_private:
        photos.sweep()
    out = {"source_id": source_id, "snapshot_id": snapshot_id, "stats": stats(result)}
    if supplier is not None:
        out["supplier"] = supplier
    if fields:
        out.update(work_order_id=resync, outdated=outdated)
    return out


def _revise_absent(conn: sqlite3.Connection, product_id: str, snapshot_id: str, now: str) -> None:
    """A new revision with the product's stored data, for one the delivery does not name but whose data it changed."""
    revision_id = str(uuid.uuid4())
    conn.execute(
        "INSERT INTO product_revision (id, product_id, snapshot_id, content_hash, raw, normalized, provenance, created_at) "
        "SELECT ?, r.product_id, ?, r.content_hash, r.raw, r.normalized, r.provenance, ? FROM product_revision r "
        "JOIN product p ON p.current_revision_id = r.id WHERE p.id = ?", (revision_id, snapshot_id, now, product_id))
    conn.execute("UPDATE product SET current_revision_id = ? WHERE id = ?", (revision_id, product_id))


def _delivered(result: Plan, created: dict[int, str]) -> list[tuple[str, Row]]:
    """Every product the import names with its row, unchanged ones too."""
    return [(created[r.position], r) for r in result.new] + [(pid, r) for pid, r, _c in result.changed] + \
        list(result.unchanged)


def _supplier_values(conn: sqlite3.Connection, portfolio_id: str, snapshot_id: str, result: Plan,
                     created: dict[int, str]) -> dict | None:
    """The supplier columns of every product the import names, unchanged ones too (the product's hash never sees
    them), filed under the profile's lead indicator as it is now. None when the mapping maps no supplier column: then
    the values stay as they are."""
    rows = _delivered(result, created)
    if not any(r.supplier is not None for _pid, r in rows):
        return None
    profile = conn.execute("SELECT body FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                           (portfolio_id,)).fetchone()
    body = (json.loads(profile["body"]) if profile else None) or {}
    lead = next(([str(p) for p in m] for m in body.get("methods") or [] if m), None)
    written, skipped = 0, []
    for product_id, row in rows:
        why = references.write_imported(conn, product_id, row.supplier, lead, snapshot_id, "import")
        if why:
            skipped.append({"row": row.position, "key": row.key, "why": why})
        elif (row.supplier or {}).get("value") not in (None, ""):
            written += 1
    return {"written": written, "skipped": len(skipped), "skipped_rows": skipped[:LIST_LIMIT]}


def _replace(conn: sqlite3.Connection, portfolio_id: str, product_id: str, levels: list[str]) -> None:
    """A product whose category changed moves with it — unless a person placed it."""
    row = conn.execute("SELECT node_origin, family_key FROM product WHERE id = ?", (product_id,)).fetchone()
    if row["node_origin"] == "user":
        return
    family = row["family_key"] if row["node_origin"] == "classify" else None
    node = tree.placement(conn, portfolio_id, levels, family)
    conn.execute(
        "UPDATE product SET node_id = ?, node_origin = ? WHERE id = ?",
        (node, row["node_origin"] or ("import" if node else None), product_id),
    )
