"""Waiting for a report's numbers without holding the caller: build in the background, answer in time.

Reading a report needs its data snapshot, and a cold one is a complete study — every variant's LCIA,
the breakdowns, the inventory: a minute on a small comparison, several on a large one over ecoinvent.
The app's own page waits behind a progress bar. A caller with a tool timeout cannot: its call is cut
off, it asks again, and the study starts twice.

So a read first asks `ready_within`. A warm report answers at once. A cold one is built on a thread
of its own while the caller waits a bounded time; if the build is not done by then the caller is told
where it stands and asks again — the same call, which then finds the build running or finished.
A build that failed hands its error to the next caller, once: it is the sentence that says what is
wrong with the report (no reference process, a method that is gone), and worth more than "try again".
"""
from __future__ import annotations

import threading
import time
from collections.abc import Callable
from typing import Any

from prism_lca.engine import left_workspace, report_pipeline, report_snapshot
from prism_lca.engine.report_pipeline import RenderRequest
from prism_lca.engine.report_store import ReportStore

#: The builds in flight or just failed, by snapshot key. One thread per key; entries leave when read.
_builds: dict[tuple, dict[str, Any]] = {}
_lock = threading.Lock()

#: How long a read waits by default before it answers "still computing" — well inside the shortest
#: tool timeout of the clients this is for (60 s).
DEFAULT_WAIT_S = 25.0
MAX_WAIT_S = 45.0


def state_key(database: str, report_id: str) -> tuple:
    report = ReportStore().get(database, report_id)
    return report_snapshot.snapshot_key(database, report_id, report, RenderRequest())


def warm(key: tuple) -> bool:
    """Both halves a read uses are in memory: the judging snapshot and the document's inputs."""
    return report_snapshot.snapshot_get(key) is not None and report_snapshot.memo_get(key) is not None


def judgeable(key: tuple) -> bool:
    """The judging snapshot is in memory — enough for the staleness verdict on a chapter.

    Less than `warm`: the Report page's own staleness check leaves the snapshot behind, while the
    document's inputs are built only for a read or a preview, and a verdict needs none of them.
    """
    return report_snapshot.snapshot_get(key) is not None


def _build(database: str, report_id: str, key: tuple) -> None:
    record = _builds.get(key)
    try:
        report_pipeline.analysis_snapshot(database, report_id, RenderRequest())
        # The snapshot may have outlived the inputs it was built from (the memo is the smaller cache).
        report_pipeline.render_inputs(database, report_id, RenderRequest())
    except Exception as exc:  # noqa: BLE001 — handed to the next caller, who asked for this report
        if record is not None:
            record["error"] = exc
    finally:
        if record is not None:
            record["done"] = True


def ready_within(database: str, report_id: str, wait_s: float = DEFAULT_WAIT_S) -> dict[str, Any] | None:
    """None once the report's numbers are in memory; otherwise where the running build stands.

    Starts the build when none runs. Raises what a finished build failed with.
    """
    key = state_key(database, report_id)
    if warm(key):
        with _lock:
            _builds.pop(key, None)
        return None
    with _lock:
        record = _builds.get(key)
        if record is None:
            # Finished builds nobody came back for (the model moved on, so their key is gone) go now.
            for stale in [k for k, r in _builds.items() if r["done"]]:
                del _builds[stale]
            record = {"done": False, "error": None, "started": time.monotonic()}
            _builds[key] = record
            thread = threading.Thread(
                target=left_workspace.reader(_build),
                args=(database, report_id, key),
                name=f"prism-report-read-{report_id}",
                daemon=True,
            )
            record["thread"] = thread
            thread.start()
    record["thread"].join(max(0.0, min(float(wait_s), MAX_WAIT_S)))
    if record["done"]:
        with _lock:
            _builds.pop(key, None)
        if record["error"] is not None:
            raise record["error"]
        return None
    progress = report_snapshot.build_progress(database, report_id) or {}
    return {
        "elapsed_s": round(time.monotonic() - record["started"], 1),
        **({"done": progress["done"], "total": progress["total"]} if progress else {}),
    }


def steadily[T](
    database: str,
    report_id: str,
    wait_s: float,
    answer: Callable[[dict[str, Any], dict[str, Any], str], T],
) -> tuple[dict[str, Any] | None, T | None]:
    """Build an answer from numbers that are in memory and the same from its first line to its last.

    `answer(report, data, snapshot_id)` is called once the report is warm. An answer takes several
    reads of the report's state (the snapshot, the document typeset from its inputs), and a
    recalculation or a changed scope between two of them would put the tables of one state beside
    the text of another — or make the second read compute a study inside the call. So the state is
    named before and checked after: an answer that straddled a change is thrown away and built again,
    and one that cannot be had in two tries is answered like a cold report, for the caller to ask
    again. Returns `(waiting, None)` or `(None, the answer)`.
    """
    for _attempt in range(2):
        waiting = ready_within(database, report_id, wait_s)
        if waiting is not None:
            return waiting, None
        key = state_key(database, report_id)
        if not warm(key):
            continue
        report, data = report_pipeline.analysis_snapshot(database, report_id, RenderRequest())
        built = answer(report, data, report_snapshot.snapshot_id(key))
        if state_key(database, report_id) == key:
            return None, built
    return {"elapsed_s": 0.0, "changed": "the model or the report's scope changed while it was read"}, None


def computing(progress: dict[str, Any]) -> dict[str, Any]:
    """What a caller is told while the report's numbers are being computed."""
    return {
        "state": "computing",
        "progress": progress,
        "next": (
            "The report's numbers are being computed in the background (a full study: every variant and "
            "indicator). Nothing is lost: send the same call again in about 20 seconds — it is answered "
            "as soon as the numbers are there."
        ),
    }



def forget() -> None:
    """Drop every record — for tests."""
    with _lock:
        _builds.clear()


__all__ = ["DEFAULT_WAIT_S", "MAX_WAIT_S", "computing", "forget", "ready_within", "state_key", "steadily", "warm"]
