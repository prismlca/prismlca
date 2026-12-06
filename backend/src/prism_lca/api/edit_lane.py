"""The edit lane: where the routes that change the workspace run.

The API answers every ``async`` route on one thread, the event loop. A route that changes a model waits for
``commands.PROJECT_LOCK`` and then runs its command; on the loop, nothing else would be answered meanwhile — not
the canvas, not a calculation's progress or its abort, not the assistant's next call — and not the request to
stop that a quitting app sends, which gives up after two seconds and ends the process mid-write. Some commands
take seconds on their own (copying a background supply chain into a model, duplicating or importing a model, a
large undo), and others hold the lock for seconds (a parameter change recalculates the model under it).

So these routes run here instead: in a worker thread, which leaves the loop free, and **one at a time, in the
order they were admitted** — an edit never overtakes one that is already running or waiting, which is what the
loop gave them while they ran on it. Admitted means here, at the lane (anyio's ``CapacityLimiter`` serves its
waiters first come, first served); reading the body and checking the token come before it, so two requests sent
at the same moment may still arrive in either order.

The lane is its own: an edit waiting here holds no place in the thread pool the calculations share, so edits
queued behind a long parameter change do not starve a calculation's abort, and a burst of calculations does not
keep an edit out.

Only routes that change the workspace through the bus or under the project lock belong here. A route that only
reads under the lock is a plain ``def`` in the shared pool. The parameter, scenario, workspace and custom-method
routes keep their own arrangement: they take ``lca._LCA_LOCK`` first, and waiting for a calculation here would hold
up every short edit behind it. ``engine/off_loop_lock.py`` notes a route that takes the lock on the loop after all.

An edit is written into the workspace it was admitted in. A switch of workspace does not wait in the lane, so it
may land while an edit waits; the edit then finds another workspace active when it gets the project lock, and is
refused (409, ``commands.assert_expected_project``) rather than written into a model of the same name there. A
request that names its workspace itself (``X-Prism-Project``) keeps that name; the app's own requests get the
active one at admission (:func:`in_starting_workspace`).

A handler is written as a plain ``def`` and marked with :func:`route` under its ``@router`` decorator; a handler
that has to await something first (an upload) does that inside :func:`in_starting_workspace` and hands the rest to
:func:`run`, as one call: the locations a command rewrites are recorded per thread (``engine/locations.py``), and
a transaction never spans two.
"""
from __future__ import annotations

import asyncio
import functools
import threading
import weakref
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager

import anyio
import anyio.to_thread

from prism_lca.engine import commands
from prism_lca.engine.bootstrap import get_bd

#: One lane per event loop: anyio's limiter waits on events of the loop it first ran on. The server has one loop;
#: the tests run several.
_lanes: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, anyio.CapacityLimiter] = weakref.WeakKeyDictionary()
_lanes_lock = threading.Lock()


def _lane() -> anyio.CapacityLimiter:
    loop = asyncio.get_running_loop()
    with _lanes_lock:
        lane = _lanes.get(loop)
        if lane is None:
            lane = _lanes[loop] = anyio.CapacityLimiter(1)
        return lane


@contextmanager
def in_starting_workspace() -> Iterator[None]:
    """Pin the request to the workspace active now, unless it names one itself: every write it makes checks
    that workspace under the project lock and is refused once another one is active."""
    if commands.CURRENT_PROJECT.get() is not None:
        yield
        return
    token = commands.CURRENT_PROJECT.set(get_bd().projects.current or None)
    try:
        yield
    finally:
        commands.CURRENT_PROJECT.reset(token)


async def run[**P, T](fn: Callable[P, T], *args: P.args, **kwargs: P.kwargs) -> T:
    """Run ``fn`` in the lane: in a worker thread, after every edit admitted before it, in the workspace active
    at admission. The request's context (its turn, its workspace, the chat's model fence) goes along; a request
    that is cancelled while ``fn`` runs waits for it to finish, so its lock is always released by the thread
    that took it."""
    with in_starting_workspace():
        return await anyio.to_thread.run_sync(functools.partial(fn, *args, **kwargs), limiter=_lane())


def route[**P, T](fn: Callable[P, T]) -> Callable[P, Awaitable[T]]:
    """Run a route handler written as a plain ``def`` in the lane. Goes directly above the ``def``, under the
    ``@router`` decorator; FastAPI reads the handler's parameters through the wrapper."""

    @functools.wraps(fn)
    async def in_the_lane(*args: P.args, **kwargs: P.kwargs) -> T:
        return await run(fn, *args, **kwargs)

    return in_the_lane
