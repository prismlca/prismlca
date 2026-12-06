"""Which code of a copied model is which code of its original: the copy's processes and exchanges each record
what they were copied from (``COPIED_FROM``, written by ``duplicate_foreground_database``), and this reads
it back as a map from the original's codes to the copy's.

Whatever names a part of the original by its code — an assumption on an exchange, a note on a process —
finds the same part in the copy through it. A process or exchange added to the copy afterwards has no
record and is not in the map; one rebuilt by hand neither.
"""
from __future__ import annotations

from prism_lca.engine.bootstrap import get_bd
from prism_lca.engine.difference_pairing import COPIED_FROM
from prism_lca.errors import PrismError


def copy_map(database: str) -> dict:
    """``{"processes": {original code: copy's code}, "exchanges": {original uid: copy's uid}}``."""
    bd = get_bd()
    if database not in bd.databases:
        raise PrismError(f"Database '{database}' does not exist.", code="database_not_found", status_code=404)
    processes: dict[str, str] = {}
    exchanges: dict[str, str] = {}
    for act in bd.Database(database):
        if origin := act.get(COPIED_FROM):
            processes[str(origin)] = act.key[1]
        for ex in act.exchanges():
            if (origin := ex.get(COPIED_FROM)) and ex.get("prism_uid"):
                exchanges[str(origin)] = ex["prism_uid"]
    return {"processes": processes, "exchanges": exchanges}
