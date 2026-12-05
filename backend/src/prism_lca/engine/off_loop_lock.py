"""Locks the API's event loop must never wait for.

The API answers every ``async`` route on one thread, the event loop. Two locks are held across a whole command:
``commands.PROJECT_LOCK`` (by every command, a parameter change through its recalculation, a calculation while it
prepares its inputs) and the command bus's own. A route that waited for either on the loop would hold up every other
request — the canvas, a calculation's progress and its abort, the assistant's next call — for as long as the holder
runs. The routes that take them therefore run in the edit lane (``api/edit_lane.py``) or as plain ``def`` routes in
the thread pool.

:class:`OffLoopLock` is such a lock that notices when it is taken, blocking, on a thread with a running event loop,
and keeps the place in :data:`taken_on_the_loop`. It does not refuse: taken on the loop it costs time, not
correctness, and a slow answer serves a user better than a failed one. The test suite turns every note into a
failure (``tests/conftest.py``), so a new ``async`` route that reaches one of these locks fails the first test that
takes that path. A non-blocking attempt waits for nothing and is not noted.
"""
from __future__ import annotations

import asyncio
import logging
import threading
import traceback
from typing import Any

_logger = logging.getLogger("prism_lca.off_loop_lock")

#: Where one of these locks was taken on the event loop: the lock's name and our own frames leading there. Kept
#: short, because a process that does it in a loop must not grow without bound; the test suite empties it per test.
taken_on_the_loop: list[str] = []
_KEEP = 20
#: The places already written to the log, once each.
_logged: set[str] = set()
_noted = threading.Lock()
_HERE = __file__.replace("\\", "/")


class OffLoopLock:
    """A lock (reentrant unless another is passed in) that notes being taken on the event loop. Used like the lock it
    wraps: ``with``, ``acquire``/``release``, and ``_is_owned`` where that one has it."""

    __slots__ = ("_lock", "name")

    def __init__(self, name: str, lock: Any = None) -> None:
        self.name = name
        self._lock = threading.RLock() if lock is None else lock

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if blocking and asyncio._get_running_loop() is not None:
            _note(self.name)
        return self._lock.acquire(blocking, timeout)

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


def _note(name: str) -> None:
    frames = [f for f in traceback.extract_stack() if _ours(f.filename)]
    where = " ← ".join(f"{_short(f.filename)}:{f.lineno} {f.name}" for f in reversed(frames))
    place = f"{name}: {where or 'outside PrismLCA code'}"
    with _noted:
        first = place not in _logged
        if first and len(_logged) < 200:
            _logged.add(place)
        if len(taken_on_the_loop) < _KEEP:
            taken_on_the_loop.append(place)
    if first:  # once per place: a route polled every second must not fill the log
        _logger.warning("taken on the event loop, which waits for it with every other request: %s", place)


def _ours(filename: str) -> bool:
    """Our code and our tests: not the standard library, not an installed package, not this module."""
    path = filename.replace("\\", "/")
    return not (path.startswith("<") or "/site-packages/" in path or "/lib/python" in path or path == _HERE)


def _short(filename: str) -> str:
    path = filename.replace("\\", "/")
    return path.rsplit("prism_lca/", 1)[-1] if "/prism_lca/" in path else path.rsplit("/", 1)[-1]
