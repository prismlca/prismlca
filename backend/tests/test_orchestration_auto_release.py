"""A run that releases its families itself (orchestration/pilot_release.py): a family goes on as soon as its pilots
are built and checked, one with a pilot that did not end well waits for a person, and nothing a person did — a pause,
a family left out — is overruled by it.
"""
from __future__ import annotations

import json

import pytest
from test_orchestration_import import API, H, portfolio, products, run_import, xlsx
from test_orchestration_pilots import _build, _ok, _setup, _take
from test_orchestration_review import GWP, _end, _publish, _signals
from test_orchestration_review import _start as _begin

from prism_lca.engine import reservation
from prism_lca.orchestration import knowledge, pilot_release, precedents, runs, store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _start(client, *, family: str | None = None, **profile):
    pid, by_name = _setup(client, **{"pilots_per_family": 1, "pilot_release": "automatic", **profile})
    ids = [i for n, i in by_name.items() if family is None or n.startswith(family)]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": ids}, headers=H))["run"]
    return pid, by_name, run["id"]


def _run(client, run_id) -> dict:
    return _ok(client.get(f"{API}/runs/{run_id}", headers=H))


def _family(task) -> str:
    return "Shampoo" if task["product_name"].startswith("Shampoo") else "Hand soap"


def _fail(client, task) -> None:
    _ok(client.post(f"{API}/tasks/{task['id']}/move", headers=H, json={
        "lease": task["lease"], "expect": ["provisioning"], "to": "failed", "note": "It broke."}))


def _release(client, run_id, *decisions):
    return client.post(f"{API}/runs/{run_id}/release", headers=H, json={
        "decisions": [{"family": f, "release": r} for f, r in decisions]})


def _events(run_id, kind) -> list[dict]:
    with store.reading() as conn:
        return [json.loads(r[0]) for r in conn.execute(
            "SELECT detail FROM event WHERE run_id = ? AND kind = ? ORDER BY id", (run_id, kind))]


def _half_built(client, *, failed: str = "Hand soap", **profile):
    """A run whose ``failed`` family lost its pilot while the other's was built."""
    pid, by_name, run_id = _start(client, **profile)
    first, second = _take(client, run_id), _take(client, run_id)
    for task in (first, second):
        if _family(task) == failed:
            _fail(client, task)
        else:
            _build(client, task)
    return pid, by_name, run_id


def test_a_run_releases_each_family_as_its_pilots_are_built_and_ends_without_waiting(client, project):
    pid, _, run_id = _start(client)
    first, second = _take(client, run_id), _take(client, run_id)
    assert {first["role"], second["role"]} == {"pilot"}
    _build(client, first, knowledge={"topic": "Bottle material", "statement": "HDPE.", "basis": "Labels.",
                                     "estimated": False})
    # The other family's pilot is still being built: this family's followers start already, from their pilot.
    follower = _take(client, run_id)
    assert follower["role"] == "follower" and _family(follower) == _family(first)
    assert _ok(client.post(f"{API}/tasks/{follower['id']}/start", headers=H))["strategy"] == "copy"
    run = _run(client, run_id)
    assert (run["phase"], run["pilots"]["released"], run["pilots"]["auto"], run["pilots"]["held"]) == ("pilots", 1, 1, 0)
    _build(client, second)
    _build(client, follower)
    while (task := _take(client, run_id)) is not None:
        assert task["role"] == "follower"
        _build(client, task)
    run = _run(client, run_id)
    assert (run["state"], run["phase"], run["counts"]) == ("done", "series", {"finished": 7})
    # Once per family, with what it rested on.
    said = _events(run_id, "auto_released")
    assert sorted(e["family"] for e in said) == ["Hand soap", "Shampoo"]
    assert all(e["pilots"][0]["self_score"] == 80 for e in said)
    # Nobody has looked at the pilot's entry: it stands with the new ones until a person does.
    def listed(**q):
        return _ok(client.get(f"{API}/portfolios/{pid}/knowledge", params=q, headers=H))
    assert listed()["unseen"] == 1 and [e["seen"] for e in listed(group="unseen")["entries"]] == [False]
    _ok(client.post(f"{API}/portfolios/{pid}/knowledge/seen", json={"ids": None}, headers=H))
    assert listed()["unseen"] == 0


def test_every_pilot_of_a_family_counts(client, project):
    _, _, run_id = _start(client, family="Shampoo", pilots_per_family=2)
    first = _take(client, run_id)
    _build(client, first)
    second = _take(client, run_id)
    assert second["role"] == "pilot"
    assert _take(client, run_id) is None and _events(run_id, "auto_released") == []
    _build(client, second)
    assert _take(client, run_id)["role"] == "follower"


def test_a_family_whose_pilot_failed_waits_while_the_rest_is_built(client, project):
    _, _, run_id = _half_built(client)
    built = []
    while (task := _take(client, run_id)) is not None:
        built.append(_family(task))
        _build(client, task)
        run = _run(client, run_id)
        assert run["state"] == "running" and run["pilots"]["held"] == 1
    assert built == ["Shampoo"] * 3
    run = _run(client, run_id)
    assert (run["state"], run["pause_rule"], run["waiting_for_release"]) == ("interrupted", "pilots", True)
    assert run["note"] == pilot_release.HELD_NOTE
    refused = client.post(f"{API}/runs/{run_id}/state", json={"to": "running"}, headers=H)
    assert refused.status_code == 409 and refused.json()["error"]["code"] == "run_pilots_waiting"
    families = {f["family"]: f for f in _ok(client.get(f"{API}/runs/{run_id}/pilots", headers=H))["families"]}
    assert families["Shampoo"]["released_by"] == "auto" and families["Shampoo"]["standing"] is None
    assert families["Hand soap"]["standing"] == "held" and families["Hand soap"]["followers"] == 2
    assert [r["why"] for r in families["Hand soap"]["reasons"]] == ["its model could not be built"]

    out = _ok(_release(client, run_id, ("Hand soap", True)))
    assert (out["state"], out["phase"], out["pilots"]["released"], out["pilots"]["auto"]) == ("running", "series", 2, 1)
    assert _family(_take(client, run_id)) == "Hand soap"


@pytest.mark.parametrize("model,why", [("stale", "its model is outdated"), ("deleted", "its model was deleted")])
def test_a_pilot_whose_model_no_longer_stands_holds_its_family(client, project, model, why):
    _, _, run_id = _start(client, family="Shampoo")
    task = _take(client, run_id)
    _build(client, task)
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = ? WHERE task_id = ?", (model, task["id"]))
    assert _take(client, run_id) is None
    with store.reading() as conn:
        family = pilot_release.undecided(conn, run_id)["Shampoo"]
    assert family["standing"] == "held" and [r["why"] for r in family["reasons"]] == [why]
    # Current again, it is released by itself: Resume is the way on.
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'needs_review' WHERE task_id = ?", (task["id"],))
    assert _run(client, run_id)["waiting_for_release"] is False
    _ok(client.post(f"{API}/runs/{run_id}/state", json={"to": "running"}, headers=H))
    assert _take(client, run_id)["role"] == "follower"


@pytest.mark.parametrize("how", ["pause", "restart"])
def test_a_run_halted_with_a_held_family_keeps_its_reason_and_resumes(client, project, how):
    _, _, run_id = _half_built(client)
    if how == "pause":
        _ok(client.post(f"{API}/runs/{run_id}/state", json={"to": "interrupted", "rule": "budget"}, headers=H))
    else:
        runs.sweep_after_restart()
    run = _run(client, run_id)
    assert run["pause_rule"] == ("budget" if how == "pause" else "restart") and not run["waiting_for_release"]
    # A release meanwhile does not start a run that waits for something else.
    out = _ok(_release(client, run_id, ("Hand soap", True)))
    assert out["state"] == "interrupted" and out["pause_rule"] == run["pause_rule"]
    _ok(client.post(f"{API}/runs/{run_id}/state", json={"to": "running"}, headers=H))
    families = set()
    while (task := _take(client, run_id)) is not None:
        families.add(_family(task))
        _build(client, task)
    assert families == {"Shampoo", "Hand soap"} and _run(client, run_id)["state"] == "done"


def test_a_release_while_the_run_works_decides_the_named_family_only(client, project):
    pid, _, run_id = _start(client)
    first, second = _take(client, run_id), _take(client, run_id)
    _fail(client, first)
    still = _release(client, run_id, (_family(second), True))
    assert still.status_code == 409 and still.json()["error"]["code"] == "run_pilots_open"
    empty = _release(client, run_id)
    assert empty.status_code == 400 and empty.json()["error"]["code"] == "release_empty"
    out = _ok(_release(client, run_id, (_family(first), True)))
    assert (out["state"], out["phase"], out["released"]) == ("running", "pilots", [_family(first)])
    assert _family(_take(client, run_id)) == _family(first)
    # Decided once: a stale page cannot leave out what works already.
    late = _release(client, run_id, (_family(first), False))
    assert late.status_code == 409 and late.json()["error"]["code"] == "release_decided"


def test_a_family_left_out_stays_out_whatever_becomes_of_its_pilot(client, project):
    pid, by_name, run_id = _half_built(client)
    _ok(_release(client, run_id, ("Hand soap", False)))
    with store.writing() as conn:
        conn.execute("UPDATE task SET state = 'finished', result = 'done' WHERE run_id = ? AND state = 'failed'",
                     (run_id,))
    while (task := _take(client, run_id)) is not None:
        assert _family(task) == "Shampoo"
        _build(client, task)
    run = _run(client, run_id)
    assert run["state"] == "done" and run["pilots"]["released"] == 1
    assert run["counts"]["cancelled"] == 2


def test_a_person_s_release_marks_only_its_own_families_entries_as_seen(client, project):
    pid, _, run_id = _start(client)
    first, second = _take(client, run_id), _take(client, run_id)
    for task in (first, second):
        _build(client, task, knowledge={"topic": f"{_family(task)} bottle", "statement": "HDPE.", "basis": "Labels.",
                                        "estimated": False})
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'stale' WHERE task_id = ?", (second["id"],))
    while (task := _take(client, run_id)) is not None:
        _build(client, task)
    _ok(_release(client, run_id, (_family(second), True)))
    seen = {e["topic"]: e["seen"] for e in knowledge.listing(pid)["entries"]}
    assert seen == {f"{_family(first)} bottle": False, f"{_family(second)} bottle": True}


def test_a_run_released_by_hand_does_not_take_an_automatic_release_for_a_person_s(client, project):
    pid, by_name, run_id = _start(client, family="Shampoo")
    _build(client, _take(client, run_id))
    assert _take(client, run_id)["role"] == "follower"
    with store.reading() as conn:
        assert pilot_release.pilots.released_families(conn, pid, True) == {"Shampoo"}
        assert pilot_release.pilots.released_families(conn, pid, False) == set()


def test_a_run_released_by_hand_copies_no_pilot_only_a_run_released(client, project):
    pid, by_name, run_id = _start(client, family="Shampoo")
    pilot = _take(client, run_id)
    _build(client, pilot)
    follower = _take(client, run_id)
    with store.reading() as conn:
        def found(automatic):
            return [c["product_id"] for c in precedents.candidates(
                conn, pid, "Shampoo", follower["product_id"], automatic=automatic)]

        assert found(True) == [pilot["product_id"]]
        assert found(False) == []
    # The task asks by its own run's profile; the same model counts for every run once a person accepted it.
    assert [p["product_id"] for p in precedents.for_tool(follower["id"], None)] == [pilot["product_id"]]
    with store.writing() as conn:
        conn.execute("UPDATE profile_revision SET body = json_set(body, '$.pilot_release', 'manual') WHERE id = "
                     "(SELECT profile_revision_id FROM run WHERE id = ?)", (run_id,))
    assert precedents.for_tool(follower["id"], None) == []
    assert "precedent" not in precedents.start_of(follower["id"])
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'accepted' WHERE product_id = ?", (pilot["product_id"],))
    assert [p["product_id"] for p in precedents.for_tool(follower["id"], None)] == [pilot["product_id"]]


def _pilot(client, *, own_score=70, result=0.25, supplier=None, tolerance=1.5, **profile):
    """The Shampoo family's pilot built with this own score and result; answers the family's standing after it."""
    pid, by_name, run_id = _start(client, family="Shampoo", **profile)
    if supplier is not None:
        for product in by_name.values():
            _ok(client.put(f"{API}/products/{product}/supplier-value", headers=H, json={
                "method": GWP, "value": supplier, "unit": "kg CO2-Eq", "tolerance": tolerance, "source": "PCF"}))
    task = _take(client, run_id)
    _, attempt = _begin(client, task)
    _end(client, task, attempt, "done", own_score)
    _publish(client, task, attempt, _signals(result))
    with store.reading() as conn:
        return run_id, task, pilot_release.undecided(conn, run_id)["Shampoo"]


@pytest.mark.parametrize(("own_score", "standing"), [(30, "held"), (31, "ready")])
def test_a_pilot_its_own_worker_hardly_trusts_holds_its_family(client, project, own_score, standing):
    run_id, task, family = _pilot(client, own_score=own_score)
    assert family["standing"] == standing
    if standing == "held":
        assert [r["why"] for r in family["reasons"]] == ["its own score is only 30 of 100: ok"]
        assert _take(client, run_id) is None
        run = _run(client, run_id)
        assert (run["state"], run["waiting_for_release"], run["pilots"]["held"]) == ("interrupted", True, 1)
        _ok(_release(client, run_id, ("Shampoo", True)))
        assert _take(client, run_id)["role"] == "follower"


@pytest.mark.parametrize(("supplier", "tolerance", "why"), [
    (0.05, 1.5, "its result lies 5.0× above its supplier value"),   # from the value, not from its tolerance
    (0.052, 1.5, None),
    (1.3, 1.5, "its result lies 5.2× below its supplier value"),
    (0.04, 8, None),                                                # tolerated by a person: 6.3× is inside
    (-0.2, 1.5, "its result has another sign than its supplier value, or is zero"),
])
def test_a_pilot_far_off_a_reference_value_holds_its_family(client, project, supplier, tolerance, why):
    _, _, family = _pilot(client, supplier=supplier, tolerance=tolerance)
    assert [r["why"] for r in family["reasons"]] == ([why] if why else [])
    assert family["standing"] == ("held" if why else "ready")


def test_a_literature_range_is_measured_from_its_end(client, project):
    from prism_lca.orchestration import reference_check

    def off(built, low, high):
        return reference_check.far_off({"literature": {"state": "off", "built": built, "itself": [low, high]}})

    assert off(9.9, 1.0, 2.0) is None
    assert off(10.0, 1.0, 2.0) == "its result lies 5.0× above its family's literature range"
    assert off(0.2, 1.0, None) == "its result lies 5.0× below its family's literature range"


def test_an_accepted_pilot_and_a_run_released_by_hand_know_no_extreme_case(client, project):
    run_id, task, family = _pilot(client, own_score=5, supplier=0.01)
    assert family["reasons"][0]["why"].startswith("its result lies 25.0× above its supplier value; its own score")
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'accepted' WHERE product_id = ?", (task["product_id"],))
        assert pilot_release.undecided(conn, run_id)["Shampoo"]["standing"] == "ready"
        conn.execute("UPDATE binding SET state = 'needs_review' WHERE product_id = ?", (task["product_id"],))
        conn.execute("UPDATE profile_revision SET body = json_set(body, '$.pilot_release', 'manual')")
        assert pilot_release.undecided(conn, run_id)["Shampoo"]["reasons"] == []


def test_products_without_a_family_need_no_release(client, project):
    pid = portfolio(client)
    run_import(client, pid, xlsx([["X-1", "Sponge", "Kleen", "Misc", 10, 1.0], ["X-2", "Brush", "Kleen", "Misc", 20, 1.0]]))
    cur = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()
    _ok(client.post(f"{API}/portfolios/{pid}/profile", headers=H, json={
        "body": dict(cur["body"], background={"database": ""}, pilot_release="automatic")}))
    with store.writing() as conn:
        conn.execute("UPDATE product SET family_key = NULL")
    run_id = _ok(client.post(f"{API}/portfolios/{pid}/runs", headers=H, json={
        "product_ids": [p["id"] for p in products(client, pid)]}))["run"]["id"]
    first = _take(client, run_id)
    second = _take(client, run_id)
    _fail(client, first)
    _build(client, second)
    assert _take(client, run_id) is None
    assert _run(client, run_id)["state"] == "done"


def test_more_families_than_a_page_are_all_decided():
    from prism_lca.orchestration.knowledge_routes import ReleaseBody

    body = ReleaseBody(decisions=[{"family": f"F{i}", "release": False} for i in range(5000)])
    assert len(body.decisions) == 5000
    with pytest.raises(ValueError):
        ReleaseBody(decisions=[{"family": f"F{i}"} for i in range(5001)])
    assert ReleaseBody().decisions is None
