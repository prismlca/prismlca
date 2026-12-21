"""When a model a batch run built stops being current (orchestration/basis.py, bindings.py ``outdate_behind`` and
``edited``): a new profile or rule revision that changes what models are built against makes the reviewed and
accepted ones outdated at once — after the person confirmed it — while a change of how runs work (the budget,
products at a time) leaves every model current, also where it is accepted, maintained or restored; and an edit of
the model outside a run, in the canvas, the chat or through an MCP client, makes it outdated at once — and the canvas
learns where the open model stands before that change."""
from __future__ import annotations

import json

import pytest
from maintenance_model import build
from test_orchestration_import import API, H, products
from test_orchestration_work_orders import (
    _binding_states,
    _carry_out,
    _ok,
    _order,
    _setup,
    _targets,
)

from prism_lca.engine import model_fingerprint, reservation
from prism_lca.orchestration import store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _published(pid: str) -> None:
    """The three models as a run publishes them: built on the current profile and rules, with their fingerprint
    taken the way acceptance takes it (with the indicators of the profile revision they were built against);
    m-kids waits for review, m-mild and m-soap are accepted."""
    from prism_lca.orchestration import accepting

    dbs = ("m-mild", "m-kids", "m-soap")
    with store.writing() as conn:
        dep = {"profile_revision": _latest_in(conn, "profile_revision", pid),
               "rule_revision": _latest_in(conn, "rule_revision", pid), "knowledge": []}
        for db in dbs:
            conn.execute("UPDATE binding SET dependency = ? WHERE database = ?", (json.dumps(dep), db))
    fps = {db: model_fingerprint.compute(db, accepting.target(f"b-{db}")["methods"]) for db in dbs}
    with store.writing() as conn:
        for db, fp in fps.items():
            full = dep | {"fingerprint": fp["fingerprint"], "fp_schema": fp["schema"]}
            conn.execute("UPDATE binding SET state = ?, fingerprint = ?, fp_schema = ?, dependency = ? WHERE database = ?",
                         ("needs_review" if db == "m-kids" else "accepted", fp["fingerprint"], fp["schema"],
                          json.dumps(full), db))


def _latest_in(conn, table: str, pid: str) -> str | None:
    row = conn.execute(f"SELECT id FROM {table} WHERE portfolio_id = ? ORDER BY rev DESC LIMIT 1", (pid,)).fetchone()
    return row[0] if row else None


def _profile(client, pid: str, **changes) -> dict:
    return client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()["body"] | changes


# -- what a model is built against ------------------------------------------------------------------------
def test_only_what_models_are_built_against_counts_as_a_change_of_the_profile():
    from prism_lca.orchestration import basis
    from prism_lca.orchestration.profile_format import default_body

    body = default_body(["bg"]) | {"methods": [["test", "gwp"], ["test", "water"]]}
    run_settings = body | {"budget_usd": 80, "concurrency": 8, "roles": {"pilot": "x"}, "pilots_per_family": 0,
                           "followers_start": "new", "share_precedents": False,
                           "cost_cap_per_product_usd": {"pilot": 9, "follower": 9},
                           "done": {"methods_computed": "all", "health_errors": 3, "review": "optional"}}
    assert basis.profile_changes(body, run_settings) == []
    # Ticking the same indicators in another order builds no other model.
    assert basis.profile_changes(body, body | {"methods": [["test", "water"], ["test", "gwp"]]}) == []
    assert basis.profile_changes(body, body | {"methods": [["test", "gwp"]], "boundary": "cradle-to-gate"}) == [
        "indicators", "system boundary"]
    # A setting this build does not know may change a model: it counts.
    assert basis.profile_changes(body, body | {"packaging_rule": "x"}) == ["packaging rule"]
    assert basis.profile_changes(None, body) == ["profile"]


def test_a_rule_change_names_each_line_and_skill_that_changed():
    from prism_lca.orchestration import basis

    def rev(lines, skills):
        return {"rules": json.dumps([{"id": i, "text": t} for i, t in lines]),
                "skills": json.dumps([{"id": i, "name": n, "sha256": h} for i, n, h in skills])}

    old = rev([("R1", "Use DE grid"), ("R2", "Glass is 30 % recycled")], [("s1", "Packaging", "a"), ("s2", "Old", "b")])
    new = rev([("R1", "Use FR grid"), ("R3", "Aerosols: propellant X")], [("s1", "Packaging", "c"), ("s3", "New", "d")])
    assert basis.rule_changes(old, new) == ["R1 changed", "R2 removed", "R3 added", "skill “Packaging” changed",
                                            "skill “Old” removed", "skill “New” added"]
    assert basis.rule_changes(old, old) == [] and basis.rule_changes(None, old)[:1] == ["R1 added"]


# -- a new revision -------------------------------------------------------------------------------------------
def test_a_budget_raised_for_a_paused_run_leaves_every_model_acceptable(client, token, project):
    """Raising the budget is how a run paused for it goes on. It reaches no model: nothing goes outdated, and the
    model waiting for review is still accepted afterwards."""
    pid, _ids = _setup(client, token)
    _published(pid)
    done = _ok(client.post(f"{API}/portfolios/{pid}/profile",
                           json={"body": _profile(client, pid, budget_usd=80, concurrency=8)}, headers=H))
    assert done == {"rev": 2, "created": True, "outdated": 0}
    assert {db: s for db, (s, _) in _binding_states().items()} == {
        "m-mild": "accepted", "m-kids": "needs_review", "m-soap": "accepted"}
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-kids"]}, headers=H))
    assert out["results"][0]["accepted"], out


def test_a_revision_from_before_a_setting_existed_is_no_change_by_itself(client, token, project):
    """A revision written before a key existed lacks it for good (profile_format.py ``ABSENT``). Saving it as the page
    shows it writes no new revision; raising the budget leaves the models built on it acceptable; changing what the
    gap meant still asks first."""
    pid, _ids = _setup(client, token)
    with store.writing() as conn:
        row = conn.execute("SELECT id, body FROM profile_revision WHERE portfolio_id = ?", (pid,)).fetchone()
        old = json.loads(row["body"])
        for key in ("country_of_sale", "allowed_sources", "pilots_per_family"):
            del old[key]
        del old["functional_unit"]["secondary"]
        conn.execute("UPDATE profile_revision SET body = ? WHERE id = ?", (json.dumps(old), row["id"]))
    _published(pid)
    shown = client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()["body"]
    assert (shown["country_of_sale"], shown["allowed_sources"], shown["pilots_per_family"],
            shown["functional_unit"]["secondary"]) == ("", ["product data", "knowledge base", "background database"],
                                                       2, "")
    # Leaving a field without changing it, also with the gaps sent back as gaps.
    for body in (shown, old):
        assert _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": body}, headers=H)) == {
            "rev": 1, "created": False, "outdated": 0}
    assert _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": shown | {"budget_usd": 80}},
                           headers=H)) == {"rev": 2, "created": True, "outdated": 0}
    assert {db: s for db, (s, _) in _binding_states().items()} == {
        "m-mild": "accepted", "m-kids": "needs_review", "m-soap": "accepted"}
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-kids"]}, headers=H))
    assert out["results"][0]["accepted"], out
    r = client.post(f"{API}/portfolios/{pid}/profile", json={"body": shown | {"country_of_sale": "DE"}}, headers=H)
    assert r.status_code == 409 and r.json()["error"]["details"]["change"] == "the country of sale", r.text


def test_changing_the_indicators_asks_first_then_outdates_every_model_built_on_the_old_ones(client, token, project):
    pid, _ids = _setup(client, token)
    _published(pid)
    body = _profile(client, pid, methods=[["test", "gwp"], ["test", "water"]])
    r = client.post(f"{API}/portfolios/{pid}/profile", json={"body": body}, headers=H)
    assert r.status_code == 409, r.text
    err = r.json()["error"]
    assert err["code"] == "revision_outdates_models"
    # All three could go back to review without a run afterwards (returning.py): the page says so.
    assert err["details"] == {"accepted": 2, "waiting": 1, "change": "the indicators", "without_run": 3}
    assert err["message"] == ("Changing the indicators makes 2 accepted models and 1 waiting model outdated: they "
                              "were built before this change.")
    # Refused means refused: no revision, no model touched.
    assert client.get(f"{API}/portfolios/{pid}/profile", headers=H).json()["rev"] == 1
    assert _binding_states()["m-mild"] == ("accepted", None)

    done = _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": body, "confirm": True}, headers=H))
    assert done == {"rev": 2, "created": True, "outdated": 3}
    assert set(_binding_states().values()) == {("stale", "The profile changed: indicators.")}
    out = _ok(client.post(f"{API}/portfolios/{pid}/accept", json={"binding_ids": ["b-m-kids"]}, headers=H))
    assert not out["results"][0]["accepted"] and "indicators" in out["results"][0]["why"]


def test_a_change_of_the_fixed_rules_asks_first_then_outdates(client, token, project):
    pid, _ids = _setup(client, token)
    _published(pid)
    rules = {"skills": [], "rules": ["Aerosols: propellant from dataset X"]}
    r = client.post(f"{API}/portfolios/{pid}/rules", json=rules, headers=H)
    assert r.status_code == 409 and r.json()["error"]["details"]["change"] == "the fixed rules (R1 added)"
    assert r.json()["error"]["details"]["without_run"] == 0  # only a run applies a rule
    assert client.get(f"{API}/portfolios/{pid}/rules", headers=H).json()["rev"] == 0
    done = _ok(client.post(f"{API}/portfolios/{pid}/rules", json=rules | {"confirm": True}, headers=H))
    assert done["outdated"] == 3
    assert _binding_states()["m-kids"] == ("stale", "The fixed rules changed: R1 added.")


def test_a_model_already_outdated_or_still_being_built_is_left_to_its_own_check(client, token, project):
    pid, _ids = _setup(client, token)
    _published(pid)
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'stale', stale_reason = 'The product data changed: volume.' "
                     "WHERE database = 'm-mild'")
        conn.execute("UPDATE binding SET state = 'incomplete' WHERE database = 'm-kids'")
    body = _profile(client, pid, boundary="cradle-to-gate")
    r = client.post(f"{API}/portfolios/{pid}/profile", json={"body": body}, headers=H)
    assert r.json()["error"]["details"] == {"accepted": 1, "waiting": 0, "change": "the system boundary",
                                            "without_run": 0}
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": body, "confirm": True}, headers=H))
    assert _binding_states() == {"m-mild": ("stale", "The product data changed: volume."),
                                 "m-kids": ("incomplete", None),
                                 "m-soap": ("stale", "The profile changed: system boundary.")}


# -- on the way back ------------------------------------------------------------------------------------------
@pytest.mark.parametrize("change", ["budget", "indicators"])
def test_a_work_order_that_leaves_a_model_as_it_was_hands_back_its_acceptance_only_if_the_profile_held(
        client, token, project, change):
    """While a work order maintains a model its binding is incomplete, so a profile change in that time passes it
    by. When the order then leaves the model as it was, the binding goes back to its record — unless what models
    are built against changed meanwhile; the budget is not that."""
    pid, _ids = _setup(client, token)
    _published(pid)
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("x")
    run_h = {**H, "X-Prism-Reservation": held["token"]}
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}}, headers=run_h))
    task = _ok(client.post(f"{API}/runs/{started['run_id']}/next", headers=run_h))["task"]
    begun = _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/begin", json={"lease": task["lease"]},
                            headers=run_h))
    reservation.release(held["token"])
    body = _profile(client, pid, **({"budget_usd": 80} if change == "budget" else {"methods": [["test", "water"]]}))
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": body, "confirm": True}, headers=H))
    assert _binding_states()["m-mild"][0] == "incomplete"
    run_h = {**H, "X-Prism-Reservation": reservation.acquire("x")["token"]}
    for op in begun["ops"]:
        _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/ops/{op['id']}/close",
                        json={"lease": task["lease"], "outcome": "already"}, headers=run_h))
    out = _ok(client.post(f"{API}/tasks/{task['id']}/maintenance/settle",
                          json={"lease": task["lease"], "report": {"passed": True, "gates": []}}, headers=run_h))
    if change == "budget":
        assert out == {"outcome": "unchanged", "binding_state": "accepted"}
    else:
        assert _binding_states()["m-mild"] == ("stale", "Changed meanwhile: profile (indicators).")


def test_after_a_budget_raise_a_work_order_hands_its_model_to_review_and_its_restore_hands_back_the_acceptance(
        client, token, project):
    """A maintained model is still built against the profile it was built against; a budget raised since changes
    nothing of that — the changed model goes to review, not to "outdated", and its restore brings back the
    acceptance it had."""
    pid, _ids = _setup(client, token)
    _published(pid)
    with store.writing() as conn:  # the restore's fingerprint check has tests of its own: here only the profile
        conn.execute("UPDATE binding SET fingerprint = NULL WHERE database = 'm-mild'")
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": _profile(client, pid, budget_usd=80)}, headers=H))
    order = _order(client, pid, selection='product.name = "Shampoo Mild"')
    _ok(client.post(f"{API}/work-orders/{order['id']}/dry-run", headers=H))
    held = reservation.acquire("Green power")
    started = _ok(client.post(f"{API}/work-orders/{order['id']}/start", json={"settings": {}},
                              headers={**H, "X-Prism-Reservation": held["token"]}))
    _carry_out(client, token, started["run_id"], {**H, "X-Prism-Reservation": held["token"]})
    reservation.release(held["token"])
    assert _binding_states()["m-mild"] == ("needs_review", None)
    backup = _targets(_ok(client.get(f"{API}/work-orders/{order['id']}", headers=H)))["Shampoo Mild"]["backup"]["id"]
    plan = _ok(client.post(f"{API}/backups/{backup}/restore-plan", json={"request_id": "req-12345678"}, headers=H))
    _ok(client.post("/api/v1/model/restore", headers={**token, "X-Prism-Turn": plan["op_id"]},
                    json={"database": plan["model"], "point": plan["point"], "expect_content": plan["expect_content"],
                          "force": plan["force"], "source": "ai"}))
    out = _ok(client.post(f"{API}/backups/{backup}/restored", json={"op_id": plan["op_id"]}, headers=H))
    assert (out["binding_state"], out["reason"]) == ("accepted", None)


def test_a_deleted_model_brought_back_after_the_profile_changed_comes_back_outdated(client, token, project):
    from prism_lca.orchestration import bindings

    pid, _ids = _setup(client, token)
    _published(pid)
    snapshot = bindings.snapshot_database("m-mild")
    bindings.remove_database("m-mild")
    body = _profile(client, pid, electricity="residual mix")
    _ok(client.post(f"{API}/portfolios/{pid}/profile", json={"body": body, "confirm": True}, headers=H))
    bindings.restore_database("m-mild", snapshot)
    assert _binding_states()["m-mild"] == ("stale", "Changed meanwhile: profile (electricity).")


# -- an edit outside a run --------------------------------------------------------------------------------------
def _amount(client, token, db: str, amount: float, headers: dict | None = None) -> None:
    _ok(client.post("/api/v1/model/exchanges/amount", headers={**token, **(headers or {})},
                    json={"activity_database": db, "activity_code": "fill", "uid": "fill-1", "amount": amount}))


def test_an_edit_outside_a_run_outdates_a_reviewed_or_accepted_model_at_once(client, token, project):
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.07)
    state, reason = _binding_states()["m-mild"]
    assert state == "stale" and reason.startswith("Changed outside a run: ") and reason.endswith(".")
    assert "0.07" in reason, reason  # the audit line says what changed
    # Taking the edit back makes the model what was accepted again, but not current: it goes the way back like
    # one whose product data changed.
    _ok(client.post("/api/v1/model/undo", json={"database": "m-mild"}, headers=token))
    assert _binding_states()["m-mild"][0] == "stale"
    _ok(client.post("/api/v1/study", json={"database": "m-kids", "goal": "A label claim."}, headers=token))
    assert _binding_states()["m-kids"][0] == "stale"
    assert _binding_states()["m-soap"] == ("accepted", None)  # not touched
    shown = {p["name"]: p["model"] for p in products(client, pid)}
    assert shown["Shampoo Mild"]["state"] == "stale" and "0.07" in shown["Shampoo Mild"]["stale_reason"]


def test_an_undo_or_redo_outdates_like_the_edit_it_repeats(client, token, project):
    pid, _ids = _setup(client, token)
    _amount(client, token, "m-mild", 0.07)  # before publication: no binding is reviewed yet
    _published(pid)
    _ok(client.post("/api/v1/model/undo", json={"database": "m-mild"}, headers=token))
    assert _binding_states()["m-mild"] == ("stale", _binding_states()["m-mild"][1])
    assert _binding_states()["m-mild"][1].startswith("Changed outside a run: Undo: ")
    _published(pid)
    _ok(client.post("/api/v1/model/redo", json={"database": "m-mild"}, headers=token))
    assert _binding_states()["m-mild"][1].startswith("Changed outside a run: Redo: ")


def test_saving_a_value_as_it_was_leaves_the_model_as_it_was_published(client, token, project):
    """A step that changed nothing of the model — an amount saved as it stood — leaves the acceptance where it is:
    an audit line alone is no change."""
    pid, _ids = _setup(client, token)
    _published(pid)
    _amount(client, token, "m-mild", 0.05)  # what "filling" draws already
    assert _binding_states()["m-mild"] == ("accepted", None)
    _amount(client, token, "m-mild", 0.06)
    assert _binding_states()["m-mild"][0] == "stale"


def test_moving_a_process_into_the_library_outdates_every_model_that_drew_on_it(client, token, project):
    """The move re-points the links of the other models that drew on the process: they changed as much as the
    model the process left."""
    from prism_lca.engine.bootstrap import get_bd

    pid, _ids = _setup(client, token)
    build(client, token, db="loose")
    bd = get_bd()
    soap = bd.get_node(database="m-soap", code="fill")
    soap.new_edge(input=bd.get_node(database="loose", code="fill"), amount=0.1, type="technosphere").save()
    _published(pid)
    _ok(client.post("/api/v1/model/activities/to-library", json={"database": "loose", "code": "fill"},
                    headers=token))
    state, reason = _binding_states()["m-soap"]
    assert state == "stale" and reason.startswith("Changed outside a run: Move 'filling' from loose"), reason
    assert _binding_states()["m-mild"] == ("accepted", None)


def test_a_model_being_built_and_a_model_nobody_bound_are_left_alone(client, token, project):
    pid, _ids = _setup(client, token)
    _published(pid)
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'incomplete' WHERE database = 'm-kids'")
    _amount(client, token, "m-kids", 0.09)  # a run's worker writing its own model
    assert _binding_states()["m-kids"] == ("incomplete", None)
    build(client, token, db="loose")
    _amount(client, token, "loose", 0.09)
    assert set(_binding_states()) == {"m-mild", "m-kids", "m-soap"}


# -- what the canvas says before a change -----------------------------------------------------------------------
def _standing(client, db: str) -> dict | None:
    return _ok(client.get(f"{API}/model", params={"database": db}, headers=H))["model"]


def test_the_canvas_learns_where_the_open_model_stands_and_why_it_went_outdated(client, token, project):
    """Before a person changes a model in the canvas, the canvas asks where it stands: accepted or waiting for review
    in which portfolio, for which product. After the change it is outdated, with the step that did it."""
    assert _standing(client, "m-mild") is None and not store.exists()  # asking creates no orchestration data
    pid, ids = _setup(client, token)
    _published(pid)
    mild = _standing(client, "m-mild")
    assert mild == {"state": "accepted", "stale_reason": None, "portfolio": {"id": pid, "name": "Drugstore"},
                    "product": {"id": ids["Shampoo Mild"], "name": "Shampoo Mild"}}
    assert _standing(client, "m-kids")["state"] == "needs_review"
    _amount(client, token, "m-mild", 0.07)
    after = _standing(client, "m-mild")
    assert after["state"] == "stale" and after["stale_reason"].startswith("Changed outside a run: ")
    build(client, token, db="loose")
    assert _standing(client, "loose") is None  # no run built it
    # A deleted model's binding is a tombstone: a new model under the old name is not the one the run built.
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'deleted' WHERE database = 'm-soap'")
    assert _standing(client, "m-soap") is None


def test_an_agent_hears_about_the_model_its_write_would_reach(client, token, project):
    """An agent asks before its first change to a model, so it must hear about the model the write reaches: an input
    a tag selection names by its uid alone belongs to the model that holds it. A name is taken as it is: the caller
    resolves another spelling against the database list first."""
    from prism_lca.engine.bootstrap import get_bd

    pid, _ids = _setup(client, token)
    fill = get_bd().get_node(database="m-kids", code="fill")
    ex = next(e for e in fill.exchanges() if e.get("prism_uid") == "fill-1")
    ex["prism_uid"] = "kids-fill"
    ex.save()
    _published(pid)

    def ask(**params) -> dict:
        return _ok(client.get(f"{API}/model", params=params, headers=H))

    assert ask(database="m-mild")["model"]["state"] == "accepted"
    assert ask(database="M Mild") == {"database": "M Mild", "model": None}
    held = ask(uid="kids-fill")
    assert held["database"] == "m-kids" and held["model"]["state"] == "needs_review"
    assert ask(uid="fill-1") == {"database": None, "model": None}  # two models hold it: no write reaches one
    assert ask(uid="nowhere") == {"database": None, "model": None}
    assert ask(database="no such model") == {"database": "no such model", "model": None}
    for params in ({}, {"database": "m-mild", "uid": "kids-fill"}):
        assert client.get(f"{API}/model", params=params, headers=H).status_code == 422
