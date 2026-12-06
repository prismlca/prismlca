"""Locks the API's event loop must never wait for.

The API answers every ``async`` route on one thread, the event loop. Two locks are held across a whole command:
``commands.PROJECT_LOCK`` (by every command, a parameter change through its recalculation, a calculation while it
prepares its inputs) and the command bus's own. A route that waited for either on the loop would hold up every other
request — the canvas, a calculation's progress and its abort, the assistant's next call — for as long as the holder
runs. The routes that take them therefore run in the edit lane (``api/edit_lane.py``) or as plain ``def`` routes in
the thread pool. The same holds for the locks of the stores under ``prism_meta``: a workspace switch holds them all
off while it runs (``engine/workspace_gate.py``), for minutes when a backup is copied over an existing workspace, so
they note the loop through :func:`note_if_on_the_loop`.

:class:`OffLoopLock` is such a lock that notices when it is taken, blocking, on a thread with a running event loop,
and keeps the place in :data:`taken_on_the_loop`. It does not refuse: taken on the loop it costs time, not
correctness, and a slow answer serves a user better than a failed one. The test suite turns every note into a
failure (``tests/conftest.py``), so a new ``async`` route that reaches one of these locks fails the first test that
takes that path. A non-blocking attempt waits for nothing and is not noted.

A lock that must come before another in the lock order can say so (``taken_before``): taken after it, it notes the
place in :data:`taken_out_of_order`, which the test suite fails on too. ``PROJECT_LOCK`` comes before the stores'
locks: a store operation that takes it can wait for a switch that waits for the store operation.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import traceback
from collections.abc import Callable
from typing import Any

_logger = logging.getLogger("prism_lca.off_loop_lock")

#: Where one of these locks was taken on the event loop: the lock's name and our own frames leading there. Kept
#: short, because a process that does it in a loop must not grow without bound; the test suite empties it per test.
taken_on_the_loop: list[str] = []
#: Where one of these locks was taken after a lock it has to come before. Kept like :data:`taken_on_the_loop`.
taken_out_of_order: list[str] = []
_KEEP = 20
#: The places already written to the log, once each.
_logged: set[str] = set()
_noted = threading.Lock()
_HERE = __file__.replace("\\", "/")


class OffLoopLock:
    """A lock (reentrant unless another is passed in) that notes being taken on the event loop. Used like the lock it
    wraps: ``with``, ``acquire``/``release``, and ``_is_owned`` where that one has it.

    ``taken_before`` names, for the note, the locks this one must be taken before, and answers whether this thread
    holds one of them now."""

    __slots__ = ("_lock", "_taken_before", "name")

    def __init__(
        self, name: str, lock: Any = None, *, taken_before: tuple[str, Callable[[], bool]] | None = None
    ) -> None:
        self.name = name
        self._lock = threading.RLock() if lock is None else lock
        self._taken_before = taken_before

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if blocking:
            note_if_on_the_loop(self.name)
            if self._taken_before is not None and self._taken_before[1]() and not self._owned_here():
                _note(f"{self.name} after {self._taken_before[0]}", taken_out_of_order)
        return self._lock.acquire(blocking, timeout)

    def _owned_here(self) -> bool:
        owned = getattr(self._lock, "_is_owned", None)
        return bool(owned()) if owned is not None else False

    def release(self) -> None:
        self._lock.release()

    def _is_owned(self) -> bool:
        return self._lock._is_owned()

    def __enter__(self) -> bool:
        return self.acquire()

    def __exit__(self, *_exc: object) -> None:
        self.release()

    def __repr__(self) -> str:
        return f"<OffLoopLock {self.name!r} {self._lock!r}>"


def note_if_on_the_loop(name: str) -> None:
    """Note the lock ``name`` as taken on the event loop if this thread runs one: for a lock about to be waited for
    that may be held for long (:class:`OffLoopLock`, the stores' locks)."""
    if asyncio._get_running_loop() is not None:
        _note(name, taken_on_the_loop)


def _note(name: str, notes: list[str]) -> None:
    frames = [f for f in traceback.extract_stack() if _ours(f.filename)]
    where = " ← ".join(f"{_short(f.filename)}:{f.lineno} {f.name}" for f in reversed(frames))
    place = f"{name}: {where or 'outside PrismLCA code'}"
    with _noted:
        first = place not in _logged
        if first and len(_logged) < 200:
            _logged.add(place)
        if len(notes) < _KEEP:
            notes.append(place)
    if not first:  # once per place: a route polled every second must not fill the log
        return
    if notes is taken_on_the_loop:
        _logger.warning("taken on the event loop, which waits for it with every other request: %s", place)
    else:
        _logger.warning("taken out of lock order, which can hold up a workspace switch: %s", place)


def _ours(filename: str) -> bool:
    """Our code and our tests: not the standard library, not an installed package, not this module."""
    path = filename.replace("\\", "/")
    return not (path.startswith("<") or "/site-packages/" in path or "/lib/python" in path or path == _HERE)


def _short(filename: str) -> str:
    path = filename.replace("\\", "/")
    return path.rsplit("prism_lca/", 1)[-1] if "/prism_lca/" in path else path.rsplit("/", 1)[-1]
