"""Writes into bw2data's registries from outside the command bus.

bw2data keeps a workspace's registries (``databases.json``, ``methods.json``, ``geomapping.pickle``) as one
in-memory dict each and writes the whole dict out on every change, with no lock of its own. Commands write
them under ``commands.PROJECT_LOCK``. Everything else that makes bw2data write them takes one of two ways:

- :func:`held` — a short step takes the lock for its whole length. That is a calculation's input preparation
  (building an LCA, switching its method, Monte Carlo): bw2calc processes every changed database there,
  records it in the registry and then clears the database's "changed" mark. An edit landing in between would
  be cleared with it, and the next calculation would use arrays that do not contain it.
  A recalculation of one model's parameters and the values a scenario window sets are such a step too
  (``engine/model_writes.py``): one transaction, a fraction of a second.
- :func:`settled` — a long step (seconds to minutes: the recalculation of a whole workspace, the library and
  background imports) runs without the lock, because every edit waits for that lock (in the edit lane, ``api/edit_lane.py``)
  and would stand still for the whole step. Its writes are
  atomic (``engine/temp_dir.py``; on Windows only while nothing reads, see below), but one of them may still put
  an older snapshot on disk after a newer one;
  so when the step ends, the registries are written once more under the lock, from memory, where every change
  is. A stale file outlives the step only if the process dies inside it — or if the workspace is switched
  before the settle, so a job that claims its workspace settles before it lets go of it.

  Settling repairs the file, not the "changed" mark that a calculation's preparation clears. A long step
  that marks a database changed row by row and leaves its processing to the next calculation — the library
  import — therefore also holds ``lca._LCA_LOCK``, as a parameter write does: no calculation prepares in the
  middle of it. The background imports process what they wrote themselves (``Database.write``, the sync);
  where that is a database an edit can change — the sync re-maps models and the library — the processing is
  a short step under :func:`held`, because processing ends by clearing the mark as well.

A method's factors are a file of their own besides ``methods.json``: bw2data rewrites ``processed/<method>.zip``
in place (``ProcessedDataStore.process`` opens it with ``"wb"``), and calculations read it under one of the two
locks — the full path under ``lca._LCA_LOCK``, the split path (``engine/lca_split.py``) under ``PROJECT_LOCK``. A
long writer of methods (the LCIA workbook import, BAFU's bundled methods) therefore writes each method as a short
step under both: :func:`writing_method`. A custom-method edit holds the same two (``engine/lcia_methods.py``).

Lock order where both are held: ``lca._LCA_LOCK`` → ``PROJECT_LOCK``.

Windows: a registry write is atomic only while nobody else has the file open. ``os.replace`` is refused there
while another handle holds the target (Python opens files without delete sharing), and bw2data's ``fatomic``
then copies over the target — truncated first, then written — or the write fails. With long writers outside
the lock, nothing in the process may therefore read a registry while it can be written. bw2data 4.7 read
``databases.json`` again before every write of it (for the revision log), so nearly every save did; 4.8 skips
that read in a workspace without a revision log, as PrismLCA creates them, and ``tests/test_registry_writes.py``
keeps it so. We accept what remains rather than holding the lock over long writers: a workspace restored from
a Brightway backup that keeps a revision log still reads first, and another program (a virus scanner) may hold
the file for a moment; both stay with bw2data's ``fatomic``.

Brightway workaround: bw2data is not written for threads — its registries have no lock, and processing a
database clears its "changed" mark without looking whether an edit came in meanwhile. Once bw2data
serializes both itself (or keeps the registries in SQLite), this module and its call sites can go.
"""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager


def held():
    """``PROJECT_LOCK``, for a short step that makes bw2data write a registry. Taken after ``_LCA_LOCK``."""
    from prism_lca.engine.commands import PROJECT_LOCK

    return PROJECT_LOCK


def settle(project: str | None) -> None:
    """Write the registries of ``project`` once more from memory, under the lock — the end of a long writer.
    The location registry with them: records and methods with a new location write it as well. Without
    signals: the content is what the writer's own writes already announced, and the rewrite costs
    milliseconds instead of a revision diff of the whole registry."""
    from prism_lca.engine.bootstrap import get_bd

    with held():
        bd = get_bd()
        # After a switch the registries in memory are another workspace's: nothing of this one to settle.
        if bd.projects.current == project:
            bd.databases.flush(signal=False)
            bd.methods.flush(signal=False)
            bd.geomapping.flush(signal=False)


@contextmanager
def writing_method() -> Iterator[None]:
    """One method of a long writer — its registration, metadata and processed file — as one step under
    ``lca._LCA_LOCK`` and then :func:`held`, so that no calculation reads the file while it is rewritten. Per
    method, not over the whole writer: a calculation or an edit waits for one method (milliseconds), not for the
    import. The cached systems are dropped before the locks are released, also when the step fails half-way:
    in between, a calculation would be served a system characterised with the factors from before."""
    from prism_lca.engine import lca

    with lca._LCA_LOCK, held():
        try:
            yield
        finally:
            lca.invalidate_lca_cache()


@contextmanager
def settled(project: str | None = None) -> Iterator[None]:
    """Run a long registry writer without the lock, then :func:`settle` — also after a failure. ``project``:
    the workspace it writes, by default the active one."""
    from prism_lca.engine.bootstrap import get_bd

    project = project if project is not None else get_bd().projects.current
    try:
        yield
    finally:
        settle(project)
