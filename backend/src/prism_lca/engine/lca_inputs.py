"""What a calculation reads: the databases its demand reaches, processed, as bw2calc's inputs.

bw2calc builds a system through ``bw2data.prepare_lca_inputs``, and that starts with ``databases.clean()``:
it processes EVERY database in the workspace that has changed since it was last processed, not only those the
calculation reaches. With a thousand models that is the whole workspace's backlog — measured at 104 s for the
first calculation after a thousand writes in other models — and it ties every calculation to the
intermediate states of models it never reads. A method switch (``LCA.switch_method`` with a method tuple) goes
the same way, once per method of a family.

So the inputs are prepared here instead, for the **hull** of the demand: the databases its own databases draw
on, and what those draw on, to the fixpoint. ``depends`` in the registry says what a database drew on when it
was last processed; for a database changed since then that can be out of date (a link added a moment ago), so
every changed database the closure reaches is processed first — processing reads the live exchanges and
rewrites ``depends`` — and the closure is taken again, until it holds no changed database. The datapackages,
the remapping and the demand are then what ``prepare_lca_inputs`` would have produced for this hull.

Brightway workaround: ``prepare_lca_inputs`` has no way to process only the databases a demand reaches. Once
bw2data limits ``databases.clean()`` to the graph of the demand, :func:`prepare` can hand back to it.
"""
from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

from prism_lca.engine.bootstrap import get_bd


@dataclass(frozen=True)
class Prepared:
    """bw2calc's constructor arguments for one demand, the hull they cover, and the factorisation stamp of that
    hull as read before anything was loaded (:func:`process_hull`)."""

    hull: frozenset[str]
    stamp: tuple
    demand: dict[int, float]
    data_objs: list
    remapping_dicts: dict


def demand_databases(demand: Iterable[int]) -> set[str]:
    """The databases the nodes of a demand (node ids) belong to."""
    from bw2data.backends.schema import ActivityDataset as AD

    ids = list(demand)
    if not ids:
        return set()
    return {db for (db,) in AD.select(AD.database).where(AD.id << ids).distinct().tuples()}


def hull(seeds: Iterable[str]) -> frozenset[str]:
    """``seeds`` and everything they draw on according to the registry's ``depends``, without processing.

    Exact for databases processed since their last change; for a changed one it is what it drew on before the
    change. That is enough to name a cached system or a job's scope — any change that adds a link is itself a
    change of a database inside this set — but not to build a system: :func:`prepare` processes first."""
    registry = get_bd().databases
    seen: set[str] = set()
    todo = list(seeds)
    while todo:
        name = todo.pop()
        if name in seen or name not in registry:
            continue
        seen.add(name)
        todo.extend(registry[name].get("depends") or ())
    return frozenset(seen)


def process_hull(seeds: Iterable[str]) -> tuple[frozenset[str], tuple]:
    """Process every changed database the closure of ``seeds`` reaches, to the fixpoint; return the hull and its
    factorisation stamp (``lca_generation.factorisation_stamp``).

    The stamp is the read that found nothing left to process, taken before any array is loaded: an edit or a
    method change landing after it moves the stamp, so a system built from what is loaded next is at worst
    stale, never stamped newer than it is. (A "changed" mark is cleared only by processing, which no one else
    does while this runs, so no changed database at the later check means none at the stamp either.)

    Hold ``registry_writes.held()``: processing writes the registry and ends by clearing a database's
    "changed" mark, which an edit landing in between would lose."""
    from prism_lca.engine import lca_generation
    from prism_lca.engine.locations import make_stored_locations_safe

    bd = get_bd()
    seeds = set(seeds)
    while True:
        current = hull(seeds)
        stamp = lca_generation.factorisation_stamp(current)
        changed = sorted(name for name in current if bd.databases[name].get("dirty"))
        if not changed:
            return current, stamp
        make_stored_locations_safe(databases=changed)  # processing evaluates locations with a round bracket
        for name in changed:
            # Processed, the database no longer counts as changed and its `depends` names the live links: the
            # next round reaches what they point to. Each round processes at least one database, so it ends.
            bd.Database(name).process()


def prepare(demand: dict[int, float], method: tuple) -> Prepared:
    """bw2calc's inputs for ``demand`` (node id → amount) and ``method``, its hull processed first.

    Hold ``registry_writes.held()`` (see :func:`process_hull`)."""
    from bw2data.backends.schema import ActivityDataset as AD

    bd = get_bd()
    if method not in bd.methods:
        raise KeyError(method)
    own = demand_databases(demand)
    covered, stamp = process_hull(own)
    # The demand's own databases last, as `prepare_lca_inputs` orders them; the rest sorted, so that two
    # builds of the same hull lay out the same matrices.
    names = sorted(covered - own) + sorted(own)
    data_objs = [bd.Database(name).datapackage() for name in names]
    data_objs.append(bd.Method(method).datapackage())
    # Like `prepare_lca_inputs`: every node id of the hull mapped to its key, for each of the three dicts.
    reversed_mapping = {
        i: (d, c) for d, c, i in AD.select(AD.database, AD.code, AD.id).where(AD.database << names).tuples()
    }
    remapping = {"activity": reversed_mapping, "product": reversed_mapping, "biosphere": reversed_mapping}
    return Prepared(hull=covered, stamp=stamp, demand=dict(demand), data_objs=data_objs, remapping_dicts=remapping)


def switch_method(lca, method: tuple) -> None:
    """Characterise ``lca`` with another method, keeping its factorisation; ``lca.method`` names it afterwards.

    ``LCA.switch_method`` given a method tuple prepares its inputs through ``prepare_lca_inputs`` and therefore
    processes every changed database of the workspace; given the method's datapackage it only loads it. Until
    the switch has succeeded the system is characterised with nothing anybody may rely on, so ``lca.method`` is
    unset meanwhile: a switch that raises half-way leaves a cached system that the next use switches again."""
    lca.method = None
    lca.switch_method([get_bd().Method(method).datapackage()])
    lca.method = method
