"""The factorised systems a calculation reuses, one per hull, within a few slots and a memory limit.

Building and factorising the technosphere is the expensive step of a calculation (about a second on ecoinvent)
and depends only on the databases the demand reaches — its hull (``engine/lca_inputs.py``) — not on the demand
or the method. So a built system is kept per (workspace, hull) and reused for every solve inside it: another
demand by back-substitution, another method by rebuilding only the characterisation.

The key used to be (workspace, every registered database): one slot per workspace in practice, so two models
calculated in turn rebuilt each other's system every time. Keyed by hull, models that do not draw on each other
keep their own systems. An entry is served only while :func:`lca_generation.factorisation_stamp` of its hull is
what it was when the entry was built — a write in another model leaves it standing, a write in its own hull
does not.

Bounded twice: by slots, and by an estimate of the memory the entries hold (an ecoinvent system with its
inventory matrices is around a hundred megabytes). Least recently used goes first; the entry just stored stays
even alone over the limit. All of it under ``lca._LCA_LOCK``, like the systems themselves: they are stateful.

The pardiso solver keeps one factorisation for the whole process, so switching between two cached systems
still refactorises the solver's matrix; what the slots save is reading, processing and assembling the arrays.
"""
from __future__ import annotations

import os
from collections import OrderedDict
from dataclasses import dataclass, field

from prism_lca.engine import lca_generation
from prism_lca.engine.bootstrap import get_bd
from prism_lca.errors import PrismError

#: Systems kept at most, across workspaces.
MAX_SLOTS = 4
#: What the kept systems may hold together, by the estimate of :func:`entry_bytes`. Overridable for a machine
#: with little memory, or for a long batch that alternates more models than four.
MAX_BYTES = int(os.environ.get("PRISM_LCA_CACHE_MB", "1024")) * 1024 * 1024


@dataclass
class Entry:
    lca: object
    method: tuple
    stamp: tuple
    hull: frozenset[str] = field(default_factory=frozenset)


_ENTRIES: OrderedDict[tuple[str, frozenset[str]], Entry] = OrderedDict()


def lookup(project: str, hull: frozenset[str], demand: dict) -> Entry | None:
    """A live entry that holds every node of ``demand``: the one built for ``hull``, else the most recent one
    whose hull contains it. A larger system answers a smaller demand exactly — the hull of a demand is closed
    under "draws on", so nothing outside it feeds into the demand's supply chain — and a background dataset
    looked up in the middle of a model's computation then reuses the model's system instead of building its
    own. An entry whose stamp moved is dropped on the way: it can never be served again, and its memory is
    better given to its successor."""
    exact = (project, hull)
    candidates = [exact] if exact in _ENTRIES else []
    candidates += [k for k in reversed(_ENTRIES) if k != exact and k[0] == project and hull <= k[1]]
    for key in candidates:
        entry = _ENTRIES[key]
        if entry.stamp != lca_generation.factorisation_stamp(entry.hull):
            _drop(key)
            continue
        if all(nid in entry.lca.dicts.activity for nid in demand):
            _ENTRIES.move_to_end(key)
            return entry
    return None


def store(project: str, hull: frozenset[str], lca, method: tuple, stamp: tuple) -> None:
    """Keep a freshly built system, then evict down to the limits. ``stamp`` was read right after the hull was
    processed, so a write landing during the build leaves the entry already stale."""
    key = (project, hull)
    if key in _ENTRIES:
        _drop(key)
    _ENTRIES[key] = Entry(lca=lca, method=method, stamp=stamp, hull=hull)
    _evict()


def _evict() -> None:
    while len(_ENTRIES) > MAX_SLOTS:
        _drop(next(iter(_ENTRIES)))
    while len(_ENTRIES) > 1 and sum(entry_bytes(e.lca) for e in _ENTRIES.values()) > MAX_BYTES:
        _drop(next(iter(_ENTRIES)))


def _drop(key, close: bool = False) -> None:
    """Forget an entry. ``close`` also closes the ZIP files its datapackages keep open (see
    :func:`release_cached`) — only there: an evicted system may still be in use by the computation that holds
    the lock and evicted it, and garbage collection closes the files once nothing does."""
    entry = _ENTRIES.pop(key, None)
    if entry is None or not close:
        return
    for package in getattr(entry.lca, "packages", None) or []:
        fs = getattr(package, "fs", None)
        if fs is not None:
            try:
                fs.close()
            except Exception:  # noqa: BLE001 - an already closed or odd filesystem must not fail an eviction
                pass


def _nbytes(obj) -> int:
    if obj is None:
        return 0
    total = 0
    for part in ("data", "indices", "indptr"):  # a scipy sparse matrix
        arr = getattr(obj, part, None)
        total += int(getattr(arr, "nbytes", 0) or 0)
    return total or int(getattr(obj, "nbytes", 0) or 0)


def entry_bytes(lca) -> int:
    """An estimate of the memory a built system holds: its matrices and vectors and the unit impacts cached on
    it, four times over. The rest of it — the mapped arrays, the datapackages and the id dictionaries bw2calc
    keeps beside the matrices — is not cheap to count, and on an ecoinvent system it came to three times the
    matrices: about 30 MB counted, 100 to 130 MB resident per system."""
    matrices = sum(
        _nbytes(getattr(lca, name, None))
        for name in (
            "technosphere_matrix", "biosphere_matrix", "characterization_matrix", "inventory",
            "characterized_inventory", "supply_array", "demand_array",
        )
    )
    adjoint = sum(int(getattr(v, "nbytes", 0) or 0) for v in (getattr(lca, "_prism_adjoint", None) or {}).values())
    return 4 * (matrices + adjoint)


def release_cached(project: str) -> None:
    """Drop the cached systems of ``project`` and close the ZIP files their datapackages keep open. bw2calc
    reads a database's processed arrays from ZIP files for as long as its LCA lives, and Windows refuses to
    delete an open file: a project directory cannot be removed while one of its LCAs is cached."""
    # The calculation module owns the lock, and imports this one.
    from prism_lca.engine.lca import _LCA_LOCK

    with _LCA_LOCK:
        for key in [k for k in _ENTRIES if k[0] == project]:
            _drop(key, close=True)


def cached_method(project: str) -> tuple | None:
    """A method some cached system of ``project`` is characterised with."""
    return next((e.method for k, e in _ENTRIES.items() if k[0] == project and e.method), None)


def inventory_method() -> tuple:
    """A registered LCIA method to solve the technosphere with, for a read that needs the inventory only.

    The supply vector does not depend on the method, so any method will do; one a cached system already holds
    spares rebuilding its characterisation. Only a method of THIS project's cache: the cache outlives a project
    switch, and the previous project's custom method is unknown here — the inventory then failed on a method it
    never needed.
    """
    bd = get_bd()
    method = cached_method(str(bd.projects.current))
    if method is None:
        method = next(iter(bd.methods), None)
    if method is None:
        raise PrismError(
            "No LCIA method is registered, so the technosphere cannot be solved.",
            code="no_methods",
            hint="Import impact methods for this workspace first.",
        )
    return tuple(method)


def _reset_for_tests() -> None:
    for key in list(_ENTRIES):
        _drop(key, close=True)
