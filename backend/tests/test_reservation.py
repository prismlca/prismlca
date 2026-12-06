"""The workspace reservation (engine/reservation.py): while a batch run holds the workspace, every change
that is not the run's is refused with 423 and a sentence, every workspace switch too; the run's own
requests pass, and a request of a run that lost the reservation is refused as such."""
from __future__ import annotations

import pytest

from prism_lca.engine import reservation
from prism_lca.errors import PrismError


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _model(client, token, name, headers=None) -> int:
    return client.post("/api/v1/databases/foreground", json={"name": name}, headers={**token, **(headers or {})}).status_code


def _param(client, token, database, name, amount, headers=None):
    return client.post(
        "/api/v1/params", json={"database": database, "name": name, "amount": amount}, headers={**token, **(headers or {})}
    )


def _acquire(client, token, label="Autumn range") -> dict:
    r = client.post("/api/v1/reservation/acquire", json={"label": label}, headers=token)
    assert r.status_code == 200, r.text
    return r.json()


def _refused(r, code: str = "workspace_reserved") -> str:
    assert r.status_code == (423 if code == "workspace_reserved" else 409), r.text
    error = r.json()["error"]
    assert error["code"] == code, error
    return error["message"]


def test_foreign_changes_are_refused_with_a_sentence_and_the_runs_own_pass(client, token, project):
    assert _model(client, token, "m1") == 200
    held = _acquire(client, token)
    run = {"X-Prism-Reservation": held["token"]}

    message = _refused(_param(client, token, "m1", "mass", 2.0))
    assert "Autumn range" in message and "Stop the run, or take it over" in message
    assert _refused(client.post("/api/v1/databases/foreground", json={"name": "m2"}, headers=token))
    # Undo by a person would take back the run's step: refused like any other change.
    assert client.post("/api/v1/model/undo", json={}, headers=token).status_code in (409, 423)

    # The run's own requests pass.
    assert _param(client, token, "m1", "mass", 2.0, run).status_code == 200
    assert _model(client, token, "m2", run) == 200

    # Reading stays free.
    assert client.get("/api/v1/databases", headers=token).status_code == 200
    assert client.get("/api/v1/reservation", headers=token).json()["reservation"]["label"] == "Autumn range"
    assert "token" not in client.get("/api/v1/reservation", headers=token).json()["reservation"]

    assert client.post("/api/v1/reservation/release", json={"token": held["token"]}, headers=token).json() == {
        "released": True
    }
    assert _param(client, token, "m1", "mass", 3.0).status_code == 200


def test_workspace_switches_and_new_workspaces_are_refused(client, token, project):
    _acquire(client, token)
    _refused(client.post(f"/api/v1/projects/{project}/activate", headers=token))
    _refused(client.post("/api/v1/projects", json={"name": "other-" + project}, headers=token))


def test_impact_methods_and_parameter_recalculation_wait_for_the_run(client, token, project):
    assert _model(client, token, "m1") == 200
    _acquire(client, token)
    _refused(client.post("/api/v1/lcia/method", json={"family": "Mine", "name": "x", "unit": "kg"}, headers=token))
    assert "recalculating parameters" in _refused(client.post("/api/v1/params/recalculate?database=m1", headers=token))


def test_a_method_write_in_flight_finishes_before_a_run_takes_the_workspace(client, token, project):
    import threading

    writing, release, acquired = threading.Event(), threading.Event(), threading.Event()

    def write():
        with reservation.checked_write("changing an impact method"):
            writing.set()
            release.wait(5)

    def take():
        reservation.acquire("Autumn range")
        acquired.set()

    writer = threading.Thread(target=write)
    writer.start()
    assert writing.wait(5)
    taker = threading.Thread(target=take)
    taker.start()
    # The write passed its check before the run asked; the run waits for it instead of slipping in.
    assert not acquired.wait(0.3)
    release.set()
    writer.join(5)
    assert acquired.wait(5)
    taker.join(5)
    with pytest.raises(PrismError) as refused, reservation.checked_write("changing an impact method"):
        pass
    assert refused.value.status_code == 423


def test_a_parameter_window_opens_only_for_the_run(client, token, project):
    from prism_lca.engine import param_window

    held = _acquire(client, token)
    with pytest.raises(Exception) as refused:
        param_window.open_window("m1", "scenario", "S", {}, {})
    assert getattr(refused.value, "code", "") == "workspace_reserved"
    mark = reservation.CURRENT_RESERVATION.set(held["token"])
    try:
        reservation.assert_may_write("a scenario")  # the run's own window would pass this check
    finally:
        reservation.CURRENT_RESERVATION.reset(mark)


def test_a_token_that_is_not_the_current_one_is_refused_even_without_a_reservation(client, token, project):
    assert _model(client, token, "m1") == 200
    held = _acquire(client, token)
    client.post("/api/v1/reservation/release", json={"token": held["token"]}, headers=token)
    stale = {"X-Prism-Reservation": held["token"]}
    message = _refused(_param(client, token, "m1", "mass", 2.0, stale), code="reservation_lost")
    assert "no longer holds the workspace" in message
    _refused(_param(client, token, "m1", "mass", 2.0, {"X-Prism-Reservation": "x" * 500}), code="reservation_lost")
    # Releasing with a wrong token does nothing.
    _acquire(client, token)
    assert client.post("/api/v1/reservation/release", json={"token": "nope"}, headers=token).json() == {
        "released": False
    }


def test_only_one_run_holds_it_and_a_running_import_refuses_it(client, token, project, monkeypatch):
    _acquire(client, token)
    r = client.post("/api/v1/reservation/acquire", json={"label": "second"}, headers=token)
    assert r.status_code == 409 and "already holds" in r.json()["error"]["message"]
    reservation._reset_for_tests()

    from prism_lca.engine import ecoinvent

    monkeypatch.setattr(ecoinvent._status, "state", ecoinvent.JobState.running)
    r = client.post("/api/v1/reservation/acquire", json={"label": "x"}, headers=token)
    assert r.status_code == 409 and r.json()["error"]["code"] == "import_running"


def test_the_runs_chats_are_not_deleted_under_it(client, token, project):
    assert _model(client, token, "m1") == 200
    mine = client.post("/api/v1/ai/chats/m1", json={}, headers=token).json()["id"]
    other = client.post("/api/v1/ai/chats/m1", json={}, headers=token).json()["id"]
    held = _acquire(client, token)
    r = client.post("/api/v1/reservation/chats", json={"token": held["token"], "chat_id": mine}, headers=token)
    assert r.json() == {"ok": True}
    _refused(client.post(f"/api/v1/ai/chats/m1/{mine}/delete", headers=token))
    assert client.post(f"/api/v1/ai/chats/m1/{other}/delete", headers=token).status_code == 200


def test_the_runs_calculations_have_their_own_cancel_channel(client, token, project):
    from prism_lca.api.v1 import calc

    held = _acquire(client, token)
    assert calc._owned("contribution") == "contribution"
    mark = reservation.CURRENT_RESERVATION.set(held["token"])
    try:
        own = calc._owned("contribution")
    finally:
        reservation.CURRENT_RESERVATION.reset(mark)
    assert own.startswith("contribution@run-")
    mine = calc._next_gen(own, "k")
    calc._cancel_channel("contribution")  # the Results page's Cancel
    assert calc._canceller(own, mine, "k")() is False


def test_a_lifecycle_note_carries_the_requests_turn(client, token, project):
    r = client.post("/api/v1/databases/foreground", json={"name": "m-turn"}, headers={**token, "X-Prism-Turn": "op-1"})
    assert r.status_code == 200, r.text
    entries = client.get("/api/v1/model/audit", headers=token).json()
    created = [e for e in entries if e.get("database") == "m-turn"]
    assert created and created[-1].get("turn") == "op-1"


def test_a_model_is_found_by_its_birth_id_after_a_rename_and_a_namesake_is_not(client, token, project):
    r = client.post("/api/v1/databases/foreground", json={"name": "Shampoo", "birth": "op-7"}, headers=token)
    assert r.status_code == 200, r.text
    assert client.get("/api/v1/databases/born/op-7", headers=token).json() == {"database": "Shampoo"}
    r = client.post("/api/v1/databases/foreground/rename", json={"database": "Shampoo", "name": "Shampoo 2"}, headers=token)
    assert r.status_code == 200, r.text
    assert client.get("/api/v1/databases/born/op-7", headers=token).json() == {"database": "Shampoo 2"}
    # A copy is born anew; a model deleted and recreated under the same name is not the run's.
    client.post("/api/v1/databases/foreground/duplicate", json={"source": "Shampoo 2", "name": "Copy"}, headers=token)
    client.post("/api/v1/databases/foreground/delete", json={"database": "Shampoo 2"}, headers=token)
    client.post("/api/v1/databases/foreground", json={"name": "Shampoo 2"}, headers=token)
    assert client.get("/api/v1/databases/born/op-7", headers=token).json() == {"database": None}
    bad = client.post("/api/v1/databases/foreground", json={"name": "x", "birth": "no spaces"}, headers=token)
    assert bad.status_code == 422


def test_reading_a_fingerprint_stays_free_while_a_run_holds_the_workspace(client, token, project):
    assert _model(client, token, "m1") == 200
    _acquire(client, token)
    r = client.post("/api/v1/model/fingerprint", json={"database": "m1"}, headers=token)
    assert r.status_code == 200, r.text
