"""A worker's report that its product belongs to another family (orchestration/family_report.py): asked before
the model is deleted, recorded after, the task waiting for a person; the person moves the products or keeps them,
and the task goes on in the family it has then — or ends when that family has no pilot yet.
"""
from __future__ import annotations

import json

import pytest
from test_orchestration_import import API, H
from test_orchestration_pilots import _build, _ok, _setup, _take

from prism_lca.engine import reservation
from prism_lca.orchestration import store


@pytest.fixture(autouse=True)
def _free():
    reservation._reset_for_tests()
    yield
    reservation._reset_for_tests()


def _task(task_id: str) -> dict:
    with store.reading() as conn:
        row = dict(conn.execute("SELECT * FROM task WHERE id = ?", (task_id,)).fetchone())
    row["plan"] = json.loads(row["plan"]) if row["plan"] else {}
    return row


def _family(product_id: str) -> tuple[str, str]:
    with store.reading() as conn:
        row = conn.execute("SELECT family_key, classification FROM product WHERE id = ?", (product_id,)).fetchone()
    return row["family_key"], row["classification"]


def _in_hand(client, task, model: str) -> str:
    """The task's model made and bound as provision.ts does, and an attempt on it; returns the attempt."""
    birth = f"op-{task['id'][:8]}-{model.replace(' ', '-')}"  # a fresh birth for each model, as provision.ts plans it
    _ok(client.post("/api/v1/databases/foreground", json={"name": model, "birth": birth}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/bind",
                    json={"lease": task["lease"], "database": model, "birth": birth}, headers=H))
    return _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                           json={"lease": task["lease"], "turn_id": f"t-{birth}", "chat_id": "c"},
                           headers=H))["id"]


def _report(client, task, attempt: str, family: str, model: str | None) -> dict:
    """As wrongFamily.ts does it: ask, delete the model, record; then the turn ends and the task moves on."""
    url = f"{API}/tasks/{task['id']}/wrong-family"
    body = {"attempt_id": attempt, "family": family, "reason": "It is a hand soap, not a shampoo: pump, no hair."}
    may = _ok(client.post(url, json={**body, "check": True}, headers=H))
    assert may["database"] == model
    if model:
        _ok(client.post("/api/v1/databases/foreground/delete", json={"database": model, "source": "ai"}, headers=H))
    rec = _ok(client.post(url, json=body, headers=H))
    _ok(client.post(f"{API}/attempts/{attempt}/end", json={"outcome": "answered", "cost_usd": 0.05}, headers=H))
    _ok(client.post(f"{API}/tasks/{task['id']}/after-turn", json={"lease": task["lease"], "attempt_id": attempt},
                    headers=H))
    return rec


def _released_run(client, pid, by_name) -> str:
    """A run of every product whose pilots (one per family) are built and released: its followers are next."""
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values())},
                          headers=H))["run"]
    while (task := _take(client, run["id"])) is not None:
        _build(client, task)
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))
    return run["id"]


def _decisions(client, pid) -> list[dict]:
    return _ok(client.get(f"{API}/portfolios/{pid}/review", headers=H))["decisions"]


def test_a_follower_reports_its_family_waits_and_a_person_moves_it_to_a_released_family(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    run_id = _released_run(client, pid, by_name)
    task = _take(client, run_id)
    while not task["product_name"].startswith("Shampoo"):
        task = _take(client, run_id)
    start = _ok(client.post(f"{API}/tasks/{task['id']}/start", headers=H))
    assert start["strategy"] == "copy"
    attempt = _in_hand(client, task, "Copy")
    url = f"{API}/tasks/{task['id']}/wrong-family"

    # Refusals come before anything is deleted, each with what to do instead.
    for family, reason, code, says in (
            ("Hand soap", " ", "family_report_invalid", "needs the reason"),
            ("Conditioner", "why", "family_report_invalid", "Its families: Hand soap. Name one"),
            ("shampoo", "why", "family_report_invalid", "is the product's family already")):
        r = client.post(url, json={"attempt_id": attempt, "family": family, "reason": reason, "check": True},
                        headers=H)
        assert r.status_code in (400, 409) and r.json()["error"]["code"] == code and says in r.json()["error"]["message"]
    # Recorded only once the model is gone.
    stands = client.post(url, json={"attempt_id": attempt, "family": "Hand soap", "reason": "why"}, headers=H)
    assert stands.status_code == 409 and stands.json()["error"]["code"] == "family_report_model_stands"

    rec = _report(client, task, attempt, "Skin care › hand soap", "Copy")  # by its path, in any case
    assert rec["family"] == "Hand soap" and rec["id"].startswith("D-")
    t = _task(task["id"])
    assert (t["state"], t["binding_id"], "start" in t["plan"]) == ("waiting_for_decision", None, False)
    with store.reading() as conn:
        finish = json.loads(conn.execute("SELECT finish FROM attempt WHERE id = ?", (attempt,)).fetchone()["finish"])
    assert finish["status"] == "waiting" and "belongs to “Hand soap”, not to “Shampoo”" in finish["summary"]
    # Asked again after a lost answer: already recorded, nothing more.
    again = _ok(client.post(url, json={"attempt_id": attempt, "family": "Hand soap", "reason": "why", "check": True},
                            headers=H))
    assert again == {"database": None, "family": "Hand soap", "already": True, "id": rec["id"]}

    (group,) = _decisions(client, pid)
    assert group["report"]["from"] == "Shampoo" and group["report"]["to"] == "Hand soap"
    assert group["report"]["reasons"][0]["reason"].startswith("It is a hand soap")
    # Not answered by a text: that would leave the product where it is.
    text = client.post(f"{API}/portfolios/{pid}/decisions/{group['group_id']}/answer", json={"answer": "Move it."},
                       headers=H)
    assert text.status_code == 409 and text.json()["error"]["code"] == "decision_family_report"

    out = _ok(client.post(f"{API}/portfolios/{pid}/decisions/{group['group_id']}/family",
                          json={"action": "move", "family": "Hand soap"}, headers=H))
    assert out["family"] == "Hand soap" and out["tasks"] == [{"task_id": task["id"], "to": "queued"}]
    assert _family(task["product_id"]) == ("Hand soap", "confirmed")
    t = _task(task["id"])
    assert (t["state"], t["family_key"], t["role"], t["plan"]["wave"]) == ("queued", "Hand soap", "follower", True)
    # Its next attempt starts from the new family's released model.
    start = _ok(client.post(f"{API}/tasks/{task['id']}/start", headers=H))
    assert start["strategy"] == "copy" and start["precedent"]["database"].startswith("Hand soap")
    assert _decisions(client, pid) == []


def test_reports_alike_are_one_decision_and_keeping_them_starts_them_afresh_in_their_family(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    run_id = _released_run(client, pid, by_name)
    shampoos = []
    while (task := _take(client, run_id)) is not None:
        if task["product_name"].startswith("Shampoo"):
            shampoos.append(task)
    first, second = shampoos[:2]
    _report(client, first, _in_hand(client, first, "Copy 1"), "Hand soap", "Copy 1")
    _report(client, second, _in_hand(client, second, "Copy 2"), "Hand soap", "Copy 2")
    (group,) = _decisions(client, pid)
    assert group["product_count"] == 2 and len(group["report"]["reasons"]) == 2
    # A decision need in other words is not taken for the report.
    _ok(client.post(f"{API}/tasks/{shampoos[2]['id']}/start", headers=H))
    other = _in_hand(client, shampoos[2], "Copy 3")
    need = _ok(client.post(f"{API}/attempts/{other}/decisions", json={
        "question": "Does it belong to “Hand soap” rather than to “Shampoo”?", "affects": "x", "consequence": "y",
        "info_needed": "z"}, headers=H))
    assert need["created"] is True

    _ok(client.post(f"{API}/portfolios/{pid}/decisions/{group['group_id']}/family", json={"action": "keep"},
                    headers=H))
    for task in (first, second):
        t = _task(task["id"])
        assert (t["state"], t["family_key"], t["binding_id"]) == ("queued", "Shampoo", None)
        assert _family(task["product_id"]) == ("Shampoo", "confirmed")
        start = _ok(client.post(f"{API}/tasks/{task['id']}/start", headers=H))
        assert start["strategy"] == "copy" and start["precedent"]["database"].startswith("Shampoo")
        brief = _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))
        assert brief["family_check"] is None
        assert any("kept it in “Shampoo”" in a["answer"] for a in brief["previous_attempt"]["answers"])
    # Kept by a person: its worker cannot report it again.
    lease = _take(client, run_id)
    assert lease["id"] in (first["id"], second["id"])
    attempt = _in_hand(client, lease, "Copy again")
    kept = client.post(f"{API}/tasks/{lease['id']}/wrong-family",
                       json={"attempt_id": attempt, "family": "Hand soap", "reason": "why", "check": True}, headers=H)
    assert kept.status_code == 409 and kept.json()["error"]["code"] == "family_report_kept"


def test_a_pilot_that_reports_hands_its_place_on_and_a_family_without_a_pilot_ends_the_task(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    pilot = _take(client, run["id"])
    assert pilot["role"] == "pilot"
    _report(client, pilot, _in_hand(client, pilot, "Pilot"), "none", "Pilot")
    stand_in = [t for t in run["tasks"] if t["id"] != pilot["id"] and _task(t["id"])["role"] == "pilot"]
    assert len(stand_in) == 1 and "takes the place" in _task(stand_in[0]["id"])["plan"]["why"]
    nxt = _take(client, run["id"])
    assert nxt["id"] == stand_in[0]["id"]  # the wave goes on without waiting for the answer

    (group,) = _decisions(client, pid)
    assert group["report"]["to"] is None and "none of the portfolio's families" in group["question"]
    missing = client.post(f"{API}/portfolios/{pid}/decisions/{group['group_id']}/family", json={"action": "move"},
                          headers=H)
    assert missing.status_code == 400 and missing.json()["error"]["code"] == "family_empty"
    out = _ok(client.post(f"{API}/portfolios/{pid}/decisions/{group['group_id']}/family",
                          json={"action": "move", "family": "Conditioner"}, headers=H))
    assert out["tasks"][0]["to"] == "cancelled"
    t = _task(pilot["id"])
    assert t["state"] == "cancelled" and "the next run builds it as that family's pilot" in t["note"]
    assert _family(pilot["product_id"]) == ("Conditioner", "confirmed")


def test_moved_into_a_family_whose_pilots_this_run_builds_it_waits_for_their_release(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values())},
                          headers=H))["run"]
    task = _take(client, run["id"])
    while not task["product_name"].startswith("Shampoo"):
        _build(client, task)
        task = _take(client, run["id"])
    _report(client, task, _in_hand(client, task, "Pilot"), "Hand soap", "Pilot")
    (group,) = _decisions(client, pid)
    _ok(client.post(f"{API}/portfolios/{pid}/decisions/{group['group_id']}/family",
                    json={"action": "move", "family": "Hand soap"}, headers=H))
    t = _task(task["id"])
    assert (t["state"], t["family_key"], t["role"], t["plan"]["wave"]) == ("queued", "Hand soap", "follower", False)


def test_a_published_model_is_never_deleted_for_a_report(client, project):
    pid, by_name = _setup(client, pilots_per_family=0)
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": [by_name["Shampoo Mild"]]},
                          headers=H))["run"]
    built = _build(client, _take(client, run["id"]))
    with store.writing() as conn:
        conn.execute("UPDATE binding SET state = 'stale', stale_reason = 'The profile changed.' WHERE database = ?",
                     (built["database"],))
    again = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": [by_name["Shampoo Mild"]]},
                            headers=H))["run"]
    task = _take(client, again["id"])
    attempt = _ok(client.post(f"{API}/tasks/{task['id']}/attempts",
                              json={"lease": task["lease"], "turn_id": "t-o", "chat_id": "c"}, headers=H))["id"]
    assert _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))["family_check"] is None
    r = client.post(f"{API}/tasks/{task['id']}/wrong-family",
                    json={"attempt_id": attempt, "family": "Hand soap", "reason": "why", "check": True}, headers=H)
    assert r.status_code == 409 and r.json()["error"]["code"] == "family_report_invalid"


def test_the_worker_compares_with_the_family_s_products_and_the_families_of_its_own_category(client, project):
    pid, by_name = _setup(client, pilots_per_family=0)
    first = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": [by_name["Shampoo Repair"]]},
                            headers=H))["run"]
    _build(client, _take(client, first["id"]))
    # Filed in the wrong family: its path is still its own category ("Skin care › Shampoo"), so it cannot tell.
    _ok(client.post(f"{API}/portfolios/{pid}/classify/decide",
                    json={"product_ids": [by_name["Hand soap Rose"]], "family": "Shampoo", "state": "confirmed"},
                    headers=H))
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": [by_name["Hand soap Rose"]]},
                          headers=H))["run"]
    task = _take(client, run["id"])
    brief = _ok(client.get(f"{API}/tasks/{task['id']}/briefing", headers=H))
    assert brief["family"]["path"] == ["Skin care", "Shampoo"]
    assert brief["family_check"] == {
        "family": "Shampoo", "member_count": 4, "more": 0, "families": [],
        # The one with a model first, then by name.
        "members": ["Shampoo Repair", "Shampoo Family", "Shampoo Kids", "Shampoo Mild"],
        # The family its own category's other products were filed in.
        "near": ["Hand soap"]}


def _assumptions(task_id: str) -> list[tuple[str, str | None, str]]:
    """(state, why dropped, target model) of each assumption recorded for the task, oldest first."""
    with store.reading() as conn:
        rows = conn.execute("SELECT state, body, target FROM assumption WHERE task_id = ? ORDER BY created_at, rowid",
                            (task_id,)).fetchall()
    return [(r["state"], (json.loads(r["body"] or "{}")).get("dropped"), json.loads(r["target"])["database"])
            for r in rows]


def test_a_deleted_copy_s_assumptions_are_dropped_and_a_fresh_copy_inherits_its_own(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]
    _build(client, _take(client, run["id"]), assume=[{"code": "p1", "statement": "The cap weighs 3 g."}])
    assert _take(client, run["id"]) is None
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={}, headers=H))

    def copied(task, name: str) -> int:
        """The task's copy made, bound and its assumptions inherited, as provision.ts does."""
        start, birth = _ok(client.post(f"{API}/tasks/{task['id']}/start", headers=H)), f"op-{name.replace(' ', '-')}"
        _ok(client.post("/api/v1/databases/foreground/duplicate",
                        json={"source": start["precedent"]["database"], "name": name, "birth": birth}, headers=H))
        _ok(client.post(f"{API}/tasks/{task['id']}/bind",
                        json={"lease": task["lease"], "database": name, "birth": birth}, headers=H))
        return _ok(client.post(f"{API}/tasks/{task['id']}/inherit", json={
            "lease": task["lease"], "mapping": {"processes": {"p1": "p1-copy"}}}, headers=H))["assumptions"]

    follower = _take(client, run["id"])
    step = _ok(client.post(f"{API}/tasks/{follower['id']}/operations", json={
        "kind": "provision", "target": {"name": "Copy", "birth": "op-Copy", "copy_of": "x"}}, headers=H))
    assert copied(follower, "Copy") == 1
    attempt = _ok(client.post(f"{API}/tasks/{follower['id']}/attempts",
                              json={"lease": follower["lease"], "turn_id": "t-r", "chat_id": "c"}, headers=H))["id"]
    _report(client, follower, attempt, "Hand soap", "Copy")
    # The copy is gone, and with it what it held: its gate must not ask for the cap's block in the next model.
    ((state, dropped, model),) = _assumptions(follower["id"])
    assert (state, model) == ("rendered", "Copy") and dropped.startswith("The model was deleted")
    # The step that made it is closed: the next model is planned anew, under a birth id of its own.
    with store.reading() as conn:
        assert conn.execute("SELECT state FROM operation WHERE id = ?", (step["id"],)).fetchone()[0] == "done"

    (group,) = _decisions(client, pid)
    _ok(client.post(f"{API}/portfolios/{pid}/decisions/{group['group_id']}/family", json={"action": "keep"},
                    headers=H))
    again = _take(client, run["id"])
    while again["id"] != follower["id"]:
        again = _take(client, run["id"])
    # A fresh copy of the same pilot inherits its assumptions afresh, onto the fresh copy.
    assert copied(again, "Copy 2") == 1
    assert [(s, m) for s, _, m in _assumptions(follower["id"])] == [("rendered", "Copy"), ("pending", "Copy 2")]


def test_two_pilots_that_both_report_leave_their_family_a_stand_in(client, project):
    pid, by_name = _setup(client)  # two pilots per family
    shampoo = [i for n, i in by_name.items() if n.startswith("Shampoo")]
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": shampoo}, headers=H))["run"]

    def pilots() -> set[str]:
        return {t["id"] for t in run["tasks"] if _task(t["id"])["role"] == "pilot"}

    first = _take(client, run["id"])
    _report(client, first, _in_hand(client, first, "Pilot 1"), "Hand soap", "Pilot 1")
    assert len(pilots()) == 2  # the other pilot is left
    second = _take(client, run["id"])
    assert second["role"] == "pilot" and second["id"] != first["id"]
    # The first pilot waits for its answer: it is no pilot the family can count on.
    _report(client, second, _in_hand(client, second, "Pilot 2"), "Hand soap", "Pilot 2")
    assert len(pilots() - {first["id"], second["id"]}) == 1


def test_moved_into_a_family_a_person_left_out_at_its_release_it_is_not_built_in_this_run(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    run = _ok(client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": list(by_name.values())},
                          headers=H))["run"]
    while (task := _take(client, run["id"])) is not None:
        _build(client, task)
    _ok(client.post(f"{API}/runs/{run['id']}/release", json={"decisions": [
        {"family": "Hand soap", "release": False}, {"family": "Shampoo", "release": True}]}, headers=H))
    follower = _take(client, run["id"])
    assert follower["product_name"].startswith("Shampoo")
    _report(client, follower, _in_hand(client, follower, "Copy"), "Hand soap", "Copy")
    (group,) = _decisions(client, pid)
    out = _ok(client.post(f"{API}/portfolios/{pid}/decisions/{group['group_id']}/family",
                          json={"action": "move", "family": "Hand soap"}, headers=H))
    # Its pilot was built in this run, but a person did not release the family: a new run builds it as a pilot.
    assert out["tasks"][0]["to"] == "cancelled"
    assert _task(follower["id"])["state"] == "cancelled"


def test_reports_that_name_no_family_stay_apart_and_hold_their_products_out_of_a_new_run(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    run_id = _released_run(client, pid, by_name)
    shampoos = []
    while (task := _take(client, run_id)) is not None:
        if task["product_name"].startswith("Shampoo"):
            shampoos.append(task)
    for n, task in enumerate(shampoos[:2]):
        _report(client, task, _in_hand(client, task, f"Copy {n}"), "none", f"Copy {n}")
    # A toothbrush and a razor that fit none of the families need not fit the same one.
    assert len(_decisions(client, pid)) == 2
    # Nothing is built for a reported product until a person has moved it: a new run does not take it.
    r = client.post(f"{API}/portfolios/{pid}/runs", json={"product_ids": [shampoos[0]["product_id"]]}, headers=H)
    assert r.status_code == 409 and "waits for a person to move it to another family" in r.json()["error"]["message"]


def test_a_task_whose_report_stands_waits_after_a_restart_or_a_stop_instead_of_being_handed_out(client, project):
    pid, by_name = _setup(client, pilots_per_family=1)
    run_id = _released_run(client, pid, by_name)
    task = _take(client, run_id)
    while not task["product_name"].startswith("Shampoo"):
        task = _take(client, run_id)
    attempt = _in_hand(client, task, "Copy")
    url = f"{API}/tasks/{task['id']}/wrong-family"
    body = {"attempt_id": attempt, "family": "Hand soap", "reason": "It is a hand soap."}
    _ok(client.post(url, json={**body, "check": True}, headers=H))
    _ok(client.post("/api/v1/databases/foreground/delete", json={"database": "Copy", "source": "ai"}, headers=H))
    _ok(client.post(url, json=body, headers=H))
    # The app closes before the turn is over: the task is interrupted, the run too; Resume queues it again.
    _ok(client.post(f"{API}/runs/sweep", headers=H))
    assert _task(task["id"])["state"] == "interrupted"
    _ok(client.post(f"{API}/runs/{run_id}/state", json={"to": "running"}, headers=H))
    while (other := _take(client, run_id)) is not None:
        assert other["id"] != task["id"]
    assert (_task(task["id"])["state"], _task(task["id"])["binding_id"]) == ("waiting_for_decision", None)
