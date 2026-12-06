"""Keeping a workspace switch out of the middle of a store operation.

Every store under ``prism_meta`` finds its folder through the active workspace, at the moment it opens a file
(``_store.prism_meta_dir``). A read-modify-write opens two files or the same one twice, so a switch that falls
between the read and the write takes what was read in one workspace into the other: the chat index of A written
over the one of B, a chat file in A and its index line in B, the attachments B's chats cite deleted because A's
chats do not cite them. The project locks do not prevent it: the stores take only their own locks, so that a
chat message or a view need not wait for a parameter change that holds the project lock for seconds.

The gate is a shared/exclusive lock between the two. Every store's lock (:class:`StoreLock`) holds it shared:
store operations run side by side as before, each serialised only against its own store. Every workspace switch
holds it exclusively (:func:`switching`, :func:`set_current`): it waits until the store operations under way have
finished, and none starts until it is done. So a store operation meets one workspace from start to end, and it
is the one that was active when it began. Work that spans several stores and must meet one workspace takes the
gate itself (:func:`one_workspace`), and so does a store with locks of its own (the orchestration database).

A request that names its workspace (``commands.CURRENT_PROJECT``) is refused once it holds the gate and another
workspace is active. The gate alone would let a request that waited behind a switch go on in the workspace
switched to.

Lock order: ``lca._LCA_LOCK`` → ``commands.PROJECT_LOCK`` → the gate → a store's own lock. A switch takes the
project lock before the gate (:func:`switching` takes it itself), and a store operation must not take the project
lock or the LCA lock after the gate — a switch holding them would wait for it while it waited for the switch.
``PROJECT_LOCK`` notes being taken that way, and the test suite fails on the note. Should it happen anyway, a
switch gives up after :data:`SWITCH_WAIT_S` with a refusal instead of holding everything forever.

A switch is never made from inside a store operation: it would wait for itself. :func:`switching` refuses that
outright. And nothing waits for the gate on the API's event loop: a route that takes a store's lock is no
``async def`` (``engine/off_loop_lock.py`` notes one that is), since a switch can hold the gate for minutes — a
backup restored over an existing workspace is copied under it.
"""
from __future__ import annotations

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from prism_lca.engine.off_loop_lock import note_if_on_the_loop
from prism_lca.errors import PrismError

#: How long a switch waits for the store operations under way. They take milliseconds; this is the bound on a
#: store operation that, against the lock order, waits for the locks the switch holds.
SWITCH_WAIT_S = 60.0


class _Gate:
    """Shared by many threads or held by one; reentrant either way, and the thread that holds it exclusively may
    take it shared as well. A switch that waits goes first: no store operation starts while one does, so a steady
    stream of chat messages cannot keep it out."""

    def __init__(self) -> None:
        self._cond = threading.Condition(threading.Lock())
        #: Depth of the shared hold, by thread.
        self._shared: dict[int, int] = {}
        self._owner: int | None = None
        self._depth = 0
        self._waiting = 0

    def enter_shared(self) -> None:
        me = threading.get_ident()
        with self._cond:
            if me in self._shared or self._owner == me:
                self._shared[me] = self._shared.get(me, 0) + 1
                return
            while self._owner is not None or self._waiting:
                self._cond.wait()
            self._shared[me] = 1

    def leave_shared(self) -> None:
        me = threading.get_ident()
        with self._cond:
            depth = self._shared[me] - 1
            if depth:
                self._shared[me] = depth
                return
            del self._shared[me]
            self._cond.notify_all()

    def enter_exclusive(self, wait_s: float) -> None:
        me = threading.get_ident()
        with self._cond:
            if self._owner == me:
                self._depth += 1
                return
            self._waiting += 1
            free = False
            try:
                free = self._cond.wait_for(lambda: self._owner is None and not self._shared, timeout=wait_s)
            finally:
                self._waiting -= 1
                if not free:  # given up or interrupted: the store operations held back for it may go on
                    self._cond.notify_all()
            if not free:
                raise PrismError(
                    "The workspace was not switched: a save in it did not finish in time.",
                    code="workspace_busy",
                    situational=True,
                    status_code=409,
                    hint="Try again in a moment.",
                )
            self._owner, self._depth = me, 1

    def leave_exclusive(self) -> None:
        with self._cond:
            self._depth -= 1
            if not self._depth:
                self._owner = None
                self._cond.notify_all()

    def held_shared_here(self) -> bool:
        """Whether this thread is inside a store operation (and not the switch itself)."""
        me = threading.get_ident()
        with self._cond:
            return me in self._shared and self._owner != me


_GATE = _Gate()


class StoreLock:
    """A store's own lock, taken inside the gate: reentrant, and used with ``with``. Its store's operations are
    serialised against each other, and none of them overlaps a workspace switch."""

    __slots__ = ("_lock", "name")

    def __init__(self, name: str) -> None:
        self.name = name
        self._lock = threading.RLock()

    def __enter__(self) -> bool:
        note_if_on_the_loop(f"{self.name} store lock")
        _enter_store_operation()
        try:
            self._lock.acquire()
        except BaseException:
            _GATE.leave_shared()
            raise
        return True

    def __exit__(self, *_exc: object) -> None:
        self._lock.release()
        _GATE.leave_shared()

    def __repr__(self) -> str:
        return f"<StoreLock {self.name!r}>"


def _enter_store_operation() -> None:
    """Take the gate shared, and then refuse a request that named another workspace than the active one
    (``commands.CURRENT_PROJECT``: an MCP session, a chat run, an edit admitted in the edit lane). Checked
    after the wait, not before it: a request held back by a switch would otherwise go on in the workspace
    switched to."""
    _GATE.enter_shared()
    try:
        from prism_lca.engine.commands import assert_expected_project

        assert_expected_project()
    except BaseException:
        _GATE.leave_shared()
        raise


@contextmanager
def one_workspace() -> Iterator[None]:
    """The active workspace does not change until the block ends: for work over several stores that has to meet
    one workspace throughout (the attachment prune reads which files the chats cite, then deletes the rest), or
    for a store with locks of its own (the orchestration database)."""
    note_if_on_the_loop("workspace gate")
    _enter_store_operation()
    try:
        yield
    finally:
        _GATE.leave_shared()


def in_store_operation() -> bool:
    """Whether this thread holds the gate shared: what ``PROJECT_LOCK`` checks before it is taken."""
    return _GATE.held_shared_here()


@contextmanager
def switching() -> Iterator[None]:
    """Hold off every store operation for a switch, or for a run of switches that must look like one (switching
    to a workspace to copy a backup over it, and back). Takes the project lock first, as every switch holds it."""
    if _GATE.held_shared_here():
        raise RuntimeError(
            "A workspace switch was started inside a store operation (a store's lock or "
            "workspace_gate.one_workspace() is held); it would wait for that operation to end, which waits for it. "
            "If the switch is part of this work (to a workspace and back), wrap the whole span in "
            "`with workspace_gate.switching():` — it holds every store off until it ends, so no store's lock is "
            "needed around it; take one inside it only where the code inside needs that store's lock. If the "
            "switch is not part of this work, make it outside the store operation (engine/workspace_gate.py)."
        )
    from prism_lca.engine.commands import PROJECT_LOCK

    with PROJECT_LOCK:
        _GATE.enter_exclusive(SWITCH_WAIT_S)
        try:
            yield
        finally:
            _GATE.leave_exclusive()


def set_current(name: str, **kwargs: Any) -> None:
    """Brightway's ``projects.set_current``, as the one way this app switches workspaces."""
    from prism_lca.engine.bootstrap import get_bd

    with switching():
        get_bd().projects.set_current(name, **kwargs)
