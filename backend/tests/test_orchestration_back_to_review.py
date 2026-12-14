"""An outdated model given back to review without a run (orchestration/returning.py): when only its indicators or an
edit outside a run left it behind, it is calculated again as it is and waits for review in a group of its own, with
what changed since a run built it; whatever only a run answers keeps it outdated, with the reason."""
from __future__ import annotations

import json

import pytest
from test_orchestration_export import _csv, _export
from test_orchestration_import import API, H, products
from test_orchestration_outdated import _amount, _binding_states, _ok, _profile, _published, _setup

from prism_lca.engine import model_fingerprint, reservation
from prism_lca.orchestration import accepting, store

GWP = ["test", "gwp"]
WATER = ["test", "water"]


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _water() -> None:
    from prism_lca.engine.bootstrap import get_bd

    bd = get_bd()
    if tuple(WATER) not in bd.methods:
        bd.Method(tuple(WATER)).write([(("biosphere", "co2"), 2.0)])


def _indicators(client, pid: str, methods: list) -> None:
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": _profile(client, pid, methods=methods),
                                                           "confirm": True}, headers=H))


def _signals(profile: dict) -> dict:
    return {"reference": {"code": "fill", "amount": 1, "unit": "kg", "name": "filling"},
            "lead": profile["methods"][0] if profile["methods"] else None,
            "health": {"errors": 0, "warnings": 1},
            "results": [{"method": m, "score": 0.5 * (n + 1), "unit": "kg"} for n, m in enumerate(profile["methods"])]}


def _back(client, pid: str, ids: list[str] | None = None, report: dict | None = None) -> tuple[dict, list[dict]]:
    """Start the run that gives models back, and do for each task what recomputeWork.ts does."""
    held = reservation.acquire("Back to review")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/portfolios/{pid}/back-to-review", json={"binding_ids": ids}, headers=run_h))
    ends = []
    while True:
        task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
        if task is None:
            break
        begun = _ok(client.post(f"{API}/tasks/{task['id']}/back-to-review/begin", json={"lease": task["lease"]},
                                headers=run_h))
        if begun["done"]:
            ends.append(begun)
            continue
        ends.append(_ok(client.post(
            f"{API}/tasks/{task['id']}/back-to-review/settle",
            json={"lease": task["lease"], "report": report or {"passed": True, "first": None, "gates": []},
                  "signals": _signals(begun["profile"])}, headers=run_h)))
    reservation.release(held["token"])
    return started, ends


def _stale_in_queue(client, pid: str) -> list[dict]:
    """The outdated models as the review queue lists them: it lists a model a run published, with its signals."""
    with store.writing() as conn:
        conn.execute("UPDATE binding SET signals = '{}' WHERE signals IS NULL")
    return _ok(client.get(f"{API}/portfolios/{pid}/review", headers=H))["groups"]["stale"]


def _binding(db: str) -> dict:
    with store.reading() as conn:
        row = dict(conn.execute("SELECT * FROM binding WHERE database = ?", (db,)).fetchone())
    for key in ("dependency", "after_build", "signals"):
        row[key] = json.loads(row[key]) if row[key] else None
    return row


def _latest_profile(pid: str) -> str:
    with store.reading() as conn:
        return conn.execute("SELECT id FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                            (pid,)).fetchone()[0]


# -- what may go back --------------------------------------------------------------------------------------------
def test_an_indicator_added_sends_every_outdated_model_back_to_review_without_a_run(client, token, project):
    """The models are what was built; only the water results are missing. Each goes back to review with them,
    fingerprinted with the indicators it is now calculated with, so accepting it holds."""
    pid, _ids = _setup(client, token)
    _water()
    _published(pid)
    _indicators(client, pid, [GWP, WATER])
    assert {s for s, _ in _binding_states().values()} == {"stale"}
    assert _ok(client.get(f"{API}/portfolios/{pid}/back-to-review", headers=H)) == {"back": 3, "stay": 0, "why": []}
    assert [e["needs_run"] for e in _stale_in_queue(client, pid)] == [[]] * 3
    started, ends = _back(client, pid)
    assert started["back"] == 3 and [e["outcome"] for e in ends] == ["returned"] * 3
    run = _ok(client.get(f"{API}/runs/{started['run_id']}", headers=H))
    assert run["kind"] == "recompute" and run["state"] == "done"
    mild = _binding("m-mild")
    assert mild["state"] == "needs_review" and mild["stale_reason"] is None
    assert mild["after_build"]["changes"] == ["indicators added: test › water"]
    assert mild["dependency"]["profile_revision"] == _latest_profile(pid)
    assert accepting.target(mild["id"])["methods"] == [GWP, WATER]
    assert mild["fingerprint"] == model_fingerprint.compute("m-mild", [GWP, WATER])["fingerprint"]
    with store.reading() as conn:
        methods = {r[0] for r in conn.execute("SELECT method FROM idx_result WHERE model = 'm-mild'")}
    assert methods == {json.dumps(GWP), json.dumps(WATER)}
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": [mild["id"]]}, headers=H))
    assert out["accepted"] == 1, out


def test_a_profile_without_indicators_sends_nothing_back(client, token, project):
    """Calculated with none, a model would pass every check, lose its results and show those of its last acceptance:
    with every indicator taken away it stays outdated, and the question before the change does not offer the way."""
    pid, _ids = _setup(client, token)
    _published(pid)
    body = _profile(client, pid, methods=[], method_family="")
    r = client.post(f"{API}/portfolios/{pid}/profile", json={"body": body}, headers=H)
    assert r.status_code == 409 and r.json()["error"]["details"]["without_run"] == 0, r.text
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": body, "confirm": True}, headers=H))
    preview = _ok(client.get(f"{API}/portfolios/{pid}/back-to-review", headers=H))
    assert preview == {"back": 0, "stay": 3, "why": [{"reason": "the profile names no indicators to calculate",
                                                       "models": 3}]}


def test_an_edit_outside_a_run_goes_back_with_what_was_edited(client, token, project):
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    _back(client, pid, ["b-m-mild"])
    mild = _binding("m-mild")
    assert mild["state"] == "needs_review"
    [change] = mild["after_build"]["changes"]
    assert change.startswith("edited outside a run: ") and "0.07" in change, change
    assert not change.endswith("."), change  # a part of a list; the line around it ends the sentence
    assert _binding_states()["m-soap"] == ("accepted", None)  # not asked for, not touched
    # Edited again and given back again: the note keeps what changed since the run built it.
    _water()
    _indicators(client, pid, [GWP, WATER])
    _amount(client, token, "m-mild", 0.08)
    _back(client, pid, ["b-m-mild"])
    # The second edit came after the indicators made the model outdated, so its reason does not quote it: the
    # fingerprint tells that the model changed, not by whom.
    assert _binding("m-mild")["after_build"]["changes"] == [
        change, "indicators added: test › water",
        "the model, or a process or parameter it draws on, changed since it was published"]


@pytest.mark.parametrize("change", ["boundary", "rules"])
def test_what_only_a_run_answers_keeps_the_model_outdated_and_says_so(client, token, project, change):
    pid, _ids = _setup(client, token)
    _published(pid)
    if change == "boundary":
        _ok(client.post(f"{API}/portfolios/{pid}/profile", json={
            "body": _profile(client, pid, boundary="cradle-to-gate"), "confirm": True}, headers=H))
        why = "the profile changed: system boundary"
    else:
        rules = {"rules": [{"id": "R1", "text": "Glass is 30 % recycled."}], "skills": []}
        _ok(client.post(f"{API}/portfolios/{pid}/rules", json=rules | {"confirm": True}, headers=H))
        why = "the fixed rules changed: R1 added"
    preview = _ok(client.get(f"{API}/portfolios/{pid}/back-to-review", headers=H))
    assert preview == {"back": 0, "stay": 3, "why": [{"reason": why, "models": 3}]}
    # The queue says so at each model, so it offers no "Back to review" that would only be refused.
    assert [e["needs_run"] for e in _stale_in_queue(client, pid)] == [[why]] * 3
    r = client.post(f"{API}/portfolios/{pid}/back-to-review", json={"binding_ids": None}, headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "recompute_none", r.text
    assert {s for s, _ in _binding_states().values()} == {"stale"}


def test_a_model_a_running_run_holds_waits_for_it_and_is_not_told_to_rebuild(client, token, project):
    """Held by a run without AI that has not ended, a model needs no new run, only that run's end: the queue says
    so apart from what only a new run answers."""
    pid, _ids = _setup(client, token)
    _water()
    _published(pid)
    _indicators(client, pid, [GWP, WATER])
    held = reservation.acquire("Back to review")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    try:
        _ok(client.post(f"{API}/portfolios/{pid}/back-to-review", json={"binding_ids": ["b-m-mild"]}, headers=run_h))
        stale = {e["model"]: (e["needs_run"], e["held_by_run"]) for e in _stale_in_queue(client, pid)}
    finally:
        reservation.release(held["token"])
    assert stale.pop("m-mild") == ([], True)
    assert stale and all(v == ([], False) for v in stale.values()), stale


def test_a_run_that_takes_up_an_outdated_model_is_told_why(client, token, project):
    """The worker builds on what a person reviewed, perhaps corrected by hand: its briefing says why the model is
    outdated, so it brings it up to date instead of taking the correction for its own earlier mistake."""
    pid, ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    rules = {"rules": [{"id": "R1", "text": "Glass is 30 % recycled."}], "skills": []}
    _ok(client.post(f"{API}/portfolios/{pid}/rules", json=rules | {"confirm": True}, headers=H))
    reasons = {b: r for b, (s, r) in _binding_states().items()}
    assert reasons["m-mild"].startswith("Changed outside a run: ") and "0.07" in reasons["m-mild"]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(ids.values())},
                          headers=H))["run"]
    told = {}
    for task in run["tasks"]:
        told[task["database"]] = _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))["outdated"]
    assert told == reasons | {None: None}  # the product without a model is built new


def test_the_reason_is_read_again_not_trusted(client, token, project):
    """An outdated model's reason names only what made it outdated first: a boundary changed afterwards keeps it
    from going back although its reason speaks of indicators; changed product data does too."""
    pid, ids = _setup(client, token)
    _water()
    _published(pid)
    _indicators(client, pid, [GWP, WATER])
    with store.writing() as conn:
        conn.execute("UPDATE binding SET product_revision_id = 'older' WHERE database = 'm-soap'")
    preview = _ok(client.get(f"{API}/portfolios/{pid}/back-to-review",
                             params={"ids": ["b-m-mild", "b-m-soap"]}, headers=H))
    assert preview["back"] == 1 and preview["stay"] == 1
    assert preview["why"][0]["reason"].startswith("the product data changed")
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={
        "body": _profile(client, pid, boundary="cradle-to-gate"), "confirm": True}, headers=H))
    assert _binding_states()["m-mild"][1] == "The profile changed: indicators."  # the first reason only
    assert _ok(client.get(f"{API}/portfolios/{pid}/back-to-review", headers=H))["back"] == 0


def test_a_change_after_the_run_started_is_checked_again_when_it_ends(client, token, project):
    """The run was created when only the indicators had moved on; by the time a model's turn comes, the profile's
    boundary has too: the model stays outdated, and its reason says why it did not go back."""
    pid, _ids = _setup(client, token)
    _water()
    _published(pid)
    _indicators(client, pid, [GWP, WATER])
    held = reservation.acquire("Back to review")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/portfolios/{pid}/back-to-review", json={"binding_ids": ["b-m-mild"]},
                              headers=run_h))
    task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
    begun = _ok(client.post(f"{API}/tasks/{task['id']}/back-to-review/begin", json={"lease": task["lease"]},
                            headers=run_h))
    assert begun["done"] is False and begun["profile"]["methods"] == [GWP, WATER]
    # A new revision written meanwhile (a person cannot while the run holds the workspace; another process could).
    with store.writing() as conn:
        latest = conn.execute("SELECT * FROM profile_revision WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1",
                              (pid,)).fetchone()
        body = json.loads(latest["body"]) | {"boundary": "cradle-to-gate"}
        conn.execute("INSERT INTO profile_revision (id, portfolio_id, rev, body, created_at, created_by) "
                     "VALUES (?, ?, ?, ?, ?, 'you')", ("pr-late", pid, latest["rev"] + 1, json.dumps(body),
                                                       latest["created_at"]))
    out = _ok(client.post(f"{API}/tasks/{task['id']}/back-to-review/settle",
                          json={"lease": task["lease"], "report": {"passed": True, "gates": []},
                                "signals": _signals(begun["profile"])}, headers=run_h))
    assert out["outcome"] == "skipped" and "system boundary" in out["note"], out
    state, reason = _binding_states()["m-mild"]
    assert state == "stale"
    assert reason == ("The profile changed: indicators. Not back in review without a run: needs a new run: the "
                      "profile changed: system boundary."), reason


def test_a_failed_check_leaves_the_model_outdated_with_the_finding(client, token, project):
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    first = _binding_states()["m-mild"][1]
    report = {"passed": False, "first": "health: check_model_health finds 1 error(s).", "gates": []}
    _started, [end] = _back(client, pid, ["b-m-mild"], report=report)
    assert end["outcome"] == "failed"
    expected = first + " Not back in review without a run: health: check_model_health finds 1 error(s)."
    assert _binding_states()["m-mild"] == ("stale", expected)
    _back(client, pid, ["b-m-mild"], report=report)  # tried again: the reason says it once
    assert _binding_states()["m-mild"] == ("stale", expected)


# -- in review --------------------------------------------------------------------------------------------------
def test_a_model_back_without_a_run_waits_in_its_own_group_and_is_never_accepted_as_green(client, token, project):
    pid, _ids = _setup(client, token)
    _water()
    _published(pid)
    _indicators(client, pid, [GWP, WATER])
    _back(client, pid)
    q = _ok(client.get(f"{API}/portfolios/{pid}/review", headers=H))
    assert {e["model"] for e in q["groups"]["back"]} == {"m-mild", "m-kids", "m-soap"}
    assert q["groups"]["back"][0]["after_build"]["changes"] == ["indicators added: test › water"]
    assert q["counts"]["back"] == 3 and q["counts"]["waiting"] == 3
    assert q["green_waiting"] == [] and not any(q["groups"][g] for g in ("red", "odd", "sample", "yellow"))
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept",
                          json={"binding_ids": ["b-m-mild"], "only_green": True}, headers=H))
    assert out["accepted"] == 0
    assert out["results"][0]["why"].startswith("It went back to review without a run")
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-mild"]}, headers=H))
    assert out["accepted"] == 1
    # Accepted, it still says no run built it — in the export too.
    rows = {r["model"]: r for r in _csv(_export(client, pid)[1])}
    assert rows["m-mild"]["after_build"] == "indicators added: test › water"
    assert rows["m-mild"]["status"] == "accepted"
    shown = {p["name"]: p for p in products(client, pid)}
    assert shown["Shampoo Mild"]["model"]["state"] == "accepted"


def test_a_run_that_builds_the_model_again_clears_the_mark(client, token, project):
    """``after_build`` says no run built the model as it is; a build's publication says one did."""
    from prism_lca.orchestration import bindings

    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    _back(client, pid, ["b-m-mild"])
    with store.writing() as conn:
        run = conn.execute("SELECT * FROM run WHERE kind = 'recompute'").fetchone()
        task = conn.execute("SELECT * FROM task WHERE run_id = ?", (run["id"],)).fetchone()
        conn.execute("INSERT INTO run (id, portfolio_id, title, state, profile_revision_id, rule_revision_id, "
                     "settings, created_at, updated_at) VALUES ('r-build', ?, 'Build', 'running', ?, ?, '{}', "
                     "'2026-01-01', '2026-01-01')", (pid, run["profile_revision_id"], run["rule_revision_id"]))
        conn.execute("INSERT INTO task (id, run_id, product_id, product_revision_id, sort, state, binding_id, lease, "
                     "updated_at) VALUES ('t-build', 'r-build', ?, ?, 0, 'gating', 'b-m-mild', 1, '2026-01-01')",
                     (task["product_id"], task["product_revision_id"]))
        conn.execute("INSERT INTO attempt (id, task_id, n, turn_id, state, finish_status, started_at) VALUES "
                     "('a-build', 't-build', 1, 'turn-build', 'ended', 'done', '2026-01-01')")
        conn.execute("UPDATE binding SET state = 'incomplete' WHERE id = 'b-m-mild'")
    fp = model_fingerprint.compute("m-mild", [GWP])
    out = bindings.publish("t-build", 1, "a-build", fp, {"passed": True, "gates": []}, None)
    assert out["binding_state"] == "needs_review", out
    assert _binding("m-mild")["after_build"] is None
