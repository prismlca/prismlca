"""The datasets a knowledge entry's text cites by their code, by name.

Workers write the datasets they chose into an entry's statement and basis as codes (``market for glycerine RER
(277e4bda…)``): exact for the next worker, unreadable for a person. The page shows a name instead, read here:
from the workspace's databases and the models' index (``idx_input``, the inputs the orchestrated models link, which
still answers where the databases cannot be read). A code found nowhere, or naming different datasets in different
databases, stays a code — it may be a typo or ambiguous, and a guessed name would hide that.
"""
from __future__ import annotations

import re
import sqlite3
from collections.abc import Iterable
from typing import Any

from prism_lca import _log

#: A dataset code as Brightway and ecoinvent write them: 32 hexadecimal characters.
CODE = re.compile(r"\b[0-9a-f]{32}\b")
#: Codes resolved in one answer at most: a page of entries rarely cites more than a few dozen.
MAX_CODES = 500


def codes_in(texts: Iterable[Any]) -> list[str]:
    """The distinct dataset codes in ``texts``, in the order they first appear."""
    seen: dict[str, None] = {}
    for text in texts:
        if isinstance(text, str):
            for code in CODE.findall(text):
                seen.setdefault(code, None)
    return list(seen)[:MAX_CODES]


def names(conn: sqlite3.Connection, codes: list[str]) -> dict[str, dict]:
    """``{code: {"name", "location"}}`` for the codes that name one dataset. A code is unique only within its
    database, and the text does not say which: every database is asked, and a code that names different datasets
    stays unresolved — also where one of them is in the models' index and the other is not."""
    # What each model recorded when it was indexed: models are indexed one by one, so two may differ.
    by_db: dict[tuple[str, str], set[tuple]] = {}
    for i in range(0, len(codes), 500):
        part = codes[i:i + 500]
        for r in conn.execute(
                f"SELECT input_db, input_code, input_name, input_location FROM idx_input WHERE input_code IN "
                f"({','.join('?' * len(part))}) AND input_name IS NOT NULL", part):
            by_db.setdefault((r["input_db"], r["input_code"]), set()).add((r["input_name"], r["input_location"]))
    # The databases as they are now settle what the index recorded.
    for key, named in _from_databases(codes).items():
        by_db[key] = {named}
    found: dict[str, set[tuple]] = {}
    for (_db, code), named in by_db.items():
        found.setdefault(code, set()).update(named)
    out: dict[str, dict] = {}
    for code, named in found.items():
        if len(named) == 1:
            name, location = next(iter(named))
            out[code] = {"name": name, "location": location}
    return out


def _from_databases(codes: list[str]) -> dict[tuple[str, str], tuple]:
    """``{(database, code): (name, location)}`` for every dataset with one of these codes in the workspace's
    databases. Nothing when they cannot be read: the index alone answers then, or the page shows the code."""
    if not codes:
        return {}
    try:
        from prism_lca.engine.bootstrap import get_bd

        get_bd()
        from bw2data.backends import ActivityDataset as AD

        rows = AD.select(AD.database, AD.code, AD.name, AD.location).where(AD.code.in_(codes)).tuples()
        return {(db, code): (name, location) for db, code, name, location in rows if name}
    except Exception as exc:  # noqa: BLE001 - a name is a convenience: the code stays readable without it
        _log.swallowed(exc, "cited_datasets._from_databases")
        return {}


def with_names(conn: sqlite3.Connection, entries: list[dict]) -> list[dict]:
    """Each entry with ``datasets``: the codes its statement and basis cite, by name (an entry citing none gets
    an empty map). One lookup for all of them."""
    texts = [t for e in entries for t in (e.get("statement"), e.get("basis"))]
    found = names(conn, codes_in(texts))
    for e in entries:
        cited = codes_in((e.get("statement"), e.get("basis")))
        e["datasets"] = {c: found[c] for c in cited if c in found}
    return entries
