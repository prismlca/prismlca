"""Keeps a family's literature range out of what builds its models.

The range checks models; it must not become what they are built towards. A worker sees the range's counted studies
only beside a review finding on the range, to read up on — so a knowledge entry or an assumption of a worker that
cites one of them is refused, and the refusal names the study and what to rest the value on instead. A study is cited
when the text names its exact address (with or without scheme or ``www.``) or its DOI; another page of the same site
is another source. Every version of the family's research counts, as a worker may have read any of them; a study the
program did not count is no part of a range and never refuses anything.
"""

from __future__ import annotations

import json
import re
import sqlite3
from urllib.parse import unquote

_DOI = re.compile(r"10\.\d{4,9}/[^\s\"'<>?#]+", re.IGNORECASE)
#: An address in a worker's text: with or without scheme, a host with a dot, and its path up to a space or a quote.
_ADDRESS = re.compile(r"(?:[a-z][a-z0-9+.-]*://)?(?:[a-z0-9-]+\.)+[a-z]{2,}(?::\d+)?(?:/[^\s\"'<>)\]]*)?",
                      re.IGNORECASE)


def _url_key(url: str) -> str:
    """An address as two are compared: no scheme, no ``www.``, no query or fragment, no trailing slash or stop."""
    key = re.sub(r"^[a-z][a-z0-9+.-]*://", "", unquote(url.strip()).lower())
    key = re.sub(r"^www\.", "", key)
    key = re.split(r"[?#]", key, maxsplit=1)[0]
    return key.rstrip("/.,;:")


def _doi(text: str) -> str:
    found = _DOI.search(unquote(text or ""))
    return found.group(0).rstrip(".,;)]").lower() if found else ""


def _studies(conn: sqlite3.Connection, portfolio_id: str, family: str) -> list[tuple[str, set[str], str]]:
    """Each counted study of the family's research: its label, its address keys and its DOI."""
    out = []
    for row in conn.execute("SELECT studies FROM literature_range WHERE portfolio_id = ? AND family_key = ?",
                            (portfolio_id, family)):
        for s in json.loads(row["studies"] or "[]"):
            if not s.get("counted"):
                continue
            keys = {k for k in (_url_key(s.get("url") or ""), _url_key(s.get("address") or "")) if "." in k}
            doi = _doi(s.get("doi") or "") or _doi(s.get("address") or "") or _doi(s.get("url") or "")
            if keys or doi:
                out.append((str(s.get("citation") or "a study").strip()[:120], keys, doi))
    return out


def cited(conn: sqlite3.Connection, portfolio_id: str, family: str | None, texts: list[str]) -> str | None:
    """The refusal when ``texts`` cite a study of the family's literature range, else None."""
    if not family:
        return None
    hay = " ".join(t for t in texts if t)
    if not hay:
        return None
    addresses = {_url_key(m.group(0)) for m in _ADDRESS.finditer(hay)}
    dois = {d.rstrip(".,;)]").lower() for d in _DOI.findall(unquote(hay))}
    for label, keys, doi in _studies(conn, portfolio_id, family):
        # A publisher's page often carries the DOI and goes on after it (…/10.1016/x/fulltext).
        if keys & addresses or (doi and any(d == doi or d.startswith(doi + "/") for d in dois)):
            return (f"Not recorded: it cites {label}, a study of your family's literature range. That range checks "
                    "the models and must not build them. Rest the value on its own source — the product data, a "
                    "dataset, or a publication on this question — or leave it out.")
    return None


def cited_by_attempt(conn: sqlite3.Connection, attempt_id: str, texts: list[str]) -> str | None:
    """:func:`cited` for the family of the attempt's product."""
    row = conn.execute(
        "SELECT r.portfolio_id, COALESCE(t.family_key, p.family_key) AS family FROM attempt a "
        "JOIN task t ON t.id = a.task_id JOIN run r ON r.id = t.run_id JOIN product p ON p.id = t.product_id "
        "WHERE a.id = ?", (attempt_id,)).fetchone()
    return cited(conn, row["portfolio_id"], row["family"], texts) if row else None
