"""Which process a foreground model is about when nothing else names it: the rule that ranks its reference process.

A model is a tree that ends in one process — the packaged product, the delivered service — and the process no
other process of the model consumes is that end, a root. Roots rank by a stated reference quantity first
(``model.set_reference_quantity`` has said which process is the functional unit), then by how many technosphere
inputs they have, then by name, then by code. A model without a root (a cycle) ranks all its processes the same
way. Of several processes marked as the reference quantity — the app never writes two, a bundle or a write from
outside could — the one with the lowest code counts.

The code comes last because Brightway reads a database in random order (``Database.__iter__`` without
``order_by`` sorts by ``RANDOM()``): two roots alike in everything else swapped places from call to call, and with
them the process the results open on, the process a new reference quantity divides and the process the health
check calls "not part of the result". The code is the field that stays the same through undo, renaming and a
bundle round trip; which of two twins it picks means nothing, that it always picks the same one is the point.

One rule for every reader, so all of them name the same process: the model view, the report and the health check
(``model.reference_candidates``, ``model.find_reference_quantity``), the model hash (engine/model_fingerprint.py)
and the model index (orchestration/model_index/index.py).
"""
from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

#: Marks the small process that divides a model by a parameter, so a second call finds it instead of
#: stacking another one on top. Two of them would divide twice and make every result 1/n² of the
#: truth — the one failure mode this feature must not have (V233).
REF_QUANTITY_KEY = "prism_ref_quantity"


def follow_codes(node, codes: dict[str, str]) -> None:
    """In a copied process that is the reference quantity, name the copy of the process it divides: ``codes`` maps
    the original's codes to the copy's."""
    quantity = node.get(REF_QUANTITY_KEY)
    if quantity and quantity.get("of") in codes:
        node[REF_QUANTITY_KEY] = {**quantity, "of": codes[quantity["of"]]}


def rank(marked: bool, inputs: int, name: Any, code: str) -> tuple:
    """The sort key of a candidate reference process; the lowest comes first."""
    return (not marked, -inputs, str(name or "").lower(), code)


def stated(nodes: Mapping[str, Any]) -> str | None:
    """The code of the process marked as the model's reference quantity, the lowest of several; ``nodes``: the
    model's processes by code (bw2data nodes or their data — anything with ``get``)."""
    return min((code for code, node in nodes.items() if node.get(REF_QUANTITY_KEY)), default=None)


def reference_process(database: str, nodes: Mapping[str, Any], exchanges: Iterable[tuple]) -> str | None:
    """The code of the model's reference process from its rows, ``None`` for a model without processes.

    ``nodes``: the model's processes by code, as for :func:`stated`. ``exchanges``: its exchange rows as
    ``(output_code, input_database, input_code, type column, data)``. An exchange counts by the type in its data,
    the way bw2data's ``exchange.get("type")`` reads it in ``model.reference_candidates``, not by the column."""
    consumed: set[str] = set()
    inputs = dict.fromkeys(nodes, 0)
    for out_code, in_db, in_code, _type, data in exchanges:
        if out_code not in nodes or (data or {}).get("type") != "technosphere":
            continue
        inputs[out_code] += 1
        if in_db == database and in_code != out_code:
            consumed.add(in_code)
    pool = [code for code in nodes if code not in consumed] or list(nodes)
    if not pool:
        return None
    return min(pool, key=lambda c: rank(bool(nodes[c].get(REF_QUANTITY_KEY)), inputs[c], nodes[c].get("name"), c))
