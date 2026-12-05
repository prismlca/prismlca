"""Which databases changed, as two stamps: one for a cached factorisation, one for a model-state reader.

A global counter used to answer both: every write anywhere moved it, so with many models and parallel work a
write in one model threw away the factorisation of every other and stopped every running family job. Here the
answer is per database.

**A factorisation** (:func:`factorisation_stamp`) is read from processed arrays, and Brightway itself records
when those may be out of date: every write marks its database ``dirty`` and stamps ``modified``
(``databases.set_dirty``, called by every row save and delete, by the parameter recalculation and by
``Database.write``), and every processing stamps ``processed``. So the stamp of a hull is those three marks of
each of its databases, read from the registry — nothing has to remember to announce a change, and a reversible
parameter window (scenario apply → restore) is covered the same way, because its writes mark the database too.
On top comes an epoch for the changes that are not a database's: a method's factors (the cache keeps a system
across methods), and every caller that invalidates without saying where (imports, background resets).

**A model-state reader** — a running calculation job — needs to know whether the MODEL changed, which a
reversible window does not do. That is a counter per database (:func:`model_stamp`), moved by
``lca.invalidate_lca_cache(databases=…)``: the command bus names what each command changed by comparing the
registry before and after it (:func:`changes`, through ``lca.invalidating_what_changes`` — so a command whose
attribution says one model but whose undo rewrites the library is still counted where it wrote), a parameter
recalculation names its model, a model deletion names the model. Every unnamed model change moves an epoch that every stamp contains.

What still moves everyone: the global ``lca.model_generation()`` that long-lived caches key on (report
snapshots, review logs), which counts every change anywhere, as before.
"""
from __future__ import annotations

import itertools
from collections.abc import Iterable, Iterator
from contextlib import contextmanager

from prism_lca.engine.bootstrap import get_bd

#: One sequence for every counter below: each bump stores a value no reader has seen before, so two threads
#: bumping at once cannot leave a counter where a reader recorded it.
_TICK = itertools.count(1)
#: Unnamed changes that may move a factorisation (method factors, imports, resets).
_FACTOR_EPOCH = 0
#: Unnamed changes of the model.
_MODEL_EPOCH = 0
#: (workspace, database) → the tick of its last named model change.
_MODEL_GEN: dict[tuple[str, str], int] = {}


def _project() -> str:
    return str(get_bd().projects.current)


def _marks(meta: dict | None) -> tuple:
    """What says a database's processed arrays may have changed: written since (``modified``, ``dirty``) or
    processed again (``processed``), and what it draws on."""
    if meta is None:
        return ("absent",)
    return (meta.get("modified"), meta.get("processed"), bool(meta.get("dirty")), tuple(meta.get("depends") or ()))


def registry_marks() -> dict[str, tuple]:
    """The marks of every database of the active workspace."""
    return {name: _marks(meta) for name, meta in get_bd().databases.data.items()}


def factorisation_stamp(hull: Iterable[str]) -> tuple:
    """Equal for two reads of the same hull exactly when no array a factorisation of it holds can differ."""
    registry = get_bd().databases.data
    return (_FACTOR_EPOCH, tuple((name, _marks(registry.get(name))) for name in sorted(hull)))


def model_stamp(databases: Iterable[str]) -> tuple:
    """Equal for two reads exactly when none of ``databases`` changed as a model in between (see the module)."""
    project = _project()
    return (_MODEL_EPOCH, tuple((name, _MODEL_GEN.get((project, name), 0)) for name in sorted(databases)))


def bump(databases: Iterable[str] | None, *, model_change: bool) -> None:
    """Record a change: of ``databases``, or — ``None`` — of anything. ``model_change=False`` is a reversible
    window: it moves no model stamp, and the factorisation stamp sees its writes in the registry already."""
    global _FACTOR_EPOCH, _MODEL_EPOCH
    if databases is None:
        if model_change:
            _FACTOR_EPOCH = next(_TICK)
            _MODEL_EPOCH = next(_TICK)
        return
    if not model_change:
        return
    project = _project()
    for name in databases:
        _MODEL_GEN[(project, name)] = next(_TICK)


@contextmanager
def changes() -> Iterator[set[str]]:
    """Collect the databases whose registry entry a block changes — added, removed, written or processed.

    Yields a set that is filled when the block ends (also when it raises): what a command wrote, read off the
    registry rather than off its own account of itself."""
    before = registry_marks()
    changed: set[str] = set()
    try:
        yield changed
    finally:
        after = registry_marks()
        changed.update(name for name in before.keys() | after.keys() if before.get(name) != after.get(name))
