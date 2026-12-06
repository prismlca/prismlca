"""The LCA lock (engine/lca_lock.py): one holder at a time, and a side door for the split path's processing that opens
beside a holder that only reads and never beside one that may write."""
from __future__ import annotations

import re
import threading
from pathlib import Path

import pytest

from prism_lca.engine.lca_lock import LcaLock

WAIT = 10.0


def _until(condition) -> None:
    """Wait until ``condition()`` holds, at most WAIT seconds."""
    tick = threading.Event()
    for _ in range(int(WAIT / 0.01)):
        if condition():
            return
        tick.wait(0.01)
    raise AssertionError("the condition never held")


def _hold(lock: LcaLock, *, reading: bool):
    """A thread holding ``lock`` until the returned event is set; returns (thread, release)."""
    holding, release = threading.Event(), threading.Event()

    def run():
        with lock.reading() if reading else lock:
            holding.set()
            release.wait(30)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    assert holding.wait(WAIT)
    return thread, release


def _admitted(lock: LcaLock) -> bool:
    """Whether another thread would be let through the side door now."""
    out: list[bool] = []

    def run():
        with lock.processing() as admitted:
            out.append(admitted)

    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(WAIT)
    return out[0]


def test_it_is_one_reentrant_holder_at_a_time() -> None:
    lock = LcaLock()
    with lock, lock.reading(), lock:
        assert lock._is_owned()
        other: list[bool] = []
        thread = threading.Thread(target=lambda: other.append(lock.acquire(blocking=False)))
        thread.start()
        thread.join(WAIT)
        assert other == [False]
    assert not lock._is_owned()
    assert lock.acquire(timeout=0.1)
    lock.release()
    with pytest.raises(RuntimeError):
        lock.release()


def test_a_reader_excludes_writers_and_readers_as_before() -> None:
    lock = LcaLock()
    holder, release = _hold(lock, reading=True)
    try:
        assert lock.acquire(timeout=0.1) is False
        got: list[bool] = []
        thread = threading.Thread(target=lambda: got.append(lock._acquire(False, False, -1)))
        thread.start()
        thread.join(WAIT)
        assert got == [False]
    finally:
        release.set()
        holder.join(WAIT)


def test_the_side_door_opens_beside_a_reader_and_on_a_free_lock() -> None:
    lock = LcaLock()
    assert _admitted(lock)
    holder, release = _hold(lock, reading=True)
    try:
        assert _admitted(lock)
    finally:
        release.set()
        holder.join(WAIT)


def test_the_side_door_stays_shut_beside_a_holder_that_may_write() -> None:
    lock = LcaLock()
    holder, release = _hold(lock, reading=False)
    try:
        assert not _admitted(lock)
    finally:
        release.set()
        holder.join(WAIT)


def test_the_holder_itself_is_always_admitted_and_may_take_the_lock_again() -> None:
    lock = LcaLock()
    with lock:
        with lock.processing() as admitted:
            assert admitted
            with lock:  # the holder's own processing never waits for itself
                pass


def test_a_writer_waits_until_the_admitted_processing_has_ended() -> None:
    lock = LcaLock()
    inside, leave = threading.Event(), threading.Event()

    def processing():
        with lock.processing() as admitted:
            assert admitted
            inside.set()
            leave.wait(30)

    worker = threading.Thread(target=processing, daemon=True)
    worker.start()
    assert inside.wait(WAIT)
    assert lock.acquire(timeout=0.2) is False  # a writer does not start beside it
    with lock.reading():  # a reader does
        pass
    got: list[bool] = []
    writer = threading.Thread(target=lambda: got.append(lock.acquire(timeout=WAIT)) or lock.release(), daemon=True)
    writer.start()
    leave.set()
    writer.join(WAIT)
    worker.join(WAIT)
    assert got == [True]


def test_a_reader_that_widens_waits_for_the_processing_and_shuts_the_door_meanwhile() -> None:
    lock = LcaLock()
    inside, leave, widened = threading.Event(), threading.Event(), threading.Event()
    order: list[str] = []

    def processing():
        with lock.processing() as admitted:
            assert admitted
            inside.set()
            leave.wait(30)
            order.append("processed")

    def reader():
        with lock.reading():
            assert inside.wait(WAIT)
            with lock:  # a window inside a breakdown
                order.append("widened")
                widened.set()

    worker = threading.Thread(target=processing, daemon=True)
    worker.start()
    assert inside.wait(WAIT)
    holder = threading.Thread(target=reader, daemon=True)
    holder.start()
    _until(lambda: lock._widening)
    assert not _admitted(lock)  # no new processing while the reader waits to widen
    leave.set()
    assert widened.wait(WAIT)
    holder.join(WAIT)
    worker.join(WAIT)
    assert order == ["processed", "widened"]


def test_a_writer_waiting_for_a_free_lock_goes_before_new_processing() -> None:
    lock = LcaLock()
    inside, leave = threading.Event(), threading.Event()

    def processing():
        with lock.processing():
            inside.set()
            leave.wait(30)

    worker = threading.Thread(target=processing, daemon=True)
    worker.start()
    assert inside.wait(WAIT)
    writer = threading.Thread(target=lambda: lock.acquire(timeout=WAIT) and lock.release(), daemon=True)
    writer.start()
    _until(lambda: lock._writers_waiting)
    assert not _admitted(lock)  # a stream of processing cannot keep the writer out
    leave.set()
    writer.join(WAIT)
    worker.join(WAIT)
    assert _admitted(lock)


def test_a_writer_waiting_behind_a_reader_does_not_shut_the_door() -> None:
    """Behind a reader the writer cannot start anyway; processing beside the reader costs it nothing."""
    lock = LcaLock()
    holder, release = _hold(lock, reading=True)
    writer = threading.Thread(target=lambda: lock.acquire(timeout=WAIT) and lock.release(), daemon=True)
    writer.start()
    try:
        _until(lambda: lock._writers_waiting)
        assert _admitted(lock)
    finally:
        release.set()
        holder.join(WAIT)
        writer.join(WAIT)


def test_taking_the_lock_inside_the_side_door_raises_instead_of_deadlocking() -> None:
    lock = LcaLock()
    errors: list[str] = []

    def processing():
        with lock.processing() as admitted:
            assert admitted
            for take in (lock.acquire, lambda: lock._acquire(False, True, -1)):
                try:
                    take()
                except RuntimeError as exc:
                    errors.append(str(exc))

    thread = threading.Thread(target=processing)
    thread.start()
    thread.join(WAIT)
    assert len(errors) == 2 and "side door" in errors[0]


def test_writing_under_a_reading_hold_is_refused() -> None:
    lock = LcaLock()
    lock.refuse_reading("a window")  # not held: nothing to refuse
    with lock:
        lock.refuse_reading("a window")
        with lock.reading():
            lock.refuse_reading("a window")  # inside a hold that may write
    with lock.reading():
        with pytest.raises(RuntimeError, match="reading hold"):
            lock.refuse_reading("a window")
        with lock:
            lock.refuse_reading("a window")  # widened for its span


#: Every reading hold of the LCA lock, per file. A reading hold lets the split path process a changed model beside
#: the code under it, so that code must write nothing outside the project lock — no model, no parameter, no
#: registry — unless it takes the lock for writing around that span (engine/lca_lock.py). A window opened under a
#: reading hold raises at run time; the other writers do not, which is what this list is for.
READING_HOLDS = {
    "engine/background.py": 1,  # the scored expand of one process
    "engine/calc_jobs.py": 1,  # a family job with the engine's own compute
    "engine/inventory_per_unit.py": 1,
    "engine/lca.py": 6,  # score and family on the full path, hotspots, contribution tree, stacked bars, flows
    "engine/lca_split.py": 1,  # its own processing, when a writer kept the side door shut
    "engine/montecarlo.py": 1,  # sampling only; the paired comparison applies scenarios and may write
    "engine/phase_attribution.py": 1,
}


def test_every_reading_hold_is_one_somebody_checked() -> None:
    src = Path(__file__).resolve().parents[1] / "src" / "prism_lca"
    found: dict[str, int] = {}
    for path in sorted(src.rglob("*.py")):
        n = len(re.findall(r"_LCA_LOCK\.reading\(\)", path.read_text(encoding="utf-8")))
        if n:
            found[path.relative_to(src).as_posix()] = n
    assert found == READING_HOLDS, (
        "The reading holds of the LCA lock changed. A reading hold lets the split path process a model beside the "
        "code under it: check that nothing under the new one writes a model, a parameter or a registry outside the "
        "project lock — or wrap that write in `with lca._LCA_LOCK:` — then update READING_HOLDS here."
    )
