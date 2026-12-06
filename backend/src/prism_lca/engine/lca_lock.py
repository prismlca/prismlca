"""The LCA lock: one holder at a time, and a side door for the split path's processing while that holder only reads.

**Who holds it.** Two kinds of work, for different reasons. Calculations on the full path share state that is not
theirs alone: the factorised systems of ``engine/lca_cache.py`` and the process-wide solver, which keeps one
factorisation. And the long writers change a model without ``commands.PROJECT_LOCK``, because every edit waits for
that lock and would stand still for seconds: a parameter write and its recalculation (``api/v1/params.py``), the
library import, the scenario and sensitivity windows (``engine/param_window.py``). Holding this lock keeps every
calculation out of the middle of such a write. One holder at a time, reentrant, as ``threading.RLock`` was.

**What only the split path needs.** A score on the split path (``engine/lca_split.py``) processes a changed model
under ``PROJECT_LOCK`` and then reads it; it touches neither the factorised systems nor the solver of the full path.
It must not process in the middle of a long write — processing ends by clearing the database's "changed" mark,
which a row written meanwhile would lose, and it would read a model half written. A calculation that only reads
does not mind it: the full path loads a database's processed arrays under ``PROJECT_LOCK`` and into memory
(bw_processing loads a package whole), so processing beside it rewrites nothing it still reads, and an edit, which
never waited for this lock, could change the model under it before as well. Waiting behind such a calculation —
a contribution tree or a hotspot matrix holds the lock for seconds on ecoinvent — was the split path's only wait.

**Two kinds of hold.** ``with LCA_LOCK:`` (and ``acquire``) may write: every holder that says nothing else, so a
holder nobody looked at keeps the split path out as before. ``with LCA_LOCK.reading():`` reads only: the code under
it writes nothing outside ``PROJECT_LOCK`` — no model, no parameter, no registry — unless it takes the lock again
with ``with LCA_LOCK:`` for that span, which widens the hold until that block ends (a scenario window inside a
breakdown). A window opened under a reading hold is a mistake, and :meth:`LcaLock.refuse_reading` says so.

**The side door.** :meth:`LcaLock.processing` admits a thread, without waiting, while the lock is free or its holder
only reads; it refuses while a holder may write, while a writer waits for the free lock (it goes first, so a stream
of processing cannot keep it out) and while the reading holder widens. A writer that wants to start, or a reader
that widens, waits until the admitted processing has ended. The caller of a refused processing waits for the lock
the ordinary way, with a reading hold. Admission only with ``PROJECT_LOCK`` held: the processing then ends without
waiting for anything a writer holds, and a holder that widens while it holds ``PROJECT_LOCK`` cannot meet one.
Under the side door the lock itself must not be taken — a writer would wait for that very processing; it raises.
"""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager


class LcaLock:
    """The lock itself; see the module."""

    def __init__(self) -> None:
        self._cond = threading.Condition(threading.Lock())
        self._owner: int | None = None
        #: The owner's holds, innermost last: True for one that may write.
        self._holds: list[bool] = []
        #: How many of them may write.
        self._writes = 0
        #: Threads admitted by the side door that do not hold the lock.
        self._processing: set[int] = set()
        #: Threads waiting to start a hold that may write on a free lock.
        self._writers_waiting = 0
        #: The owner waits to widen its reading hold.
        self._widening = False

    # --- holds -------------------------------------------------------------------------------------------------

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        """A hold that may write, as ``RLock.acquire``."""
        return self._acquire(True, blocking, timeout)

    def release(self) -> None:
        me = threading.get_ident()
        with self._cond:
            if self._owner != me:
                raise RuntimeError("cannot release un-acquired lock")
            self._writes -= self._holds.pop()
            if not self._holds:
                self._owner = None
            self._cond.notify_all()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *_exc: object) -> None:
        self.release()

    @contextmanager
    def reading(self) -> Iterator[None]:
        """A hold that only reads (see the module): the split path may process a changed model meanwhile."""
        self._acquire(False, True, -1)
        try:
            yield
        finally:
            self.release()

    def _acquire(self, write: bool, blocking: bool, timeout: float) -> bool:
        me = threading.get_ident()
        wait = None if timeout is None or timeout < 0 else timeout
        with self._cond:
            if me in self._processing:
                raise RuntimeError(
                    "The LCA lock was taken while this thread processes a model through its side door "
                    "(LCA_LOCK.processing()); a writer would wait for that processing, and the processing for it. "
                    "Process without calculating, or take the lock before processing (engine/lca_lock.py)."
                )
            if self._owner == me:
                if write and not self._writes and self._processing:
                    if not blocking:
                        return False
                    self._widening = True
                    try:
                        if not self._cond.wait_for(lambda: not self._processing, wait):
                            return False
                    finally:
                        self._widening = False
                        self._cond.notify_all()
                self._holds.append(write)
                self._writes += write
                return True
            if not self._free_for(write):
                if not blocking:
                    return False
                self._writers_waiting += write
                try:
                    if not self._cond.wait_for(lambda: self._free_for(write), wait):
                        return False
                finally:
                    self._writers_waiting -= write
                    self._cond.notify_all()
            self._owner, self._holds, self._writes = me, [write], int(write)
            return True

    def _free_for(self, write: bool) -> bool:
        return self._owner is None and not (write and self._processing)

    # --- the side door -----------------------------------------------------------------------------------------

    @contextmanager
    def processing(self) -> Iterator[bool]:
        """Whether this thread may process a changed model now, beside the holder (see the module). Enter it with
        ``PROJECT_LOCK`` held; it never waits. The holder itself is always admitted: it holds the lock already."""
        me = threading.get_ident()
        with self._cond:
            if self._owner == me:
                admitted, counted = True, False
            else:
                if self._owner is None:
                    admitted = not self._writers_waiting
                else:
                    admitted = not self._writes and not self._widening
                counted = admitted
                if counted:
                    self._processing.add(me)
        try:
            yield admitted
        finally:
            if counted:
                with self._cond:
                    self._processing.discard(me)
                    self._cond.notify_all()

    # --- questions ---------------------------------------------------------------------------------------------

    def _is_owned(self) -> bool:
        """Whether this thread holds the lock, either kind (as ``RLock._is_owned``)."""
        with self._cond:
            return self._owner == threading.get_ident()

    def refuse_reading(self, what: str) -> None:
        """Raise when this thread holds the lock only for reading: ``what`` writes outside ``PROJECT_LOCK``, and the
        split path may be processing the model beside it."""
        with self._cond:
            reading = self._owner == threading.get_ident() and not self._writes
        if reading:
            raise RuntimeError(
                f"{what} under a reading hold of the LCA lock (LCA_LOCK.reading()): it writes the model outside the "
                "project lock, and a reading hold lets the split path process that model meanwhile. Take the lock "
                "for writing around it — `with lca._LCA_LOCK:` — which widens the hold for that span "
                "(engine/lca_lock.py)."
            )
