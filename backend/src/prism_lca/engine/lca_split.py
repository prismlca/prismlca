"""Scores from a background factorised once: the split path of a calculation.

A background database (ecoinvent, BAFU) never draws on a model, so the technosphere of every calculation is
block-triangular. With ``A`` the technosphere (products × activities), ``B`` the biosphere and ``c`` the
characterisation of one method, split into background rows and columns (b) and the rest (f) — the model and the
libraries it links — the block ``A_fb`` is zero, and the score of a demand ``f`` is::

    score = yᵀ·f_b + (h_f − A_bfᵀ·y)ᵀ · A_ff⁻¹·f_f        with   h = Bᵀ·c   and   y = A_bb⁻ᵀ·h_b

``y`` is the score of one unit of every background product. It needs the background factorised — once per
background state — and one transposed solve per method, and nothing a model does changes it: not an edit, not a
calculation of another model. What is left per calculation is the small foreground system. The full path
(``lca.get_lca``) factorises the whole hull instead, about a second on ecoinvent, every time another model was
calculated in between, because the solver keeps one factorisation per process.

**What is kept.** One :class:`Background` per (workspace, background databases) — its matrices, its own solver
with the factorisation of ``A_bbᵀ`` (not the process-wide one the full path uses, which every full calculation
replaces), and per method the characterisation factors and ``y``. One :class:`Foreground` per (workspace,
foreground databases), rebuilt after every change to one of them, which costs milliseconds. Both are built from
Brightway's processed datapackages through ``matrix_utils``, with the arguments bw2calc uses itself: flipped
inputs, implicit production, summed duplicates and the site-generic filter of regionalised factors are Brightway's,
not a second reading of the exchanges.

**What it computes.** Scores and the direct share of one process, for one demand and any number of methods —
``compute_lcia``, ``compute_multi`` and the calculation jobs. Everything that reads the solved system (contribution
trees, the hotspot matrix, inventories, Monte Carlo, graphs, comparisons and differences that observe the system)
stays on the full path. The result agrees with the full path to solver precision, not bit for bit: the order of
the arithmetic differs, so tests compare with a tolerance.

**When it steps aside.** :func:`scores` answers ``None`` and the caller takes the full path whenever the split
cannot vouch for the result: switched off (``PRISM_LCA_SPLIT=0``), no background in the hull, a background that
draws on an editable database, a scenario or sensitivity window open on the model (it writes the model and must
see its own state), a foreground that is not square or singular, a demand or a link that the model and its
background do not produce, a direct share asked of a background dataset, a calculation none of whose databases holds
an elementary flow (Brightway refuses it, and the full path says why), a background or model that changed while it
was read, or any unexpected error. Each time the reason is counted (:func:`stats`, ``GET /calc/split``) and
logged once per workspace and reason, so a fallback is never silent.

**Locks.** The full path computes under ``lca._LCA_LOCK``, and long full calculations hold it for seconds. The split
path does not wait for them when it does not have to: when nothing in its hull needs processing and no window is
open on it, it reads under ``PROJECT_LOCK`` only (``registry_writes.held()``: no edit, no processing and no
workspace switch meanwhile) — the processed arrays, the registry marks, the foreground. When something needs
processing — after every edit — it must not process in the middle of a long writer that runs without
``PROJECT_LOCK`` (a parameter recalculation, the library import, a scenario window); those hold ``_LCA_LOCK`` for
writing. So it processes through the lock's side door (``engine/lca_lock.py``): under ``PROJECT_LOCK``, beside a
holder that only reads — a contribution tree, a hotspot matrix, an inventory — and without waiting for it. Only
while a writer holds the lock or waits for it does it take a reading hold itself and wait. A background is built
outside both locks from packages opened under them, and kept only if its databases did not change meanwhile. Lock
order: ``_LCA_LOCK`` → ``PROJECT_LOCK`` → ``_CACHE_LOCK``; a background's own lock and ``_BUILD_LOCK`` are taken
with none of the first two held.
"""
from __future__ import annotations

import logging
import os
import threading
from collections import Counter, OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field

from prism_lca.engine import (
    lca_generation,
    lca_inputs,
    left_workspace,
    param_window,
    registry_writes,
)
from prism_lca.engine.bootstrap import get_bd

logger = logging.getLogger(__name__)

#: ``PRISM_LCA_SPLIT=0`` sends every calculation down the full path (a comparison, or a suspected fault here).
ENABLED = os.environ.get("PRISM_LCA_SPLIT", "1") != "0"
#: Backgrounds kept at most, across workspaces: each holds a factorisation (about 130 MB for ecoinvent 3.12 cutoff).
MAX_BACKGROUNDS = 2
#: Foregrounds kept at most: a model and its libraries, rebuilt in milliseconds.
MAX_FOREGROUNDS = 64

_CACHE_LOCK = threading.Lock()  # the two caches; held only for lookups and stores
_BUILD_LOCK = threading.Lock()  # one background build at a time: two threads asking for the same one build it once


class Ineligible(Exception):
    """The split path cannot vouch for this calculation; the message says why, for the record."""


@dataclass(frozen=True)
class Result:
    """Scores in the order of the methods asked for, the direct share of the process asked for (or None), and what
    they were read from: the workspace, the hull and its model stamp at that moment (``lca_generation``)."""

    scores: list[float]
    direct: list[float] | None
    project: str
    hull: frozenset[str]
    model_stamp: tuple


class _Ids:
    """Node ids → positions, vectorised: ``ids`` sorted, ``positions[i]`` where ``ids[i]`` sits."""

    def __init__(self, ids, positions=None):
        import numpy as np

        ids = np.asarray(ids, dtype=np.int64)
        positions = np.arange(len(ids)) if positions is None else np.asarray(positions, dtype=np.int64)
        order = np.argsort(ids, kind="stable")
        self.ids, self.positions = ids[order], positions[order]

    def find(self, query):
        """Positions of ``query`` ids, −1 where an id is absent."""
        import numpy as np

        query = np.asarray(query, dtype=np.int64)
        if not len(self.ids):
            return np.full(len(query), -1, dtype=np.int64)
        at = np.clip(np.searchsorted(self.ids, query), 0, len(self.ids) - 1)
        return np.where(self.ids[at] == query, self.positions[at], -1)

    def one(self, node_id: int) -> int:
        return int(self.find([node_id])[0])


@dataclass
class _Factors:
    """One method's site-generic characterisation factors by flow id, as bw2calc's characterisation matrix holds
    them (flipped, duplicates summed, regionalised factors filtered out)."""

    flows: _Ids
    values: object  # ndarray, aligned with ``flows.ids``

    def at(self, flow_ids):
        import numpy as np

        pos = self.flows.find(flow_ids)
        out = np.zeros(len(pos))
        hit = pos >= 0
        out[hit] = self.values[pos[hit]]
        return out


def _method_factors(package) -> _Factors:
    import matrix_utils as mu
    import numpy as np
    from bw2calc.utils import consistent_global_index

    # As bw2calc's `load_lcia_data`, except that the rows are the method's own flows rather than one system's:
    # a factor is then looked up for the background and every foreground alike.
    try:
        global_index = consistent_global_index([package])
        keep = (lambda x: x["col"] == global_index) if global_index is not None else None
        mm = mu.MappedMatrix(
            packages=[package], matrix="characterization_matrix", use_arrays=False, use_distributions=False,
            seed_override=None, diagonal=True, custom_filter=keep,
        )
    except mu.errors.AllArraysEmpty as exc:
        raise Ineligible("the method has no site-generic characterisation factors") from exc
    finally:
        _close([package])
    return _Factors(flows=_Ids(mm.row_mapper.array), values=np.asarray(mm.matrix.diagonal(), dtype=float))


class _Solver:
    """Solves ``A_bbᵀ·Y = H`` with a factorisation of its own. pypardiso's module-level solver keeps one
    factorisation for the whole process, and every full calculation replaces it; an own instance keeps ours."""

    def __init__(self, technosphere):
        self.transposed = technosphere.T.tocsr()
        self.transposed.sort_indices()
        self._pardiso = None
        self._lu = None
        try:
            from pypardiso.pardiso_wrapper import PyPardisoSolver

            self._pardiso = PyPardisoSolver()
            self._pardiso.factorize(self.transposed)
        except ImportError as exc:  # pragma: no cover - the bundle ships MKL (prism_backend.spec)
            from scipy.sparse.linalg import splu

            from prism_lca.engine.lca import _warn_scipy_fallback

            _warn_scipy_fallback(exc)
            self._lu = splu(technosphere.tocsc())

    def solve(self, rhs):
        import numpy as np

        if self._pardiso is not None:
            out = self._pardiso.solve(self.transposed, rhs)
        else:  # pragma: no cover - see __init__
            out = self._lu.solve(rhs, trans="T")
        return np.asarray(out).reshape(rhs.shape)

    def nbytes(self) -> int:
        """Memory of the factorisation: PARDISO's own count (permanent symbolic plus numerical factor, in KiB),
        or the stored factors of SuperLU."""
        pardiso, lu = self._pardiso, self._lu  # read once: `free` may run meanwhile (stats holds no background lock)
        if pardiso is not None:
            return int(pardiso.iparm[15] + pardiso.iparm[16]) * 1024
        if lu is not None:  # pragma: no cover - see __init__
            return int(lu.L.nnz + lu.U.nnz) * 12
        return 0

    def free(self) -> None:
        """Give the factorisation's memory back: pypardiso does not when the object is collected."""
        if self._pardiso is not None:
            self._pardiso.free_memory(everything=True)
            self._pardiso = None
        self._lu = None


@dataclass
class Background:
    """The background of a workspace, factorised once, with what each method needs of it."""

    project: str
    databases: frozenset[str]
    stamp: tuple
    products: _Ids
    biosphere_t: object  # csr, background activities × flows
    flow_ids: object  # ndarray, the flows of biosphere_t's columns
    solver: _Solver | None
    #: Its databases that hold elementary flows. A larger background answers a smaller one, but Brightway's test for
    #: an empty inventory reads the calculation's own databases, so this is asked per database.
    with_flows: frozenset[str] = frozenset()
    factors: dict = field(default_factory=dict)  # method → _Factors
    intensity: dict = field(default_factory=dict)  # method → y (score of one unit of each background product)
    lock: threading.Lock = field(default_factory=threading.Lock)
    released: bool = False

    def intensities(self, methods: list[tuple]):
        """``y`` of each method as columns (background products × methods); missing ones in one solve. Hold
        ``self.lock``."""
        import numpy as np

        missing = [m for m in dict.fromkeys(methods) if m not in self.intensity]
        if missing and self.solver is not None:
            rhs = np.column_stack([self.biosphere_t @ self.factors[m].at(self.flow_ids) for m in missing])
            solved = self.solver.solve(rhs)
            if not np.all(np.isfinite(solved)):
                raise Ineligible("the background solve did not give finite intensities")
            for j, m in enumerate(missing):
                self.intensity[m] = solved[:, j]
        elif missing:
            for m in missing:
                self.intensity[m] = np.zeros(0)
        return np.column_stack([self.intensity[m] for m in methods])

    def nbytes(self) -> int:
        """What this background holds: the factorisation, the biosphere matrix and the intensity of each method."""
        matrix = sum(int(getattr(getattr(self.biosphere_t, a, None), "nbytes", 0)) for a in ("data", "indices"))
        factor = self.solver.nbytes() if self.solver is not None else 0
        return factor + matrix + sum(int(v.nbytes) for v in self.intensity.values())

    def release(self) -> None:
        """Free the factorisation once no calculation uses it."""
        with self.lock:
            self.released = True
            if self.solver is not None:
                self.solver.free()


@dataclass
class Foreground:
    """The model and the libraries it links, as the small system the split solves per calculation."""

    project: str
    databases: frozenset[str]
    stamp: tuple
    rows: _Ids  # foreground products → row of A_ff
    cols: _Ids  # foreground activities → column of A_ff
    lu: object  # splu of A_ff
    interface: object  # csr, background products this foreground draws on × foreground activities (A_bf)
    interface_ids: object  # ndarray, the product ids of interface's rows
    biosphere_t: object  # csr, foreground activities × flows
    flow_ids: object
    _bound: tuple | None = None  # (background, positions of interface_ids in it)

    def bind(self, background: Background):
        """Where the background products this foreground draws on sit in ``background``."""
        bound = self._bound
        if bound is not None and bound[0] is background:
            return bound[1]
        pos = background.products.find(self.interface_ids)
        if (pos < 0).any():
            raise Ineligible("the model links a dataset its background does not produce")
        self._bound = (background, pos)  # one background at a time
        return pos


_BACKGROUNDS: OrderedDict[tuple[str, frozenset[str]], Background] = OrderedDict()
_FOREGROUNDS: OrderedDict[tuple[str, frozenset[str]], Foreground] = OrderedDict()
#: Backgrounds dropped under ``_CACHE_LOCK`` and released after it: releasing waits for a calculation using one.
_later: list[Background] = []
_STATS: dict = {"split": 0, "full": Counter()}
_LOGGED: set[tuple[str, str]] = set()


# --- what the hull is made of ---------------------------------------------------------------------------------


def partition(hull: frozenset[str]) -> tuple[frozenset[str], frozenset[str]]:
    """(background, foreground) of a processed hull. The background is what the imported backgrounds in it draw
    on, to the fixpoint; the foreground is the rest — the model, the libraries it links, a biosphere nothing in
    the background reaches. Raises :class:`Ineligible` when there is no background to factorise once, or when a
    background draws on something editable (then a write there would have to refactorise it)."""
    from prism_lca.engine.backgrounds.common import is_background
    from prism_lca.engine.guardrails import is_read_only
    from prism_lca.engine.library import is_library

    seeds = {name for name in hull if is_background(name)}
    if not seeds:
        raise Ineligible("no background database in the calculation")
    background = lca_inputs.hull(seeds)
    editable = sorted(n for n in background if n not in seeds and (is_library(n) or not is_read_only(n)))
    if editable:
        raise Ineligible(f'a background draws on the editable database "{editable[0]}"')
    return frozenset(background), frozenset(hull - background)


def _processed_package(name: str):
    """The last processed datapackage of a database, without processing it first. ``Database.datapackage()``
    processes a database marked changed on the spot — here that could be in the middle of a long writer that
    relies on the LCA lock to keep calculations out (see the module)."""
    from bw_processing import load_datapackage
    from fsspec.implementations.zip import ZipFileSystem

    db = get_bd().Database(name)
    return load_datapackage(ZipFileSystem(db.dirpath_processed() / db.filename_processed()))


def _close(packages) -> None:
    """Close the ZIP files the packages read from: Windows refuses to delete a workspace with one open."""
    for package in packages:
        fs = getattr(package, "fs", None)
        if fs is not None:
            try:
                fs.close()
            except Exception:  # noqa: BLE001 - an already closed or odd filesystem must not fail a calculation
                pass


# --- building ---------------------------------------------------------------------------------------------------


def _inventory_matrices(packages, *, empty_ok: bool = False):
    """Technosphere and biosphere ``MappedMatrix`` of ``packages``, built as bw2calc's ``load_lci_data`` builds
    them (no arrays, no distributions). ``None`` when they hold no technosphere and ``empty_ok``."""
    import matrix_utils as mu

    kw = {"use_arrays": False, "use_distributions": False, "seed_override": None}
    try:
        tech = mu.MappedMatrix(packages=packages, matrix="technosphere_matrix", **kw)
    except mu.errors.AllArraysEmpty:
        if empty_ok:
            return None
        raise
    bio = mu.MappedMatrix(packages=packages, matrix="biosphere_matrix", col_mapper=tech.col_mapper, empty_ok=True, **kw)
    return tech, bio


def _holds_flows(package) -> bool:
    """Whether a processed database holds elementary flows (rows of the biosphere matrix)."""
    biosphere = package.filter_by_attribute("matrix", "biosphere_matrix")
    return any(
        res.get("kind") == "indices" and len(package.get_resource(res["name"])[0]) for res in biosphere.resources
    )


def _build_background(project: str, databases: frozenset[str], stamp: tuple, packages: list) -> Background:
    """``packages``: the processed datapackages of ``databases``, in sorted order (as ``_snapshot`` opens them)."""
    import numpy as np

    try:
        with_flows = frozenset(n for n, p in zip(sorted(databases), packages, strict=True) if _holds_flows(p))
        built = _inventory_matrices(packages, empty_ok=True)
    finally:
        _close(packages)
    if built is None:  # backgrounds without processes: factors only
        return Background(project, databases, stamp, _Ids([]), None, np.zeros(0, dtype=np.int64), None, with_flows)
    tech, bio = built
    if len(tech.row_mapper) != len(tech.col_mapper):
        raise Ineligible("the background technosphere is not square")
    technosphere = tech.matrix.tocsr().astype(float)
    return Background(
        project, databases, stamp,
        products=_Ids(tech.row_mapper.array),
        biosphere_t=bio.matrix.T.tocsr().astype(float),
        flow_ids=np.asarray(bio.row_mapper.array, dtype=np.int64),
        solver=_Solver(technosphere),
        with_flows=with_flows,
    )


def _build_foreground(project: str, databases: frozenset[str], stamp: tuple) -> Foreground | None:
    """Read the foreground's processed arrays now (under the project lock: nothing processes them meanwhile).
    ``None`` when it holds no process — a demand in the background, or a biosphere only."""
    import numpy as np
    from bw2data.backends.schema import ActivityDataset as AD
    from scipy.sparse.linalg import splu

    packages = [_processed_package(n) for n in sorted(databases)]
    try:
        built = _inventory_matrices(packages, empty_ok=True)
    finally:
        _close(packages)
    if built is None:
        return None
    tech, bio = built
    row_ids = np.asarray(tech.row_mapper.array, dtype=np.int64)
    col_ids = np.asarray(tech.col_mapper.array, dtype=np.int64)
    nodes = np.fromiter(
        (i for (i,) in AD.select(AD.id).where(AD.database << sorted(databases)).tuples()), dtype=np.int64
    )
    own = np.isin(row_ids, nodes)
    if int(own.sum()) != len(col_ids):
        raise Ineligible("the model's technosphere is not square")
    matrix = tech.matrix.tocsr().astype(float)
    try:
        lu = splu(matrix[own].tocsc())
    except RuntimeError as exc:  # "Factor is exactly singular"
        raise Ineligible("the model's technosphere is singular") from exc
    return Foreground(
        project, databases, stamp,
        rows=_Ids(row_ids[own]),
        cols=_Ids(col_ids),
        lu=lu,
        interface=matrix[~own],
        interface_ids=row_ids[~own],
        biosphere_t=bio.matrix.T.tocsr().astype(float),
        flow_ids=np.asarray(bio.row_mapper.array, dtype=np.int64),
    )


# --- the caches ------------------------------------------------------------------------------------------------


def _live_background(project: str, databases: frozenset[str]) -> Background | None:
    """Under ``_CACHE_LOCK``. The entry for ``databases``, else one whose databases contain them — a larger
    background answers a smaller one exactly, since a background is closed under "draws on". Stale ones go."""
    exact = (project, databases)
    keys = ([exact] if exact in _BACKGROUNDS else []) + [
        k for k in reversed(_BACKGROUNDS) if k != exact and k[0] == project and databases <= k[1]
    ]
    for key in keys:
        entry = _BACKGROUNDS[key]
        if entry.released or entry.stamp != lca_generation.factorisation_stamp(entry.databases):
            _BACKGROUNDS.pop(key, None)
            _later.append(entry)
            continue
        _BACKGROUNDS.move_to_end(key)
        return entry
    return None


def _release_dropped() -> None:
    with _CACHE_LOCK:
        dropped = list(_later)
        _later.clear()
    for entry in dropped:
        entry.release()


def _store_background(entry: Background) -> None:
    with _CACHE_LOCK:
        _BACKGROUNDS[(entry.project, entry.databases)] = entry
        while len(_BACKGROUNDS) > MAX_BACKGROUNDS:
            _later.append(_BACKGROUNDS.popitem(last=False)[1])
    _release_dropped()


def _live_foreground(project: str, databases: frozenset[str], stamp: tuple) -> Foreground | None:
    """Under ``_CACHE_LOCK``."""
    entry = _FOREGROUNDS.get((project, databases))
    if entry is None:
        return None
    if entry.stamp != stamp:
        _FOREGROUNDS.pop((project, databases), None)
        return None
    _FOREGROUNDS.move_to_end((project, databases))
    return entry


def _store_foreground(entry: Foreground) -> None:
    with _CACHE_LOCK:
        _FOREGROUNDS[(entry.project, entry.databases)] = entry
        while len(_FOREGROUNDS) > MAX_FOREGROUNDS:
            _FOREGROUNDS.popitem(last=False)


def release(project: str) -> None:
    """Forget the systems of ``project`` and free their factorisations — a workspace deleted or replaced."""
    with _CACHE_LOCK:
        for key in [k for k in _BACKGROUNDS if k[0] == project]:
            _later.append(_BACKGROUNDS.pop(key))
        for key in [k for k in _FOREGROUNDS if k[0] == project]:
            _FOREGROUNDS.pop(key)
    _release_dropped()


# --- one calculation -------------------------------------------------------------------------------------------


@dataclass
class _Snapshot:
    project: str
    demand: dict[int, float]  # node id → amount, read with everything else
    hull: frozenset[str]
    model_stamp: tuple
    background: frozenset[str]
    bg_stamp: tuple
    bg_entry: Background | None
    bg_packages: list | None  # opened under the lock when the background has to be built
    foreground: Foreground | None
    factors: dict  # method → _Factors the background entry does not hold yet


_NEEDS_PROCESSING = object()


def _snapshot(demand_of: Callable[[], dict[int, float]], methods: list[tuple], *, process: bool):
    """Everything the calculation reads, read under ``PROJECT_LOCK`` (and, with ``process``, with no writer of
    ``_LCA_LOCK`` under way: :func:`_processed_snapshot`). Without ``process`` answers ``_NEEDS_PROCESSING`` when a
    database of the hull is marked changed."""
    bd = get_bd()
    project = str(bd.projects.current)
    switches = left_workspace.switch_count()
    windows = param_window.generation()
    # Read here, after the counters: the demand's sign follows the reference flow, which a scenario window may
    # have flipped while this calculation waited for it to close.
    demand = demand_of()
    seeds = lca_inputs.demand_databases(demand)
    if not seeds:
        raise Ineligible("the demand names no process")
    if process:
        hull, _stamp = lca_inputs.process_hull(seeds)
    else:
        hull = lca_inputs.hull(seeds)
        if any(bd.databases[n].get("dirty") for n in hull):
            return _NEEDS_PROCESSING
    if param_window.open_databases() & hull:
        raise Ineligible("a scenario or sensitivity window is open on the model")
    background, foreground = partition(hull)
    bg_stamp = lca_generation.factorisation_stamp(background)
    fg_stamp = lca_generation.factorisation_stamp(foreground)
    unknown = [m for m in methods if m not in bd.methods]
    if unknown:
        raise Ineligible("a method is not registered")  # the full path says which, in its own words
    with _CACHE_LOCK:
        bg_entry = _live_background(project, background)
        fg_entry = _live_foreground(project, foreground, fg_stamp) if foreground else None
    if fg_entry is None and foreground:
        fg_entry = _build_foreground(project, foreground, fg_stamp)
        if fg_entry is not None:
            _store_foreground(fg_entry)
    known = bg_entry.factors if bg_entry is not None else {}
    factors = {m: _method_factors(bd.Method(m).datapackage()) for m in dict.fromkeys(methods) if m not in known}
    bg_packages = None if bg_entry is not None else [_processed_package(n) for n in sorted(background)]
    # Nothing moved while it was read: no window opened or closed, no switch, no change in the hull.
    moved = (
        param_window.generation() != windows
        or left_workspace.switch_count() != switches
        or str(bd.projects.current) != project
        or lca_generation.factorisation_stamp(background) != bg_stamp
        or lca_generation.factorisation_stamp(foreground) != fg_stamp
    )
    if moved:
        if bg_packages:
            _close(bg_packages)
        raise Ineligible("the model or its workspace changed while it was read")
    return _Snapshot(
        project=project, demand=demand, hull=hull, model_stamp=lca_generation.model_stamp(hull), background=background,
        bg_stamp=bg_stamp, bg_entry=bg_entry, bg_packages=bg_packages, foreground=fg_entry, factors=factors,
    )


def _background_of(snap: _Snapshot) -> Background:
    """The snapshot's background: the live entry it found, else one built now from the packages it opened."""
    if snap.bg_entry is not None:
        return snap.bg_entry
    with _BUILD_LOCK:
        with _CACHE_LOCK:
            entry = _live_background(snap.project, snap.background)
        if entry is not None:  # another calculation built it while this one waited
            _close(snap.bg_packages)
        else:
            entry = _build_background(snap.project, snap.background, snap.bg_stamp, snap.bg_packages)
            # Built from packages opened under the lock; kept only if nothing processed them since.
            bd = get_bd()
            if str(bd.projects.current) != snap.project or (
                lca_generation.factorisation_stamp(snap.background) != snap.bg_stamp
            ):
                entry.release()
                raise Ineligible("the background changed while it was factorised")
            _store_background(entry)
    _release_dropped()
    return entry


def _solve(bg: Background, fg: Foreground | None, demand: dict[int, float], methods: list[tuple], direct_of):
    import numpy as np

    with bg.lock:
        if bg.released:
            raise Ineligible("the background was released while it was in use")
        Y = bg.intensities(methods)
        factors = [bg.factors[m] for m in methods]
    scores = np.zeros(len(methods))
    f_f = np.zeros(len(fg.rows.ids)) if fg is not None else None
    for node, amount in demand.items():
        row = fg.rows.one(node) if fg is not None else -1
        if row >= 0:
            f_f[row] += amount
            continue
        product = bg.products.one(node)
        if product < 0:
            raise Ineligible("the demand is neither in the model nor in its background")
        scores += amount * Y[product]
    direct = None
    if fg is not None and f_f.any():
        supply = fg.lu.solve(f_f)  # A_ff⁻¹·f_f: the runs of each foreground activity
        H = fg.biosphere_t @ np.column_stack([f.at(fg.flow_ids) for f in factors])  # h_f per method
        R = H - fg.interface.T @ Y[fg.bind(bg)]  # h_f − A_bfᵀ·y
        scores += supply @ R
        if direct_of is not None:
            col = fg.cols.one(direct_of)
            if col < 0:
                raise Ineligible("the process has no column of its own")
            direct = H[col] * supply[col]
    elif direct_of is not None:
        raise Ineligible("direct and upstream of a background dataset are read off the full system")
    if not np.all(np.isfinite(scores)):
        raise Ineligible("the split gave a score that is not finite")
    return [float(s) for s in scores], None if direct is None else [float(d) for d in direct]


def _processed_snapshot(demand_of: Callable[[], dict[int, float]], methods: list[tuple]) -> _Snapshot:
    """The snapshot of a hull that needs processing: through the LCA lock's side door beside a holder that only
    reads, else — a writer holds the lock or waits for it — after waiting for a reading hold of our own."""
    from prism_lca.engine.lca import _LCA_LOCK

    with registry_writes.held(), _LCA_LOCK.processing() as admitted:
        if admitted:
            return _snapshot(demand_of, methods, process=True)
    with _LCA_LOCK.reading(), registry_writes.held():
        return _snapshot(demand_of, methods, process=True)


def _compute(demand_of: Callable[[], dict[int, float]], methods: list[tuple], direct_of) -> Result:
    with registry_writes.held():
        snap = _snapshot(demand_of, methods, process=False)
    if snap is _NEEDS_PROCESSING:
        snap = _processed_snapshot(demand_of, methods)
    bg = _background_of(snap)
    with bg.lock:
        # The snapshot's factors join the background only while nothing they were read from has changed: a
        # background another calculation built meanwhile may stem from an edited method, and would keep the old
        # factors under its new stamp. A change after this check makes the background itself stale.
        if lca_generation.factorisation_stamp(snap.background) != snap.bg_stamp:
            raise Ineligible("the background changed while it was read")
        for m, f in snap.factors.items():
            bg.factors.setdefault(m, f)
    if not (bg.with_flows & snap.background) and (snap.foreground is None or not len(snap.foreground.flow_ids)):
        # Brightway refuses this (EmptyBiosphere) and the full path explains it; a zero here would pass for a result.
        raise Ineligible("no database of the calculation holds an elementary flow")
    scores, direct = _solve(bg, snap.foreground, snap.demand, methods, direct_of)
    return Result(scores, direct, snap.project, snap.hull, snap.model_stamp)


def scores(
    demand: dict[int, float] | Callable[[], dict[int, float]], methods: list[tuple], *, direct_of: int | None = None
) -> Result | None:
    """The scores of ``demand`` (node id → amount) for each of ``methods`` on the split path, with the direct share
    of node ``direct_of`` when asked — or ``None``, and the reason recorded, when the full path has to compute
    them (see the module). Takes no lock the caller has to hold. A demand that depends on the model's state (the
    sign of a reference flow) is passed as a function: it is read with the matrices, under the same locks."""
    if not ENABLED:
        return skipped("switched off (PRISM_LCA_SPLIT=0)")
    methods = [tuple(m) for m in methods]
    demand_of = demand if callable(demand) else (lambda: demand)
    try:
        result = _compute(demand_of, methods, direct_of)
    except Ineligible as exc:
        return skipped(str(exc))
    except Exception as exc:  # noqa: BLE001 - never fail a calculation the full path can still do
        logger.warning("Split calculation failed, computing on the full path", exc_info=True)
        return skipped(f"unexpected error ({type(exc).__name__})")
    _STATS["split"] += 1
    return result


def skipped(reason: str) -> None:
    """Record that a calculation takes the full path, and why; log it once per workspace and reason."""
    _STATS["full"][reason] += 1
    try:
        project = str(get_bd().projects.current)
    except Exception:  # noqa: BLE001 - the record must not fail the calculation
        project = ""
    if (project, reason) not in _LOGGED and len(_LOGGED) < 1000:
        _LOGGED.add((project, reason))
        logger.info("Calculating on the full path: %s", reason)
    return None


def stats() -> dict:
    """How many calculations took which path since the start, and what is kept."""
    with _CACHE_LOCK:
        backgrounds = [
            {"workspace": e.project, "databases": sorted(e.databases), "methods": len(e.intensity),
             "megabytes": round(e.nbytes() / 2**20, 1)}
            for e in _BACKGROUNDS.values()
        ]
        foregrounds = len(_FOREGROUNDS)
    return {
        "enabled": ENABLED,
        "split": _STATS["split"],
        "full": dict(_STATS["full"]),
        "backgrounds": backgrounds,
        "foregrounds": foregrounds,
    }


def _reset_for_tests() -> None:
    with _CACHE_LOCK:
        dropped = list(_BACKGROUNDS.values()) + _later
        _BACKGROUNDS.clear()
        _FOREGROUNDS.clear()
        _later.clear()
    for entry in dropped:
        entry.release()
    _STATS["split"] = 0
    _STATS["full"].clear()
    _LOGGED.clear()
