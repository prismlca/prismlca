"""A model kept to be looked at long after it changed: its restore point, and what a restore point leaves outside.

A restore point (restore_point.py) gives a model back in the workspace it came from. Read years later, or beside
another background, it says too little: an input from outside the model is only a database and a code. An archive adds

* ``names``: name, product, unit, location and categories of every dataset the model draws on from outside;
* ``linked``: the processes it reaches in databases that can change ("My processes", another model), with their
  exchanges — without them a part of the model could not be seen as it was once somebody edits the library;
* ``research``: the model's research log, where its masses and figures come from.

**One archive per content.** :func:`key` is the archive's hash. It covers everything in it but the two fields
bw2data stamps on a parameter group whenever it recalculates (:data:`_STAMPS`): a recalculation changes no model.
``model_fingerprint.content_digest`` would be too coarse a key; it knows neither the research log nor an unused
parameter group.

**Old archives stay readable.** :data:`FORMAT` counts the archive's own format; :func:`unpack` keeps a reader for
every format there has been, and does not go through ``restore_point.read``, which reads the current one only.
"""
from __future__ import annotations

import gzip
import hashlib
import json
import zlib
from typing import Any

from peewee import chunked

from prism_lca.engine import restore_point
from prism_lca.engine.guardrails import is_read_only
from prism_lca.engine.model_fingerprint import Reader
from prism_lca.engine.research_log import ResearchLogStore
from prism_lca.errors import PrismError

FORMAT = 1
_STAMPS = ("updated", "fresh")
_CHUNK = 400

Key = tuple[str, str]


class Archivist:
    """Archives many models of one state of the workspace, each thing they share read once."""

    def __init__(self) -> None:
        self.reader = Reader()
        self._names: dict[Key, list] = {}
        self._research: dict[str, list] | None = None

    def capture(self, database: str) -> dict:
        """The archive of ``database`` as it is now. The caller holds ``reservation.still()``."""
        point = restore_point.capture(database, self.reader)
        linked, outside = self._linked(database, point["exchanges"])
        if self._research is None:
            self._research = ResearchLogStore()._load()
        names: dict[str, dict[str, list]] = {}
        for (db, code), said in self._named(outside).items():
            names.setdefault(db, {})[code] = said
        return {"format": FORMAT, "point": point, "names": names, "linked": linked,
                "research": restore_point.encode(self._research.get(database) or [])}

    def _linked(self, database: str, exchanges: list[dict]) -> tuple[dict, set[Key]]:
        """The processes of other changeable databases the model reaches, link by link; and every dataset outside
        the model that it or one of them draws on."""
        from bw2data.backends import ActivityDataset as AD
        from bw2data.backends import ExchangeDataset as ED

        bd = self.reader.bd
        outside: set[Key] = set()
        frontier: dict[str, set[str]] = {}
        linked: dict[str, dict[str, list]] = {}

        def follow(rows: list[dict]) -> None:
            for e in rows:
                key = (e["input_database"], e["input_code"])
                if key[0] == database or key in outside:
                    continue
                outside.add(key)
                if key[0] in bd.databases and not is_read_only(key[0]):
                    frontier.setdefault(key[0], set()).add(key[1])

        follow(exchanges)
        while frontier:
            db, codes = frontier.popitem()
            found = linked.setdefault(db, {"activities": [], "exchanges": []})
            for part in chunked(sorted(codes), _CHUNK):
                found["activities"] += restore_point.encode(
                    restore_point._rows(AD, (AD.database == db) & (AD.code << part)))
                rows = restore_point._rows(ED, (ED.output_database == db) & (ED.output_code << part))
                found["exchanges"] += restore_point.encode(rows)
                follow(rows)
        for found in linked.values():
            found["activities"].sort(key=lambda a: a["code"])
            found["exchanges"].sort(key=lambda e: json.dumps(e, sort_keys=True))
        return dict(sorted(linked.items())), outside

    def _named(self, keys: set[Key]) -> dict[Key, list]:
        from bw2data.backends import ActivityDataset as AD

        by_db: dict[str, list[str]] = {}
        for db, code in sorted(keys - self._names.keys()):
            by_db.setdefault(db, []).append(code)
        for db, codes in by_db.items():
            for part in chunked(codes, _CHUNK):
                for code, name, product, location, data in AD.select(
                        AD.code, AD.name, AD.product, AD.location, AD.data).where(
                        (AD.database == db) & (AD.code << part)).tuples():
                    data = data if isinstance(data, dict) else {}
                    self._names[(db, code)] = restore_point.encode(
                        [name, product, data.get("unit"), location, list(data.get("categories") or ())])
        return {k: self._names[k] for k in sorted(keys) if k in self._names}


def key(archive: dict) -> str:
    """The hash one content is kept under (see the module docstring)."""
    point = archive["point"]
    groups = [{k: v for k, v in g.items() if k not in _STAMPS} for g in point["parameters"]["groups"]]
    same = {**archive, "point": {**point, "parameters": {**point["parameters"], "groups": groups}}}
    return hashlib.sha256(json.dumps(same, sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()


def pack(archive: dict) -> bytes:
    return gzip.compress(json.dumps(archive, ensure_ascii=False, separators=(",", ":")).encode("utf-8"), mtime=0)


def unpack(data: bytes) -> dict:
    """An archive as :func:`Archivist.capture` made it, its values as Python values again."""
    try:
        archive = json.loads(gzip.decompress(data))
    except (OSError, EOFError, zlib.error, ValueError) as exc:
        raise PrismError("The stored model can no longer be read.", code="archive_corrupt", status_code=409) from exc
    if not isinstance(archive, dict) or archive.get("format") != FORMAT:
        raise PrismError("This model was stored by a newer PrismLCA.", code="archive_format", status_code=409,
                         hint="Update PrismLCA to open it.")
    return restore_point.decode(archive)


# -- as a table ---------------------------------------------------------------------------------------------
def _data(row: dict) -> dict:
    return row["data"] if isinstance(row.get("data"), dict) else {}


def _said(name: Any, product: Any, unit: Any, location: Any, categories: Any = ()) -> dict:
    return {"name": name, "product": product, "unit": unit, "location": location,
            "categories": [str(c) for c in categories or ()]}


def _processes(database: str, rows: dict, known: dict[Key, dict]) -> list[dict]:
    inputs: dict[str, list[dict]] = {}
    for e in rows["exchanges"]:
        d = _data(e)
        source = (e["input_database"], e["input_code"])
        said = known.get(source) or _said(d.get("name"), None, d.get("unit"), None)
        inputs.setdefault(e["output_code"], []).append({
            **said, "type": e["type"], "amount": d.get("amount"), "formula": d.get("formula") or None,
            "unit": d.get("unit") or said["unit"], "comment": d.get("comment") or None,
            "database": None if source[0] == database else source[0],
        })
    out = []
    for a in rows["activities"]:
        d = _data(a)
        comment = d.get("comment")
        out.append({**known[(database, a["code"])], "code": a["code"],
                    "comment": comment if isinstance(comment, str) else None,
                    "exchanges": inputs.get(a["code"], [])})
    return out


def table(archive: dict, reference: str | None = None) -> dict:
    """An unpacked archive as a person reads it: every process with its exchanges, the process ``reference`` first,
    the processes of other databases it reaches, its parameters and its research log."""
    point = archive["point"]
    model = point["model"]
    known: dict[Key, dict] = {(db, code): _said(*said) for db, codes in archive["names"].items()
                              for code, said in codes.items()}
    for db, rows in ((model, point), *archive["linked"].items()):
        for a in rows["activities"]:
            d = _data(a)
            known[(db, a["code"])] = _said(a["name"], a["product"], d.get("unit"), a["location"], d.get("categories"))
    own = _processes(model, point, known)
    own.sort(key=lambda p: p["code"] != reference)
    return {
        "model": model,
        "processes": own,
        "linked": [{"database": db, "processes": _processes(db, rows, known)} for db, rows in archive["linked"].items()],
        "parameters": [{"name": p["name"], "amount": p["amount"], "formula": p["formula"] or None,
                        "unit": _data(p).get("unit"), "description": _data(p).get("description")}
                       for p in point["parameters"]["database"]],
        "research": len(archive["research"]),
    }
