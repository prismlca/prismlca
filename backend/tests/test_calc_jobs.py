"""Background LCIA jobs (engine/calc_jobs.py + /calc/jobs): start at once, poll, read, cancel
between methods, stale after a change of the model or what it draws on. The calculation itself is stubbed — the job machinery
is what is under test, not Brightway."""

import threading
import time

from fastapi.testclient import TestClient

from prism_lca.engine import calc_jobs, lca, lca_generation
from prism_lca.engine.bootstrap import get_bd


def _stub(gate: threading.Event | None = None):
    def compute(database, code, method, amount, direct_split):  # noqa: ANN001
        if gate is not None:
            gate.wait(5)
        return {
            "activity": {"database": database, "code": code, "name": "stub"},
            "amount": amount,
            "method": list(method),
            "unit": "kg",
            "score": float(len(method)),
        }

    return compute


def test_a_job_runs_method_by_method_and_keeps_its_result() -> None:
    calc_jobs._reset_for_tests()
    job = calc_jobs.start("db", "c", [["a"], ["b", "c"]], compute=_stub(), run_in_thread=False)
    snap = calc_jobs.snapshot(job, with_result=True)
    assert snap["state"] == "done"
    assert snap["progress"] == {"done": 2, "total": 2}
    assert [r["score"] for r in snap["result"]["results"]] == [1.0, 2.0]
    assert snap["stale"] is False
    assert calc_jobs.get(job.id) is job


def test_cancel_lands_between_methods() -> None:
    calc_jobs._reset_for_tests()
    gate = threading.Event()
    job = calc_jobs.start("db", "c", [["a"], ["b"], ["c"]], compute=_stub(gate))
    assert calc_jobs.cancel(job.id) is job
    gate.set()
    for _ in range(100):
        if job.state != "running":
            break
        time.sleep(0.02)
    assert job.state == "cancelled"
    assert job.done == 1  # the method in flight finished, the next never started
    snap = calc_jobs.snapshot(job, with_result=True)
    assert "Cancelled after 1 of 3" in snap["result"]["note"]


def test_a_project_switch_or_model_edit_stops_the_job_between_methods(monkeypatch) -> None:
    calc_jobs._reset_for_tests()
    proj = {"name": "A"}
    monkeypatch.setattr(calc_jobs, "_current_project", lambda: proj["name"])
    calls = {"n": 0}

    def compute(database, code, method, amount, direct_split):  # noqa: ANN001
        calls["n"] += 1
        proj["name"] = "B"  # the app switches projects while the first method computes
        return {"activity": {"database": database, "code": code}, "method": list(method), "unit": "kg", "score": 1.0}

    job = calc_jobs.start("db", "c", [["a"], ["b"]], compute=compute, run_in_thread=False)
    assert job.state == "invalidated"
    assert calls["n"] == 1  # the second method never ran
    assert "active workspace changed" in job.error
    assert job.project == "A"


def _finished(job: calc_jobs.CalcJob) -> str:
    for _ in range(250):
        if job.state != "running":
            break
        time.sleep(0.02)
    return job.state


def test_a_job_that_waited_for_the_lock_checks_cancel_and_workspace_before_processing(monkeypatch) -> None:
    calc_jobs._reset_for_tests()
    processed: list = []
    monkeypatch.setattr(calc_jobs.lca_inputs, "process_hull",
                        lambda seeds: processed.append(seeds) or (frozenset(seeds), ()))
    proj = {"name": "A"}
    monkeypatch.setattr(calc_jobs, "_current_project", lambda: proj["name"])

    with lca._LCA_LOCK:  # another calculation holds the lock while the job waits
        cancelled = calc_jobs.start("db", "c", [["a"]], compute=_stub())
        calc_jobs.cancel(cancelled.id)
    assert _finished(cancelled) == "cancelled" and cancelled.done == 0

    with lca._LCA_LOCK:
        moved = calc_jobs.start("db", "c", [["a"]], compute=_stub())
        proj["name"] = "B"  # a workspace with a database of the same name may be active now
    assert _finished(moved) == "invalidated" and "active workspace changed" in moved.error
    assert processed == []  # neither processed anything

    proj["name"] = "A"
    with lca._LCA_LOCK:
        waited = calc_jobs.start("db", "c", [["a"]], compute=_stub())
        lca_generation.bump(None, model_change=True)  # an import, say: nothing was computed yet to go stale
    assert _finished(waited) == "done" and waited.done == 1


def test_a_job_is_read_back_only_in_its_own_project(monkeypatch) -> None:
    calc_jobs._reset_for_tests()
    proj = {"name": "A"}
    monkeypatch.setattr(calc_jobs, "_current_project", lambda: proj["name"])
    job = calc_jobs.start("db", "c", [["a"]], compute=_stub(), run_in_thread=False)
    assert calc_jobs.get_in_current_project(job.id) is job
    proj["name"] = "B"
    try:
        calc_jobs.get_in_current_project(job.id)
    except Exception as exc:  # noqa: BLE001
        assert getattr(exc, "code", None) == "job_other_project"
    else:
        raise AssertionError("a job of another project was handed out")


def test_an_error_is_carried_to_the_reader() -> None:
    calc_jobs._reset_for_tests()

    def boom(*_a, **_k):  # noqa: ANN002, ANN003
        raise ValueError("no such activity")

    job = calc_jobs.start("db", "c", [["a"]], compute=boom, run_in_thread=False)
    assert job.state == "error"
    assert calc_jobs.snapshot(job)["error"] == "no such activity"


def test_stale_only_after_a_change_of_what_the_job_reads() -> None:
    calc_jobs._reset_for_tests()
    job = calc_jobs.start("db", "c", [["a"]], compute=_stub(), run_in_thread=False)
    assert calc_jobs.snapshot(job)["stale"] is False
    lca.invalidate_lca_cache(databases=["another model"])
    assert calc_jobs.snapshot(job)["stale"] is False  # a write elsewhere leaves the result current
    lca.invalidate_lca_cache(model_change=False, databases=["db"])
    assert calc_jobs.snapshot(job)["stale"] is False  # a scenario window is no change of the model
    lca.invalidate_lca_cache(databases=["db"])
    assert calc_jobs.snapshot(job)["stale"] is True

    job = calc_jobs.start("db", "c", [["a"]], compute=_stub(), run_in_thread=False)
    lca.invalidate_lca_cache()  # a change that names no database counts for every job
    assert calc_jobs.snapshot(job)["stale"] is True


def _writing_into(target: str):
    def compute(database, code, method, amount, direct_split):  # noqa: ANN001
        lca.invalidate_lca_cache(databases=[target])  # someone edits a model while this method computes
        return {"activity": {"database": database, "code": code}, "method": list(method), "unit": "kg", "score": 1.0}

    return compute


def test_a_write_in_another_model_leaves_the_job_running_one_in_its_own_stops_it() -> None:
    calc_jobs._reset_for_tests()
    job = calc_jobs.start("db", "c", [["a"], ["b"], ["c"]], compute=_writing_into("other"), run_in_thread=False)
    assert job.state == "done" and job.done == 3

    job = calc_jobs.start("db", "c", [["a"], ["b"], ["c"]], compute=_writing_into("db"), run_in_thread=False)
    assert job.state == "invalidated" and job.done == 1
    assert "model changed" in job.error


def test_a_write_in_a_database_the_model_draws_on_stops_the_job(project: str) -> None:
    bd = get_bd()
    bd.Database("lib").write({("lib", "x"): {"name": "x", "unit": "kg", "exchanges": []}})
    bd.Database("m").write({("m", "p"): {"name": "p", "unit": "kg", "exchanges": [
        {"input": ("lib", "x"), "amount": 1.0, "type": "technosphere"}]}})
    calc_jobs._reset_for_tests()
    job = calc_jobs.start("m", "p", [["a"], ["b"]], compute=_writing_into("lib"), run_in_thread=False)
    assert job.scope == {"m", "lib"}
    assert job.state == "invalidated" and job.done == 1


def test_a_link_added_since_the_last_processing_is_in_the_job_s_scope(project: str) -> None:
    bd = get_bd()
    bd.Database("lib").write({("lib", "x"): {"name": "x", "unit": "kg", "exchanges": []}})
    bd.Database("lib2").write({("lib2", "y"): {"name": "y", "unit": "kg", "exchanges": []}})
    bd.Database("m").write({("m", "p"): {"name": "p", "unit": "kg", "exchanges": [
        {"input": ("lib", "x"), "amount": 1.0, "type": "technosphere"}]}})
    act = bd.get_activity(("m", "p"))
    act.new_exchange(input=bd.get_activity(("lib2", "y")), amount=1.0, type="technosphere").save()
    assert "lib2" not in (bd.databases["m"].get("depends") or [])  # not processed since the link
    calc_jobs._reset_for_tests()
    job = calc_jobs.start("m", "p", [["a"], ["b"]], compute=_writing_into("lib2"), run_in_thread=False)
    assert job.scope == {"m", "lib", "lib2"}
    assert job.state == "invalidated" and job.done == 1


def test_routes_start_poll_and_cancel(client: TestClient, token: dict[str, str], project: str, monkeypatch) -> None:
    del project
    calc_jobs._reset_for_tests()
    # The route resolves its methods before the job starts, so they have to be installed.
    for name in ("a", "b"):
        get_bd().Method((name,)).write([])
    gate = threading.Event()
    monkeypatch.setattr(calc_jobs.lca, "compute_lcia", _stub(gate))
    r = client.post(
        "/api/v1/calc/jobs", json={"database": "db", "code": "c", "methods": [["a"], ["b"]]}, headers=token
    )
    assert r.status_code == 200, r.text
    body = r.json()
    assert body["state"] == "running"
    assert body["progress"] == {"done": 0, "total": 2}
    job_id = body["job_id"]
    r = client.get(f"/api/v1/calc/jobs/{job_id}", headers=token)
    assert r.status_code == 200 and r.json()["state"] == "running"
    r = client.post(f"/api/v1/calc/jobs/{job_id}/cancel", headers=token)
    assert r.status_code == 200
    gate.set()
    for _ in range(100):
        if client.get(f"/api/v1/calc/jobs/{job_id}", headers=token).json()["state"] != "running":
            break
        time.sleep(0.02)
    final = client.get(f"/api/v1/calc/jobs/{job_id}?result=true", headers=token).json()
    assert final["state"] == "cancelled"
    assert "result" in final
    assert client.get("/api/v1/calc/jobs/nope", headers=token).status_code == 404


def test_running_count_sees_only_jobs_still_computing() -> None:
    """What the app asks before a bridge-launched instance quits for want of use: a job
    still computing is work someone comes back for; a finished one is not."""
    calc_jobs._reset_for_tests()
    assert calc_jobs.running_count() == 0
    gate = threading.Event()
    job = calc_jobs.start("db", "c", [["a"]], compute=_stub(gate))
    assert calc_jobs.running_count() == 1
    gate.set()
    for _ in range(100):
        if calc_jobs.get(job.id).state != "running":
            break
        time.sleep(0.02)
    assert calc_jobs.running_count() == 0


def test_running_route_answers_before_the_job_id_route(client: TestClient, token: dict[str, str], project: str) -> None:
    calc_jobs._reset_for_tests()
    r = client.get("/api/v1/calc/jobs/running", headers=token)
    assert r.status_code == 200
    assert r.json() == {"running": 0}
