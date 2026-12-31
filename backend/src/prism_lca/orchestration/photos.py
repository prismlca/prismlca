"""Product photos: the address a list delivers for each product, and the picture saved from it.

What a product is packed in often stands on its photo alone. A list can carry the photo's address in a column of its
own (``photo_url``). The address is no product data: it changes with every new upload to the shop's server while the
product stays the same, so it never enters the product's fields, its hash or a briefing, and no model goes stale for it.

**Fetching is not done here.** This module says which photos wait and from which servers; the main process fetches them
when a person asks for it (``frontend/src/main/orchestration/photos``), and hands over a picture it encoded itself from
the pixels. This module takes nothing else: a baseline or progressive JPEG up to :data:`MAX_BYTES` and
:data:`MAX_EDGE`, whose segments it walks to the end without decoding anything.

**Kept for good.** A saved photo is a file named by its content's hash under ``photos/`` and a row that says for which
product, from which address and when, with the hash and type of what the server sent. A new address adds a row; the
photo saved before stays, and is shown until the new one is saved. Only deleting the portfolio removes them. The folder
is part of the workspace, so a workspace backup carries it.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import uuid
from collections import Counter
from pathlib import Path
from urllib.parse import urlsplit

from prism_lca.engine._store import now_iso
from prism_lca.errors import PrismError
from prism_lca.orchestration import store
from prism_lca.orchestration.normalize import EXTRA, PHOTO, PRIVATE, content_hash

WAITING, SAVED, FAILED = "waiting", "saved", "failed"
#: The longest edge and the size a photo is kept with. The main process scales to the edge.
MAX_EDGE = 1024
MAX_BYTES = 3 * 1024 * 1024
MAX_URL = 2048
_SHA256 = re.compile(r"^[0-9a-f]{64}$")
#: What the server may have sent, as the main process recognised it by its content.
SOURCE_TYPES = ("image/jpeg", "image/png", "image/webp")

#: Deleting a portfolio: before its products (portfolios.py); :func:`sweep` takes the files after.
DELETE_FIRST = ("DELETE FROM product_photo WHERE product_id IN (SELECT id FROM product WHERE portfolio_id = ?)",)


def folder(base: Path | None = None) -> Path:
    return (base or store.data_dir()) / "photos"


def _path(sha256: str, base: Path | None = None) -> Path:
    if not _SHA256.match(sha256):
        raise PrismError("That is not a photo.", code="photo_missing", status_code=404)
    return folder(base) / f"{sha256}.jpg"


def host_of(url: str) -> str | None:
    """The server a photo's address names, or None when it is no web address."""
    try:
        parts = urlsplit(url)
        return parts.hostname.lower() if parts.scheme.lower() == "https" and parts.hostname else None
    except ValueError:
        return None


# -- what a delivery says --------------------------------------------------------------------------------------
def write_delivered(conn: sqlite3.Connection, product_id: str, url: str | None) -> None:
    """The address a delivery gives a product: the current one from now on. The same address again changes nothing; an
    empty cell takes the current address back and leaves the saved photo."""
    conn.execute("UPDATE product_photo SET current = 0 WHERE product_id = ? AND url IS NOT ?", (product_id, url))
    if url:
        conn.execute(
            "INSERT INTO product_photo (id, product_id, url, current, state, delivered_at) VALUES (?, ?, ?, 1, ?, ?) "
            "ON CONFLICT (product_id, url) DO UPDATE SET current = 1",
            (f"ph-{uuid.uuid4()}", product_id, url, WAITING, now_iso()))


def _was(columns: dict[str, dict], previous: dict | None, now: str) -> dict[str, str]:
    """The columns the mapping reads as ``now``, with what the last delivery read them as."""
    before = (previous or {}).get("columns") or {}
    return {label: (before.get(label) or {}).get("field") or "" for label, spec in columns.items() if spec["field"] == now}


def made_private(columns: dict[str, dict], previous: dict | None) -> bool:
    """Whether a column that gave the photos is kept from every model from now on."""
    return PHOTO in _was(columns, previous, PRIVATE).values()


def newly_addresses(columns: dict[str, dict], previous: dict | None) -> set[str]:
    """The columns read as photo addresses now that the last delivery took over as they were."""
    return {label for label, was in _was(columns, previous, PHOTO).items() if was == EXTRA}


def any_saved(conn: sqlite3.Connection, source_id: str) -> bool:
    return conn.execute("SELECT 1 FROM product_photo f JOIN product p ON p.id = f.product_id WHERE p.source_id = ? AND "
                        "f.state = ? LIMIT 1", (source_id, SAVED)).fetchone() is not None


def leave_product_data(conn: sqlite3.Connection, source_id: str, labels: set[str]) -> None:
    """Take addresses an earlier delivery took over as an extra field out of the products' stored data. The import
    counts that as no change, so no new revision would, and workers would go on reading a web address (with whatever
    access it carries) as a property of the product."""
    if not labels:
        return
    for r in conn.execute("SELECT r.id, r.normalized FROM product_revision r JOIN product p ON p.id = r.product_id "
                          "WHERE p.source_id = ?", (source_id,)).fetchall():
        fields = json.loads(r["normalized"])
        extra = fields.pop("extra", None) or {}
        if kept := {k: v for k, v in extra.items() if k not in labels}:
            fields["extra"] = kept
        if kept != extra:
            conn.execute("UPDATE product_revision SET normalized = ?, content_hash = ? WHERE id = ?",
                         (json.dumps(fields, ensure_ascii=False), content_hash(fields), r["id"]))


def withdraw(conn: sqlite3.Connection, source_id: str) -> None:
    """Forget every photo of a list's products: its column was made private, and a photo goes to AI workers."""
    conn.execute("DELETE FROM product_photo WHERE product_id IN (SELECT id FROM product WHERE source_id = ?)", (source_id,))


# -- what there is to fetch ------------------------------------------------------------------------------------
def overview(conn: sqlite3.Connection | None, portfolio_id: str) -> dict:
    """The portfolio's current photos by state, the ones to fetch with their addresses, and the servers those name.
    ``refused``: addresses that are no https address, which nothing will ever fetch."""
    out: dict = {"saved": 0, "failed": 0, "refused": 0, "waiting": [], "hosts": [], "failures": []}
    if conn is None:
        return out
    hosts: Counter[str] = Counter()
    for r in conn.execute("SELECT f.id, f.url, f.state, f.reason, p.external_key FROM product_photo f JOIN product p "
                          "ON p.id = f.product_id WHERE p.portfolio_id = ? AND f.current = 1 ORDER BY f.rowid",
                          (portfolio_id,)):
        if r["state"] == SAVED:
            out["saved"] += 1
            continue
        host = host_of(r["url"])
        if host is None or len(r["url"]) > MAX_URL:
            out["refused"] += 1
            continue
        if r["state"] == FAILED:
            out["failed"] += 1
            out["failures"].append({"key": r["external_key"], "reason": r["reason"]})
        out["waiting"].append({"id": r["id"], "url": r["url"], "host": host})
        hosts[host] += 1
    out["hosts"] = [{"host": h, "photos": n} for h, n in hosts.most_common()]
    out["failures"] = out["failures"][:20]
    return out


# -- a fetched photo -------------------------------------------------------------------------------------------
def jpeg_size(data: bytes) -> tuple[int, int] | None:
    """Width and height of a JPEG that is whole and nothing more: every segment in place, one frame, and the end marker
    as the last two bytes. None for anything else. Reads lengths only; nothing is decoded."""
    if data[:2] != b"\xff\xd8" or data[-2:] != b"\xff\xd9":
        return None
    size, at, end = None, 2, len(data) - 2
    while at + 4 <= end:
        if data[at] != 0xFF:
            return None
        marker, length = data[at + 1], int.from_bytes(data[at + 2:at + 4])
        if marker in (0x00, 0xFF, 0x01) or 0xD0 <= marker <= 0xD9 or length < 2 or at + 2 + length > end:
            return None
        if marker in (0xC0, 0xC1, 0xC2):  # a frame header: precision, height, width
            if size is not None or length < 8:
                return None
            size = int.from_bytes(data[at + 7:at + 9]), int.from_bytes(data[at + 5:at + 7])
        at += 2 + length
        if marker == 0xDA:  # compressed data up to the next marker that is no stuffed byte and no restart
            while at < end and not (data[at] == 0xFF and data[at + 1] != 0 and not 0xD0 <= data[at + 1] <= 0xD7):
                at += 1
    return size if at == end and size and min(size) > 0 else None


def _waiting_row(conn: sqlite3.Connection, photo_id: str) -> sqlite3.Row:
    row = conn.execute("SELECT * FROM product_photo WHERE id = ?", (photo_id,)).fetchone()
    if row is None:
        raise PrismError("That photo is not known.", code="photo_missing", status_code=404)
    return row


def save(photo_id: str, data: bytes, source_sha256: str, source_type: str) -> dict:
    """Keep a fetched photo. A photo already saved stays as it is."""
    size = jpeg_size(data) if len(data) <= MAX_BYTES else None
    if size is None or max(size) > MAX_EDGE:
        raise PrismError("That is no photo as PrismLCA keeps them.", code="photo_invalid",
                         hint=f"A JPEG of at most {MAX_EDGE} pixels an edge and {MAX_BYTES // 1024 // 1024} MB.")
    if not _SHA256.match(source_sha256) or source_type not in SOURCE_TYPES:
        raise PrismError("The photo's origin is not said properly.", code="photo_invalid")
    sha256 = hashlib.sha256(data).hexdigest()
    with store.pinned() as base, store.writing(base) as conn:
        row = _waiting_row(conn, photo_id)
        if row["state"] == SAVED:
            return {"id": photo_id, "state": SAVED, "sha256": row["sha256"]}
        target = _path(sha256, base)
        if not target.exists():
            target.parent.mkdir(parents=True, exist_ok=True)
            partial = target.with_name(f"{uuid.uuid4().hex}.part")
            try:
                with partial.open("wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
                partial.replace(target)
            finally:
                partial.unlink(missing_ok=True)
        conn.execute("UPDATE product_photo SET state = ?, reason = NULL, sha256 = ?, bytes = ?, width = ?, height = ?, "
                     "source_sha256 = ?, source_type = ?, fetched_at = ? WHERE id = ?",
                     (SAVED, sha256, len(data), *size, source_sha256, source_type, now_iso(), photo_id))
    return {"id": photo_id, "state": SAVED, "sha256": sha256}


def fail(photo_id: str, reason: str) -> dict:
    """Why a photo could not be fetched. It can be tried again."""
    with store.writing() as conn:
        _waiting_row(conn, photo_id)
        conn.execute("UPDATE product_photo SET state = ?, reason = ? WHERE id = ? AND state != ?",
                     (FAILED, reason[:300], photo_id, SAVED))
    return {"id": photo_id, "state": FAILED}


def of_product(conn: sqlite3.Connection, product_id: str) -> dict | None:
    """The product's saved photo — the current address's, else the one saved last — and what became of the current
    address. None for a product no list ever gave a photo."""
    rows = conn.execute("SELECT * FROM product_photo WHERE product_id = ? ORDER BY current DESC, fetched_at DESC",
                        (product_id,)).fetchall()
    if not rows:
        return None
    current = rows[0] if rows[0]["current"] else None
    saved = next((r for r in rows if r["state"] == SAVED), None)
    return {
        "state": current["state"] if current else None,
        "reason": current["reason"] if current else None,
        "saved": saved and {k: saved[k] for k in ("sha256", "width", "height", "bytes", "url", "fetched_at")}
        | {"current": bool(saved["current"])},
    }


def read(product_id: str) -> tuple[dict, bytes]:
    """The product's saved photo with its bytes, checked against the hash it was saved under."""
    with store.pinned() as base:
        with store.reading(base) as conn:
            photo = of_product(conn, product_id) if conn is not None else None
        saved = (photo or {}).get("saved")
        try:
            data = _path(saved["sha256"], base).read_bytes() if saved else b""
        except OSError:
            data = b""
    if not saved or hashlib.sha256(data).hexdigest() != saved["sha256"]:
        raise PrismError("No photo is saved for that product.", code="photo_missing", status_code=404)
    return saved, data


def sweep() -> None:
    """Remove the files no row refers to any more. Called once the rows are gone for good, never before the commit."""
    with store.pinned() as base:
        with store.reading(base) as conn:
            if conn is None:
                return
            kept = {r[0] for r in conn.execute("SELECT DISTINCT sha256 FROM product_photo WHERE sha256 IS NOT NULL")}
        try:
            entries = [Path(e.path) for e in os.scandir(folder(base)) if e.is_file()]
        except FileNotFoundError:
            return
        for path in entries:
            if path.stem not in kept:
                path.unlink(missing_ok=True)
